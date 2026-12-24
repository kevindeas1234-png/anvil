# BICKIRON backlog

Paste-ready issues. Each one has a pass condition, because a ticket without one
is just a wish. `[x]` marks work already done in this tree.

## BICKIRON kernel

### [x] M0-M6 — boot, protected mode, paging, interrupts, heap, serial shell
Boot sector → GDT → 32-bit → IDT/PIC/PIT → identity map → heap → shell.
**Pass:** `test.bat` reaches `AOS TICK TEST COMPLETE` and catches a deliberate `#UD`.

### [x] M7 — virtio-blk read
Legacy virtio-pci, 256-entry ring, read sector 0, FNV-1a hash.
**Pass:** kernel hash equals the host's hash of `images\testdisk.img` (`0x206ce5e2`).

### [x] M8 — virtio-blk write and read-back
Write a known pattern to sector 1, clear the buffer, read it back, compare.
**Passed:** `sector0 fnv=0x206ce5e2` and `writeback fnv=0xe161b9c5 roundtrip ok`, both matching host-computed hashes (2026-11-12).

### [x] M9 — read an arbitrary sector
Expose `blk_read(lba, buffer)` and read a sector whose contents are not zero.
**Passed:** `virtio: sector2048 fnv=0xe7b1b310`, matching the host's hash of that sector.

### [x] M13 — panic handler instead of triple fault
*Renumbered from M10 on 2026-11-15: the raw record store below was built first and took
the M10 slot. Numbers follow the order the work happened, not the order it was imagined.*
On any exception, dump vector, error code, EIP, and the last N log lines, then halt cleanly.
**Pass:** an intentional null dereference prints a panic block and does not reset.

### [x] M11 — run the io_bench policy inside BICKIRON
Sample the first 4 MiB, compress, choose plain vs packed, write, verify.
**Pass:** 256 MiB written as ~4 MiB with a matching round-trip hash.

### [ ] M12 — recovery path for a worn disk image
Retry a failed request, reset the queue, log the failure.
**Pass:** a deliberately truncated image produces a logged error, not a hang.

### [x] M20 — the kernel speaks to an agent, not to a reader
Records instead of prose: `evt id=store.pack seq=41 bytes_in=1024 bytes_out=10 writes=512 chk=0x…`,
asserted by `verify.py` on fields, with unknown ids, `seq` gaps and bad checksums all fatal.
**Pass:** a corrupted record, a missing `seq` and an unknown `id` each make the suite FAIL.
**Spec:** `M20-AGENT-INTERFACE.md`.

### [ ] M35 - the bench: how the resident AI grows, and how we know it did
Knowledge cannot live in fixed weights, so it lives in records attached to evidence and scored against
tasks. A bounded bench (the guest, read-only host probes, one sacrificial disk, allowlisted fetch), a
notebook with evidence / falsifier / scope / retired and **search**, and a score written to `BENCH.md`
before and after each batch of lessons.
**Pass:** a question it cannot answer becomes a bounded test, a measurement, a lesson with a falsifier -
and a later session retrieves that lesson by search and uses it; the score improves with no regression,
and a deliberately wrong lesson is caught by its own falsifier and marked wrong.
**Spec:** `M35-BENCH.md`. **Why before more agent features:** without retrieval and scoring, "it is
learning" is a story rather than a number.

### [ ] M34 — the pritchel hole: the interface between kernel and human interface
**Route chosen by the owner, 2026-12-24 (Decision 32): A — a loader and an ABI.**
Not B (interface code in the boot path) and not C (interface stays off the metal). Sliced so each part
stands alone: **A1** load one image and call `panel_cell`; **A2** a fault in it must not cost the machine;
**A3** the five-call ABI documented and versioned; **A4** Pritchel's first panel drawn on BICKIRON.
**Pass (whole):** a separately licensed program runs on the kernel, draws through the documented calls
alone, cannot damage the machine, and the kernel still boots and passes the suite without it.
The narrow, documented fitting point - "put these characters at this cell", "give me a key" -
that the **Pritchel** add-on (decision 22) uses without linking into the kernel image (decision 21).
Called the pritchel hole because that is what it is: the small hole in the anvil that a tool fits
into, and nothing else does.
A narrow, documented call surface: "put these characters at this cell", "give me a key" - so the
human interface can be a separately licensed add-on without linking into the kernel image
(decision 21).
**Pass:** a program outside the kernel draws text and reads a key through the interface, using no
kernel source, with a written list of every call and what it may assume.
**Why before the add-on:** a plugin surface grown by accident makes the licence question
unanswerable later.

### [x] M27 — the machine can draw on any screen
VBE mode chosen by the firmware in stage1; the kernel writes into a linear framebuffer with its
own 8x16 font, falling back to VGA text when there is no VBE.
**Pass:** banner, step counter and panic render at 1024x768x24 (the mode block said 24, not 32);
`evt id=boot.video ... set=` reports which path ran, and both paths have been run; every store,
virtio, ahci and block hash unchanged. Three named differences only - see `M27-FRAMEBUFFER.md`.
**Spec:** `M27-FRAMEBUFFER.md`.

### [ ] M27b — a font designed on the 8x16 grid
`kernel/font8x16.c` is a 14-pixel TrueType face thresholded into an 8x16 cell: legible, every glyph
distinct, and not much like a console font - single-pixel strokes, thin diagonals, small x-height.
**Why it matters:** this is the machine's face. The banner and the panic dump are how a person reads
BICKIRON on metal, where there is no serial log to fall back on.
**Pass:** the same text captured by `screendump` compares as well as the classic VGA 8x16 table does
at 1:1, and `tools/mkfont.py --check` passes - so the table and the recipe that made it agree.
**Either** draw the 95 glyphs ourselves (no licence question at all, and a lot of careful work),
**or** commit the font file the recipe needs so `--check` stops exiting 2.

### [x] M28 — the machine can hear a keyboard
PS/2 scancodes from IRQ1 into a ring buffer the shell reads; serial and keyboard merged.
**Pass:** typing reaches the shell, QEMU `sendkey` reproduces it in the log, and no keyboard attached
is never an error. `tools/human-check.py` types `help` at the booted machine and reads back
`bickiron> help`, the answer, and `input.line hex=68656c70`. **Metal not yet typed at** - the QEMU path
is the same one, but that is a claim about QEMU until someone sits at the node.
**Spec:** `M28-KEYBOARD.md`.

### [ ] M29 - the machine keeps a journal
Append-only, hash-chained records in the store, plus a bounded resume note. Blocked on M24: until the
kernel can write to its own medium, any journal would live and die with the emulator.
**Pass:** chain verifies across a reboot; one tampered byte and one truncated tail are both detected;
a later session can resume from the medium alone.
**Spec:** `M29-JOURNAL.md`.

### [ ] M24 - boot from its own disk, and keep the store on it
Half done: **BICKIRON boots from a partitioned hard disk** (`tools/mkbootdisk.py`, verified
against a floppy boot — identical log apart from the boot path marker and the drive
number). What remains is the collision: `block.c` prefers AHCI, so a disk BICKIRON boots
from is also the disk the store targets, and formatting it would overwrite LBA 0 — the
boot sector — on first boot.
**Pass:** boot from the disk, write records, power off, boot again from the same disk,
find them; LBA 0 unchanged. Needs a `STORE_BASE` so one disk holds boot sector, kernel
and store without overlap.
**Spec:** `M24-BIOS-CALLER.md`, section "The boot half".

### [ ] M21 - the capability table (was 0.3.0 in the ladder)
A grant table the kernel owns: capability plus bound, checked per request, refusals recorded.
**Pass:** a plugin granted only console.write is refused storage.write, and the refusal appears as an
event.
**Partly there, and honestly stated:** the *policy* exists and is enforced for the resident agent -
`/etc/anvil/capabilities.json` (grants, and a withheld list of `sudo`, `disk_write`, `reboot`,
`unattended_metal_boot`, `network_egress_unlogged`), with every grant and refusal appended to
`capabilities.log` (78 entries as of 2026-12-24). What is **not** done is the pass condition itself: it
needs a *plugin* going through the kernel, which is blocked on M34. The agent is not a plugin.
**Spec:** `INTERFACE.md` (the contract), `CAPABILITY.md` (the measurement).

### [ ] M31 - read-only FAT32, so BICKIRON reads its own stick
Parse the BPB, walk the FAT, follow a directory entry, copy clusters. Enough to load `PLUGIN.BIN` and a
driver bundle from the volume the machine was booted from. No write path, no allocation.
**Pass:** a file placed on the stick is read by BICKIRON, its SHA-256 matches the manifest, and the plugin it
contains runs. A missing or corrupt file fails loudly rather than jumping into garbage.
**Why before M30:** BIOS reads already work (`AH=42h` returns 0), so FAT32 read needs no new driver, and it
delivers the plugin-on-the-stick objective sooner than AHCI does.

### [x] M30 - AHCI, polled
Native SATA read/write with no interrupts. Retires the BIOS write path and gives BICKIRON real storage.
**Pass:** write a record to a SATA disk, read it back, hashes match; `store_selftest` runs on metal.
**Done:** commit `3fd7303` - "BICKIRON persists on metal: 64 records, verified after a power cycle", and
the emulator path is graded on every run (`ahci: controller at`, `block: ahci, serial QM00005`).
*This row read `[ ]` until 2026-12-24, four days after it shipped - the backlog was not being kept in
step with the commits. Found by auditing the records against git rather than reading them.*
**Why first among drivers:** it removes the `AH=43h` blocker instead of working around it.

## io_bench

### [x] Baseline harness
Five data paths, hashed outputs, numbered runs, `reproduce.bat`.

### [x] Findings with negative control
Queue depth: no effect. In-place: worse. Compression: 3.6x when it pays, 0.17x when it doesn't.

### [x] `choose.py` policy
Probe 4 MiB, decide, write, verify.

### [ ] M19 — access planner
*Renumbered from M13 on 2026-11-15: the implemented panic handler took that number first. A
duplicate identifier is worse than a gap, and the numbers follow the order work happened.*
`planner.py`: probe device + data, choose path/chunk/depth/compression, execute, verify.
**Pass:** HDD picks sequential depth-1 4 MiB and verifies; NVMe picks 1 MiB depth 16; text payload packs.
**Status:** implemented and self-tested (in-memory FS); awaiting real-media runs. Depth is recommended but execution is depth-1 only.

### [ ] Sustained-state run
1 GiB on both drives to expose the SLC-cache cliff.
**Pass:** a reported figure that is lower than the 256 MiB burst number, on both media.

### [ ] Publish
`git init`, remote, and a short write-up: "write less, not faster".
**Pass:** a public URL where a stranger can run `reproduce.bat`.

## Tooling

### [x] Skills
`bickiron-kernel`, `io-bench`, `aos-audit` installed globally.

### [x] Source snapshots
`tools\history.py`; `test.bat` snapshots before every build.

### [ ] CI hook
Run `test.bat` from a scheduled task or post-commit hook.
**Pass:** a failing build produces a non-zero exit without human intervention.

### [x] M10 — raw record store, no partition, no filesystem
Append-only records written straight to the bare disk: a superblock commit count, a
per-record FNV-1a, and tolerance for a record written but never committed. No partition
table, no filesystem, nothing between the request and the device. Full format, layouts and
pass condition in `M10-RAWSTORE.md`.

**Pass:** all eleven checks present in the serial log and agreed by `verify.py`, including a
negative test in which the host corrupts one byte inside a committed record and the guest
must report it rather than pass silently.

**Passed 2026-11-15:** `test.bat` reaches milestone 10 in ~6 s. Region hash
`0x50370dfe` matched the host's independent computation; a deliberately corrupted record was
detected and repaired; a record written but never committed was ignored; replay reproduced
identical bytes. Reference verifier: `py tools\rawstore_check.py --selftest`.

**First run disagreed with the host** — `0xbf8c9bfe` in the guest against `0x50370dfe` on
the host — because `format` left the reserved sectors holding the previous disk contents.
Fixed by zeroing them. A self-check would have agreed with itself.

### [x] M14 — boot from a disk that has it (geometry-independent boot)
`stage1.asm` reads the kernel with floppy CHS arithmetic (18 sectors/track, 2 heads), so the
same bytes cannot boot from a USB stick or a hard disk. Replace it with INT 13h LBA reads
(AH=42h), keeping the CHS loop as a fallback for any drive whose BIOS lacks extensions.
Emit `L` or `C` to COM1 so the path taken is observable in the log rather than claimed.
Full design, packet layout and pass condition in `M14-BOOT.md`.

**Pass:** floppy boot still reaches milestone 10 with unchanged hashes; the same image
attached as USB mass storage and as a hard disk also reaches milestone 10, with the store
region hash identical across all three; marker `L` present on both non-floppy runs; a medium
truncated to 16 sectors produces a logged disk error and no hang.

**Why it matters:** without it, BICKIRON cannot leave the floppy it was born on, and no
installer is possible.

**No USB hardware required.** QEMU presents a file as a USB mass storage device, which tests
the thing that is actually in question — geometry independence. Real firmware compatibility
is a separate, parked concern.

**Passed 2026-11-15:** floppy boot reports marker `C` (SeaBIOS offers no INT 13h extensions
for a floppy) and reaches milestone 10; the same image as USB mass storage reports `L` and
reaches milestone 10 with an identical `store: region fnv=0x50370dfe`. Truncating the medium
to 16 KB produces `BICKIRON: disk read failed` and a clean halt. At 32 KB the overrun read
*succeeded with zeros* instead of failing - which is why reads are bounds-checked against
capacity rather than trusting the device to complain.
### [x] M16 — let the policy be replaced, not the mechanisms
The kernel owns the mechanisms and the measurements; the decision layer is a 16-byte table on
disk, so better judgement improves the machine without a rebuild. Invariant: policy may change
cost, never correctness. Full spec in `M16-POLICY.md`.

**Pass:** two policy tables, one unchanged suite. Both pass every existing check, `store:
region fnv` is identical under both, and the larger chunk reports strictly fewer sectors moved.
A corrupt or missing policy table falls back to defaults and still passes.

**Why:** charter directives 3, 4 and 5 — an AI that directs the hardware, and does it better as
it improves. "Let the AI manage the machine" is unfalsifiable; "two policies, identical bytes,
fewer sectors" is a claim that can be wrong, which is what makes it worth building.

**Ordering note:** M11 (compression policy) moves ahead of the panic handler. Reliability
matters, but efficiency is directive 4 and it is measurable.

**Passed 2026-11-15:** `py tools\policy_test.py` runs three policies against one unchanged
suite. All three pass the full verifier with an identical region hash `0x50370dfe`;
`flush=16` moves 292 sectors against 352 for the defaults, and `chunk=4` issues 104 requests
against 352. Byte-identical output, 17% fewer sectors, 70% fewer requests.

Two defects found while building it: the policy table had to move out of the hashed region
(at LBA 1 every policy changed the hash), and `format`'s writes were not being counted, which
under-reported the baseline as 322 instead of 352.
### [x] M17 — close the loop: propose a policy, let the verifier judge it
M16 built the seam but a script still writes the policy by hand, so "better judgement produces
a better machine" has been made possible, never tested. This closes the loop: measure baseline,
propose, run, and keep a proposal only if the output is byte-identical and the cost is strictly
lower. The proposer can be a grid search today and a model tomorrow - the kernel cannot tell
the difference, which is the point. Spec in `M17-LOOP.md`.

**Pass:** baseline recorded; at least one proposal accepted with an identical region hash and
strictly lower sectors or requests; every accepted policy re-verified; a deliberately bad
proposal REJECTED (a loop that only accepts is a rubber stamp); repeatable across two runs;
decisions recorded append-only outside the kernel.

### [x] M18 — know the size of what you manage (64-bit capacity and LBA)
The kernel kept only the low dword of the device's sector count, so a 3 TiB device was
described as ~1 TiB and every LBA past that boundary was refused - with the entire suite
passing, because every test worked near the start of the disk. Capacity is now 64-bit, all
bounds checks widened, and `store_probe_last_sector()` reads LBA capacity-1 and reports its
hash so the 64-bit path cannot regress unnoticed. Spec and results in `M18-LARGE-MEDIA.md`.

**Passed 2026-11-15:** 3 TiB device reports 6,442,450,944 sectors (lo=2147483648 hi=1); last
sector read at LBA 6,442,450,943 with fnv 0x1c9cd7c5, identical to the host's own FNV of the
pattern it wrote there with qemu-io. 8 MiB suite, USB boot and the policy comparison all still
pass. Two checks print [SKIP] rather than quietly passing, because the device is not testdisk.img.

**Passed 2026-11-15:** a fault now prints the vector by name, the error code, and the last
twelve lines the kernel wrote, then halts and exits the VM rather than resetting. Two faults
are exercised: `#UD` by default, and a genuine `#GP` when the policy reserved byte is `0x0D`.
A null dereference is impossible here - the identity map covers all 4 GiB - and that is stated
rather than quietly substituted. Two defects were found building it: the panic report captured
its own output (fixed with a quiet flag), and the new vector assertion sat in a branch
milestone-10 logs never reach, so a wrong expected vector passed silently.

**This closes condition 4 of the publishing bar** in `CHARTER.md`.

**Passed 2026-11-20:** `py tools\policy_loop.py` measures the baseline, then judges five
proposals. Three were accepted (`chunk4_flush8` 296/104, `chunk1_flush16` 292/292,
`chunk2_flush32` 290/162) and two refused (an identical policy, and a corrupted table that
fell back to defaults) — every acceptance with an unchanged region hash `0x50370dfe`.
Repeatable across two runs; decisions recorded append-only in `D:\AOS_Logs\policy_loop.log`.

**Found while building it:** `run_vm.bat` returned before the guest finished writing (its
watchdog read "not started yet" as "already exited"), so anything that read the log
immediately was racing it. Fixed, plus a stability wait in the loop.

**Passed 2026-11-20:** the kernel packs a 1024-byte block of runs to 10 bytes and writes 512
bytes; a block of pseudo-random noise is written plain at 1024, because packing would have
cost more. Both are read back and compared by FNV. The verdict line fails the test if the
noise ever gets packed. Threshold comes from the policy table, so the decision is data.
`verify.py` asserts the measurements, not just the presence of the lines.
