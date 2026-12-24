"""Milestone checker for AOS boot logs.

    M0  boot sector only     : banner, memory size, AOS HALT
    M1  protected mode       : + 32-bit mode, ticks 1..10 from the PIT handler
    M2  memory map + paging  : + E820 summary, MMU on, remap verified
    M3  exception handling   : + a deliberate #UD caught and reported
    M4  C kernel             : + freestanding C running at 0x10000

Exit codes: 0 = pass, 1 = fail, 2 = no log found (usable as a CI gate).

    python verify.py                 # newest log in logs\
    python verify.py logs\boot.log   # specific log
"""

from __future__ import annotations

import glob
import os
import re
import sys

M0_MARKERS = (
    # The oldest milestone, and every name this machine has had: the asm kernel called
    # itself AOS, the C kernel ANVIL, then BICKERN for an afternoon, now BICKIRON. Any of
    # them is this machine - the log decides, and no evidence is rewritten.
    ("AOS KERNEL ONLINE", "ANVIL KERNEL ONLINE", "BICKERN KERNEL ONLINE",
     "BICKIRON KERNEL ONLINE"),
    "memory: ",
    " KB conventional",
)

M1_MARKERS = (
    "protected mode: 32-bit",
    "AOS TICK TEST COMPLETE",
)

M2_MARKERS = (
    "e820: ",
    "paging: enabled",
    "paging: remap verified",
)

M3_MARKERS = (
    "fault test: raising #UD",
    "exception 0x",          # the vector is checked exactly below, not matched here
    " handled",
)

# M13: a fault must report what it was, where, and what the kernel had been doing.
M11_MARKERS = (
    "store: pack runs   ",
    "(packed), wrote ",
    "store: pack noise  ",
    "(plain), wrote ",
    "store: pack verdict runs packed, noise plain",
)

M13_MARKERS = (
    "panic: vector=0x",
    "panic: recent output",
    "panic: halted",
)

# One machine, two names on the record: BICKIRON from 2026-12-24, ANVIL before it. The log
# decides which it is, and a marker is satisfied by either spelling - the alternative was
# rewriting 90 logs, which is not a thing this project does.
M4_MARKERS = (
    # Three names, one machine: AOS in the earliest logs, ANVIL until 2026-12-24, BICKIRON
    # after it. The log's own words decide the era; no evidence is rewritten to suit a tool.
    ("BICKIRON KERNEL ONLINE", "BICKERN KERNEL ONLINE",
     "ANVIL KERNEL ONLINE", "AOS KERNEL ONLINE"),
    ("bickiron: started", "bickern: started", "anvil: started"),
    ("bickiron: serial online", "bickern: serial online", "anvil: serial online"),
)

M7_MARKERS = (
    "virtio: found at",
    "virtio: sector0 fnv=",
)

M8_MARKERS = (
    "virtio: sector1 written",
    "virtio: writeback fnv=",
    "roundtrip ok",
)

M9_MARKERS = (
    "virtio: sector2048 fnv=",
)

M30_MARKERS = (
    "ahci: controller at",
    "ahci: port ",
    "ahci: sector0 fnv=",
    "ahci: write lba ",
)

M10_MARKERS = (
    "store: formatted ",
    "store: appended 64, count=64",
    "store: verify ok 64/64",
    "store: orphan ignored",
    "store: verify FAIL rec 32",
    "store: out of range 64",
    "store: full 4092",
    "store: replay identical",
)

# The expected hashes come from the reference implementation, not from a second
# copy of the kernel's assumptions. If the two disagree, that is the finding.
try:
    import rawstore_check as storeref
except ImportError:
    # it lives in tools\; add that to the path rather than duplicating the
    # format logic here
    _tools = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools")
    if _tools not in sys.path:
        sys.path.insert(0, _tools)
    try:
        import rawstore_check as storeref
    except ImportError:
        storeref = None
try:
    import mkdisk as diskref          # the medium's bytes, for the epoch being graded
except ImportError:
    diskref = None

LBA_MARKER = 2048

TICK_LINE = re.compile(r"^\s*tick\s+(\d+)\s*$", re.MULTILINE)


def fnv1a32(data: bytes) -> int:
    """Same hash the kernel computes, so the two can be compared."""
    value = 2166136261
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return value

# Ordered progress markers. The last one present tells us where a crash
# happened when the log stops early.
STAGE_MARKERS = (
    # milestone 1-3 (assembly kernel)
    "stage2: entered",
    "gdt: loaded",
    "pmode: entered",
    # milestone 4+ (C kernel), in the order kmain prints them
    "bickiron: started",
    "bickiron: serial online",
    "memory: ",
    "protected mode: 32-bit",
    "idt: ready",
    "pic: remapped",
    "pit: started",
    "e820: ",
    "paging: enabled",
    "paging: remap verified",
    "heap: arena",
    "heap: alloc/free ok",
    "AOS TICK TEST COMPLETE",
    "fault test: raising #UD",
    " handled",
)


# --- epochs: what the machine's on-disk format and test medium looked like, when ----
#
# A log is evidence of what happened. It is never rewritten to suit a later tool. So when
# the *format* changes - which a rename did on 2026-12-24, because the superblock magic was
# branded - the checker has to be able to grade an old log against the model of its own
# time, or the log stops being evidence and becomes a document you have to trust.
#
# A log says which era it belongs to: `evt id=boot.model fmt=... v=...` from 2026-12-24
# onwards, and before that its own banner (ANVIL vs BICKIRON) is enough.
EPOCHS = {
    "AOSRS001": {
        "label": "AOS record store 001",
        "since": "2026-12-24",
        "magic": b"AOSRS001",
        "disk": b"AOS VIRTIO TEST SECTOR 0",
        "marker": b"AOS LBA 2048 MARKER",
        "banners": ("BICKIRON KERNEL ONLINE", "bickiron: started"),
    },
    "ANVILRS1": {
        "label": "ANVIL record store 1",
        "since": "before 2026-12-24",
        "magic": b"ANVILRS1",
        "disk": b"ANVIL VIRTIO TEST SECTOR 0",
        "marker": b"ANVIL LBA 2048 MARKER",
        "banners": ("ANVIL KERNEL ONLINE", "anvil: started"),
    },
}
CURRENT_EPOCH = "AOSRS001"


def detect_epoch(text: str) -> str:
    """Which model does this log belong to? Its own words decide, not today's code."""
    match = re.search(r"evt id=boot\.model [^\n]*fmt=(\S+)", text)
    if match and match.group(1) in EPOCHS:
        return match.group(1)
    for name, epoch in EPOCHS.items():
        for banner in epoch["banners"]:
            if banner in text:
                return name
    return CURRENT_EPOCH


def store_expectations(count: int = 64, epoch: str = CURRENT_EPOCH) -> dict | None:
    """The hashes a correct guest must print, computed independently here."""
    if storeref is None:
        return None
    sectors = storeref.DATA_START + count * storeref.REC_SECTORS
    image = bytearray(sectors * storeref.SECTOR)
    image[0:storeref.SECTOR] = storeref.superblock(count, EPOCHS[epoch]["magic"])
    for index in range(count):
        start = storeref.lba_of(index) * storeref.SECTOR
        image[start:start + storeref.REC_SIZE] = storeref.record(
            index, index + 1, storeref.payload_for(index, storeref.MAX_PAYLOAD))
    return {
        "superblock": fnv1a32(bytes(image[0:0x18])),
        "rec0": fnv1a32(storeref.payload_for(0, storeref.MAX_PAYLOAD)),
        "rec63": fnv1a32(storeref.payload_for(count - 1, storeref.MAX_PAYLOAD)),
        "region": fnv1a32(bytes(image)),
    }


def newest_log(base: str) -> str | None:
    logs = glob.glob(os.path.join(base, "logs", "*.log"))
    return max(logs, key=os.path.getmtime) if logs else None


# --- M20: machine-readable event records --------------------------------
#
#   evt id=store.rec seq=8 index=0 hash=0x23f9753d chk=0xf7ef02f2
#
# These rules are deliberately stricter than the prose checks. Prose can be
# reworded and the assertion silently stops testing anything; a record can only
# be absent, malformed, or wrong - and all three are fatal here.

EVT_HEAD = re.compile(r"^evt id=([a-z0-9]+(?:\.[a-z0-9]+)*) seq=([0-9]+)"
                      r"((?: [a-z_]+=[A-Za-z0-9._:-]+)*)$")

# Required fields per id. An unknown id is a failure, not something to ignore:
# a silently dropped emitter is otherwise invisible.
EVT_FIELDS = {
    "boot.mem":     ("kb",),
    "boot.e820":    ("entries", "usable_kb"),
    "boot.video":   ("mode", "width", "height", "bpp", "pitch", "set"),
    "input.line":   ("keys", "hex"),
    "boot.version": ("name", "v"),  # the release that wrote this log
    "boot.model":   ("fmt", "v"),   # the log names the format that wrote it
    "page.on":      ("verified",),
    "heap.ok":      ("arena", "size_kb"),
    "virtio.read":  ("lba", "hash"),
    "virtio.write": ("lba", "hash"),
    "store.pack":   ("bytes_in", "bytes_out", "writes", "verdict"),
    "store.rec":    ("index", "hash"),
    "store.region": ("hash",),
    "store.super":  ("hash",),
    "store.replay": ("identical",),
    # M30: the AHCI path. Registered here at the same time as the emitter, because
    # the harness refusing an unknown id is what stops the kernel inventing
    # evidence nobody was told about.
    "ahci.controller": ("bus", "slot", "abar"),
    "ahci.port":       ("port", "sig"),
    "ahci.identify":   ("model",),
    "ahci.target":     ("serial", "sectors_lo"),
    "ahci.read":       ("lba", "hash"),
    "ahci.write":      ("lba", "hash"),
    "panic":        ("vector", "eip", "err", "step"),
    "tick":         ("n",),
    "irq":          ("n",),   # unexpected hardware IRQ; never seen in QEMU
    "log.flush":    ("ok", "bytes", "fnv", "why"),  # M24: text handed to the BIOS
    "pci.dev":      ("vendor", "device", "class", "slot"),  # what this machine actually is
}


def hint(text: str) -> None:
    """Attach a lesson to the failure itself.

    Knowledge printed where the failure appears beats knowledge read at the start
    of a session, because the session that needs it is the one looking at this
    output. Each string here was paid for once already; see SYMPTOMS.md.
    """
    print(f"  hint: {text}")


def check_records(text: str, expect: dict | None) -> bool:
    """Validate the record stream. No silent skips: a gap, a bad checksum, an
    unknown id or a missing field all fail the run."""
    ok = True
    lines = [line for line in text.splitlines() if line.startswith("evt ")]

    if not lines:
        if "BICKIRON shell ready" in text:
            print("  [FAIL] kernel reached the shell but emitted no event records")
            hint("if this run went green before, suspect a call placed after an early "
                 "return: the validation exists but is never reached (M20, 2026-11-26)")
            return False
        print("  [SKIP] no event records (log predates M20)")
        return True

    records = []
    last_seq = 0
    problems = 0
    checksum_failed = 0
    unknown_ids = 0

    for number, line in enumerate(lines, 1):
        head = chk = match = None
        problem = None
        if " chk=" not in line:
            problem = "has no checksum"
        else:
            head, chk = line.rsplit(" chk=", 1)
            match = EVT_HEAD.match(head)
            if not match:
                problem = "does not parse"
            elif not re.fullmatch(r"0x[0-9a-f]{8}", chk):
                problem = "checksum is not 8 lowercase hex digits"
            elif fnv1a32(head.encode("ascii")) != int(chk, 16):
                problem = "checksum does not match the line"
                checksum_failed += 1
        if problem:
            print(f"  [FAIL] record {number} {problem}: {line[:70]!r}")
            ok = False
            problems += 1
            continue

        rid, seq, fields_text = match.group(1), int(match.group(2)), match.group(3)
        fields = {}
        for pair in fields_text.split():
            key, value = pair.split("=", 1)
            if key in fields:
                print(f"  [FAIL] record {number} repeats field {key!r}")
                ok = False
                problems += 1
            fields[key] = value

        if seq != last_seq + 1:
            print(f"  [FAIL] sequence gap: expected seq={last_seq + 1}, got {seq}")
            ok = False
            problems += 1
        last_seq = seq

        if rid not in EVT_FIELDS:
            print(f"  [FAIL] record {number} has unknown id {rid!r}")
            ok = False
            problems += 1
            unknown_ids += 1
            continue
        required = EVT_FIELDS[rid]
        missing = [key for key in required if key not in fields]
        extra = [key for key in fields if key not in required]
        if missing:
            print(f"  [FAIL] {rid} at seq={seq} missing {', '.join(missing)}")
            ok = False
            problems += 1
        if extra:
            print(f"  [FAIL] {rid} at seq={seq} has undeclared {', '.join(extra)}")
            ok = False
            problems += 1
        records.append((rid, fields))

    by_id: dict[str, list[dict]] = {}
    for rid, fields in records:
        by_id.setdefault(rid, []).append(fields)

    if not problems:
        print(f"  [PASS] {len(records)} records: checksums recomputed on the host, "
              f"sequence and fields valid")
    if checksum_failed == len(lines):
        hint("every record failed its checksum: a whole-log rewrite is the usual cause - "
             "CRLF conversion, or a tool that stripped trailing spaces")
    if unknown_ids:
        hint("the emitter and EVT_FIELDS disagree: add the id to the registry, or the "
             "kernel is emitting something the harness was never told about")

    # Values the host can compute for itself. These are the ones that count as
    # integrity rather than legibility: a guest cannot satisfy them by printing.
    if expect:
        wanted = (("store.rec", 0, "rec0"), ("store.rec", 63, "rec63"),
                  ("store.super", None, "superblock"),
                  ("store.region", None, "region"))
        for rid, index, label in wanted:
            seen = by_id.get(rid, [])
            if index is not None:
                seen = [f for f in seen if int(f.get("index", "-1")) == index]
            elif rid in ("store.super", "store.region"):
                seen = seen[:1]
            if not seen:
                print(f"  [FAIL] no {rid} record for {label}")
                ok = False
                continue
            got = int(seen[0].get("hash", "0x0"), 16)
            same = got == expect[label]
            detail = f"index={index} " if index is not None else ""
            print(f"  [{'PASS' if same else 'FAIL'}] record {rid} {detail}0x{got:08x} "
                  f"(host expects 0x{expect[label]:08x})")
            ok = ok and same

    # Structural: ticks must arrive in order, and the panic record must agree
    # with the prose. The second is self-consistency, not integrity - two guest
    # outputs compared with each other prove only that they agree.
    ticks = [int(f["n"]) for f in by_id.get("tick", [])]
    if ticks:
        ordered = ticks == list(range(1, len(ticks) + 1))
        print(f"  [{'PASS' if ordered else 'FAIL'}] record ticks in order: {ticks[:12]}")
        ok = ok and ordered

    prose = re.search(r"panic: vector=0x([0-9a-fA-F]{8})", text)
    if by_id.get("panic") and prose:
        same = int(by_id["panic"][0]["vector"], 16) == int(prose.group(1), 16)
        print(f"  [{'PASS' if same else 'FAIL'}] panic record agrees with the prose vector")
        ok = ok and same

    return ok


def check(path: str, require_lba: bool = False,
          device_sectors: int = 0, no_device_hashes: bool = False,
          expect_panic_vector: int = -1, boot_only: bool = False,
          declared: int = 0) -> bool:
    print(f"\n{path}")
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError as exc:
        print(f"  [FAIL] cannot read log: {exc}")
        return False

    print("  --- log ---")
    for line in text.splitlines():
        print(f"  | {line}")
    print("  -----------")

    # Which era is this log from? It decides what the medium and the store format were,
    # and therefore what a correct run looks like. Old logs are never rewritten to match
    # a later tool: the tool is the thing that moves.
    epoch = detect_epoch(text)
    print(f"  epoch: {epoch} ({EPOCHS[epoch]['label']}, {EPOCHS[epoch]['since']})")

    reached = [marker for marker in STAGE_MARKERS if marker in text]
    if reached:
        print(f"  last stage marker: {reached[-1]!r}")

    # Order matters: this ladder returns the FIRST match, so the highest
    # milestone must be tested first. A run that reached AHCI also contains every
    # earlier marker, and testing those first would grade it as M10 and skip the
    # M30 checks entirely - a green result that proved less than it appeared to.
    if "ahci: controller at" in text:
        milestone = 30
    elif "store: replay identical" in text:
        milestone = 10
    elif "virtio: sector2048 fnv=" in text:
        milestone = 9
    elif "virtio: writeback fnv=" in text:
        milestone = 8
    elif "virtio: sector0 fnv=" in text:
        milestone = 7
    elif "bickiron:" in text or "c-kernel:" in text:
        milestone = 4
    elif "exception 0x" in text or "fault test: raising #UD" in text:
        milestone = 3
    elif "paging: " in text or "e820: " in text:
        milestone = 2
    elif "AOS HALT" in text and not reached and "tick " not in text:
        milestone = 0
    else:
        milestone = 1
    detected = milestone
    print(f"  milestone detected: {milestone}")

    ok = True

    # M14: stage1 announces how it loaded the kernel, on COM1, before anything
    # else. A boot loader that merely claims to have used LBA reads is worth
    # nothing; this is the claim written into the log.
    # Strictly the FIRST line: stage1 writes it before anything else runs.
    # An earlier version searched the whole log, and the kernel's own A/B/C/D/E
    # boot sequence contains a bare "C" - so a wrong marker passed by finding an
    # unrelated line. The failure message always said "first line"; now the code
    # means it.
    lines = text.splitlines()
    first = lines[0].strip() if lines else ""
    marker = first if first in ("L", "C") else None
    if marker is None:
        print("  [FAIL] no boot-path marker (expected 'L' or 'C' on the first line)")
        ok = False
    else:
        label = "extended LBA reads" if marker == "L" else "CHS fallback"
        print(f"  [PASS] boot path marker {marker!r} ({label})")
        if require_lba and marker != "L":
            print("  [FAIL] this configuration must use extended LBA reads, "
                  "but the guest fell back to CHS - geometry is still a dependency")
            ok = False

    # Optional: a device larger than 2 TiB. Every other check works near the start
    # of the disk, so without this a 32-bit sector count can describe a 3 TiB
    # device as ~1 TiB and nothing fails. The test contract is that the host
    # writes 0xAB into the device's last sector before booting.
    if device_sectors:
        match = re.search(r"virtio: capacity lo=(\d+) hi=(\d+)", text)
        if not match:
            print("  [FAIL] no capacity line in the log")
            ok = False
        else:
            reported = (int(match.group(2)) << 32) | int(match.group(1))
            same = reported == device_sectors
            print(f"  [{'PASS' if same else 'FAIL'}] capacity {reported} sectors "
                  f"(host expects {device_sectors})")
            ok = ok and same

        expected_fnv = fnv1a32(bytes([0xAB]) * 512)
        match = re.search(
            r"store: last sector lba_lo=(\d+) lba_hi=(\d+) fnv=0x([0-9a-fA-F]{8})", text)
        if not match:
            print("  [FAIL] no last-sector read in the log")
            ok = False
        else:
            lba = (int(match.group(2)) << 32) | int(match.group(1))
            fnv = int(match.group(3), 16)
            lba_ok = lba == device_sectors - 1
            fnv_ok = fnv == expected_fnv
            print(f"  [{'PASS' if lba_ok else 'FAIL'}] last sector lba {lba} "
                  f"(host expects {device_sectors - 1})")
            print(f"  [{'PASS' if fnv_ok else 'FAIL'}] last sector 0x{fnv:08x} "
                  f"(host expects 0x{expected_fnv:08x})")
            ok = ok and lba_ok and fnv_ok

    def require(markers) -> None:
        """A marker is satisfied by any of its spellings.

        ANVIL and BICKIRON are the same machine at different times, and the logs before
        2026-12-24 say the old name. Rewriting evidence to suit a later tool is not
        something this project does, so the checker reads both.
        """
        nonlocal ok
        for marker in markers:
            if isinstance(marker, (tuple, list)):
                hit = any(alt in text for alt in marker)
                shown = " or ".join(repr(alt) for alt in marker)
            else:
                hit = marker in text
                shown = repr(marker)
            print(f"  [{'PASS' if hit else 'FAIL'}] {shown}")
            ok = ok and hit

    def check_panic() -> None:
        """M13. Defined once and called from every branch that runs a fault test.

        It used to live inline in the lower branch only, which milestone-10 logs
        never reach - so a wrong expected vector passed silently. A check that
        cannot fail is worse than no check.
        """
        nonlocal ok
        if "panic:" not in text:
            return
        require(M13_MARKERS)
        match = re.search(r"panic: vector=0x([0-9a-fA-F]{8})", text)
        if not match:
            print("  [FAIL] panic block has no vector")
            ok = False
            return
        got = int(match.group(1), 16)
        if expect_panic_vector >= 0:
            same = got == expect_panic_vector
            print(f"  [{'PASS' if same else 'FAIL'}] panic vector 0x{got:08x} "
                  f"(expected 0x{expect_panic_vector:08x})")
            ok = ok and same
        else:
            print(f"  [PASS] panic vector reported: 0x{got:08x}")

    def check_ticks() -> None:
        nonlocal ok
        observed = [int(value) for value in TICK_LINE.findall(text)]
        print(f"  ticks observed: {observed}")
        expected = list(range(1, 11))
        if observed != expected:
            print(f"  [FAIL] expected ticks {expected}")
            ok = False
        else:
            print("  [PASS] ticks 1..10 in order")

    if milestone >= 4:
        # The C kernel must reach feature parity with the milestone-3 asm
        # kernel: memory map, MMU, timer interrupts and exception handling.
        require(M4_MARKERS)
        require(M2_MARKERS)
        if "paging: REMAP FAILED" in text:
            print("  [FAIL] translation is not working - the remap check failed")
            ok = False
        if "heap: " in text:
            require(("heap: alloc/free ok",))
        check_ticks()
        require(M3_MARKERS)
        check_panic()

        if "store: pack" in text:
            # M11: the pack/plain decision, proven by a round trip both ways.
            require(M11_MARKERS)
            m_runs = re.search(r"store: pack runs\s+1024 -> (\d+) bytes \(packed\), wrote (\d+)", text)
            m_noise = re.search(r"store: pack noise\s+1024 -> (\d+) bytes \(plain\), wrote (\d+)", text)
            if not m_runs or not m_noise:
                print("  [FAIL] could not read the pack measurements")
                ok = False
            else:
                packed_bytes, packed_wrote = int(m_runs.group(1)), int(m_runs.group(2))
                noise_wrote = int(m_noise.group(2))
                cheaper = packed_wrote < noise_wrote and packed_bytes < 1024
                print(f"  [{'PASS' if cheaper else 'FAIL'}] compressible wrote {packed_wrote} bytes "
                      f"({packed_bytes} packed) vs {noise_wrote} plain")
                ok = ok and cheaper

        if "store: formatted" in text:
            # M10: records on the bare disk, no partition table, no filesystem.
            # Every hash is compared with the reference implementation in
            # tools/rawstore_check.py, not with a second copy of the kernel's
            # own assumptions.
            require(M10_MARKERS)
            if text.count("store: verify ok 64/64") < 2:
                print("  [FAIL] verification must pass both before and after the "
                      "corruption test")
                ok = False
            expected = store_expectations(epoch=epoch)
            for label, pattern in (
                    ("rec0", r"store: rec0 fnv=0x([0-9a-fA-F]{8})"),
                    ("rec63", r"store: rec63 fnv=0x([0-9a-fA-F]{8})"),
                    ("superblock", r"store: superblock fnv=0x([0-9a-fA-F]{8})"),
                    ("region", r"store: region fnv=0x([0-9a-fA-F]{8})")):
                match = re.search(pattern, text)
                if not match:
                    print(f"  [FAIL] no {label} hash in the log")
                    ok = False
                    continue
                got = int(match.group(1), 16)
                if expected is None:
                    # Without the reference there is no independent check at all,
                    # so this must fail rather than quietly pass.
                    print(f"  [FAIL] {label}: reference implementation missing, "
                          f"so the hash cannot be verified")
                    ok = False
                    continue
                same = got == expected[label]
                print(f"  [{'PASS' if same else 'FAIL'}] {label} 0x{got:08x} "
                      f"(host expects 0x{expected[label]:08x})")
                ok = ok and same

        if milestone >= 7:
            require(M7_MARKERS)
            match = re.search(r"virtio: sector0 fnv=0x([0-9a-fA-F]{8})", text)
            image = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "images", "testdisk.img")
            if not match:
                print("  [FAIL] no sector-0 hash in the log")
                ok = False
            elif no_device_hashes:
                # A non-test-disk device has different contents, so this
                # comparison has no meaning here. Say so out loud rather than
                # letting it pass quietly - a skipped check must be visible.
                print("  [SKIP] sector0 not compared: the device is not "
                      "images/testdisk.img")
            elif diskref is not None:
                # Built from the epoch's own pattern, so a log written before the name
                # changed is graded against the medium it actually read.
                sector = diskref.build_sector(EPOCHS[epoch]["disk"])
                expected = fnv1a32(sector)
                got = int(match.group(1), 16)
                same = got == expected
                print(f"  [{'PASS' if same else 'FAIL'}] sector0 0x{got:08x} "
                      f"(host expects 0x{expected:08x} for {epoch})")
                ok = ok and same
                if os.path.isfile(image):
                    with open(image, "rb") as handle:
                        if handle.read(512) != sector:
                            print("  [WARN] images/testdisk.img is not the medium this "
                                  "epoch describes - it is stale or from another era")
            else:
                print("  [WARN] no medium model available - hash not cross-checked")

        if milestone >= 8:
            require(M8_MARKERS)
            pattern = bytes((i * 7 + 3) & 0xFF for i in range(512))
            expected_wb = fnv1a32(pattern)
            match_wb = re.search(r"virtio: writeback fnv=0x([0-9a-fA-F]{8})", text)
            if match_wb:
                got_wb = int(match_wb.group(1), 16)
                same_wb = got_wb == expected_wb
                print(f"  [{'PASS' if same_wb else 'FAIL'}] writeback 0x{got_wb:08x} "
                      f"(host expects 0x{expected_wb:08x})")
                ok = ok and same_wb
            else:
                print("  [FAIL] no writeback hash in the log")
                ok = False

        if milestone >= 9:
            require(M9_MARKERS)
            match_lba = re.search(r"virtio: sector2048 fnv=0x([0-9a-fA-F]{8})", text)
            if match_lba and no_device_hashes:
                print("  [SKIP] lba 2048 not compared: the device is not "
                      "images/testdisk.img")
            elif match_lba and diskref is not None:
                expected_lba = fnv1a32(diskref.build_marker(EPOCHS[epoch]["marker"]))
                got_lba = int(match_lba.group(1), 16)
                same_lba = got_lba == expected_lba
                print(f"  [{'PASS' if same_lba else 'FAIL'}] lba {LBA_MARKER}: "
                      f"0x{got_lba:08x} (host expects 0x{expected_lba:08x} for {epoch})")
                ok = ok and same_lba
            else:
                print("  [FAIL] no sector-2048 hash to check")
                ok = False

        # --- M30: AHCI, held to the same numeric standard as virtio ---------
        if milestone >= 30:
            require(M30_MARKERS)

            # Two independent drivers read the same bytes. If their hashes agree
            # with each other AND with the host's expectation, three separate
            # things have to be wrong before a pass can be false.
            image_ah = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "images", "ahcitest.img")
            match_ah = re.search(r"ahci: sector0 fnv=0x([0-9a-fA-F]{8})", text)
            match_v0 = re.search(r"virtio: sector0 fnv=0x([0-9a-fA-F]{8})", text)
            if not match_ah:
                print("  [FAIL] no AHCI sector-0 hash in the log")
                ok = False
            elif diskref is not None:
                # Same medium, different driver - and the medium is the epoch's, so an
                # old log is graded against what the AHCI disk actually held then.
                expected_ah = fnv1a32(diskref.build_sector(EPOCHS[epoch]["disk"]))
                got_ah = int(match_ah.group(1), 16)
                same_ah = got_ah == expected_ah
                print(f"  [{'PASS' if same_ah else 'FAIL'}] ahci sector0 0x{got_ah:08x} "
                      f"(host expects 0x{expected_ah:08x})")
                ok = ok and same_ah
                if match_v0:
                    agree = int(match_v0.group(1), 16) == got_ah
                    print(f"  [{'PASS' if agree else 'FAIL'}] virtio and ahci agree on "
                          f"sector 0: two drivers, the same bytes")
                    ok = ok and agree
            else:
                print("  [WARN] ahcitest.img missing - AHCI hash not cross-checked")

            # The write path. This is the operation the BIOS could not do:
            # AH=43h never returned, so a verified write on metal is the point
            # of the whole driver.
            pattern_ah = bytes((i * 31 + 7) & 0xFF for i in range(512))
            expected_w = fnv1a32(pattern_ah)
            match_w = re.search(
                r"ahci: write lba \d+ fnv=0x([0-9a-fA-F]{8}) readback=0x([0-9a-fA-F]{8})",
                text)
            if not match_w:
                print("  [FAIL] no AHCI write/readback line in the log")
                ok = False
            else:
                written = int(match_w.group(1), 16)
                readback = int(match_w.group(2), 16)
                same_w = written == expected_w and readback == expected_w
                print(f"  [{'PASS' if same_w else 'FAIL'}] ahci write/readback "
                      f"0x{written:08x}/0x{readback:08x} "
                      f"(host expects 0x{expected_w:08x})")
                ok = ok and same_w

            # The model, from IDENTIFY DEVICE, must be a real string and must not
            # carry a space: the record grammar is space separated.
            model_match = re.search(r"ahci: model=\"([^\"]*)\"", text)
            record_match = re.search(r"evt id=ahci\.identify .*?model=(\S+)", text)
            if model_match and model_match.group(1).strip() and record_match:
                print(f"  [PASS] ahci identify model {model_match.group(1).strip()!r} "
                      f"(record: {record_match.group(1)})")
            else:
                print(f"  [FAIL] ahci identify model missing or unparseable: "
                      f"{model_match.group(1) if model_match else None!r}")
                ok = False

        # The block layer's choice, checked in EVERY run that has a disk.
        #
        # This sits outside the M30 gate deliberately. An AHCI-omitted run has no
        # M30 markers, so gating it there meant the one run that exists to test
        # the driver choice was the one run where the choice went unchecked - and
        # it passed green. "The store passed" is not the same claim as "the store
        # passed on the driver that will exist on metal".
        if "store: formatted" in text:
            block_ahci = re.search(r"block: ahci, serial (\S+) sectors=(\d+)", text)
            block_virtio = re.search(r"block: virtio, sectors=(\d+)", text)
            sector_count = None
            if block_ahci:
                sector_count = int(block_ahci.group(2))
                print(f"  [PASS] block layer chose ahci, serial {block_ahci.group(1)}, "
                      f"{sector_count} sectors")
            elif block_virtio:
                sector_count = int(block_virtio.group(1))
                print(f"  [PASS] block layer chose virtio ({sector_count} sectors) "
                      f"- emulator only, not a metal driver")
            else:
                print("  [FAIL] the block layer never said which driver it used")
                ok = False

            image_any = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                     "images", "ahcitest.img")
            if sector_count is not None and os.path.isfile(image_any):
                real = os.path.getsize(image_any) // 512
                same_cap = sector_count == real
                print(f"  [{'PASS' if same_cap else 'FAIL'}] block capacity {sector_count} "
                      f"sectors (host expects {real})")
                ok = ok and same_cap

        ok = check_records(text, store_expectations(epoch=epoch) if milestone >= 10 else None) and ok

        # Invariant 14: a skipped check prints SKIP and is counted. Every storage
        # assertion is guarded by "if 'store: formatted' in text", so a log that
        # never reached the store used to pass in silence - on real hardware that
        # means half the kernel, unexercised, reported as PASS.
        if "store: formatted" not in text:
            if boot_only:
                print("  [SKIP] storage tests did not run (--boot-only): the record "
                      "store was never exercised on this medium")
            else:
                print("  [FAIL] storage tests did not run: no 'store: formatted' in the log")
                hint("a run that never reaches the store still passes every assertion "
                     "above it - pass --boot-only if that is intended")
                ok = False

        # The milestone is inferred from the log, which means a run that stopped
        # early is graded against a lower standard. A declared floor makes that
        # impossible: say what you expected, and a log that fell short is caught.
        if declared:
            if detected < declared:
                if boot_only:
                    print(f"  [SKIP] log reports milestone {detected}, declared {declared} "
                          f"(--boot-only)")
                else:
                    print(f"  [FAIL] log reports milestone {detected}, expected {declared}")
                    hint("grading a log against the milestone it happens to contain "
                         "is how a truncated run passes - declare the floor with "
                         "--milestone N")
                    ok = False
            else:
                print(f"  [PASS] milestone {detected} meets the declared {declared}")

        if not ok and reached:
            print(f"  hint: execution got as far as {reached[-1]!r} and then stopped")
        if "fault test: raising #UD" not in text and "AOS TICK TEST COMPLETE" in text:
            hint("the log stops after the tick test: the guest may have been killed by "
                 "the watchdog before it faulted. Check host load and the cap in "
                 "run_vm.bat - a truncated log reads exactly like a kernel failure")
        return ok

    require(M0_MARKERS)

    if milestone >= 1:
        require(M1_MARKERS)

        check_ticks()
    else:
        hit = "AOS HALT" in text
        print(f"  [{'PASS' if hit else 'FAIL'}] 'AOS HALT'")
        ok = ok and hit

    if milestone >= 2:
        require(M2_MARKERS)
        if "paging: REMAP FAILED" in text:
            print("  [FAIL] translation is not working - the remap check failed")
            ok = False

    if milestone >= 3:
        require(M3_MARKERS)
        check_panic()

    if not ok and reached:
        print(f"  hint: execution got as far as {reached[-1]!r} and then stopped")
    return ok


def main(argv: list[str]) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    require_lba = "--require-lba" in argv
    argv = [item for item in argv if item != "--require-lba"]
    # A run on real hardware has no virtio device, so the storage half of the
    # suite cannot execute. That absence must be STATED rather than inferred:
    # without this flag a log that never reached the store still passes every
    # assertion above it, and "PASS" then means less than it looks.
    boot_only = "--boot-only" in argv
    argv = [item for item in argv if item != "--boot-only"]
    declared = 0
    if "--milestone" in argv:
        index = argv.index("--milestone")
        declared = int(argv[index + 1])
        del argv[index:index + 2]
    no_device_hashes = "--no-device-hashes" in argv
    argv = [item for item in argv if item != "--no-device-hashes"]
    expect_panic_vector = -1
    if "--expect-panic-vector" in argv:
        index = argv.index("--expect-panic-vector")
        expect_panic_vector = int(argv[index + 1], 0)
        del argv[index:index + 2]
    device_sectors = 0
    if "--device-sectors" in argv:
        index = argv.index("--device-sectors")
        device_sectors = int(argv[index + 1])
        del argv[index:index + 2]
    if argv:
        paths = argv
    else:
        found = newest_log(here)
        paths = [found] if found else []

    if not paths:
        print("No logs found in", os.path.join(here, "logs"))
        print("Run run_vm.bat first.")
        return 2

    passed = all([check(path, require_lba, device_sectors, no_device_hashes,
                        expect_panic_vector, boot_only, declared) for path in paths])
    print("\nRESULT:", "PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
