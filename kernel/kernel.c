/* BICKIRON - milestone 4b: the asm kernel's capabilities, in C.
 *
 * Named for the bickiron: the stake anvil a smith fits into the anvil when the work
 * needs a shape the main face does not have. A kernel is the surface everything else
 * is forged on, and this one is built to be fitted to rather than admired - see
 * D:\AOS\NAMING.md for why the old name could not stay.
 * AOS (the sandbox, chambers and audit log) is the system that will later run
 * on top of this - different layers, not rivals.
 *
 * Ported from the milestone-3 assembly kernel:
 *   E820 memory map -> IDT with 32 exception gates -> PIC remap -> PIT 100 Hz
 *   -> paging with 4 MB pages -> tick test -> deliberate #UD
 *
 * Freestanding: no libc, no headers, no runtime.
 */

typedef unsigned char      u8;
typedef unsigned short     u16;
typedef unsigned int       u32;
typedef unsigned long long u64;

#include "evt.h"          /* M20: machine-readable event records */

#define COM1      0x3F8
#define EXIT_PORT 0x501
#define PAGE_DIR  0x100000

extern u32  isr_table[32];
extern u32  irq_table[16];
extern u32  bios_disk_write(u32 drive, u32 lba, u32 count, u32 buf_phys);
extern u32  bios_test(void);
extern u32  bios_disk_reset(u32 drive);
extern const char *store_fmt_id(void);     /* the on-disk format id, e.g. AOSRS001 */
extern u32 store_fmt_version(void);
extern u32  bios_disk_params(u32 drive);
extern u32  bios_disk_read(u32 drive, u32 lba, u32 count, u32 buf_phys);
extern void isr_irq0(void);

/* keyboard.c - PS/2 input (M28). Absence of a keyboard is never an error: the
 * ring simply stays empty and the shell is fed by serial as it always was. */
extern void kbd_init(void);
extern void kbd_isr(void);
extern int  kbd_ready(void);
extern int  kbd_getc(void);
extern void exception_panic(u32 vector, u32 error, u32 eip);
extern void timer_tick(void);
extern int virtio_test(void);
extern int store_selftest(void);
extern int ahci_test(void);
extern int ahci_present(void);
extern unsigned long long ahci_capacity_sectors(void);
extern const char *ahci_serial(void);
extern const char *ahci_seen_serial(void);
extern const char *ahci_target(void);
extern int ahci_seen_port(void);
extern int ahci_pci_seen(void);
extern int ahci_pci_storage(void);
extern unsigned ahci_bar5(void);
extern unsigned ahci_bar6(void);
extern unsigned ahci_cap(void);
extern unsigned ahci_pi(void);
extern int ahci_ports_present(void);
extern int ahci_ports_started(void);
extern unsigned ahci_first_ssts(void);
extern unsigned ahci_last_is(void);
extern unsigned ahci_id0(void);
extern unsigned ahci_id1(void);
extern unsigned ahci_w10(void);
extern unsigned ahci_w11(void);
extern unsigned ahci_w27(void);
extern unsigned ahci_w28(void);
extern unsigned ahci_last_tfd(void);
extern unsigned ahci_last_serr(void);
extern int ahci_pci_class_count(void);
extern u32 ahci_pci_class_at(int index);
extern const char *blk_name(void);
extern u32 store_count(void);
extern u32 store_fault_mode(void);

typedef struct {
    u32 count;      /* number of E820 entries            */
    u32 addr;       /* physical address of the entries   */
    u32 mem_kb;     /* conventional memory from int 12h  */
    u32 drive;      /* BIOS drive number we were booted from (M24) */
    u32 fb_addr;    /* linear framebuffer address, 0 = none (M27)     */
    u32 fb_pitch;   /* bytes per scanline                            */
    u32 fb_w;       /* pixels across                                 */
    u32 fb_h;       /* pixels down                                   */
    u32 fb_bpp;     /* bits per pixel, expect 32                     */
    u32 fb_mode;    /* 1 = the firmware switched to it (M27 step 2)   */
} boot_info;

typedef struct {
    u64 base;
    u64 length;
    u32 type;
    u32 acpi;
} e820_entry;

static u8 idt[256 * 8] __attribute__((aligned(16)));

/* --- M24: the machine carries its own testimony -------------------------
 * The console text is kept in RAM as it is produced, and on the way out it is
 * handed to the BIOS, which writes it to a reserved area of the medium we were
 * booted from. No USB stack, no AHCI driver - the firmware already has both.
 *
 * Layout on the medium (sectors):
 *   32768          header: magic, length, FNV-1a of the text
 *   32769..32776   the text, one sector per BIOS call
 *
 * One sector per call on purpose: some firmware will not transfer a buffer
 * that crosses a 64 KB boundary, and a single sector cannot.
 */
#define LOG_LBA      32768
#define LOG_SECTORS  8
#define LOG_MAGIC    0x31474F4Cu        /* "LOG1" little-endian */

/* Drive 0x00 is the floppy, so zero cannot mean "unknown". Track validity
 * separately, or a legitimate floppy boot is silently skipped. */
static u32  panic_boot_drive;
static u32  panic_have_drive;
static u8   log_sector[512] __attribute__((aligned(512)));
static char log_text[LOG_SECTORS * 512] __attribute__((aligned(512)));
static u32  log_len;

static void log_char(char c)
{
    if (log_len < sizeof(log_text) - 1) log_text[log_len++] = c;
}

struct idtr {
    u16 limit;
    u32 base;
} __attribute__((packed));

static struct idtr idtr;
static volatile u32 ticks;
static volatile int tests_done;
static u32 e820_count;
static u32 e820_mb;
static int shell_exit;
static u32 heap_arena;          /* set by heap_init, reported by the shell */
static u32 heap_size_bytes;

/* --- port I/O and CPU helpers ----------------------------------------- */
static inline void outb(u16 port, u8 value)
{
    __asm__ __volatile__("outb %0, %1" : : "a"(value), "Nd"(port));
}

static inline u8 inb(u16 port)
{
    u8 value;
    __asm__ __volatile__("inb %1, %0" : "=a"(value) : "Nd"(port));
    return value;
}

static inline void cpu_hlt(void) { __asm__ __volatile__("hlt"); }
static inline void cpu_cli(void) { __asm__ __volatile__("cli"); }

/* --- serial ------------------------------------------------------------ */
static void serial_init(void)
{
    outb(COM1 + 1, 0x00);
    outb(COM1 + 3, 0x80);
    outb(COM1 + 0, 0x01);      /* 115200 baud */
    outb(COM1 + 1, 0x00);
    outb(COM1 + 3, 0x03);      /* 8N1 */
    outb(COM1 + 2, 0xC7);
}

/* clang may emit calls to these even with -ffreestanding; provide them so
 * the link never fails on an undefined symbol. */
void *memset(void *dest, int value, u32 count)
{
    u8 *p = (u8 *)dest;
    while (count--) *p++ = (u8)value;
    return dest;
}

void *memcpy(void *dest, const void *src, u32 count)
{
    u8 *d = (u8 *)dest;
    const u8 *s = (const u8 *)src;
    while (count--) *d++ = *s++;
    return dest;
}

void print(const char *s);      /* declared ahead of the ring buffer that uses it */
static void evt_line(const char *text, u32 len);   /* defined with the evt helpers */

/* --- recent-output ring -------------------------------------------------
 * A panic that says only "vector 13" is nearly useless. This keeps the last
 * few lines the kernel printed so the fault can be printed with its context,
 * which is usually the only clue that survives.
 */
#define PANIC_LINES 12
#define PANIC_WIDTH 60

static char panic_lines[PANIC_LINES][PANIC_WIDTH];
static int  panic_next;
static int  panic_col;
static int  panic_wrapped;
static int  panic_quiet;      /* set while reporting, so the report cannot capture itself */

static void panic_capture(char c)
{
    if (panic_quiet) return;
    if (c == '\r') return;
    if (c == '\n') {
        panic_lines[panic_next][panic_col] = 0;
        panic_next = (panic_next + 1) % PANIC_LINES;
        if (panic_next == 0) panic_wrapped = 1;
        panic_col = 0;
        return;
    }
    if (panic_col < PANIC_WIDTH - 1) {
        panic_lines[panic_next][panic_col++] = c;
    }
}

static void panic_dump_recent(void)
{
    int count = panic_wrapped ? PANIC_LINES : panic_next;
    int i;

    /* Reading the ring while printing into it corrupts both: the report
     * captured itself and the lines came out interleaved. Stop capturing
     * first, then report. */
    panic_quiet = 1;
    print("panic: recent output\r\n");
    for (i = 0; i < count; i++) {
        int index = (panic_next - count + i + PANIC_LINES * 2) % PANIC_LINES;
        print("  | ");
        print(panic_lines[index]);
        print("\r\n");
    }
}

static const char *vector_name(u32 vector)
{
    switch (vector) {
    case 0:  return "divide error";
    case 6:  return "invalid opcode";
    case 8:  return "double fault";
    case 13: return "general protection";
    case 14: return "page fault";
    default: return "exception";
    }
}

/* --- the console, and the two screens it can drive -----------------------
 * The serial log is the test artefact; this is for the humans watching the VM.
 * Same characters, same order, through one cursor - with one of two screens
 * underneath it:
 *
 *   VGA text     the 80x25 buffer at 0xB8000, two bytes a cell. Works on any
 *                machine with a legacy VGA BIOS, and it is what BICKIRON has used
 *                since 0.1.2.
 *   framebuffer  a linear buffer the firmware chose (M27). One byte per channel,
 *                no driver, just stores to memory: 1024x768x24 is 128x48 cells of
 *                8x16, so the console gets more room, pixel scrolling, and a font
 *                this project owns.
 *
 * Which one is used is decided once, in con_init, from what the firmware
 * reported - never by a compile-time switch, because one image has to run on
 * both and the log has to say which happened. NOTHING here feeds back into the
 * serial path, so what verify.py checks stays byte-for-byte unchanged.
 *
 * THE SCREEN IS A HUMAN INTERFACE, NEVER A DEPENDENCY (Decision 24). BICKIRON has
 * to boot, run, record and be auditable with no display at all: no framebuffer,
 * no VGA, no monitor attached. The screen draws characters that are already on
 * their way to the serial log, and it is allowed to do nothing else. Three rules
 * keep it that way, and each of them is a place where the screen could otherwise
 * have taken the machine down:
 *
 *   1. ADOPT ONLY WHAT PROVES IT IS THERE. The framebuffer is written to and read
 *      back before it is used (fb_probe). This runs before paging, where a wild
 *      address cannot fault - it simply fails to store - so the probe is safe to
 *      attempt and its answer can be trusted about presence.
 *   2. A FAULT ON THE SCREEN TURNS THE SCREEN OFF. If an exception is taken while
 *      drawing, the display is dead for good and the record goes to serial alone.
 *      A display that can fault must not be able to take the log down with it, or
 *      the machine resets in a loop with nothing recorded - which is the exact
 *      failure this project keeps paying for.
 *   3. A BUILD WITHOUT IT EXISTS. AOS_SCREEN=0 produces an image that never draws,
 *      and the suite is run that way as well as the normal way.
 */
#define VGA_MEM   ((volatile u16 *)0xB8000)
#define VGA_COLS  80
#define VGA_ROWS  25
#define VGA_ATTR  0x0F          /* white on black */

/* The top three rows are a header, drawn once and never scrolled. The console
 * owns the rows below. Without a reserved region the banner scrolls away in the
 * first second and the machine loses its face. */
#define HEADER_ROWS 3

/* Cell geometry of the 8x16 font, shared by both screens. */
#define GLYPH_W 8
#define GLYPH_H 16

/* Rule 3. Overridable on the compiler's command line: -DAOS_SCREEN=0 builds an
 * image that never draws, so "BICKIRON does not need a screen" is something anyone
 * can check rather than something this comment asserts. */
#ifndef AOS_SCREEN
#define AOS_SCREEN 1
#endif

/* AOS_SELFTEST: 1 (the default) is the build the harness grades. It runs the tick
 * test and the deliberate fault at the end, and lets a silent shell time out so CI
 * terminates. 0 is the build a person sits in front of: the machine reaches the
 * prompt and stays there, with the keyboard live, and never faults itself on
 * purpose. Both get tested - test.sh grades the first, tools/human-check.py drives
 * the second with real keystrokes - because "the installed machine is ready" is a
 * claim about a running system, not about a build. */
#ifndef AOS_SELFTEST
#define AOS_SELFTEST 1
#endif

/* The project's version, supplied by the build from the VERSION file. "0.0-unversioned"
 * is deliberately ugly: a build that forgot to pass it should look wrong rather than
 * claim a number it was not given. */
#ifndef AOS_VERSION
#define AOS_VERSION "0.0-unversioned"
#endif

/* -DAOS_FB_PROBE_LIE=1 makes the framebuffer probe always fail, so the refusal
 * branch can be exercised on a machine whose firmware is telling the truth. That
 * branch is the half of rule 1 that matters - it is what keeps a lying firmware
 * from scribbling over working memory - and a branch nobody can make fail is
 * decoration, not a guard. */
#ifndef AOS_FB_PROBE_LIE
#define AOS_FB_PROBE_LIE 0
#endif

/* -DAOS_SCREEN_FAULT=1 raises #UD inside a drawing primitive, which is the only
 * way to find out whether rule 2 holds: does a display that faults take the
 * record down with it, or does the panic still reach serial while the screen dies?
 * The expected result is a *contained* failure - one boot, one complete panic,
 * 'console: off', and no reset loop. */
#ifndef AOS_SCREEN_FAULT
#define AOS_SCREEN_FAULT 0
#endif

/* A linear framebuffer never lives below the kernel, the page directory or the
 * heap arena; anything reported down there is a firmware mistake, and adopting it
 * would scribble over working memory. 4 MB clears everything BICKIRON places itself. */
#define FB_MIN_ADDR 0x00400000u

static u32 con_row = HEADER_ROWS;   /* cursor in cells, whichever screen is live */
static u32 con_col;
static u32 con_last_step;

/* Rule 2's two flags. screen_dead: the display is gone for good. in_screen: a
 * drawing primitive is running right now, which is how the exception handler can
 * tell a fault that came from the screen from one that came from the kernel. */
static int screen_dead;
static int in_screen;

extern const unsigned char font8x16[95][16];   /* generated by tools/mkfont.py */

static void con_step(u32 step);     /* defined below; con_putc pins it on newline */

/* --- the VGA text screen (unchanged; the console's fallback) -------------- */
static void vga_text_at(u32 row, u32 col, const char *s)
{
    u32 i = row * VGA_COLS + col;

    while (*s && i < (row + 1) * VGA_COLS) {
        VGA_MEM[i++] = (u16)((VGA_ATTR << 8) | (u8)*s++);
    }
}

static void vga_cell(u32 row, u32 col, char c)
{
    if (row < VGA_ROWS && col < VGA_COLS)
        VGA_MEM[row * VGA_COLS + col] = (u16)((VGA_ATTR << 8) | (u8)c);
}

static void vga_scroll_region(void)
{
    u32 i;

    /* Scroll only the console region: rows above HEADER_ROWS are the header. */
    for (i = HEADER_ROWS * VGA_COLS; i < (VGA_ROWS - 1) * VGA_COLS; i++)
        VGA_MEM[i] = VGA_MEM[i + VGA_COLS];
    for (i = (VGA_ROWS - 1) * VGA_COLS; i < VGA_ROWS * VGA_COLS; i++)
        VGA_MEM[i] = (u16)((VGA_ATTR << 8) | ' ');
}

static void vga_clear(void)
{
    u32 i;
    for (i = 0; i < VGA_ROWS * VGA_COLS; i++)
        VGA_MEM[i] = (u16)((VGA_ATTR << 8) | ' ');
}

/* Row 0, col 78: written straight to the buffer, before anything is initialised,
 * without scrolling and without touching the serial port. */
static void vga_step_at(u32 step)
{
    u32 c = 78;

    VGA_MEM[c]     = (u16)((0x0F << 8) | (u8)('0' + (step / 10) % 10));
    VGA_MEM[c + 1] = (u16)((0x0F << 8) | (u8)('0' + step % 10));
}

/* --- the framebuffer (M27) ----------------------------------------------
 * fb_base is the switch: zero means "no screen of this kind, use the text
 * buffer", and every console write asks it. Nothing else in the kernel needs to
 * know which screen is live.
 */
static u8 *fb_base;
static u32 fb_pitch;    /* bytes per scanline */
static u32 fb_bypp;     /* bytes per pixel: 3 at 24bpp, 4 at 32bpp */
static u32 fb_cols;     /* cells across */
static u32 fb_rows;     /* cells down */

/* Fill a byte range of the framebuffer. Four bytes at a time when the geometry
 * allows it: this memory is above 0xF0000000 and the page tables mark that
 * uncached, so a scroll is about 2 MB of stores and byte-at-a-time was visibly
 * slow inside the VM. */
static void fb_fill(u32 offset, u32 bytes, u8 value)
{
    u32 word = (u32)value * 0x01010101u;

    if (((offset | bytes) & 3) == 0) {
        volatile u32 *p = (volatile u32 *)(fb_base + offset);
        u32 n = bytes >> 2, i;
        for (i = 0; i < n; i++) p[i] = word;
    } else {
        u32 i;
        for (i = 0; i < bytes; i++) fb_base[offset + i] = value;
    }
}

/* One character cell: 8 pixels by 16 rows of the generated font, most
 * significant bit leftmost. VBE 24bpp stores BGR, but this console draws white
 * on black, so every channel gets the same byte and the channel order cannot
 * matter - a deliberate simplification, not an oversight. The day colour
 * arrives, this is the function that learns about it.
 *
 * A code the font does not carry draws '?', so a stray byte is visible instead
 * of leaving a silent hole in the output. */
static void __attribute__((noinline)) fb_glyph(u32 row, u32 col, char ch)
{
    const unsigned char *glyph;
    u32 x, y, gy, gx, code;

    if (row >= fb_rows || col >= fb_cols) return;   /* a bad cell writes nothing */

    code = (unsigned char)ch;
    if (code < 32 || code > 126) code = (u32)'?';
    glyph = font8x16[code - 32];

    x = col * GLYPH_W;
    y = row * GLYPH_H;
    for (gy = 0; gy < GLYPH_H; gy++) {
        u8 *dst = fb_base + (y + gy) * fb_pitch + x * fb_bypp;
        u32 bits = glyph[gy];
        for (gx = 0; gx < GLYPH_W; gx++) {
            u8 value = (bits & (0x80u >> gx)) ? (u8)0xFF : (u8)0x00;
            u32 i;
            for (i = 0; i < fb_bypp; i++) dst[gx * fb_bypp + i] = value;
        }
    }
}

static void fb_text_at(u32 row, u32 col, const char *s)
{
    while (*s && col < fb_cols) fb_glyph(row, col++, *s++);
}

static void fb_scroll_region(void)
{
    u32 row_bytes = fb_pitch;
    u32 first = HEADER_ROWS * GLYPH_H;      /* first pixel row that moves */
    u32 last  = fb_rows * GLYPH_H;          /* one past the console */
    u32 bytes = (last - first - GLYPH_H) * row_bytes;
    u8 *dst = fb_base + first * row_bytes;
    u8 *src = dst + GLYPH_H * row_bytes;

    if ((((u32)dst | bytes) & 3) == 0) {
        volatile u32 *d = (volatile u32 *)dst;
        volatile u32 *s = (volatile u32 *)(void *)src;
        u32 n = bytes >> 2, i;
        for (i = 0; i < n; i++) d[i] = s[i];
    } else {
        u32 i;
        for (i = 0; i < bytes; i++) dst[i] = src[i];
    }
    fb_fill((last - GLYPH_H) * row_bytes, GLYPH_H * row_bytes, 0);
}

/* --- the console: one cursor, whichever screen is underneath ------------- */
static u32 con_cols(void) { return fb_base ? fb_cols : VGA_COLS; }
static u32 con_rows(void) { return fb_base ? fb_rows : VGA_ROWS; }

/* Every drawing primitive goes through these two, so rule 2 is enforced in one
 * place: once screen_dead is set, nothing reaches a display again. in_screen is
 * raised around the work so a fault inside a store is identifiable as ours. */
static void __attribute__((noinline)) con_cell(u32 row, u32 col, char c)
{
    if (screen_dead) return;
    in_screen = 1;
    /* The injected fault waits for step 6: before the IDT is installed there is no
     * handler at all, so a fault is a triple fault and the record dies with it -
     * true of any bug that early, and nothing to do with the screen. */
    if (AOS_SCREEN_FAULT && con_last_step >= 6) __asm__ __volatile__("ud2");
    if (fb_base) fb_glyph(row, col, c);
    else         vga_cell(row, col, c);
    in_screen = 0;
}

static void __attribute__((noinline)) con_text_at(u32 row, u32 col, const char *s)
{
    if (screen_dead) return;
    in_screen = 1;
    if (fb_base) fb_text_at(row, col, s);
    else         vga_text_at(row, col, s);
    in_screen = 0;
}

/* What the machine says about itself, before it says anything else.
 *
 * It says "booting", not "installing": this kernel loads itself and writes
 * nothing to any disk, and rule 2 of the node charter is no lies. The word
 * becomes true the day there is an installer to go with it (M15).
 */
static void con_banner(void)
{
    /* The version is not written here, and not written twice. The build reads the VERSION
     * file in the repository root and passes it as -DAOS_VERSION, so the number a person
     * reads on the screen is the number in the tree. A banner with a hand-typed version in
     * it is a banner that lies the first time somebody forgets. */
    static const char *const lines[3] = {
        "BICKIRON " AOS_VERSION " - an AOS system",
        "booting from removable disk - nothing is written to it",
        "every action is recorded - and this is " AOS_VERSION
    };
    u32 i;

    for (i = 0; i < 3; i++) con_text_at(i, 1, lines[i]);
}

/* Does this machine have a framebuffer we are actually looking at?
 *
 * "There is one" is not the question: a framebuffer we did not switch to is a
 * buffer nobody can see, and drawing to it would leave the screen blank while
 * the log claimed the console had moved. So both halves are required - the
 * address the firmware reported, and the flag saying the mode was set - and
 * anything implausible (a depth we cannot write, a buffer smaller than the text
 * console it replaces) is refused rather than half-used - and, since rule 1, a
 * buffer that does not read back is refused too. */

/* Rule 1. Write a sentinel to the first and the last byte of the buffer and read
 * it back. A display that is not there cannot store it; a display that is there
 * returns it. Running before paging is what makes this safe to attempt at all - a
 * wild address is not a fault down here, only a failed store - and it is the one
 * moment in the boot where the question "is this really memory" can be asked
 * without risking the machine to find out. */
static int fb_probe(u32 addr, u32 pitch, u32 w, u32 h, u32 bypp)
{
    volatile u8 *base;
    u32 last;
    int ok;

    if (addr < FB_MIN_ADDR) return 0;
    last = (h - 1) * pitch + (w - 1) * bypp;

    base = (volatile u8 *)addr;
    in_screen = 1;
    base[0] = 0xA5;
    base[last] = 0x5A;
    ok = (base[0] == 0xA5) && (base[last] == 0x5A);
    if (AOS_FB_PROBE_LIE) ok = 0;
    base[0] = 0;
    base[last] = 0;
    in_screen = 0;
    return ok;
}

static int con_take_framebuffer(const boot_info *bi)
{
    u32 bypp;

    if (!AOS_SCREEN) return 0;              /* rule 3: this image does not draw */
    if (!bi->fb_addr || !bi->fb_mode) return 0;
    if (bi->fb_bpp != 24 && bi->fb_bpp != 32) return 0;
    bypp = bi->fb_bpp / 8;
    if (bi->fb_w < VGA_COLS * GLYPH_W) return 0;
    if (bi->fb_h < VGA_ROWS * GLYPH_H) return 0;
    if (bi->fb_pitch < bi->fb_w * bypp) return 0;
    if (!fb_probe(bi->fb_addr, bi->fb_pitch, bi->fb_w, bi->fb_h, bypp)) return 0;

    fb_base  = (u8 *)bi->fb_addr;
    fb_pitch = bi->fb_pitch;
    fb_bypp  = bypp;
    fb_cols  = bi->fb_w / GLYPH_W;
    fb_rows  = bi->fb_h / GLYPH_H;
    return 1;
}

static void con_init(const boot_info *bi)
{
    if (con_take_framebuffer(bi)) fb_fill(0, fb_rows * GLYPH_H * fb_pitch, 0);
    else                          vga_clear();
    con_row = HEADER_ROWS;
    con_col = 0;
    con_banner();
}

/* noinline matters here: serial_putc is called from every print/put_dec/put_hex
 * call site in kmain and shell. Once it grew to include the screen path the
 * compiler inlined it into hundreds of sites and .text jumped from 24 KB to 98
 * KB. Keeping the console writers out of line costs a call per character and
 * keeps the image inside the boot window. */
static void __attribute__((noinline)) con_putc(char c)
{
    if (c == '\r') {
        con_col = 0;
        return;
    }
    if (c == '\n') {
        con_col = 0;
        con_row++;
    } else if (c == '\b') {
        if (con_col) con_col--;
        else if (con_row) { con_row--; con_col = con_cols() - 1; }
        /* Erase the cell we moved back onto, but never into the header. */
        if (con_row >= HEADER_ROWS) con_cell(con_row, con_col, ' ');
    } else {
        con_cell(con_row, con_col, c);
        if (++con_col >= con_cols()) { con_col = 0; con_row++; }
    }
    while (con_row >= con_rows()) {
        if (!screen_dead) {
            in_screen = 1;
            if (fb_base) fb_scroll_region();
            else         vga_scroll_region();
            in_screen = 0;
        }
        con_row--;
    }

    /* Pinned AFTER the scroll: writing it before means the shift erases it,
     * which is exactly what happened the first time. Top-right, so the number
     * survives a full screen of output. */
    con_step(con_last_step);
}

/* On a board with no UART at 0x3F8 the line-status register returns whatever
 * the chipset gives for an unimplemented port. If that is 0x00, the transmit
 * wait below never completes: the kernel spins at the first character, before
 * anything reaches the screen, and a firmware watchdog turns the hang into a
 * boot loop. QEMU always provides a UART, so this can only bite on metal.
 *
 * Three changes: the wait is bounded, a dead port is remembered, and the VGA
 * write happens FIRST so the screen shows how far the kernel got even when the
 * serial line is the thing that is broken.
 */
#define SERIAL_SPIN_LIMIT 200000

/* Zero-initialised on purpose: kmain clears .bss before anything else runs, so a
 * flag that defaults to 1 in .data would be the one thing that survived. */
static int serial_dead;

/* The screen is written FIRST, and that order survives Decision 24 only because of
 * what the console now guarantees: a framebuffer that was probed and proved, writes
 * bounded by geometry, no firmware call, no loop that cannot end, and a fault gate
 * that kills the display rather than the record. The original reason still holds on
 * metal - a machine with a dead UART should still show how far it got - and a display
 * that cannot fault or block cannot cost the record anything by going first. */
static void __attribute__((noinline)) serial_putc(char c)
{
    con_putc(c);
    panic_capture(c);
    log_char(c);

    if (!serial_dead) {
        u32 spins = 0;

        while ((inb(COM1 + 5) & 0x20) == 0) {
            if (++spins > SERIAL_SPIN_LIMIT) {
                serial_dead = 1;    /* give up once, then stop trying */
                return;
            }
        }
        outb(COM1, (u8)c);
    }
}

void print(const char *s)
{
    while (*s) serial_putc(*s++);
}

/* Screen-only marker. Never touches the serial port, so it cannot change what
 * verify.py checks - and on metal it is the only evidence left when a hang or a
 * reset happens before the panic path can report anything. */
static void con_note(const char *s)
{
    con_putc('[');
    while (*s) con_putc(*s++);
    con_putc(']');
    con_putc('\r');
    con_putc('\n');
}

/* The step counter, drawn top-right. It is the whole diagnosis on a machine we
 * cannot see into: the coarse notes say which phase, this says which statement.
 *
 *   01 kmain entered        08 e820 done
 *   02 .bss cleared         09 paging on
 *   03 screen ready         10 heap
 *   04 serial ready         11 virtio probed
 *   05 first print          12 store tested
 *   06 idt ready            13 interrupts on
 *   07 pit started          14 shell
 *
 * Steps 01 and 02 are written before the screen's geometry is known, so on a
 * framebuffer boot they land in the dead text buffer and the first number seen
 * on screen is 03. Nothing is lost: both steps are already on the serial log as
 * the entry beacons, and the work between them is a .bss clear that cannot hang.
 */
static void con_step(u32 step)
{
    con_last_step = step;       /* the record, not the screen: this always happens */
    if (screen_dead) return;
    in_screen = 1;
    if (fb_base) {
        u32 col = fb_cols > 2 ? fb_cols - 2 : 0;
        fb_glyph(0, col,     (char)('0' + (step / 10) % 10));
        fb_glyph(0, col + 1, (char)('0' + step % 10));
    } else {
        vga_step_at(step);
    }
    in_screen = 0;
}

void put_dec(u32 value)
{
    char buffer[11];
    int i = 0;

    if (value == 0) {
        serial_putc('0');
        return;
    }
    while (value > 0) {
        buffer[i++] = (char)('0' + (value % 10));
        value /= 10;
    }
    while (i-- > 0) serial_putc(buffer[i]);
}

void put_hex(u32 value)
{
    int shift;
    for (shift = 28; shift >= 0; shift -= 4) {
        u32 digit = (value >> shift) & 0xF;
        serial_putc(digit < 10 ? (char)('0' + digit) : (char)('a' + digit - 10));
    }
}

/* --- machine-readable events (M20) --------------------------------------
 * The prose above is for humans. These records are for the agent: fields it
 * can assert on, instead of sentences it has to match. The hash covers the
 * line up to " hash=", so a truncated record cannot still verify.
 */
static u32 evt_seq;
static u32 evt_h;

static void __attribute__((noinline)) evt_char(char c)
{
    serial_putc(c);
    evt_h = (evt_h ^ (u8)c) * 16777619u;
}

static void evt_puts(const char *s)
{
    while (*s) evt_char(*s++);
}

static void evt_dec(u32 v)
{
    char buf[11];
    int i = 0;

    if (!v) { evt_char('0'); return; }
    while (v) { buf[i++] = (char)('0' + (v % 10)); v /= 10; }
    while (i-- > 0) evt_char(buf[i]);
}

static void evt_hex(u32 v)
{
    int shift;

    evt_puts("0x");
    for (shift = 28; shift >= 0; shift -= 4) {
        u32 digit = (v >> shift) & 0xF;
        evt_char(digit < 10 ? (char)('0' + digit) : (char)('a' + digit - 10));
    }
}

void evt_begin(const char *id)
{
    evt_h = 2166136261u;            /* FNV-1a offset basis */
    evt_seq++;
    evt_puts("evt id=");
    evt_puts(id);
    evt_puts(" seq=");
    evt_dec(evt_seq);
}

void evt_u32(const char *key, unsigned value)
{
    evt_char(' ');
    evt_puts(key);
    evt_char('=');
    evt_dec(value);
}

void evt_hex32(const char *key, unsigned value)
{
    evt_char(' ');
    evt_puts(key);
    evt_char('=');
    evt_hex(value);
}

void evt_str(const char *key, const char *value)
{
    evt_char(' ');
    evt_puts(key);
    evt_char('=');
    evt_puts(value);
}

void evt_end(void)
{
    u32 v = evt_h;
    int i;

    /* chk=, not hash=: several events carry a field called `hash` (the payload
     * hash), and one line cannot have two fields with the same key. Found the
     * moment the first virtio record printed two of them.
     *
     * Written with serial_putc, not evt_char: the checksum is not part of what
     * the checksum covers. */
    serial_putc(' '); serial_putc('c'); serial_putc('h'); serial_putc('k');
    serial_putc('='); serial_putc('0'); serial_putc('x');
    for (i = 7; i >= 0; i--) {
        u32 digit = (v >> (i * 4)) & 0xF;
        serial_putc(digit < 10 ? (char)('0' + digit) : (char)('a' + digit - 10));
    }
    serial_putc('\r');
    serial_putc('\n');
}

/* A record of what was typed, emitted by the shell when a line is submitted.
 *
 * Two decisions worth keeping: it is written at COLUMN ZERO, because a record that
 * starts mid-line cannot be checksummed on the host and therefore disappears from
 * verification without a word (the first version of M28 proved that); and the text
 * is HEX, so a space, a quote or a control character cannot break the field it sits
 * in. The echoed characters just above the record are the readable copy. */
static void evt_line(const char *text, u32 len)
{
    static const char digits[] = "0123456789abcdef";
    char hex[64 * 2 + 1];
    u32 i;

    if (len > 64) len = 64;
    for (i = 0; i < len; i++) {
        hex[i * 2]     = digits[((u8)text[i]) >> 4];
        hex[i * 2 + 1] = digits[((u8)text[i]) & 0x0F];
    }
    hex[len * 2] = 0;

    evt_begin("input.line");
    evt_u32("keys", len);
    evt_str("hex", hex);
    evt_end();
}

/* --- IDT --------------------------------------------------------------- */
static void idt_set(int vector, u32 handler)
{
    u8 *entry = idt + vector * 8;

    entry[0] = (u8)(handler & 0xFF);
    entry[1] = (u8)((handler >> 8) & 0xFF);
    entry[2] = 0x08;                 /* kernel code selector */
    entry[3] = 0x00;
    entry[4] = 0x00;
    entry[5] = 0x8E;                 /* present, ring 0, 32-bit interrupt gate */
    entry[6] = (u8)((handler >> 16) & 0xFF);
    entry[7] = (u8)((handler >> 24) & 0xFF);
}

static void idt_install(void)
{
    int i;

    for (i = 0; i < 32; i++) idt_set(i, isr_table[i]);
    /* All sixteen IRQ vectors, not just the timer. An uninstalled gate turns a
     * spurious IRQ7 into a #GP before the kernel has printed a single tick. */
    for (i = 0; i < 16; i++) idt_set(32 + i, irq_table[i]);

    idtr.limit = (u16)(sizeof(idt) - 1);
    idtr.base = (u32)idt;
    __asm__ __volatile__("lidt %0" : : "m"(idtr));
}

/* --- 8259 PIC ---------------------------------------------------------- */
static void pic_remap(void)
{
    outb(0x20, 0x11); outb(0xA0, 0x11);
    outb(0x21, 0x20); outb(0xA1, 0x28);
    outb(0x21, 0x04); outb(0xA1, 0x02);
    outb(0x21, 0x01); outb(0xA1, 0x01);
    /* IRQ0 (timer) and IRQ1 (keyboard, M28). Nothing else is unmasked: an
     * interrupt nobody handles is a surprise in the record, not a feature. */
    outb(0x21, 0xFC);
    outb(0xA1, 0xFF);
    kbd_init();
}

/* --- PIT --------------------------------------------------------------- */
static void pit_start(void)
{
    u16 divisor = 11932;           /* 1193182 / 11932 ~ 100 Hz */

    outb(0x43, 0x36);
    outb(0x40, (u8)(divisor & 0xFF));
    outb(0x40, (u8)(divisor >> 8));
}

/* --- E820 -------------------------------------------------------------- */
/* What the CONSOLE is doing, as opposed to what the firmware offered: two different
 * facts, and a log that conflated them would claim a screen nobody is drawing on. */
static const char *con_state(const boot_info *bi)
{
    if (fb_base) return "framebuffer, drawing here";
    if (!AOS_SCREEN) return "VGA text - this build has no screen support";
    if (screen_dead) return "off - a fault came from it";
    if (!bi->fb_addr) return "VGA text - no linear framebuffer offered";
    if (!bi->fb_mode) return "VGA text - the firmware did not switch";
    return "VGA text - the reported buffer did not read back";
}

/* What the firmware said it could give us for a screen, and what the console decided to
 * do about it (M27). The record exists so that "is there a framebuffer here, what shape
 * is it, and is anything drawing on it" has an answer in the log, on any machine. */
static void report_video(const boot_info *bi)
{
    print("video: ");
    if (bi->fb_addr) {
        print("fb 0x");
        put_hex(bi->fb_addr);
        print(" ");
        put_dec(bi->fb_w);
        print("x");
        put_dec(bi->fb_h);
        print("x");
        put_dec(bi->fb_bpp);
        print(" pitch ");
        put_dec(bi->fb_pitch);
    } else {
        print("no linear framebuffer");
    }
    print(" - console: ");
    print(con_state(bi));
    print("\r\n");
    evt_begin("boot.video");
    evt_str("mode", bi->fb_addr ? "fb" : "vga");
    evt_u32("width", bi->fb_w);
    evt_u32("height", bi->fb_h);
    evt_u32("bpp", bi->fb_bpp);
    evt_u32("pitch", bi->fb_pitch);
    evt_u32("set", bi->fb_mode);
    evt_end();
}

static void report_e820(const boot_info *bi)
{
    const e820_entry *entries = (const e820_entry *)bi->addr;
    u32 usable = 0;
    u32 i;

    print("e820: ");
    put_dec(bi->count);
    print(" entries, ");

    for (i = 0; i < bi->count; i++) {
        if (entries[i].type == 1) {
            usable += (u32)entries[i].length;
        }
    }

    e820_count = bi->count;
    e820_mb = usable >> 20;

    put_dec(usable >> 20);
    print(" MB usable\r\n");

    evt_begin("boot.e820");
    evt_u32("entries", bi->count);
    evt_u32("usable_kb", usable >> 10);
    evt_end();
}

/* --- serial console -----------------------------------------------------
 * The link to the outside world: AOS (or any terminal) writes a line, the
 * kernel answers. All polling - no IRQ4 - so it cannot deadlock the timer.
 */
static int serial_rx_ready(void)
{
    return (inb(COM1 + 5) & 0x01) != 0;
}

static int streq(const char *a, const char *b)
{
    while (*a && *a == *b) {
        a++;
        b++;
    }
    return *a == 0 && *b == 0;
}

static void run_command(const char *line)
{
    if (streq(line, "help")) {
        print("commands: help, mem, heap, ticks, exit\r\n");
    } else if (streq(line, "mem")) {
        print("e820 entries: ");
        put_dec(e820_count);
        print(", usable MB: ");
        put_dec(e820_mb);
        print("\r\n");
    } else if (streq(line, "heap")) {
        print("arena 0x");
        put_hex(heap_arena);
        print(", " );
        put_dec(heap_size_bytes >> 10);
        print(" KB\r\n");
    } else if (streq(line, "ticks")) {
        put_dec(ticks);
        print(" ticks since boot\r\n");
    } else if (streq(line, "exit")) {
        shell_exit = 1;
    } else {
        print("unknown command: ");
        print(line);
        print("\r\n");
    }
}

/* Idle-exit: with no link attached (file-backed serial), the loop times out
 * and the self-test continues, so CI still terminates on its own. */
static void shell(void)
{
    char line[64];
    u32 len = 0;
    u32 last_activity;
    int seen_input = 0;

    print("\r\nBICKIRON shell ready. type 'help'\r\nbickiron> ");
    last_activity = ticks;

    while (!shell_exit) {
        char c;

        if (!serial_rx_ready() && !kbd_ready()) {
            /* Short timeout when nobody is talking (keeps CI terminating);
             * generous once a session is under way. A person-facing build has no
             * timeout at all: a machine that stops being usable because its user
             * paused to think is not a machine anyone will keep. */
            u32 limit = seen_input ? 1500 : 400;

            if (AOS_SELFTEST && ticks - last_activity > limit) {
                print("\r\n");
                return;
            }
            continue;
        }

        /* Two producers, one prompt: the keyboard on the machine (M28) and the
         * serial line from the operator (or the harness). Neither is required,
         * and the shell cannot tell them apart - which is the point. */
        if (kbd_ready()) c = (char)kbd_getc();
        else            c = (char)inb(COM1);
        last_activity = ticks;
        seen_input = 1;

        if (c == '\r' || c == '\n') {
            line[len] = 0;
            print("\r\n");
            if (len) {
                /* Recorded HERE, at column zero, and not in the keyboard
                 * interrupt: a record written mid-line cannot be checksummed on
                 * the host, so it would vanish from verification without anyone
                 * noticing (M28, SYMPTOMS row 84). */
                evt_line(line, len);
                run_command(line);
            }
            len = 0;
            if (!shell_exit) {
                print("bickiron> ");
            }
            continue;
        }

        if ((c == 8 || c == 127) && len) {
            len--;
            print("\b \b");
            continue;
        }

        if (len < sizeof(line) - 1) {
            line[len++] = c;
            serial_putc(c);
        }
    }

    print("\r\n");
}

/* --- paging ------------------------------------------------------------ */
static void enable_paging(void)
{
    u32 *pd = (u32 *)PAGE_DIR;
    int i;

    /* All 1024 entries, not four: each 4 MB page covers 4 MB, so four entries
     * map 16 MB. Device BARs live near the top of the 4 GB space and fault
     * without a full identity map. MMIO pages are marked uncached (PCD). */
    for (i = 0; i < 1024; i++) {
        u32 flags = 0x83;
        if (i >= 960) {
            flags |= 0x10;         /* 0xF0000000..0xFFFFFFFF: PCI MMIO */
        }
        pd[i] = ((u32)i << 22) | flags;
    }
    pd[768] = 0x00000083;          /* 0xC0000000 -> physical 0 (remap test) */

    __asm__ __volatile__("mov %%cr4, %%eax\n"
                         "or $0x10, %%eax\n"
                         "mov %%eax, %%cr4" : : : "eax");
    __asm__ __volatile__("mov %0, %%cr3" : : "r"(PAGE_DIR) : "memory");
    __asm__ __volatile__("mov %%cr0, %%eax\n"
                         "or $0x80000000, %%eax\n"
                         "mov %%eax, %%cr0" : : : "eax", "memory");

    print("paging: enabled\r\n");

    *(volatile u32 *)0xC0200000 = 0xA05A05A0;
    if (*(volatile u32 *)0x00200000 == 0xA05A05A0) {
        print("paging: remap verified\r\n");
        evt_begin("page.on");
        evt_u32("verified", 1);
        evt_end();
    } else {
        print("paging: REMAP FAILED\r\n");
    }
}

/* --- interrupt callbacks (called from isr.asm) ------------------------- */
/* Every hardware IRQ lands here through its own stub (vectors 32..47).
 *
 * Only the timer is expected. Anything else is recorded rather than ignored:
 * on real hardware a spurious IRQ7 arrives during PIC initialisation, and
 * seeing `irq n=7` in the log is how we know the 8259 did what 8259s do.
 * Confirmed absent in QEMU, which is exactly why it took a metal boot to find.
 */
void irq_handler(u32 vector)
{
    u32 irq = vector - 32;

    if (irq == 0) {
        timer_tick();              /* takes its own EOI */
        return;
    }
    if (irq == 1) {
        /* The keyboard (M28). Read the scancode, then acknowledge: without the
         * EOI the controller holds IRQ1 and the second key of a session is
         * never delivered - which looks exactly like a dead keyboard. */
        kbd_isr();
        outb(0x20, 0x20);
        return;
    }

    evt_begin("irq");
    evt_u32("n", irq);
    evt_end();

    if (irq >= 8) outb(0xA0, 0x20); /* slave first, then master */
    outb(0x20, 0x20);
}

void timer_tick(void)
{
    outb(0x20, 0x20);              /* EOI */

    ticks++;

    /* The tick test is the harness's, not the machine's. A person sitting in front
     * of an installed BICKIRON should not watch ten lines of self-test scroll past
     * before the prompt appears, so the printing is compiled out of the
     * person-facing build while the count itself keeps running - the shell's idle
     * timeout is measured in ticks. */
    if (AOS_SELFTEST) {
        if (ticks <= 10) {
            print("tick ");
            put_dec(ticks);
            print("\r\n");
            evt_begin("tick");
            evt_u32("n", ticks);
            evt_end();
        } else if (ticks == 11) {
            print("AOS TICK TEST COMPLETE\r\n");
            tests_done = 1;
        }
    }
}

void exception_panic(u32 vector, u32 error, u32 eip)
{
    /* Rule 2: a fault taken inside a drawing primitive kills the screen for good,
     * so the panic below goes to serial alone. Without this, a display that faults
     * would fault again while printing the fault, take a double fault and reset -
     * losing the machine's whole record to save a picture nobody asked for. A fault
     * from anywhere else leaves the screen alone: the dump on screen is worth
     * keeping, and the capture in docs/ is exactly that. */
    if (in_screen) {
        screen_dead = 1;
        in_screen = 0;
    }
    print("exception 0x");
    put_hex(vector);
    print(" eip=0x");
    put_hex(eip);
    print(" err=0x");
    put_hex(error);
    print(" handled\r\n");

    /* M13: a fault with no context is a mystery. Say what it was, where it
     * happened, and what the kernel had just been doing. */
    print("panic: vector=0x");
    put_hex(vector);
    print(" ");
    print((char *)vector_name(vector));
    print("\r\n");
    print("panic: step=");
    put_dec(con_last_step);   /* how far the kernel had got, as a number */
    print("\r\n");

    /* The disk path, in one line, for machines with no serial port.
     *
     * The first metal boot reached the shell, ticked ten times and panicked
     * correctly - and told us nothing about the disk, because the ahci: lines
     * had scrolled off and the panic ring holds ten lines. This is the state at
     * the moment of the fault, which is what a person reading a photograph of
     * the screen actually needs. */
    /* Three short lines, not one long one: the screen is 80 columns and a line
     * that wraps loses its tail to the wrong row. The first metal boot's line
     * ended "block=none s" with the store count cut off. */
    print("panic: disk ahci=");
    put_dec((u32)ahci_present());
    print(" port=");
    if (ahci_seen_port() < 0) print("-"); else put_dec((u32)ahci_seen_port());
    print(" block=");
    print((char *)blk_name());
    print(" store=");
    put_dec(store_count());
    print("\r\n");
    print("panic: seen=");
    print((char *)(ahci_seen_serial()[0] ? ahci_seen_serial() : "-"));
    print(" want=");
    print((char *)(ahci_target()[0] ? ahci_target() : "-"));
    print("\r\n");
    print("panic: pci seen=");
    put_dec((u32)ahci_pci_seen());
    print(" storage=");
    put_dec((u32)ahci_pci_storage());
    print("\r\n");
    print("panic: ahci cap=");
    put_hex(ahci_cap());
    print(" pi=");
    put_hex(ahci_pi());
    print("\r\n");
    print("panic: ahci bar5=");
    put_hex(ahci_bar5());
    print(" bar6=");
    put_hex(ahci_bar6());
    print("\r\n");
    print("panic: ahci cmd is=");
    put_hex(ahci_last_is());
    print(" tfd=");
    put_hex(ahci_last_tfd());
    print(" serr=");
    put_hex(ahci_last_serr());
    print("\r\n");
    print("panic: ahci id=0x");
    put_hex(ahci_id0());
    print(" 0x");
    put_hex(ahci_id1());
    print("\r\n");
    print("panic: ahci w10=0x");
    put_hex(ahci_w10());
    print(" w11=0x");
    put_hex(ahci_w11());
    print(" w27=0x");
    put_hex(ahci_w27());
    print(" w28=0x");
    put_hex(ahci_w28());
    print("\r\n");
    print("panic: ahci ports present=");
    put_dec((u32)ahci_ports_present());
    print(" started=");
    put_dec((u32)ahci_ports_started());
    print(" ssts=");
    put_hex(ahci_first_ssts());
    print("\r\n");

    /* Every storage class, not just the first: the first was the NVMe, and
     * knowing it exists told us nothing about the controller that should match. */
    {
        int k, n = ahci_pci_class_count();
        for (k = 0; k < n; k++) {
            print("panic: storage class=");
            put_hex(ahci_pci_class_at(k));
            print("\r\n");
        }
        if (n == 0)
            print("panic: no storage devices seen\r\n");
    }
    print("panic: eip=0x");
    put_hex(eip);
    print(" err=0x");
    put_hex(error);
    print("\r\n");
    panic_dump_recent();

    /* After the dump, so the record cannot capture itself into the ring. */
    evt_begin("panic");
    evt_hex32("vector", vector);
    evt_hex32("eip", eip);
    evt_hex32("err", error);
    evt_u32("step", con_last_step);
    evt_end();


    /* The console text goes to the medium, through the BIOS. This is the point
     * of M24: the machine leaves a record, so nobody has to photograph a
     * screen. If the firmware refuses, the attempt is recorded as a failure
     * rather than passed over in silence. */
    {
        u32 drive = panic_boot_drive;
        u32 saved = 0;
        u32 why = 0;
        u32 hash = 2166136261u;
        u32 i;

        print("log: flushing drive=0x");
        put_hex(drive);
        print(" known=");
        put_dec(panic_have_drive);
        print("\r\n");

        for (i = 0; i < log_len; i++) hash = (hash ^ (u8)log_text[i]) * 16777619u;

        if (panic_have_drive) {
            *(u32 *)(log_sector + 0) = LOG_MAGIC;
            *(u32 *)(log_sector + 4) = log_len;
            *(u32 *)(log_sector + 8) = hash;
            why = bios_disk_write(drive, LOG_LBA, 1, (u32)log_sector);
            if (why == 0) {
                saved = 1;
                for (i = 0; i < LOG_SECTORS; i++) {
                    u32 r = bios_disk_write(drive, LOG_LBA + 1 + i, 1,
                                            (u32)(log_text + i * 512));
                    if (r != 0) { saved = 0; why = r; break; }
                }
            }
        }

        evt_begin("log.flush");
        evt_u32("ok", saved);
        evt_u32("bytes", log_len);
        evt_hex32("fnv", hash);
        evt_hex32("why", why);      /* 0, or 0xNN01 where NN is the BIOS AH */
        evt_end();

        print("log: why=0x");
        put_hex(why);              /* 0xNN01 - NN is the BIOS AH code */
        print("\r\n");
        if (saved) print("log: saved to the medium\r\n");
        else       print("log: NOT saved (no usable BIOS drive)\r\n");
    }

    print("panic: halted\r\n");

    outb(EXIT_PORT, 0x10);

    for (;;) {
        cpu_cli();
        cpu_hlt();
    }
}

/* --- heap ---------------------------------------------------------------
 * First-fit free list over an arena carved out of usable E820 memory.
 * Blocks carry a header; kfree coalesces adjacent free blocks. The arena is
 * identity-mapped physical memory, so no translation games are involved.
 */
typedef struct heap_block {
    u32 size;                      /* payload bytes                  */
    u32 free;                      /* 1 = available                  */
    struct heap_block *next;
} heap_block;

static heap_block *heap_head;   /* arena address/size live with the other
                                   kernel statics, above the shell code */

static void heap_init(u32 base, u32 size)
{
    heap_head = (heap_block *)base;
    heap_head->size = size - (u32)sizeof(heap_block);
    heap_head->free = 1;
    heap_head->next = 0;
    heap_arena = base;
    heap_size_bytes = size;
}

void *kmalloc(u32 size)
{
    heap_block *b = heap_head;

    size = (size + 7) & ~7u;

    while (b) {
        if (b->free && b->size >= size) {
            if (b->size >= size + (u32)sizeof(heap_block) + 16) {
                heap_block *split =
                    (heap_block *)((u8 *)b + sizeof(heap_block) + size);
                split->size = b->size - size - (u32)sizeof(heap_block);
                split->free = 1;
                split->next = b->next;
                b->size = size;
                b->next = split;
            }
            b->free = 0;
            return (u8 *)b + sizeof(heap_block);
        }
        b = b->next;
    }
    return 0;
}

void kfree(void *ptr)
{
    heap_block *b;

    if (!ptr) {
        return;
    }
    ((heap_block *)((u8 *)ptr - sizeof(heap_block)))->free = 1;

    b = heap_head;
    while (b) {
        if (b->free && b->next && b->next->free) {
            b->size += (u32)sizeof(heap_block) + b->next->size;
            b->next = b->next->next;
        }
        b = b->next;
    }
}

/* An arena is only taken if E820 says the range is really usable RAM. */
static u32 find_arena(const boot_info *bi, u32 *size)
{
    const e820_entry *entries = (const e820_entry *)bi->addr;
    u32 base = 0x00200000;         /* 2 MB - above the page directory */
    u32 want = 0x00100000;         /* 1 MB arena                      */
    u32 i;

    for (i = 0; i < bi->count; i++) {
        u64 start = entries[i].base;
        u64 end = start + entries[i].length;

        if (entries[i].type == 1 && start <= base && end >= (u64)base + want) {
            *size = want;
            return base;
        }
    }
    *size = 0;
    return 0;
}

/* Allocate, write, free, reallocate: proves reuse and that live data survives. */
static int heap_selftest(void)
{
    u8 *a;
    u8 *b;
    u8 *d;
    u32 i;
    int ok = 1;

    a = (u8 *)kmalloc(64);
    b = (u8 *)kmalloc(128);
    if (!a || !b) {
        print("heap: alloc/free FAILED\r\n");
        return 0;
    }

    for (i = 0; i < 64; i++) a[i] = (u8)i;
    for (i = 0; i < 128; i++) b[i] = (u8)(i * 3);

    kfree(b);
    d = (u8 *)kmalloc(96);
    if (!d) {
        ok = 0;
    } else {
        for (i = 0; i < 96; i++) d[i] = 0xAA;
    }

    for (i = 0; i < 64; i++) {
        if (a[i] != (u8)i) ok = 0;
    }

    print(ok ? "heap: alloc/free ok\r\n" : "heap: alloc/free FAILED\r\n");
    return ok;
}

/* --- entry point ------------------------------------------------------- */
extern u8 __bss_start[];
extern u8 __bss_end[];

void kmain(u32 boot_info_addr)
{
    const boot_info *bi = (const boot_info *)boot_info_addr;
    u8 *cursor;

    con_step(1);                 /* kmain entered: the load path and the jump worked */

    /* A flat binary carries no zero-filled segment: clear .bss explicitly so
     * ticks, the IDT and tests_done all start from a known state. */
    for (cursor = __bss_start; cursor < __bss_end; cursor++) *cursor = 0;
    con_step(2);                 /* .bss cleared: the linker symbols are sane */

    /* AFTER the clear, never before: both of these live in .bss, and setting
     * them first meant the clearing loop wiped them two statements later. The
     * kernel printed the right drive number and then forgot it. */
    panic_boot_drive = bi->drive;   /* which disk the BIOS booted us from */
    /* Only a hard disk carries the log area. A floppy is 1.44 MB and LBA 32768
     * does not exist on it; asking would just hang the BIOS. */
    /* M24 is NOT finished. The mode switch works - breadcrumbs 1..a on QEMU's
     * debug port, no crash, and the BIOS teletype call returns - but the disk
     * write hangs inside the firmware on the first sector. The flush is
     * therefore disabled rather than shipped: a kernel that hangs on its way out
     * is worse than one that says plainly it cannot save. */
#define M24_ENABLED 0
    panic_have_drive = (M24_ENABLED && bi->drive >= 0x80) ? 1 : 0;

    con_init(bi);             /* which screen this machine has, and clear it */
    con_step(3);
    con_note(fb_base ? "fb" : "vga");   /* proves the screen works before anything else */
    serial_init();
    con_step(4);
    con_note("serial");       /* if this appears and 'BICKIRON' does not, the UART is the problem */
    print("BICKIRON KERNEL ONLINE\r\n");   /* the first serial write is the risky one */
    con_step(5);
    print("bickiron: started\r\n");
    print("bickiron: serial online\r\n");

    print("memory: ");
    put_dec(bi->mem_kb);
    print(" KB conventional\r\n");

    evt_begin("boot.mem");
    evt_u32("kb", bi->mem_kb);
    evt_end();
    print("protected mode: 32-bit\r\n");
    print("boot drive: 0x");
    put_hex(bi->drive);      /* where the BIOS booted us from; 0x00 floppy, 0x80 disk */
    print("\r\n");

    /* M24 (the machine writes its own log) is IN PROGRESS, not shipped.
     *
     * What works: the switch to real mode and back - breadcrumbs 1..a on QEMU's
     * debug port, no crash, and the BIOS teletype call returns with the
     * character printed. Getting there cost four real bugs: a 16-bit stack that
     * wrapped because SP is the low half of a 32-bit ESP; a real-mode entry
     * pointer aimed at the protected-mode entry, which looped forever; a `ret`
     * that popped saved flags as a return address; and null data selectors on
     * re-entry, so the first stack touch faulted.
     *
     * What does not: the disk write hangs inside the firmware, and a BIOS call
     * this early clobbers the E820 buffer the heap is carved from - the gate
     * caught that as 'heap: alloc/free ok' failing. Both need doing before this
     * ships, so the call is disabled rather than left in the boot path.
     *
     * The code stays compiled and testable: set M24_ENABLED to 1 and call
     * bios_test() to watch the switch work. */
    /* M24 experiment 1: does the simplest BIOS disk service return at all?
     * A reset touches no buffer and no sector - it only talks to the controller.
     * If this returns, the call convention and the real-mode environment are
     * sound, and the problem is specific to the write. */
/* A BIOS probe in the boot path is a bet that the firmware answers. On
 * node-0001 (A520I AC) it does not: the screen stops at "bios reset: 0x" and
 * the value is never printed, because the call never returns. Everything after
 * it - idt, e820, paging, heap, AHCI, the store - never runs.
 *
 * Metal builds set AOS_BIOS_PROBE=0 and never ask the firmware anything: with
 * AHCI there is nothing left to ask it for. Emulator builds keep the probe, so
 * the M24 evidence it produces (reads return, writes hang) is still recorded
 * where it is safe to record it. */
#if !defined(AOS_BIOS_PROBE) || AOS_BIOS_PROBE
    print("bios reset: 0x");
    put_hex(bios_disk_reset(bi->drive));
    print("\r\n");
    print("bios params: 0x");
    put_hex(bios_disk_params(bi->drive));   /* AH=08h: no transfer, so a hang here
                                             * means the fault is not the transfer */
    print("\r\n");
    /* M24 probe: extended READ of one sector - same DAP, opposite direction.
     * Returns -> the fault is in writing; hangs -> it is completion itself. */
    if (bi->drive >= 0x80) {
        print("bios read: 0x");
        put_hex(bios_disk_read(bi->drive, 2080, 1, (u32)log_sector));
        print("\r\n");
    }
#else
    print("bios: probe skipped (metal build - the firmware is not asked)\r\n");
#endif

    idt_install();
    con_step(6);
    print("idt: ready\r\n");

    pic_remap();
    print("pic: remapped\r\n");

    pit_start();
    con_step(7);
    print("pit: started\r\n");

    report_e820(bi);
    report_video(bi);

    /* A log that says which format wrote it can always be graded later: the checker does
     * not have to guess the era from the banner, and a rename cannot confuse it. This
     * exists because 90 logs became unverifiable for an afternoon when the format's
     * identifier changed with the project's name (SYMPTOMS row 88). */
    evt_begin("boot.version");
    evt_str("name", "BICKIRON");
    evt_str("v", AOS_VERSION);
    evt_end();

    evt_begin("boot.model");
    evt_str("fmt", store_fmt_id());
    evt_u32("v", store_fmt_version());
    evt_end();
    con_step(8);
    con_note("e820");
    enable_paging();
    con_step(9);
    con_note("paging on");

    {   /* allocator, carved from real firmware-described memory */
        u32 arena_size = 0;
        u32 arena = find_arena(bi, &arena_size);

        if (arena) {
            heap_init(arena, arena_size);
            print("heap: arena ");
            put_dec(heap_size_bytes >> 10);
            print(" KB at 0x");
            put_hex(heap_arena);
            print("\r\n");
            if (heap_selftest()) {
                evt_begin("heap.ok");
                evt_hex32("arena", heap_arena);
                evt_u32("size_kb", heap_size_bytes >> 10);
                evt_end();
            }
        } else {
            print("heap: no usable arena\r\n");
        }
    }

    con_step(10);                /* heap done */
    con_step(11);
    con_note("virtio");
    virtio_test();               /* read sector 0 and hash it */
    /* M30 runs BEFORE the store: the block layer chooses a driver at its first
     * call, so the device has to be up before anything asks for a disk. Doing
     * this the other way round made BICKIRON pick virtio in an emulator that also
     * had AHCI - the test passed while exercising the driver that will not
     * exist on metal.
     *
     * No con_step here on purpose - the step numbering is what the panic record
     * reports, and a driver being brought up should not renumber the evidence. */
    con_note("ahci");
    ahci_test();

    con_step(12);
    con_note("store");
    store_selftest();            /* M10: records on the bare disk, no filesystem */

    con_step(13);
    __asm__ __volatile__("sti");
    con_step(14);                /* interrupts are on and we survived enabling them */

#if AOS_SELFTEST
    con_step(15);                /* reached the wait loop */
    while (!tests_done) {
        cpu_hlt();
    }
    con_step(16);                /* ticks finished */
#endif

    /* A self-test build reaches the shell to prove the prompt works, then carries
     * on to the deliberate fault. A build for a person never comes back from
     * here: the machine is ready, and it stays ready. */
    shell();

#if AOS_SELFTEST
    print("fault test: raising #UD\r\n");
    if (store_fault_mode() == 0x0D) {
        /* A genuine protection fault rather than an invalid opcode. A null
         * dereference cannot be used here: the identity map covers all 4 GiB,
         * so address 0 is as valid as any other. Loading a selector that is
         * not in the GDT faults for real. */
        print("fault test: mode=general protection\r\n");
        __asm__ __volatile__("mov $0x28, %ax\n\tmov %ax, %ds");
        print("fault test: no fault raised\r\n");
    } else {
        __asm__ __volatile__("ud2");
    }
#endif

    /* Reached only if the shell returns and no fault was raised - a self-test
     * build that somehow got past its own fault test. Halting is the honest end:
     * the machine says nothing more rather than pretending to be alive. */
    for (;;) {
        cpu_cli();
        cpu_hlt();
    }
}
