"""Build a bootable HARD DISK image: partition table, boot sector, kernel.

    py tools\\mkbootdisk.py build\\boot.bin build\\kernel.bin images\\anvil-boot.img

Why this exists: `mkimage.py` lays the same bytes out as a 1.44 MB floppy, and a
floppy has no partition table. stage1.asm already knows how to boot a partitioned
disk - it reads the table it was booted with and takes partition 1's first LBA as
the kernel's address - but nothing had ever built an image that used that path.
M24 needs one, because a machine that keeps a journal has to boot from the disk
it keeps the journal on.

Layout of the result (sector = 512 bytes):

    LBA 0            boot sector (stage1), with partition entry 1 filled in
    LBA 1 .. 2047    unused: the conventional gap before the first partition
    LBA 2048 ..      kernel, KERNEL_SECTORS of it, then free space

The gap is not decoration. Partition 1 starting at 2048 is what every real
partitioning tool does and what firmware expects; an image that started it at
sector 1 would boot under QEMU and confuse something else later.

THE BOOT SECTOR MUST CARRY THE TABLE. stage1 reads the entry out of the very
sector it was loaded from, at 0x7C00 + 446, so this tool writes the entry into
the boot sector's own bytes before writing it to disk. A copy of the boot sector
without the entry boots, looks at offset 446, finds zero, and concludes "not
partitioned" - which is a silent fall back to CHS, not an error.
"""

from __future__ import annotations

import os
import struct
import sys

SECTOR = 512
PART_START_LBA = 2048          # first sector of partition 1
KERNEL_LIMIT = 160 * SECTOR    # must match KERNEL_SECTORS in stage1.asm
DEFAULT_SIZE_MIB = 64


def build(boot: bytes, kernel: bytes, size_mib: int) -> bytes:
    total_sectors = size_mib * 1024 * 1024 // SECTOR
    if PART_START_LBA + 1 >= total_sectors:
        raise ValueError("image too small for a partition at LBA %d" % PART_START_LBA)

    mbr = bytearray(boot)                 # stage1, plus the table it reads back
    # status=0x80 bootable, CHS start (unused: LBA addressing), type 0x83, CHS end, LBA, count
    entry = struct.pack("<B3sB3sII", 0x80, b"\xfe\xff\xff", 0x83, b"\xfe\xff\xff",
                        PART_START_LBA, total_sectors - PART_START_LBA)
    mbr[446:446 + 16] = entry
    mbr[510:512] = b"\x55\xaa"

    image = bytearray(total_sectors * SECTOR)
    image[0:SECTOR] = mbr
    at = PART_START_LBA * SECTOR
    image[at:at + len(kernel)] = kernel
    return bytes(image)


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("usage: mkbootdisk.py <boot.bin> <kernel.bin> <out.img> [--size-mib N]")
        return 2

    boot_path, kernel_path, out_path = argv[0], argv[1], argv[2]
    size_mib = DEFAULT_SIZE_MIB
    if "--size-mib" in argv:
        size_mib = int(argv[argv.index("--size-mib") + 1])

    try:
        boot = open(boot_path, "rb").read()
        kernel = open(kernel_path, "rb").read()
    except OSError as exc:
        print("[mkbootdisk] cannot read input: %s" % exc)
        return 1

    if len(boot) != SECTOR:
        print("[mkbootdisk] boot sector is %d bytes, expected %d" % (len(boot), SECTOR))
        return 1
    if boot[510:512] != b"\x55\xaa":
        print("[mkbootdisk] boot sector is missing the 0xAA55 signature")
        return 1
    if not kernel:
        print("[mkbootdisk] kernel binary is empty")
        return 1
    if len(kernel) > KERNEL_LIMIT:
        print("[mkbootdisk] kernel is %d bytes, stage1 loads only %d"
              % (len(kernel), KERNEL_LIMIT))
        return 1

    image = build(boot, kernel, size_mib)
    directory = os.path.dirname(out_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(out_path, "wb") as handle:
        handle.write(image)

    print("[mkbootdisk] %s" % out_path)
    print("[mkbootdisk] size      = %.1f MiB (%d sectors)"
          % (len(image) / 1048576.0, len(image) // SECTOR))
    print("[mkbootdisk] partition = 1, type 0x83, LBA %d .. %d"
          % (PART_START_LBA, len(image) // SECTOR - 1))
    print("[mkbootdisk] kernel    = %d bytes at LBA %d" % (len(kernel), PART_START_LBA))
    print("[mkbootdisk] boot      = stage1 with the partition entry written into offset 446")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
