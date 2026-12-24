"""Boot the same build two ways and prove nothing changed but the boot path.

    py tools\\boot-disk-check.py

Builds a partitioned hard-disk image with mkbootdisk.py, boots it in QEMU, boots the
floppy image with the same build, and compares the two serial logs.

The claim being tested is narrow and exact: **BICKIRON behaves identically whichever
medium it was booted from.** Anything that differs has to be one of the known items
below, each of which is a statement about the boot device rather than about the kernel:

    line 0        the boot path marker      C = CHS fallback, L = extended LBA reads
    the drive     boot drive, 0x00 floppy  0x80 first hard disk
    log.flush     the BIOS write attempt    still fails on both, and its hash includes
                                            the drive number it tried to write to

One line can also appear on only one medium at all - a firmware disk read is only
attempted when the boot drive is 0x80 or above (M24), so the floppy boot cannot print
it. Those are compared as *removed*, not as tolerated in place: each line is stripped
from both logs before anything is compared, which keeps the two sides aligned, and a
line that appears in both logs is rejected - it would not be about the medium.

Anything else that differs is a failure, and so is a missing store hash: a boot that
reaches the shell but writes a different record store is worse than one that does not
boot, because it looks fine.

Exit code: 0 pass, 1 fail. Nothing is written outside images/ and logs/.
"""

from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QEMU = os.environ.get("QEMU") or r"C:\Program Files\qemu\qemu-system-x86_64.exe"
TIMEOUT_S = 40
HASHES = ("store: rec0 fnv=", "store: rec63 fnv=", "store: superblock fnv=",
          "store: region fnv=", "virtio: sector0 fnv=")
# Lines allowed to differ, and the reason each one is allowed. Kept as narrow as
# possible: a prefix here is a promise that the difference is about the medium, not
# about the kernel. Anything not listed is a failure.
ALLOWED = {
    0: "the boot path marker (C = CHS fallback, L = extended LBA reads)",
}
ALLOWED_PREFIXES = {
    "boot drive:": "the drive number the firmware booted from: 0x00 floppy, 0x80 disk",
    "log: flushing drive=": "the same drive number, printed as the BIOS flush target",
    "evt id=log.flush": "its checksum covers the drive byte it tried to write, so it must differ",
}
# Lines that a medium can print and the other cannot print at all, because the code that
# emits them is gated on the drive number. These are removed from both logs before the
# line-by-line comparison, so one inserted line cannot shift everything after it into a
# false failure. Each prefix is a promise that the line says something about the medium;
# a line matching one of these prefixes is also required NOT to appear in both logs.
MEDIUM_ONLY = {
    "bios read:": "a firmware disk read is only attempted at drive 0x80 and up (M24)",
}
# Lines that must be present in *both* logs: the store's own verdict.
REQUIRED = ("store: verify ok 64/64", "store: replay identical", "block:")


def run(boot: str, first_drive: list[str], log: str) -> int:
    argv = [QEMU, "-boot", boot] + first_drive + [
        "-drive", "file=images/testdisk.img,format=raw,if=virtio",
        "-snapshot", "-nic", "none", "-display", "none",
        "-serial", "file:" + log, "-m", "256", "-no-reboot",
        "-device", "isa-debug-exit,iobase=0x501,iosize=0x04",
    ]
    try:
        proc = subprocess.run(argv, cwd=ROOT, timeout=TIMEOUT_S,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return proc.returncode
    except subprocess.TimeoutExpired:
        return -1


def read_log(path: str) -> list[str]:
    try:
        with open(path, errors="replace") as handle:
            return handle.read().splitlines()
    except OSError:
        return []


def medium_prefix(line: str) -> str | None:
    for prefix in MEDIUM_ONLY:
        if line.startswith(prefix):
            return prefix
    return None


def strip_medium_only(lines: list[str], label: str, removed: dict[str, list[str]]) -> list[str]:
    kept = []
    for line in lines:
        prefix = medium_prefix(line)
        if prefix is None:
            kept.append(line)
        else:
            removed.setdefault(prefix, []).append("%s: %s" % (label, line))
    return kept


def main() -> int:
    # A check that has never failed is a check nobody knows the state of. --inject
    # zeroes the partition entry, which is the one thing stage1 reads from the sector
    # it was booted with: the disk boot must then fall back to CHS reads from LBA 1 and
    # fail. If it still passes, this whole file is decorative.
    inject = "--inject" in sys.argv[1:]

    os.makedirs(os.path.join(ROOT, "images"), exist_ok=True)
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)

    build = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "mkbootdisk.py"),
                            "build/boot.bin", "build/kernel.bin", "images/anvil-boot.img"],
                           cwd=ROOT, capture_output=True, text=True)
    if build.returncode != 0:
        print("[check] could not build the disk image:")
        print(build.stdout + build.stderr)
        return 1
    print(build.stdout.strip())

    if inject:
        with open(os.path.join(ROOT, "images/anvil-boot.img"), "r+b") as handle:
            handle.seek(446)
            handle.write(b"\x00" * 16)
        print("[check] INJECTED: the partition entry at offset 446 has been zeroed")

    floppy_exit = run("a", ["-drive", "format=raw,if=floppy,file=images/anvil.img"],
                      "logs/check-floppy.log")
    disk_exit = run("c", ["-drive", "file=images/anvil-boot.img,format=raw,if=ide"],
                    "logs/check-disk.log")

    floppy = read_log(os.path.join(ROOT, "logs/check-floppy.log"))
    disk = read_log(os.path.join(ROOT, "logs/check-disk.log"))
    if not floppy or not disk:
        print("[check] FAIL - a boot produced no serial log at all (floppy %d lines, "
              "disk %d lines)" % (len(floppy), len(disk)))
        return 1

    problems = []
    # Remove the lines only one medium can print, so the two sides line up again.
    removed: dict[str, list[str]] = {}
    floppy = strip_medium_only(floppy, "floppy", removed)
    disk = strip_medium_only(disk, "disk", removed)
    for prefix, hits in sorted(removed.items()):
        if len(hits) > 1:
            problems.append("%r is listed as medium-only but appears %d times (%s); "
                            "it is not about the medium"
                            % (prefix, len(hits), "; ".join(hits)))
    if len(floppy) != len(disk):
        problems.append("log lengths differ: %d (floppy) vs %d (disk)"
                        % (len(floppy), len(disk)))
    for i, (a, b) in enumerate(zip(floppy, disk)):
        if a == b or i in ALLOWED:
            continue
        if any(a.startswith(p) and b.startswith(p) for p in ALLOWED_PREFIXES):
            continue
        problems.append("line %d differs\n    floppy: %s\n    disk  : %s" % (i, a[:90], b[:90]))

    for required in REQUIRED:
        for label, lines in (("floppy", floppy), ("disk", disk)):
            if not any(line.startswith(required) for line in lines):
                problems.append("the %s boot never printed %r" % (label, required))

    if not disk[0].startswith("L"):
        problems.append("the disk boot did not use extended LBA reads (first line %r)" % disk[0])
    if floppy_exit != disk_exit:
        problems.append("QEMU exit differs: floppy %d, disk %d" % (floppy_exit, disk_exit))

    for marker in HASHES:
        found = [line for line in disk if line.startswith(marker)]
        if not found:
            problems.append("the disk boot never printed %r" % marker)
            continue
        same_in_floppy = [line for line in floppy if line.startswith(marker)]
        if same_in_floppy and same_in_floppy[0] != found[0]:
            problems.append("%r differs: floppy %r, disk %r"
                            % (marker, same_in_floppy[0], found[0]))

    print()
    print("floppy boot : %d lines, first line %r, qemu exit %d"
          % (len(floppy), floppy[0] if floppy else "", floppy_exit))
    print("disk boot   : %d lines, first line %r, qemu exit %d"
          % (len(disk), disk[0] if disk else "", disk_exit))
    print("allowed differences: %d line(s) and %d prefix(es)"
          % (len(ALLOWED), len(ALLOWED_PREFIXES)))
    for prefix, why in ALLOWED_PREFIXES.items():
        print("  %-22s %s" % (prefix, why))
    print("medium-only lines removed before comparing: %d"
          % sum(len(hits) for hits in removed.values()))
    for prefix, why in MEDIUM_ONLY.items():
        stopped = removed.get(prefix, [])
        print("  %-22s %s" % (prefix, why))
        print("  %-22s %s" % ("", ", ".join(stopped) if stopped else "absent from both logs"))
    print("unexpected differences: %d" % len(problems))
    for problem in problems:
        print("  - " + problem)
    print()
    if inject:
        caught = bool(problems)
        print("RESULT: %s" % ("PASS - the injected fault was caught, so this check works"
                              if caught else "FAIL - the fault was injected and NOT caught, "
                                            "which means this check proves nothing"))
        return 0 if caught else 1
    print("RESULT: %s" % ("PASS - same kernel behaviour from a partitioned disk"
                          if not problems else "FAIL"))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
