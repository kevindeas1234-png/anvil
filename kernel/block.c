/* block.c - one disk, two drivers, and the store none the wiser.
 *
 * Until M30 the block API lived in virtio.c, which meant "BICKIRON persists" was
 * welded to a device that only exists inside QEMU. On metal there was nothing
 * to call. This file exists so that `store.c` can keep calling blk_* and not
 * care whether the sectors come from virtio or from an AHCI controller.
 *
 * Which driver is used is decided once, at the first call, and printed. The
 * choice prefers AHCI: on metal it is the only one that can exist, and in QEMU
 * where both are present, preferring the metal driver means the code under test
 * is the code that will run on metal. A run that needs the virtio path can omit
 * the AHCI device entirely, which is what the equivalence test does - and the
 * store's hashes must be identical either way.
 */

typedef unsigned char      u8;
typedef unsigned short     u16;
typedef unsigned int       u32;
typedef unsigned long long u64;

extern void print(const char *s);
extern void put_dec(u32 value);
extern void put_hex(u32 value);

/* virtio, in QEMU only */
extern int  virtio_present(void);
extern u64  virtio_capacity_sectors(void);
extern int  virtio_read_sector(u64 lba, void *buffer);
extern int  virtio_write_sector(u64 lba, const void *buffer);
extern int  virtio_write_run(u64 lba, const void *buffer, u32 sectors);

/* AHCI, on metal */
extern int  ahci_present(void);
extern u64  ahci_capacity_sectors(void);
extern int  ahci_read_sector(u64 lba, void *buffer);
extern int  ahci_write_sector(u64 lba, const void *buffer);
extern int  ahci_write_run(u64 lba, const void *buffer, u32 sectors);
extern const char *ahci_serial(void);
extern const char *ahci_model(void);

#define BLOCK_NONE   0
#define BLOCK_VIRTIO 1
#define BLOCK_AHCI   2

static int g_backend = -1;      /* -1 = not yet chosen */

static int choose(void)
{
    if (g_backend >= 0)
        return g_backend;

    if (ahci_present()) {
        g_backend = BLOCK_AHCI;
        print("block: ahci, serial ");
        print(ahci_serial());
        print(" sectors=");
        put_dec((u32)ahci_capacity_sectors());
        print("\r\n");
    } else if (virtio_present()) {
        g_backend = BLOCK_VIRTIO;
        print("block: virtio, sectors=");
        put_dec((u32)virtio_capacity_sectors());
        print(" (emulator only)\r\n");
    } else {
        g_backend = BLOCK_NONE;
        print("block: no disk\r\n");
    }
    return g_backend;
}

int blk_present(void)
{
    return choose() != BLOCK_NONE;
}

/* Which driver is serving this disk, for the panic report. On a machine with no
 * serial port, the panic block is the only place a failure can explain itself. */
const char *blk_name(void)
{
    switch (choose()) {
    case BLOCK_AHCI:   return "ahci";
    case BLOCK_VIRTIO: return "virtio";
    default:           return "none";
    }
}

u64 blk_capacity_sectors(void)
{
    switch (choose()) {
    case BLOCK_AHCI:   return ahci_capacity_sectors();
    case BLOCK_VIRTIO: return virtio_capacity_sectors();
    default:           return 0;
    }
}

int blk_read_sector(u64 lba, void *buffer)
{
    switch (choose()) {
    case BLOCK_AHCI:   return ahci_read_sector(lba, buffer);
    case BLOCK_VIRTIO: return virtio_read_sector(lba, buffer);
    default:           return -1;
    }
}

int blk_write_sector(u64 lba, const void *buffer)
{
    switch (choose()) {
    case BLOCK_AHCI:   return ahci_write_sector(lba, buffer);
    case BLOCK_VIRTIO: return virtio_write_sector(lba, buffer);
    default:           return -1;
    }
}

int blk_write_run(u64 lba, const void *buffer, u32 sectors)
{
    switch (choose()) {
    case BLOCK_AHCI:   return ahci_write_run(lba, buffer, sectors);
    case BLOCK_VIRTIO: return virtio_write_run(lba, buffer, sectors);
    default:           return -1;
    }
}
