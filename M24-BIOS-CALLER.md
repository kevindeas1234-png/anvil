# M24 — the kernel borrows the firmware's disk driver

**Status:** in progress. The mode switch works; the sector transfer does not.
**Depends on:** M14 (boot), M20 (records).
**Sandbox:** unchanged. File-backed images, `-snapshot` for tests, no NIC.

## The principle, first

**ANVIL writes sectors, not files.** There is no FAT, no exFAT, no NTFS driver, and none is planned
near-term. A Windows-formatted stick is, to this kernel, a sequence of blocks with a structure it
cannot read. So:

- the log goes into a **reserved LBA range** of the medium ANVIL booted from — not into a file
- the witness reads those same raw sectors back through `\\.\PhysicalDriveN`, the way `write-stick.ps1`
  already does
- **a second stick is for Linux, not for ANVIL.** Linux has filesystems; this doesn't
- if files are ever needed, that is its own milestone, and the first version is a **read-only FAT**
  driver, because FAT is the only format a boot medium is guaranteed to use

Anyone expecting "save the log to the USB" to produce a text file has the wrong model, and the wrong
model is what turns a working feature into a bug report.

## What works (verified)

- Switch to real mode and back: breadcrumbs `1..a` on QEMU's debug port, no crash
- The BIOS teletype service returns with the character printed
- All sixteen IRQ vectors gated; a spurious IRQ7 is recorded rather than fatal
- The boot drive number reaches the kernel: `drive=0x80`, `known=1`
- `AH=00h` (reset) **returns** with carry set — so the call convention, the DAP, the segments and the
  stack are all sound

## What does not

**`AH=43h` (extended write) never returns.** Reset goes through the same trampoline and comes back;
the write hangs inside the transfer, waiting on something that never arrives — IRQ14 not reaching the
BIOS's real-mode handler is the leading candidate.

Consequence: `M24_ENABLED` is `0`. A kernel that hangs on its way out is worse than one that says it
cannot save.

## The two experiments that come next

| # | Experiment | What it distinguishes |
|---|---|---|
| 1 | `AH=08h` — get drive parameters | returns instantly, transfers nothing. If it succeeds, the drive number and DAP are right and only completion is broken |
| 2 | drop the `sti` before `AH=43h` | if the BIOS is waiting on an interrupt our real-mode IVT cannot serve, polling may finish the transfer |

`log: why=0xNN01` now prints the BIOS `AH` code, so whichever run returns carries the reason with it.

## What this deliberately is not

- **Not a driver.** No AHCI, no NVMe, no USB stack — the firmware already has all three
- **Not fast.** One sector per call, real-mode switch each time. Fine for a log; useless for a store
- **Not a filesystem.** See the principle above

## What this proves, and does not

**Proves:** the kernel can leave a record on its own medium without a single device driver, which is the
difference between a machine that reports and a machine that can only be watched.

**Does not prove:** anything about performance, or about writing to a medium the firmware does not
already boot from. Second disks, partitions and files all remain out of scope.
