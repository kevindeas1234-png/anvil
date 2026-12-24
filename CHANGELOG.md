# Changelog

All notable changes to BICKIRON. Format follows [Keep a Changelog](https://keepachangelog.com/).

## What a version number means here

**1.0, 1.1, 1.2 ...** - the owner's scheme: the second number is a released increment, and every
increment is an update somebody can point at. It is *not* Semantic Versioning, and the difference
matters, so it is written down rather than assumed:

* **The project version** counts releases. It is in the `VERSION` file, in the banner on the screen,
  and in every log as `evt id=boot.version name=BICKIRON v=1.0`. One file, so the number a person
  reads cannot disagree with the tree.
* **The on-disk format version** is separate and moves only when the bytes change: `AOSRS001` today.
  It appears in every log as `evt id=boot.model fmt=AOSRS001 v=1`, and it is deliberately **not**
  named after the project - a rename must never invalidate a disk (SYMPTOMS row 85).
* So: a project release can go 1.0 -> 1.1 with no change to the format at all, and the format can go
  `AOSRS002` inside 1.1 if a disk's layout has to change. The first is a headline; the second is a
  compatibility statement. Conflating them is what cost this project a disk format for ten minutes.

## [Unreleased]

Everything after the 1.0 cut, same day. Listed because a release that quietly grows is not a release.

- **The console can reach the agent's tools.** `Ask` answers from facts (~3 s, no hands); **Ask the
  agent** runs STRIKER as uid 1001 with its capability gate, so a question that needs a lookup can be
  answered by looking. The agent already had eight capabilities; the console had only ever asked a bare
  model. (SYMPTOMS 96.)
- **The model answers from facts or refuses.** `anvil-ask` sent the bare question and nothing else, so
  "details of the intruder alert" had no answer in its context. It now carries `anvil-brief` - which
  gained a **security section** (alert raised or not, the last ALERT line, lamp state, failsafe armed)
  and a **location section** - with rules against inventing, and the current-state lines repeated
  immediately before the question. (SYMPTOMS 93.)
- **One definition for every path shared between tools** - `tools/paths.env`, installed as
  `/etc/anvil/paths.env`. A rename had moved one such path inside a single tool and the security alarm
  went silent. (SYMPTOMS 90.)
- **The screen sleeps by decision and an alert wakes it.** DPMS policy set explicitly in
  `anvil-console-x.service` (burn-in on a static panel is real); `anvil-lamps` calls `xset dpms force on`
  when the state is alert or security. (SYMPTOMS 87.)
- **Listening sockets are baselined with their owner** (`0.0.0.0:8090 anvil-web`), so a new service reads
  as a service instead of an intruder. (SYMPTOMS 92.)
- **Logs are graded against the era that wrote them** - `EPOCHS`, and `evt id=boot.model` in every log, so
  a future rename cannot make 90 old logs unverifiable. (SYMPTOMS 88.)
- **`tools/anvil-where`**: where the machine is, in three labelled tiers - declared, derived offline,
  derived online - with the online guess deliberately kept out of the model's prompt.
- **`tools/installed-check.py` and `tools/deploy-node.py`**: the first compares the tools that
  *run* on the node with the tree (nothing did, and three stale copies caused three incidents in
  one day); the second refuses to overwrite a file that differs without an explicit `--force`,
  because the repository has been the stale side before. Proven by making it refuse: the node's
  md5 was unchanged. (SYMPTOMS 95.)
- **`anvil-failsafe`, `anvil-brief` and `anvil-watch` are in the repository**; they existed only on the
  machine, and `source-check` had been skipping every extension-less tool. (SYMPTOMS 91.)

## [1.0] - 2026-12-24

First release with a version on it, and the release that makes the machine usable by a person: it
draws on its own screen, hears its own keyboard, and stays at its prompt. Everything below is
verified by the suite in this repository - 92 logs, a two-media comparison and a scripted typing test.


- **The project is called BICKIRON** (ANVIL until 2026-12-24, briefly BICKERN that afternoon;
  the whole trail, including why each step happened and what each cost, is in
  `D:\AOS\NAMING.md`). "Anvil" is carried by about ten live products, two of them AI
  agent runtimes in our own neighbourhood, and the respelling "Anvill" was worse: it is already a
  Trail of Bits binary-lifting tool, and a near-miss never becomes distinct - search engines and
  GitHub normalise it, so every result still belongs to someone else. **Bickiron** is the stake anvil a
  smith fits into the anvil when the work needs a shape the main face does not have; verified clear
  where checked (see `D:\AOS\NAMING.md` for the searches and sources). The human interface stays
  **Pritchel**. This rename is identity only: names that are the interface to a *running machine* -
  `images/anvil*.img`, the `anvil-*` units and tools on the node, `~/.ssh/anvil_node` - are
  deliberately unchanged, because renaming them would desync this tree from the node for no
  discoverability gain. They move in one tested step, with the node up.
- **Two faults the rename exposed, and neither was cosmetic.** (1) The store's superblock magic was
  `"ANVILRS1"`, so renaming the project silently rewrote a **disk format**: a disk written yesterday
  would be refused today as "not mine" by an otherwise identical kernel. It is now `"AOSRS001"` -
  a format and a version, not a brand - and the host's independent model in `tools/rawstore_check.py`,
  which caught it by disagreeing, uses the same constant. (2) The test medium's bytes *contained the
  project name*, so every hash derived from the disk moved with the brand - the values this project
  quotes as proof that a read was correct. The patterns are now `"AOS VIRTIO TEST SECTOR 0"` and
  `"AOS LBA 2048 MARKER"`. Current values: sector0 `0xd1401e1b`, superblock `0x8842cb91`, region
  `0x8726eb22`; rec0 `0x23f9753d` and rec63 `0x2976596b` are unchanged because they are payload-derived.
  SYMPTOMS rows 85 and 86.
- **M28 - the machine can hear a keyboard, and an installed machine stays at its prompt.** IRQ1 feeds
  a 64-byte ring from `kernel/keyboard.c` (scancode set 1, shift and caps; no BIOS, no real mode); the
  shell reads it and the serial line through the same prompt and cannot tell them apart. Typing at a
  booted BICKIRON now answers `commands: help, mem, heap, ticks, exit`, checked by
  `tools/human-check.py`, which injects real scancodes with QEMU's `sendkey` and reads the screen.
  `AOS_SELFTEST=0` builds the image a person sits in front of: no idle timeout, no tick printing and no
  deliberate fault at the end of the boot - it reaches the prompt and stays there. The graded build
  keeps all three, and both are run every session.
- **A record written mid-line is not a record.** The first version emitted `input.key` from the
  interrupt handler, which runs inside whatever the shell is printing, so the log grew lines like
  `hevt id=input.key ...` - unchecksummable, therefore invisible to verification. Records are now
  written by the shell at column zero when a line is submitted: `input.line keys= hex=`. Exactly the
  class of silent failure this project keeps a symptoms file for (row 84).
- **The screen is a human interface, never a dependency (Decision 24).** Three rules in `kernel.c`,
  each of them run rather than asserted: the framebuffer is written to and read back before it is
  adopted (`AOS_FB_PROBE_LIE=1` exercises the refusal); the first exception raised inside a drawing
  primitive kills the screen so the panic still reaches serial (`AOS_SCREEN_FAULT=1` gives one boot,
  one complete panic and no reset loop); and `AOS_SCREEN=0` builds an image that never draws a pixel.
  Screen and no-screen builds produce **identical** device and store hashes - the whole log differs in
  two lines, the `console:` line and an `eip=`. The log now reports which console is live and why
  (`console: framebuffer, drawing here`, or `VGA text - the reported buffer did not read back`)
  instead of conflating "the firmware offered a framebuffer" with "something is drawing on it".
- **M27 - the kernel draws its own screen.** `4F02h` sets mode `0x118` (1024x768x24) in `entry.asm`
  before protected mode, `boot_info +36` records whether the firmware agreed, and the console writes
  8x16 glyphs from `kernel/font8x16.c` into the linear framebuffer instead of `0xB8000`. One cursor,
  one character path (`con_putc`), two possible screens; the VGA text console is kept as the floor
  for machines with no VBE, and `-vga none` has been run to prove that branch works. The banner, the
  step counter and the whole panic dump render at 1024x768 - captured with `screendump`, not assumed.
- **The font has a generator again.** `kernel/font8x16.c` cited `tools/mkfont.py`, which did not
  exist. The tool exists now, records the whole recipe, and `--check` compares the table with a fresh
  render - exiting 2 when it cannot (no Pillow, no font file) rather than reporting a pass it has not
  earned. `build.bat` also learned to compile and link the font, which it had never done.
- **A block layer, so the store can run on a metal driver.** `store.c` called `blk_*` functions that
  lived in `virtio.c`, which made "BICKIRON persists" depend on a device that exists only inside QEMU.
  `kernel/block.c` now owns those names, picks a driver at the first call, and prints the choice:
  `block: ahci, serial QM00005 sectors=16384`. virtio's exports became `virtio_*`; AHCI gained
  capacity, serial and the read/write entry points. The store itself was not touched - if a caller can
  tell which driver it has, the abstraction is in the wrong place.
- **The equivalence test.** `AOS_NO_AHCI=1` removes the AHCI controller, forcing virtio. Both paths
  produce identical store hashes: rec0 `0x23f9753d`, rec63 `0x2976596b`, superblock `0x661fc21c`,
  region `0x50370dfe`. Four passes: two hosts, two drivers. `verify.py` now names the driver that was
  chosen and requires the reported capacity to match the medium's real size.

### Added
- **M30 - a polled AHCI driver, so BICKIRON can write to a disk without the BIOS.** M24 established that
  this firmware never returns from `AH=43h` (extended write) and that removing `sti` did not change it.
  The answer is not to fix the BIOS but to stop asking it: the controller is memory-mapped and the
  commands are ours. `kernel/ahci.c` finds the controller by PCI class, brings up the first port with a
  drive, and issues `IDENTIFY DEVICE`, `READ DMA EXT` and `WRITE DMA EXT` one at a time with no
  interrupts. Polling over interrupt driven on purpose: a timeout can be printed, a missing IRQ cannot.
  The test image comes from the same generator virtio's disk does, so **two independent drivers read the
  same bytes** - sector 0 hashes to `0x206ce5e2` from both, and `verify.py` requires that agreement in
  addition to the host's own expectation. A verified write at LBA 8192 roundtrips to `0x4ae4d5c5`.
  Identical on Windows/QEMU 11.1 and Debian/QEMU 10.0.13. Kernel 35,764 of 49,152 bytes.
- Five findings from the driver's first hour, all recorded in `SYMPTOMS.md` rows 41-45: PCI class is
  three fields not one; ATA strings are big-endian inside each word; a record grammar that is
  space-separated cannot carry free text; the milestone ladder must test the highest milestone first;
  and `PxSIG` is meaningless until the port is started.

### Fixed
- **The kernel took a general protection fault on real hardware at `sti`.** Only vector 0x20 had an
  IDT gate - a bet that nothing but the timer would ever fire. Real hardware collects on that bet: the
  8259 raises a spurious IRQ7 during initialisation, delivery hits an empty gate, and the machine
  faults before the first tick. The error code gave it away: `0x13b` decodes as index 39 = vector
  0x27, i.e. IRQ7. All sixteen IRQ vectors now have stubs of their own, and any IRQ other than the
  timer is **recorded as `evt id=irq n=N`** and EOI'd, so the next surprise is named instead of
  fatal. QEMU never raises spurious interrupts, which is why eleven passing gates never saw it.
- **The panic block reports the step it died on**, carried in the record as `step=`. On metal that one
  number separated "died at sti" from "died in the wait loop", and saved a session of guessing.
- **The USB image had no partition table, and some firmware refuses to boot that.** The write script
  runs `diskpart clean`, which zeroes the MBR; a "USB-HDD" with no valid partition entry gets rejected,
  the machine falls through the boot order and loops - which is exactly the reboot loop seen on the
  B550. `tools\mkusb.py` now writes a real partition table with partition 1 at LBA 2048 and the kernel
  inside it, and `stage1` reads the table it was booted with: kernel at the partition start on a disk,
  LBA 1 on a floppy, one binary for both. Verified booting as USB storage, as an IDE disk, and as the
  original floppy.
- **The boot loader was invisible on real hardware.** Its markers went only to COM1, and the machine
  has no COM port - so a failed boot produced nothing at all. `mark` now writes each marker to the
  screen with INT 10h as well as to the wire.
- **The serial wait could hang the kernel on metal.** `serial_putc` spun on the line-status register
  with no bound. On a board with no UART at 0x3F8 an unimplemented port can read back `0x00`, so the
  wait never completes and the kernel hangs at the first character - before anything reaches the
  screen - which firmware watchdogs turn into a boot loop. The wait is now bounded (`SERIAL_SPIN_LIMIT`),
  a dead port is remembered, and the VGA write happens first so the screen shows progress even when
  the serial line is the broken part. QEMU always provides a UART, so no test here could have found it.
- **Screen markers at each init step.** `[vga]`, `[serial]`, `[e820]`, `[paging on]`, `[virtio]`,
  `[store]` are written to the display and never to serial, so a hang on metal is localised instead of
  guessed at. Serial output and every hash are unchanged.
- **`run_vm.bat` returned before the log was complete.** About one run in three, `verify.py` read a
  half-written serial file and reported three missing markers: a harness failure wearing a kernel
  failure's clothes. The process vanishing is not the log being finished, so the script now waits
  until the file size stops changing, sampled a second apart. Five consecutive gates since.
- **A log that never reached the store passed the suite.** Every storage assertion was guarded by
  `if "store: formatted" in text:`, so a run on a medium with no virtio device skipped all of them and
  still reported PASS. On real hardware that means half the kernel, unexercised, reported as green.
  Absence is now a failure unless `--boot-only` states it deliberately, in which case it prints SKIP.
- **The milestone was inferred from the log, so a run that stopped early was graded against a lower
  standard.** A boot-only log resolves to milestone 4 and was then judged only against M0–M1.
  `--milestone N` declares the floor: a log that falls short now fails instead of quietly lowering the
  bar it is measured against.

### Added
- **`images/anvil-usb.img`** — the standard image zero-padded to 64 MiB, for firmware that refuses to
  treat a 1.44 MB device as bootable. Boot sector unchanged at LBA 0; sha256
  `caa45f388b43d94e298982d545b1cef59dc66c590eafc5bb459653f0e941c3bd`.
- **Lessons moved from memory into things that run.** A session's judgement does not survive the
  session, so each lesson is now attached to a mechanism instead of a paragraph:
  - `tools\flake_check.py` boots the VM twice and compares the records, the exit codes and the failing
    assertions. Determinism is a property worth asserting; the watchdog bug was previously caught only
    by a human noticing that two runs disagreed.
  - `verify.py` prints a `hint:` at the point of failure — after an early return, on a whole-log
    checksum collapse (CRLF), on an emitter/registry mismatch, and on a log that stops after the tick
    test. Knowledge where the failure is seen beats knowledge at the start of a session.
  - `SYMPTOMS.md` in `D:\AOS` is keyed on **what you saw**, not on chronology: fifteen rows, each with
    what it actually was and what now guards it. **Ten guarded, five unguarded** — and the unguarded
    ones are the real backlog behind "check all we produce", separate from the 24%.
- **A fifth injection case: a valid record carrying a wrong number.** The four existing cases all
  break structure — checksum, sequence, unknown id, missing field. This one repairs the checksum and
  keeps the field set intact, so nothing structural can catch it; only the comparison against the
  host-computed hash can. It is the case that proves the difference between format checking and
  verification, and it is the one directive 19 actually demanded.

## [0.2.1] - 2026-11-26

### Fixed
- **The VM watchdog could truncate the log and the failure was blamed on the kernel.** `run_vm.bat`
  allowed about ten seconds before killing the guest. On an idle host the guest exits itself in about
  five, so it never mattered — until the host was loaded, when the kill landed before the kernel
  printed its panic block. `verify.py` then read a log that stopped after the ticks and reported three
  missing markers. The test was failing, the kernel was fine. The cap is now 45 seconds; the guest's
  own `isa-debug-exit` still ends the wait early, so a healthy run costs nothing. Found by a full gate
  run that failed immediately after one that passed.

## [0.2.0] - 2026-11-26

### Added
- **M20: the kernel speaks to an agent, not to a reader.** Every state change is now also emitted as a
  record — `evt id=store.rec seq=8 index=0 hash=0x23f9753d chk=0xf7ef02f2` — with a monotonic
  sequence, a per-line FNV-1a checksum and a registered field set. Twenty-three records per boot,
  thirteen registered ids. `verify.py` recomputes every checksum on the host, rejects unknown ids,
  `seq` gaps and missing or undeclared fields, and compares four store hashes against the reference
  implementation. `tools/evt_inject.py` breaks four rules one at a time and all four are caught.

  The prose is untouched: still printed for humans, no longer what the harness asserts on. Kernel
  26,836 bytes of 32,768. Assertions 43 → 50; the share computed host-side 16% → 24%.

  Three bugs found in the milestone itself, all by a check disagreeing with an expectation rather
  than by reading the code: the checksum key `hash=` collided with a payload field of the same name
  (now `chk=`); the id pattern required a dot, so `tick` and `panic` failed to parse; and the call to
  `check_records` was placed after an earlier `return`, leaving `test.bat` green while the validation
  never ran. A fourth, in the injection harness, searched for an id that was not in the record it was
  editing, so one case passed while testing nothing.
- **The kernel has a screen.** Every character `print` / `put_dec` / `put_hex` sends to COM1
  is also mirrored to the 80x25 VGA text buffer at `0xB8000`, so the VM shows what it is doing
  instead of a blank window. `tools/capture_boot.py` drives QEMU's monitor to screendump the
  display and encodes the frames to PNG with nothing but zlib; `docs/boot.gif` is the result.
  The serial path is untouched, so `verify.py` sees byte-identical output and every hash is
  unchanged.

  Codegen note, because it cost an hour: `serial_putc` and `vga_putc` now carry
  `__attribute__((noinline))`. Once the console writer grew to include the VGA path, the
  compiler inlined ~600 bytes of it into hundreds of `kmain` and `shell` call sites, taking
  `.text` from 24 KB to 98 KB and overflowing the 32 KB boot window. `mkimage`'s size limit
  caught it. Out of line, the kernel is 24,476 bytes - smaller than before the change.
- **M11: pack or plain, decided by measurement.** The kernel run-length packs a
  1024-byte block when the policy says it is worth it (10 bytes, 512 written) and
  writes plain when it is not (1024 written), verifying both by FNV round trip.
  Refusing to pack noise is asserted, so the decision cannot quietly stop happening.
- **M17: the closed loop.** `tools/policy_loop.py` measures a baseline, proposes
  policies, and keeps one only if the output is byte-identical and the cost strictly
  lower. Three accepted (down to 290 sectors from 352), two refused, identical region
  hash throughout, decisions recorded append-only. The proposer is a candidate list
  today; swapping in a model changes one function.
- **M10: a raw record store with no partition table and no filesystem.** Fixed-size records
  at `LBA 16 + i*4`, a superblock at `LBA 0` holding the committed count, per-record FNV-1a,
  and a commit ordering that makes an uncommitted record harmless. `verify.py` compares four
  hashes against `tools/rawstore_check.py`, an independent implementation written first.
- **M14: geometry-independent boot.** `stage1.asm` probes for INT 13h extensions and reads
the kernel by LBA when they exist, falling back to the old CHS arithmetic when they do not.
The path taken is announced on COM1 as `L` or `C`, so a log states how it booted instead of
leaving it to be assumed. The same image now boots as a floppy (`C`) and as a USB mass
storage device (`L`), reaching identical store hashes. New: `run_vm_usb.bat`.
- **M16: the policy layer.** Chunk size and commit cadence come from a 16-byte table in the
device's last sector, so how much work the machine does is a decision made above the kernel
rather than compiled into it. Byte-identical output under every policy; `flush=16` moves 17%
fewer sectors, `chunk=4` issues 70% fewer requests. New: `tools/setpolicy.py`,
`tools/policy_test.py`.
- **M13: a fault that explains itself.** A fault now prints the vector by name, the error
  code, and the last twelve lines the kernel wrote, then halts and exits the VM instead of
  resetting silently. `#UD` is the default; a genuine `#GP` is available through the policy
  table's reserved byte, so the panic path is exercised with a real protection failure.
- `CREDITS.md` — contributors, and a precise statement of what the record does and does not
  prove.
- `DRIVER-LIST.md` — why one machine's driver inventory is a fingerprint, not a plan, and
  how to compile your own.
- `CONTRIBUTING.md`, `SECURITY.md`, `.gitattributes`.

### Changed
- Personal data removed from the documentation: IP addresses, MAC addresses, WiFi name,
  hostname, account paths and device names replaced with placeholders. Build specifics
  (versions, ports, file names) are kept, because they are what make this reproducible.
- Kernel load area doubled: `KERNEL_SECTORS` in `stage1.asm` and `KERNEL_LIMIT` in
  `mkimage.py` moved together from 32 to 64 sectors, because the store pushed the kernel
  past 16 KB. The two constants must always change as a pair.

### Fixed
- `run_vm.bat` could return before the guest finished writing: its watchdog treated
  "QEMU not seen yet" as "QEMU has exited", so a caller reading the log immediately
  got a truncated one. It now waits for the process to appear first.
- `store_format()` left the reserved sectors holding whatever was on the disk beforehand, so
  the region hash depended on the disk's history rather than on the formatter. Caught by the
  host disagreeing with the guest; fixed by zeroing the reserved area.
- `run_vm.bat` used `timeout /t`, which refuses to run when stdin is redirected. A
  scheduled or automated run therefore skipped the wait, killed the VM instantly and
  logged nothing — a confusing `FAIL` with no cause. Replaced with a console-independent
  watchdog that also exits early when the guest ends itself via `isa-debug-exit`.

## [0.1.0] — 2026-11-15

First tagged release.

### Added
- Boot path: boot sector → protected mode → kernel at `0x10000`.
- GDT, IDT, PIC remap, PIT, E820 memory map, identity-mapped paging, 1 MiB kernel heap.
- Interrupt stubs for every vector; a deliberate `#UD` is caught, reported with `eip` and
  `err`, and execution continues.
- virtio-blk read, write, read-back round trip, and an arbitrary-LBA read.
- `verify.py` checks the serial log and compares guest-computed FNV-1a hashes against
  values computed on the host. `test.bat` runs build, boot and verify in one command.