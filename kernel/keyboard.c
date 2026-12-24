/* keyboard.c - the machine can hear a keyboard (M28).
 *
 * Why this and not INT 16h: the real-mode trampoline is unfinished (M24), and a
 * person who has just installed BICKIRON should not have to wait for it. The 8042
 * controller is already reachable - IRQ1's gate exists, the PIC is ours - so
 * input costs a scancode table, a ring buffer and one branch in irq_handler.
 *
 * Scancode set 1, make/break. Break codes (bit 7 set) are dropped except for the
 * modifiers, because a key being released is not a character. Nothing here
 * pretends to be a USB stack or a line editor: 64 bytes, two producers (keyboard
 * and serial, merged by the shell), one consumer.
 *
 * A NOTE ON WHERE THIS SITS
 * Input is a human-interface facility, so it follows Decision 24: an BICKIRON with no
 * keyboard attached must not behave differently in any way that matters. Nothing
 * blocks on the ring, nothing requires a key, and `evt id=input.key` is only
 * emitted for a key that actually arrived - a headless boot records no input at
 * all, which is the truth.
 */

typedef unsigned char  u8;
typedef unsigned short u16;
typedef unsigned int   u32;

static inline u8 inb_k(u16 port)
{
    u8 value;
    __asm__ __volatile__("inb %1, %0" : "=a"(value) : "Nd"(port));
    return value;
}

static inline void outb_k(u16 port, u8 value)
{
    __asm__ __volatile__("outb %0, %1" : : "a"(value), "Nd"(port));
}

#define KBD_DATA   0x60
#define KBD_STATUS 0x64
#define KBD_RING   64

/* Scancode set 1, US layout, index = make code. 0x3A and above are modifiers or
 * keys we do not map, and they read as 0 here, which is what stops a stray code
 * from becoming a character. */
static const char map_plain[0x3A] = {
    0,    27,  '1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '-', '=', '\b', '\t',
    'q',  'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p', '[', ']', '\r', 0,   'a', 's',
    'd',  'f', 'g', 'h', 'j', 'k', 'l', ';', '\'', '`', 0,   '\\','z', 'x', 'c', 'v',
    'b',  'n', 'm', ',', '.', '/', 0,   '*', 0,   ' '
};

static const char map_shift[0x3A] = {
    0,    27,  '!', '@', '#', '$', '%', '^', '&', '*', '(', ')', '_', '+', '\b', '\t',
    'Q',  'W', 'E', 'R', 'T', 'Y', 'U', 'I', 'O', 'P', '{', '}', '\r', 0,   'A', 'S',
    'D',  'F', 'G', 'H', 'J', 'K', 'L', ':', '"', '~', 0,   '|', 'Z', 'X', 'C', 'V',
    'B',  'N', 'M', '<', '>', '?', 0,   '*', 0,   ' '
};

/* Single producer (the IRQ) and single consumer (the shell), so no lock is
 * needed beyond the fact that the IRQ cannot run while the shell is reading a
 * byte out of here. head == tail means empty; the buffer is full when the next
 * head would equal tail. */
static volatile u8  ring[KBD_RING];
static volatile u32 head;
static volatile u32 tail;

static int shift_down;
static int caps_on;

int kbd_ready(void)
{
    return head != tail;
}

int kbd_getc(void)
{
    char ch;

    if (head == tail) return -1;
    ch = (char)ring[tail];
    tail = (tail + 1) & (KBD_RING - 1);
    return (int)(unsigned char)ch;
}

/* Called from irq_handler for IRQ1 with a scancode waiting on port 0x60. The
 * EOI is the caller's job, as it is for every other IRQ. */
void kbd_isr(void)
{
    u8 code;
    u32 next;
    char ch;

    /* Reading 0x60 also acknowledges the controller: the next scancode will not
     * arrive until this read happens. */
    code = inb_k(KBD_DATA);

    if (code & 0x80) {                      /* break: a key going up */
        u8 make = (u8)(code & 0x7F);
        if (make == 0x2A || make == 0x36) shift_down = 0;
        return;
    }
    if (code == 0x2A || code == 0x36) { shift_down = 1; return; }
    if (code == 0x3A) { caps_on = !caps_on; return; }
    if (code >= 0x3A) return;

    ch = shift_down ? map_shift[code] : map_plain[code];
    if (ch == 0) return;

    /* Caps lock affects letters only, and Shift cancels it - the way a keyboard
     * behaves, rather than the way the table reads. */
    if (caps_on && !shift_down && ch >= 'a' && ch <= 'z') ch = (char)(ch - 'a' + 'A');
    else if (caps_on && shift_down && ch >= 'A' && ch <= 'Z') ch = (char)(ch - 'A' + 'a');

    next = (head + 1) & (KBD_RING - 1);
    if (next == tail) return;               /* full: drop the key, never block */

    ring[head] = (u8)ch;
    head = next;

    /* NO RECORD IS EMITTED HERE, and that is a fix rather than an omission. The
     * first version recorded every key from this handler, which runs in the
     * middle of whatever the shell is printing: the record landed after "bickiron> "
     * or after an echoed character, producing lines like "hevt id=input.key ...".
     * A record whose own line is broken cannot be checksummed on the host, so it
     * silently vanished from verification - the worst kind of evidence. What is
     * recorded instead is the submitted line, from the shell, at column zero:
     * evt id=input.line keys= hex= (see evt_line in kernel.c). */
}

/* Unmask IRQ1 and say nothing. A line here would appear in every boot on every
 * machine, including the ones with no keyboard, and the record of a key that
 * arrived is better evidence than a claim that one could.
 *
 * The controller's output buffer is drained first: firmware may have left a
 * scancode in it, that byte is not the person's, and it would otherwise be
 * delivered as IRQ1 the moment the mask lifts. */
void kbd_init(void)
{
    int guard = 16;

    while ((inb_k(KBD_STATUS) & 0x01) && guard-- > 0) (void)inb_k(KBD_DATA);

    head = 0;
    tail = 0;
    shift_down = 0;
    caps_on = 0;
}
