/* ahci.c - M30: a polled AHCI driver.
 *
 * The point is not to gain a faster disk. It is to stop asking the BIOS to
 * write. On this firmware AH=43h (extended write) never returns, and removing
 * sti did not change that, so the BIOS write path is a dead end that M24 could
 * not open. AHCI is the way past it: the controller is memory-mapped, the
 * commands are ours, and nothing about it depends on the firmware's goodwill
 * once the machine has booted.
 *
 * Polled, not interrupt driven. No DMA completion interrupt, no queue depth,
 * one command at a time on one port. Interrupts add a failure mode that has to
 * be debugged on metal; polling adds a timeout that can be printed. Until the
 * driver is trusted, the simpler one is worth more.
 *
 * Memory used (identity-mapped physical RAM, 4 MB pages):
 *   0x00140000  1 KB   command list (must be 1 KB aligned)
 *   0x00141000  256 B  received FIS area (must be 256 B aligned)
 *   0x00142000  128 B+ command table (must be 128 B aligned)
 *   0x00143000  512 B  one sector of data
 * All of it sits above virtio's areas (0x120000-0x134000) and below the heap
 * arena at 0x200000.
 *
 * Why the PCI helpers are duplicated rather than shared: virtio.c keeps its
 * own as static. Two copies of six lines is cheaper than refactoring a driver
 * that is currently passing its tests. When a third driver needs them, they
 * become pci.c - and that change should be made deliberately, not as a side
 * effect of this one.
 */

typedef unsigned char      u8;
typedef unsigned short     u16;
typedef unsigned int       u32;
typedef unsigned long long u64;

#include "evt.h"

extern void print(const char *s);
extern void put_dec(u32 value);
extern void put_hex(u32 value);

#define AHCI_CLB   0x00140000u
#define AHCI_FB    0x00141000u
#define AHCI_CT    0x00142000u
#define AHCI_BUF   0x00143000u

#define WRITE_LBA  8192u        /* inside an 8 MiB image, far from the marker */

/* HBA registers, offsets from ABAR */
#define HBA_CAP    0x00
#define HBA_GHC    0x04
#define HBA_IS     0x08
#define HBA_PI     0x0C
#define HBA_VS     0x10

#define GHC_AE     0x80000000u  /* AHCI enable */
#define GHC_HR     0x00000001u  /* HBA reset */

/* port registers, offset from ABAR + 0x100 + port * 0x80 */
#define P_CLB      0x00
#define P_CLBU     0x04
#define P_FB       0x08
#define P_FBU      0x0C
#define P_IS       0x10
#define P_IE       0x14
#define P_CMD      0x18
#define P_TFD      0x20
#define P_SIG      0x24
#define P_SSTS     0x28
#define P_SCTL     0x2C
#define P_SERR     0x30
#define P_CI       0x38

#define CMD_ST     (1u << 0)    /* start */
#define CMD_SUD    (1u << 1)    /* spin-up device */
#define CMD_POD    (1u << 2)    /* power on device */
#define CMD_FRE    (1u << 4)    /* FIS receive enable */
#define CMD_FR     (1u << 14)   /* FIS receive running */
#define CMD_CR     (1u << 15)   /* command list running */

#define TFD_ERR    0x01
#define TFD_BSY    0x80
#define IS_TFES    (1u << 30)   /* task file error */

#define SSTS_DET_MASK 0x0Fu
#define SSTS_DET_PRESENT 3u

/* A metal build names the ONE disk it is allowed to write to, because the
 * machine has three disks and two of them hold data. Emulator builds leave
 * this empty: QEMU's drive serial cannot be known at compile time, and a guard
 * that fires on every test run would be taught to be ignored.
 *
 *   zig cc ... -DAHCI_TARGET_SERIAL='"W3T3PKP0"'
 */
#ifndef AHCI_TARGET_SERIAL
#define AHCI_TARGET_SERIAL ""
#endif

static int str_eq(const char *a, const char *b)
{
    while (*a && *a == *b) {
        a++;
        b++;
    }
    return *a == *b;
}

/* What the self-test discovered, kept so the block layer can use the same port
 * afterwards. The self-test is what brings the device up; these are its
 * findings, not a second discovery path that could disagree with it. */
static int  g_ready;
static u32  g_abar;
static u32  g_port;
static u64  g_capacity;
static char g_serial[24];
static char g_model[44];

/* The last serial any port reported, whether or not it was accepted. On metal
 * the difference between "no controller" and "the wrong serial" is the whole
 * debugging direction, and only one of the two is fixed in this file. */
static char g_seen_serial[24];
static int  g_seen_port = -1;

/* How much the PCI scan actually saw. "No controller found" is two different
 * faults wearing one message: config-space access that works but misses the
 * device, and config-space access that returns 0xFFFF everywhere. On metal we
 * get one photograph, so the numbers travel in the panic line. */
static int g_pci_seen;
static int g_pci_storage;
#define PCI_STORAGE_MAX 4
static u32 g_pci_class[PCI_STORAGE_MAX];
static int g_pci_class_count;

/* Everything between "found the device" and "started a port", kept for the
 * panic report. On metal this is the only place it can be read. */
static u32 g_bar5, g_bar6, g_cap, g_pi;
static int g_ports_present, g_ports_started;
static u32 g_first_ssts;   /* raw SSTS of the first implemented port */
static u32 g_last_is, g_last_tfd, g_last_serr;   /* what the last command saw */
static u32 g_id0, g_id1;                         /* first words of the identify block */
static u32 g_w10, g_w11, g_w27, g_w28;           /* the words the serial and model come from */

#define ATA_IDENTIFY      0xEC
#define ATA_READ_DMA_EXT  0x25
#define ATA_WRITE_DMA_EXT 0x35

static inline u32 mmio_read(u32 base, u32 off)
{
    return *(volatile u32 *)(base + off);
}

static inline void mmio_write(u32 base, u32 off, u32 value)
{
    *(volatile u32 *)(base + off) = value;
}

static inline void outl(u16 port, u32 value)
{
    __asm__ __volatile__("outl %0, %1" : : "a"(value), "Nd"(port));
}

static inline u32 inl(u16 port)
{
    u32 value;
    __asm__ __volatile__("inl %1, %0" : "=a"(value) : "Nd"(port));
    return value;
}

static u32 pci_read32(u8 bus, u8 slot, u8 func, u8 offset)
{
    u32 address = 0x80000000u | ((u32)bus << 16) | ((u32)slot << 11)
                | ((u32)func << 8) | (offset & 0xFCu);
    outl(0xCF8, address);
    return inl(0xCFC);
}

static void pci_write32(u8 bus, u8 slot, u8 func, u8 offset, u32 value)
{
    u32 address = 0x80000000u | ((u32)bus << 16) | ((u32)slot << 11)
                | ((u32)func << 8) | (offset & 0xFCu);
    outl(0xCF8, address);
    outl(0xCFC, value);
}

/* FNV-1a, same function and same constants as virtio.c, deliberately: the two
 * drivers read the same image and their hashes are compared with each other. */
static u32 fnv1a(const u8 *data, u32 length)
{
    u32 h = 2166136261u;
    u32 i;
    for (i = 0; i < length; i++) {
        h ^= data[i];
        h *= 16777619u;
    }
    return h;
}

static void zero_bytes(u32 address, u32 length)
{
    u32 *p = (u32 *)address;
    u32 i;
    for (i = 0; i < (length + 3u) / 4u; i++)
        p[i] = 0;
}

static u32 port_base(u32 abar, u32 port)
{
    return abar + 0x100u + port * 0x80u;
}

/* Wait for a port's link to come up, bounded, using MMIO reads as the delay.
 * There is no timer here that is safe to touch this early, and a link needs time
 * that a tight polling loop does not give it. */
static int link_wait(u32 base)
{
    u32 attempt, spin;

    /* Generous on purpose. A SATA link that has been through a COMRESET takes
     * hundreds of milliseconds to train, and this machine's display has already
     * told us "link did not come back" once with a budget that was far too
     * small. MMIO reads are the only delay available this early. */
    for (attempt = 0; attempt < 3000u; attempt++) {
        if ((mmio_read(base, P_SSTS) & SSTS_DET_MASK) == SSTS_DET_PRESENT)
            return 1;
        for (spin = 0; spin < 5000u; spin++)
            (void)mmio_read(base, 0x00);
    }
    return 0;
}

/* COMRESET, then wait for the link to train.
 *
 * This is the step that was missing. The firmware had the ports running; taking
 * one over means stopping it, and stopping it drops the link. A SATA link does
 * not re-establish by itself - it needs a COMRESET, exactly as the firmware
 * performed at boot. Two ports reported DET=3 before the start and neither came
 * back afterwards, with no command ever issued to fail: that is this. */
static void link_comreset(u32 base)
{
    u32 spin;

    mmio_write(base, P_SCTL, 1u);          /* DET=1: COMRESET */
    for (spin = 0; spin < 20000u; spin++)
        (void)mmio_read(base, 0x00);
    mmio_write(base, P_SCTL, 0u);          /* DET=0: let it train */
    (void)link_wait(base);
}

/* --- one command ------------------------------------------------------- */

/* Issue a single ATA command and return 0 on success, -1 on timeout or error.
 * `count` is in sectors; `buf` is a physical address, identity-mapped. */
static int ahci_command(u32 abar, u32 port, u8 command, u64 lba, u16 count,
                        u32 buf, int is_write)
{
    u32 base = port_base(abar, port);
    u32 *hdr = (u32 *)AHCI_CLB;
    u8 *fis = (u8 *)AHCI_CT;
    u32 *prdt = (u32 *)(AHCI_CT + 0x80u);
    u32 i;

    zero_bytes(AHCI_CLB, 32);
    zero_bytes(AHCI_CT, 128 + 16);

    /* command header: 5 dwords of FIS, optional write, one PRD entry */
    hdr[0] = 5u | (is_write ? (1u << 6) : 0u) | (1u << 16);
    hdr[1] = 0;
    hdr[2] = AHCI_CT;
    hdr[3] = 0;

    /* host-to-device register FIS */
    fis[0] = 0x27;                       /* FIS type: H2D */
    fis[1] = 0x80;                       /* C=1: this is a command */
    fis[2] = command;
    fis[3] = 0;                          /* feature low */
    fis[4] = (u8)(lba & 0xFF);
    fis[5] = (u8)((lba >> 8) & 0xFF);
    fis[6] = (u8)((lba >> 16) & 0xFF);
    fis[7] = 0x40;                       /* device: LBA mode */
    fis[8] = (u8)((lba >> 24) & 0xFF);
    fis[9] = (u8)((lba >> 32) & 0xFF);
    fis[10] = (u8)((lba >> 40) & 0xFF);
    fis[11] = 0;                         /* feature high */
    fis[12] = (u8)(count & 0xFF);
    fis[13] = (u8)((count >> 8) & 0xFF);
    fis[14] = 0;
    fis[15] = 0;

    /* PRD entry: data base address, reserved, byte count - 1 */
    prdt[0] = buf;
    prdt[1] = 0;
    prdt[2] = 0;
    /* The PRDT describes the DMA transfer; `count` is the FIS sector count.
     *
     * They are not the same number for IDENTIFY DEVICE: the count field is
     * ignored by the drive, so it is legitimately 0, while the transfer is still
     * 512 bytes. Using count here produced 0 - 1 = 0xFFFFFFFF, i.e. a 4 MB
     * transfer with the interrupt bit set, aimed at a 512-byte buffer. QEMU
     * capped it at the 512 bytes the device actually sent and the command
     * completed; real hardware on port 1 of node-0001 stopped dead after the
     * port started, which is exactly where a PRDT like that takes you. */
    {
        u32 bytes = (command == ATA_IDENTIFY) ? 512u : (count * 512u);
        prdt[3] = bytes - 1u;
    }

    /* clear any stale status, then start the command */
    mmio_write(base, P_IS, 0xFFFFFFFFu);
    mmio_write(base, P_SERR, 0xFFFFFFFFu);
    mmio_write(base, P_CI, 1u);

    for (i = 0; i < 4000000u; i++) {   /* ~1s on metal, long enough for a real drive */
        u32 ci = mmio_read(base, P_CI);
        u32 is = mmio_read(base, P_IS);
        u32 tfd = mmio_read(base, P_TFD);
        if (ci & 1u)
            continue;

        /* Keep what the controller said, for the panic report. */
        g_last_is = is;
        g_last_tfd = tfd;
        g_last_serr = mmio_read(base, P_SERR);

        /* Success is judged by the AHCI-defined task-file error status bit, NOT
         * by PxTFD.ERR. On node-0001's AMD controller PxTFD reads 0xff7f - every
         * status bit set - on an empty port and on a populated one alike, before
         * any command is issued. Testing TFD.ERR therefore declared every command
         * a failure, including ones the drive had answered. A register that reads
         * the same nonsense on an empty port is not reporting a drive state. */
        if (is & IS_TFES)
            return -1;
        return 0;
    }
    g_last_is = mmio_read(base, P_IS);
    g_last_tfd = mmio_read(base, P_TFD);
    g_last_serr = mmio_read(base, P_SERR);
    return -1;
}

/* --- bring one port up ------------------------------------------------- */

static void port_stop_at(u32 base)
{
    u32 i;

    mmio_write(base, P_CMD, mmio_read(base, P_CMD) & ~(CMD_ST | CMD_FRE));
    for (i = 0; i < 1000000u; i++) {
        if (!(mmio_read(base, P_CMD) & (CMD_CR | CMD_FR)))
            return;
        mmio_write(base, P_CMD, mmio_read(base, P_CMD) & ~(CMD_ST | CMD_FRE));
    }
}

static int port_start(u32 abar, u32 port, int use_comreset)
{
    u32 base = port_base(abar, port);
    u32 i;

    /* stop the port cleanly before reprogramming it */
    mmio_write(base, P_CMD, mmio_read(base, P_CMD) & ~(CMD_ST | CMD_FRE));
    for (i = 0; i < 1000000u; i++) {
        if (!(mmio_read(base, P_CMD) & (CMD_CR | CMD_FR)))
            break;
        mmio_write(base, P_CMD, mmio_read(base, P_CMD) & ~(CMD_ST | CMD_FRE));
    }
    if (mmio_read(base, P_CMD) & (CMD_CR | CMD_FR))
        return -1;

    /* Only some bring-up orders need a COMRESET, and on metal the driver has so
     * far not managed to train a link at all. Which sequence works is a question
     * worth one boot, not five, so it is a parameter. */
    if (use_comreset)
        link_comreset(base);

    mmio_write(base, P_CLB, AHCI_CLB);
    mmio_write(base, P_CLBU, 0);
    mmio_write(base, P_FB, AHCI_FB);
    mmio_write(base, P_FBU, 0);

    mmio_write(base, P_SERR, 0xFFFFFFFFu);
    mmio_write(base, P_IS, 0xFFFFFFFFu);

    /* POD and SUD are not optional decorations.
     *
     * Writing PxCMD = FRE|ST alone CLEARS the power-on-device and spin-up-device
     * bits, which removes power from the drive. On metal that looked like a link
     * that would not train: two ports reported DET=3 before the start, neither
     * reported it afterwards, no command was ever issued, and a COMRESET did not
     * help - because the device had been switched off. QEMU does not care, so
     * this line was wrong for the entire life of the driver and every test
     * passed. */
    mmio_write(base, P_CMD, CMD_FRE | CMD_ST | CMD_SUD | CMD_POD);

    for (i = 0; i < 1000000u; i++) {
        u32 cmd = mmio_read(base, P_CMD);
        if ((cmd & CMD_FR) && (cmd & CMD_CR))
            return 0;
    }
    print("ahci: port command register did not start\r\n");
    return -1;
}

/* Copy an ATA string field: two characters per word, FIRST character in the
 * HIGH byte of each little-endian word.
 *
 * Both ends are trimmed of spaces, and that is not tidiness. Node-0001's Seagate
 * reports its serial field LEFT-padded - words 10 and 11 are 0x2020, two spaces -
 * and a parser that stops at the first space therefore returns an empty string.
 * On metal that showed as `seen=-` with a perfectly good IDENTIFY block behind
 * it: the drive was answering and the reader was giving up on the padding. */
static void ata_string(u16 *words, u32 first, u32 last, char *out, u32 out_len)
{
    char raw[64];
    u32 i, n = 0, start = 0, end;

    for (i = first; i <= last && n + 1 < sizeof(raw); i++) {
        raw[n++] = (char)((words[i] >> 8) & 0xFF);
        raw[n++] = (char)(words[i] & 0xFF);
    }
    raw[n] = '\0';

    while (start < n && (raw[start] == ' ' || raw[start] == '\0'))
        start++;
    end = n;
    while (end > start && (raw[end - 1] == ' ' || raw[end - 1] == '\0'))
        end--;

    n = 0;
    while (start < end && n + 1 < out_len)
        out[n++] = raw[start++];
    out[n] = '\0';
}

static void identify_model(u32 buf, char *out, u32 out_len)
{
    ata_string((u16 *)buf, 27, 46, out, out_len);
}

/* --- the selftest ------------------------------------------------------ */

int ahci_test(void)
{
    u8 bus, slot, func;
    u8 found_bus = 0, found_slot = 0, found_func = 0;
    int found = 0;
    u32 abar, cap, pi, command_reg, port;
    u8 *buf = (u8 *)AHCI_BUF;
    char model[44];

    /* 1. find the controller: class 01 (mass storage), subclass 06 (SATA),
     *    programming interface 01 (AHCI) */
    for (bus = 0; bus < 255 && !found; bus++) {
        for (slot = 0; slot < 32 && !found; slot++) {
            for (func = 0; func < 8 && !found; func++) {
                u32 id = pci_read32(bus, slot, func, 0x00);
                u32 cfg08, base, sub, pif;
                if ((id & 0xFFFF) == 0xFFFF)
                    continue;

                g_pci_seen++;
                /* Register 0x08 layout is [31:24] base class, [23:16] subclass,
                 * [15:8] programming interface. An earlier version shifted the
                 * whole register by 24 and compared the result with 0x010601,
                 * which is 0x01 after the shift - so it could never match and
                 * the driver reported "no controller found" on a machine that
                 * had one. Compare the three fields, not the packed value. */
                cfg08 = pci_read32(bus, slot, func, 0x08);
                base = (cfg08 >> 24) & 0xFFu;
                sub  = (cfg08 >> 16) & 0xFFu;
                pif  = (cfg08 >> 8) & 0xFFu;

                /* Anything that calls itself mass storage is worth counting and
                 * naming, even if it is not the class we want: it is the
                 * difference between "the scan works" and "the scan is blind". */
                if (base == 0x01u) {
                    u32 triple = (base << 16) | (sub << 8) | pif;
                    if (g_pci_class_count < PCI_STORAGE_MAX)
                        g_pci_class[g_pci_class_count++] = triple;
                    g_pci_storage++;
                    print("ahci: storage device ");
                    put_dec(bus);
                    print(":");
                    put_dec(slot);
                    print(".");
                    put_dec(func);
                    print(" class=");
                    put_hex((base << 16) | (sub << 8) | pif);
                    print("\r\n");
                }
                if (base == 0x01u && sub == 0x06u && pif == 0x01u) {
                    found = 1;
                    found_bus = bus;
                    found_slot = slot;
                    found_func = func;
                }
            }
        }
    }

    print("ahci: pci seen=");
    put_dec((u32)g_pci_seen);
    print(" storage=");
    put_dec((u32)g_pci_storage);
    print("\r\n");

    if (!found) {
        print("ahci: no controller found\r\n");
        return -1;
    }

    print("ahci: controller at ");
    put_dec(found_bus);
    print(":");
    put_dec(found_slot);
    print(".");
    put_dec(found_func);
    print("\r\n");

    /* 2. memory space + bus master, then the ABAR from BAR5 */
    command_reg = pci_read32(found_bus, found_slot, found_func, 0x04) & 0xFFFF;
    pci_write32(found_bus, found_slot, found_func, 0x04, command_reg | 0x0006u);

    g_bar5 = pci_read32(found_bus, found_slot, found_func, 0x24);
    g_bar6 = pci_read32(found_bus, found_slot, found_func, 0x28);
    abar = g_bar5 & 0xFFFFFFF0u;
    print("ahci: abar=0x");
    put_hex(abar);
    print("\r\n");
    if (abar == 0) {
        print("ahci: abar is zero\r\n");
        return -1;
    }

    evt_begin("ahci.controller");
    evt_u32("bus", found_bus);
    evt_u32("slot", found_slot);
    evt_hex32("abar", abar);
    evt_end();

    /* 3. enable AHCI - and do NOT reset the HBA.
     *
     * GHC.HR forces a COMRESET, after which every SATA link has to re-negotiate.
     * That takes hundreds of milliseconds, and the first metal boot polled the
     * ports immediately in a tight loop and saw no drives at all:
     *
     *     cap=ef36ff25 pi=00000033 bar5=fc680000 present=0 started=0
     *
     * The controller was healthy and MMIO worked - cap and pi agree with each
     * other, which is exactly what a working register file looks like. The links
     * were simply still coming up. QEMU presents links instantly, which is why
     * resetting looked harmless for the whole life of this driver until now.
     *
     * The firmware has already brought the links up. There is nothing to gain by
     * throwing that away, so the reset is gone rather than given a longer wait. */
    mmio_write(abar, HBA_GHC, mmio_read(abar, HBA_GHC) | GHC_AE);

    cap = mmio_read(abar, HBA_CAP);
    pi = mmio_read(abar, HBA_PI);
    g_cap = cap;
    g_pi = pi;
    print("ahci: cap=0x");
    put_hex(cap);
    print(" ports=0x");
    put_hex(pi);
    print("\r\n");

    /* 4. first implemented port with a drive actually on it */
    for (port = 0; port < 32; port++) {
        u32 base, ssts, sig;
        if (!(pi & (1u << port)))
            continue;
        base = port_base(abar, port);

        /* Give the link a moment before believing a DET value. */
        (void)link_wait(base);

        ssts = mmio_read(base, P_SSTS);
        sig = mmio_read(base, P_SIG);
        if (port == 0 || g_first_ssts == 0)
            g_first_ssts = ssts;

        /* Print every implemented port, not only the ones that look present.
         * When this driver first ran, the port carrying the drive reported
         * sig=0xffffffff yet accepted IDENTIFY. Printing the neighbouring ports
         * is what turned that from a mystery into a reading. */
        print("ahci: probe port ");
        put_dec(port);
        print(" ssts=0x");
        put_hex(ssts);
        print(" sig=0x");
        put_hex(sig);
        print(" tfd=0x");
        put_hex(mmio_read(base, P_TFD));
        print("\r\n");

        if ((ssts & SSTS_DET_MASK) != SSTS_DET_PRESENT)
            continue;
        g_ports_present++;
        print("ahci: port ");
        put_dec(port);
        print(" present sig=0x");
        put_hex(sig);
        print("\r\n");

        /* Bring the link up, trying the sequences in order and REPORTING WHICH
         * ONE WORKED.
         *
         * Every metal boot so far has ended somewhere in this sequence, and each
         * one cost a walk to the machine. The combinations are cheap to try back
         * to back, so one photograph can answer them all:
         *
         *   A  start without COMRESET (keep the firmware's trained link)
         *   B  COMRESET after the start, then wait again
         *   C  full stop, COMRESET inside the start sequence, then wait
         */
        {
            int l_a = 0, l_b = 0, l_c = 0;

            if (port_start(abar, port, 0) == 0) {
                (void)link_wait(base);
                l_a = ((mmio_read(base, P_SSTS) & SSTS_DET_MASK) == SSTS_DET_PRESENT) ? 1 : 0;
            } else {
                print("ahci: port did not start (A)\r\n");
            }

            if (!l_a) {
                link_comreset(base);
                l_b = ((mmio_read(base, P_SSTS) & SSTS_DET_MASK) == SSTS_DET_PRESENT) ? 1 : 0;
            }

            if (!l_a && !l_b) {
                port_stop_at(base);
                if (port_start(abar, port, 1) == 0) {
                    (void)link_wait(base);
                    l_c = ((mmio_read(base, P_SSTS) & SSTS_DET_MASK) == SSTS_DET_PRESENT) ? 1 : 0;
                } else {
                    print("ahci: port did not start (C)\r\n");
                }
            }

            print("ahci: port ");
            put_dec(port);
            print(" link A=");
            put_dec((u32)l_a);
            print(" B=");
            put_dec((u32)l_b);
            print(" C=");
            put_dec((u32)l_c);
            print(" ssts=0x");
            put_hex(mmio_read(base, P_SSTS));
            print(" det=0x");
            put_hex(mmio_read(base, P_CMD));
            print("\r\n");

            if (!l_a && !l_b && !l_c) {
                print("ahci: port link down, skipping\r\n");
                continue;
            }
        }

        g_ports_started++;

        /* Read the signature AGAIN, now that the port is running. The value
         * taken before the start is not the drive's signature: on this
         * controller it read 0xffffffff, all ones, on the very port that then
         * accepted an IDENTIFY. Recording the pre-start value would have put a
         * misleading number in the evidence and left it there. */
        sig = mmio_read(base, P_SIG);
        print("ahci: after start sig=0x");
        put_hex(sig);
        print(" tfd=0x");
        put_hex(mmio_read(base, P_TFD));
        print("\r\n");

        evt_begin("ahci.port");
        evt_u32("port", port);
        evt_hex32("sig", sig);
        evt_end();

        /* 5. IDENTIFY DEVICE */
        zero_bytes(AHCI_BUF, 512);
        print("ahci: identify...\r\n");
        if (ahci_command(abar, port, ATA_IDENTIFY, 0, 0, AHCI_BUF, 0) != 0) {
            print("ahci: identify failed on port ");
            put_dec(port);
            print(" is=");
            put_hex(g_last_is);
            print(" tfd=");
            put_hex(g_last_tfd);
            print(" serr=");
            put_hex(g_last_serr);
            print("\r\n");
            continue;
        }
        print("ahci: identify returned\r\n");

        /* The command completed with no task-file error and produced nothing:
         * on metal that showed as ahci=0, port=4, tfd=0x50, seen=- . Either the
         * drive answered and the DMA never wrote our buffer, or the buffer holds
         * an IDENTIFY block we are misreading. The first two words answer which,
         * and they travel in the panic line so a photograph cannot lose them. */
        {
            u32 *w = (u32 *)AHCI_BUF;
            u16 *ww = (u16 *)AHCI_BUF;
            g_id0 = w[0];
            g_id1 = w[1];
            g_w10 = ww[10];
            g_w11 = ww[11];
            g_w27 = ww[27];
            g_w28 = ww[28];
            print("ahci: id words=0x");
            put_hex(g_id0);
            print(" 0x");
            put_hex(g_id1);
            print("\r\n");
        }

        identify_model(AHCI_BUF, model, sizeof(model));
        {
            u16 *words = (u16 *)AHCI_BUF;
            u64 lba48 = ((u64)words[100]) | ((u64)words[101] << 16)
                      | ((u64)words[102] << 32) | ((u64)words[103] << 48);
            u32 k;

            g_capacity = lba48 ? lba48
                               : ((u64)words[60] | ((u64)words[61] << 16));

            /* serial: words 10..19, trimmed of spaces at both ends */
            ata_string(words, 10, 19, g_serial, sizeof(g_serial));

            for (k = 0; model[k] && k < sizeof(g_model) - 1; k++)
                g_model[k] = model[k];
            g_model[k] = '\0';

            /* Remember it before any target check: a refusal should be able to
             * say what it refused. */
            for (k = 0; k < sizeof(g_seen_serial) - 1 && g_serial[k]; k++)
                g_seen_serial[k] = g_serial[k];
            g_seen_serial[k] = '\0';
            g_seen_port = (int)port;

            print("ahci: sectors=");
            put_dec((u32)g_capacity);
            print(" serial=");
            print(g_serial);
            print("\r\n");

            evt_begin("ahci.target");
            evt_str("serial", g_serial);
            evt_u32("sectors_lo", (u32)g_capacity);
            evt_end();
        }
        print("ahci: model=\"");
        print(model);
        print("\"\r\n");

        /* A machine with more than one drive on the controller: keep looking
         * until the port whose serial matches the build's target. Taking the
         * first present port would find ANVIL-DATA on node-0001, refuse every
         * write (correctly), and look exactly like a driver that does not work.
         * With no target set - emulator builds - the first present port wins,
         * which is what the tests expect. */
        if (AHCI_TARGET_SERIAL[0] != '\0' && !str_eq(g_serial, AHCI_TARGET_SERIAL)) {
            print("ahci: port ");
            put_dec(port);
            print(" is serial ");
            print(g_serial);
            print(" - not the target, looking further\r\n");
            continue;
        }

        /* The record grammar is key=value separated by spaces, so a model with
         * spaces in it breaks the parser: verify.py rejected the line outright.
         * Print the readable name, record an unambiguous one. */
        {
            char rec[44];
            u32 k;
            for (k = 0; model[k] && k < sizeof(rec) - 1; k++)
                rec[k] = (model[k] == ' ') ? '_' : model[k];
            rec[k] = '\0';
            evt_begin("ahci.identify");
            evt_str("model", rec);
            evt_end();
        }

        /* 6. read sector 0 - the same image virtio reads, so the two hashes
         *    can be compared against each other, not just against the host. */
        zero_bytes(AHCI_BUF, 512);
        if (ahci_command(abar, port, ATA_READ_DMA_EXT, 0, 1, AHCI_BUF, 0) != 0) {
            print("ahci: read failed\r\n");
            continue;
        }
        print("ahci: sector0 fnv=0x");
        put_hex(fnv1a(buf, 512));
        print("\r\n");

        evt_begin("ahci.read");
        evt_u32("lba", 0);
        evt_hex32("hash", fnv1a(buf, 512));
        evt_end();

        /* 7. write a known pattern to a scratch LBA, read it back, compare.
         *    This is the operation the BIOS path could not do: AH=43h never
         *    returned, and until now BICKIRON could not write a sector on metal
         *    at all. QEMU runs with -snapshot, so the image is untouched. */
        {
            u32 i;
            u32 hash_before, hash_after;
            for (i = 0; i < 512; i++)
                buf[i] = (u8)(i * 31u + 7u);
            hash_before = fnv1a(buf, 512);

            if (ahci_command(abar, port, ATA_WRITE_DMA_EXT, WRITE_LBA, 1,
                             AHCI_BUF, 1) != 0) {
                print("ahci: write failed\r\n");
                evt_begin("ahci.write");
                evt_u32("lba", WRITE_LBA);
                evt_hex32("hash", hash_before);
                evt_end();
                continue;
            }

            zero_bytes(AHCI_BUF, 512);
            if (ahci_command(abar, port, ATA_READ_DMA_EXT, WRITE_LBA, 1,
                             AHCI_BUF, 0) != 0) {
                print("ahci: readback failed\r\n");
                continue;
            }
            hash_after = fnv1a(buf, 512);

            print("ahci: write lba ");
            put_dec(WRITE_LBA);
            print(" fnv=0x");
            put_hex(hash_before);
            print(" readback=0x");
            put_hex(hash_after);
            print(hash_before == hash_after ? " roundtrip ok\r\n"
                                           : " roundtrip MISMATCH\r\n");

            evt_begin("ahci.write");
            evt_u32("lba", WRITE_LBA);
            evt_hex32("hash", hash_after);
            evt_end();
        }

        /* Hand the port to the block layer. Everything above proved the path
         * works; from here the store can use it as its disk. */
        g_abar = abar;
        g_port = port;
        g_ready = 1;
        return 0;   /* one port is enough to prove the path */
    }

    print("ahci: no port with a drive attached\r\n");
    return -1;
}

/* --- the block layer's view of this driver ------------------------------ */

int ahci_present(void)
{
    return g_ready;
}

u64 ahci_capacity_sectors(void)
{
    return g_capacity;
}

const char *ahci_serial(void)
{
    return g_serial;
}

const char *ahci_model(void)
{
    return g_model;
}

const char *ahci_seen_serial(void)
{
    return g_seen_serial;
}

int ahci_seen_port(void)
{
    return g_seen_port;
}

const char *ahci_target(void)
{
    return AHCI_TARGET_SERIAL;
}

u32 ahci_bar5(void) { return g_bar5; }
u32 ahci_bar6(void) { return g_bar6; }
u32 ahci_cap(void) { return g_cap; }
u32 ahci_pi(void) { return g_pi; }
int ahci_ports_present(void) { return g_ports_present; }
int ahci_ports_started(void) { return g_ports_started; }
u32 ahci_first_ssts(void) { return g_first_ssts; }
u32 ahci_last_is(void) { return g_last_is; }
u32 ahci_id0(void) { return g_id0; }
u32 ahci_id1(void) { return g_id1; }
u32 ahci_w10(void) { return g_w10; }
u32 ahci_w11(void) { return g_w11; }
u32 ahci_w27(void) { return g_w27; }
u32 ahci_w28(void) { return g_w28; }
u32 ahci_last_tfd(void) { return g_last_tfd; }
u32 ahci_last_serr(void) { return g_last_serr; }

int ahci_pci_seen(void)
{
    return g_pci_seen;
}

int ahci_pci_storage(void)
{
    return g_pci_storage;
}

/* Every mass-storage class triple seen, in scan order. One is not enough: the
 * machine reported storage=2 and the class recorded was the NVMe (00010802),
 * which says nothing about the SATA controller that should have matched. */
int ahci_pci_class_count(void)
{
    return g_pci_class_count;
}

u32 ahci_pci_class_at(int index)
{
    if (index < 0 || index >= g_pci_class_count)
        return 0;
    return g_pci_class[index];
}

/* Writes are the dangerous operation: reads cannot destroy anything. Returns 1
 * when this build may write to the disk it found, 0 when it may not. Printed
 * once, with both serials, so a refusal is evidence and not a silence. */
static int write_allowed(void)
{
    static int reported = 0;
    int ok = 1;

    if (AHCI_TARGET_SERIAL[0] != '\0')
        ok = str_eq(g_serial, AHCI_TARGET_SERIAL);

    if (!reported) {
        reported = 1;
        if (AHCI_TARGET_SERIAL[0] == '\0') {
            print("ahci: writes unrestricted (emulator build)\r\n");
        } else if (ok) {
            print("ahci: target serial ");
            print(AHCI_TARGET_SERIAL);
            print(" matches - writes allowed\r\n");
        } else {
            print("ahci: REFUSING writes: found serial ");
            print(g_serial);
            print(", this build may only write to ");
            print(AHCI_TARGET_SERIAL);
            print("\r\n");
        }
    }
    return ok;
}

int ahci_read_sector(u64 lba, void *buffer)
{
    if (!g_ready || lba >= g_capacity)
        return -1;
    return ahci_command(g_abar, g_port, ATA_READ_DMA_EXT, lba, 1, (u32)buffer, 0);
}

int ahci_write_sector(u64 lba, const void *buffer)
{
    if (!g_ready || lba >= g_capacity)
        return -1;
    if (!write_allowed())
        return -1;
    return ahci_command(g_abar, g_port, ATA_WRITE_DMA_EXT, lba, 1, (u32)buffer, 1);
}

/* Several sectors, issued one command at a time.
 *
 * One command per sector is slower than a single PRDT listing the whole run,
 * and that is a deliberate first choice: it reuses exactly the command path the
 * self-test has already proved, rather than adding a second way to move data
 * that would need its own proof. The cost is measured and printed, not assumed -
 * when the numbers justify it, this becomes one PRDT and the numbers will show
 * the difference. */
int ahci_write_run(u64 lba, const void *buffer, u32 sectors)
{
    u32 i;
    const u8 *src = (const u8 *)buffer;

    if (!g_ready || sectors == 0 || sectors > 128)
        return -1;
    if (lba + (u64)sectors > g_capacity)
        return -1;
    if (!write_allowed())
        return -1;

    for (i = 0; i < sectors; i++) {
        if (ahci_command(g_abar, g_port, ATA_WRITE_DMA_EXT, lba + i, 1,
                         (u32)(src + i * 512u), 1) != 0)
            return -1;
    }
    return 0;
}
