#!/bin/sh
# BICKIRON - build, boot, and verify, on Linux, macOS or the BSDs.
#
#   ./test.sh              build, boot headless, verify -> RESULT: PASS/FAIL
#   ./test.sh mylabel      same, but name the run (logs/mylabel.log)
#
# Tools, each optional to pre-set through the environment:
#   NASM   assembler          default: nasm, then tools/nasm/nasm
#   ZIG    C compiler/linker  default: zig,  then tools/zig/zig
#   QEMU   emulator           default: qemu-system-x86_64
#   PY     interpreter        default: python3, then python, then py
#
#   AOS_SELFTEST=0            person-facing build: stays at the prompt, never self-faults
#   AOS_SCREEN=0              build an image with no screen support at all (M27)
#   AOS_FB_PROBE_LIE=1        make the framebuffer probe fail, to run the refusal path
#   AOS_SCREEN_FAULT=1        fault inside a draw: the screen must die, the log must not
#   AOS_NO_AHCI=1             drop the AHCI controller, forcing the virtio path
#   AOS_METAL_TARGET=SERIAL   restrict writes to one disk, as a metal build must
#
# Everything it writes stays in this directory: build/, images/, logs/.
# The guest runs with -snapshot, no NIC and no display, so nothing outside the
# image files is touched.
set -u

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$ROOT" || exit 1
LABEL=${1:-m1test}
LOG_REL="logs/$LABEL.log"
LOG="$ROOT/$LOG_REL"

say() { printf '[AOS] %s\n' "$1"; }
die() { printf '[AOS] %s\n' "$1" >&2; exit 1; }

# --- tools -----------------------------------------------------------------
# "On PATH" is not the same as "works": Windows ships stub launchers for python3
# that exist, run, and fail immediately. Each tool is probed with the command it
# must actually answer, and the first candidate that answers is used.
nasm_ok() { "$1" -v >/dev/null 2>&1; }
zig_ok()  { "$1" version >/dev/null 2>&1; }
qemu_ok() { "$1" --version >/dev/null 2>&1; }
py_ok()   { "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; }

pick() {  # probe-function, then candidates in order of preference
    probe_fn=$1; shift
    for candidate in "$@"; do
        [ -n "$candidate" ] || continue
        if [ -x "$candidate" ] && "$probe_fn" "$candidate"; then
            printf '%s\n' "$candidate"; return 0
        fi
        if command -v "$candidate" >/dev/null 2>&1; then
            found=$(command -v "$candidate")
            if "$probe_fn" "$found"; then printf '%s\n' "$found"; return 0; fi
        fi
    done
    return 1
}

NASM=$(pick nasm_ok "${NASM:-}" nasm tools/nasm/nasm tools/nasm/nasm.exe) \
    || die "nasm not found or not working. Install it, or set NASM=/path/to/nasm"
ZIG=$(pick zig_ok "${ZIG:-}" zig tools/zig/zig tools/zig/zig.exe) \
    || die "zig not found or not working (0.13.0 required). Set ZIG=/path/to/zig"
QEMU=$(pick qemu_ok "${QEMU:-}" qemu-system-x86_64) \
    || die "qemu-system-x86_64 not found or not working. Set QEMU=/path/to/qemu"
PY=$(pick py_ok "${PY:-}" python3 python py) \
    || die "python 3.10+ not found (a Windows Store stub does not count). Set PY=/path/to/python"

say "root : $ROOT"
say "nasm : $NASM"
say "zig  : $ZIG"
say "qemu : $QEMU"
say "py   : $PY"
"$ZIG" version | sed 's/^/       zig version /'
"$PY" -c 'import sys; print("       python", sys.version.split()[0])'

# --- build -----------------------------------------------------------------
# The version a person reads on the screen comes from one file. Test and release builds
# therefore cannot disagree about what they are.
AOS_VERSION=$(cat "$ROOT/VERSION" 2>/dev/null | tr -d ' \r\n')
[ -n "$AOS_VERSION" ] || die "VERSION file missing or empty"
say "version: $AOS_VERSION"

CCFLAGS="-target x86-freestanding -ffreestanding -nostdlib -fno-builtin -fno-pic \
-fno-stack-protector -mgeneral-regs-only -mno-mmx -mno-sse -mno-sse2 -mno-avx \
-msoft-float -O2 -DAOS_VERSION=\"$AOS_VERSION\" -c"

# A metal image may only write to ONE disk, named at compile time by its serial.
# Emulator builds leave it unset: QEMU's drive serial is not knowable here, and a
# guard that fired on every test run would be taught to be ignored.
#
#   AOS_METAL_TARGET=W3T3PKP0 sh test.sh metal
#
# The escaping is deliberate: the compiler must receive a C string literal, so
# the quotes have to survive the shell and arrive as \"...\".
# AOS_SCREEN=0 builds an image that never draws a pixel. The screen is a human
# interface, never a dependency (Decision 24), and the way to keep that true is to
# run the suite both ways and compare the hashes -- not to believe the comment.
#
#   AOS_SCREEN=0 sh test.sh noscreen
#
if [ "${AOS_SCREEN:-1}" = "0" ]; then
    CCFLAGS="$CCFLAGS -DAOS_SCREEN=0"
    say "no-screen build: nothing will be drawn, and the suite must still pass"
fi

# AOS_SELFTEST=0 builds the image a person sits in front of: the shell has no
# idle timeout and the deliberate fault test is not compiled in. The machine
# reaches the prompt and stays there, ready to be used (M28).
#
#   AOS_SELFTEST=0 sh test.sh human      (graded by tools/human-check.py, not verify.py)
#
if [ "${AOS_SELFTEST:-1}" = "0" ]; then
    CCFLAGS="$CCFLAGS -DAOS_SELFTEST=0"
    say "person-facing build: no shell timeout, no self-test fault"
fi

if [ "${AOS_FB_PROBE_LIE:-0}" = "1" ]; then
    CCFLAGS="$CCFLAGS -DAOS_FB_PROBE_LIE=1"
    say "framebuffer probe told to lie: the console must refuse the buffer and stay text"
fi

# A screen that faults must not take the record down with it. This build raises #UD
# inside a drawing primitive, so the expected result is a contained failure: one
# boot, one complete panic, and the log intact. The suite is meant to FAIL here.
if [ "${AOS_SCREEN_FAULT:-0}" = "1" ]; then
    CCFLAGS="$CCFLAGS -DAOS_SCREEN_FAULT=1"
    say "screen fault injected: expect one boot, one panic, and a complete serial log"
fi

if [ -n "${AOS_METAL_TARGET:-}" ]; then
    # A metal build also refuses to call the firmware at all. On node-0001 the
    # BIOS reset call never returns, and it sits before everything useful.
    CCFLAGS="$CCFLAGS -DAHCI_TARGET_SERIAL=\"${AOS_METAL_TARGET}\" -DAOS_BIOS_PROBE=0"
    say "metal build: writes restricted to serial ${AOS_METAL_TARGET}; BIOS probe off"
fi

mkdir -p build images logs
rm -f "$LOG"

say "1/6 boot sector"
"$NASM" -f bin kernel/stage1.asm -o build/boot.bin || die "stage1 failed"
say "2/6 kernel entry"
"$NASM" -f elf32 kernel/entry.asm -o build/entry.o || die "entry failed"
say "3/6 interrupt stubs"
"$NASM" -f elf32 kernel/isr.asm -o build/isr.o || die "isr failed"
# The real-mode trampoline kernel.c calls for BIOS disk access (M24). build.bat
# assembles this as 3b/6; leaving it out here links clean on Windows and fails
# on every POSIX host with "undefined symbol: bios_disk_read".
say "3b/6 BIOS caller"
"$NASM" -f elf32 kernel/bios.asm -o build/bios.o || die "bios failed"
say "4/6 compiling C"
"$ZIG" cc $CCFLAGS kernel/kernel.c -o build/kernel.o || die "kernel.c failed"
"$ZIG" cc $CCFLAGS kernel/virtio.c -o build/virtio.o || die "virtio.c failed"
"$ZIG" cc $CCFLAGS kernel/store.c -o build/store.o || die "store.c failed"
"$ZIG" cc $CCFLAGS kernel/ahci.c -o build/ahci.o || die "ahci.c failed"
"$ZIG" cc $CCFLAGS kernel/block.c -o build/block.o || die "block.c failed"
# Input (M28). One ring buffer, two producers: this and the serial line.
"$ZIG" cc $CCFLAGS kernel/keyboard.c -o build/keyboard.o || die "keyboard.c failed"
# The font is data, not code: 1.5 KB of pixels generated by tools/mkfont.py (M27).
"$ZIG" cc $CCFLAGS kernel/font8x16.c -o build/font.o || die "font8x16.c failed"
say "5/6 linking at 0x10000"
"$ZIG" cc -target x86-freestanding -nostdlib -Wl,-T,"$ROOT/kernel/linker.ld" \
    -o build/kernel.elf build/entry.o build/isr.o build/bios.o build/kernel.o \
    build/virtio.o build/store.o build/ahci.o build/block.o build/font.o \
    build/keyboard.o \
    || die "link failed"
say "6/6 flattening and packaging"
"$ZIG" objcopy -O binary build/kernel.elf build/kernel.bin || die "objcopy failed"
"$PY" tools/mkdisk.py images/testdisk.img >/dev/null || die "mkdisk failed"
"$PY" tools/mkdisk.py images/ahcitest.img >/dev/null || die "mkdisk failed (ahci)"
"$PY" tools/mkimage.py build/boot.bin build/kernel.bin images/anvil.img \
    || die "mkimage failed (kernel too large?)"
say "built images/anvil.img"

# The person-facing build is not graded by verify.py: it never runs the tick test
# or the deliberate fault, because it is meant to sit there being useful. It is
# graded by tools/human-check.py, which types at it through QEMU and reads what
# came back.
if [ "${AOS_SELFTEST:-1}" = "0" ]; then
    say "person-facing build packaged; next: py tools/human-check.py"
    exit 0
fi

# --- boot ------------------------------------------------------------------
# Relative paths inside the QEMU arguments on purpose: a POSIX path after a
# "file:" prefix is not translated for a native Windows binary, and relative
# paths are correct on every platform.
say "booting (snapshot, no NIC, no display, 256 MB)"
# Two controllers, two disks, one image generator: virtio and AHCI read the
# same bytes, so their hashes can be compared with each other and not only with
# the host's expectation.
# AOS_NO_AHCI=1 omits the AHCI controller entirely, which forces the block
# layer onto virtio. That switch is the equivalence test: the store's hashes
# must be identical whichever driver it ends up talking to.
if [ "${AOS_NO_AHCI:-0}" = "1" ]; then
    say "AHCI omitted (AOS_NO_AHCI=1): the block layer must fall back to virtio"
    AHCI_ARGS=""
else
    AHCI_ARGS="-device ich9-ahci,id=ahci -drive file=images/ahcitest.img,format=raw,if=none,id=ahcdisk -device ide-hd,drive=ahcdisk,bus=ahci.0"
fi

# shellcheck disable=SC2086
set -- -drive format=raw,if=floppy,file=images/anvil.img \
       -drive file=images/testdisk.img,format=raw,if=virtio \
       $AHCI_ARGS \
       -snapshot -nic none -display none -serial "file:$LOG_REL" \
       -device isa-debug-exit,iobase=0x501,iosize=0x04 -m 256 -no-reboot

if command -v timeout >/dev/null 2>&1; then
    timeout 25 "$QEMU" "$@" >/dev/null 2>&1 || true
else
    "$QEMU" "$@" >/dev/null 2>&1 &
    QPID=$!
    WAITED=0
    while kill -0 "$QPID" 2>/dev/null && [ "$WAITED" -lt 25 ]; do
        sleep 1
        WAITED=$((WAITED + 1))
    done
    kill -9 "$QPID" 2>/dev/null || true
    wait "$QPID" 2>/dev/null || true
fi

if [ ! -f "$LOG" ]; then
    die "the emulator produced no serial log - is QEMU able to start?"
fi

# the serial file can still be settling when the emulator goes away
PREV=-1
for _ in 1 2 3 4 5 6 7 8 9 10; do
    NOW=$(wc -c < "$LOG" 2>/dev/null | tr -d ' ')
    [ "${NOW:-0}" = "$PREV" ] && break
    PREV=${NOW:-0}
    sleep 0.3
done

# --- verify ----------------------------------------------------------------
say "verifying $LOG_REL"
CR=$(printf '\r')
# Not `python ... | tr`: the pipeline's status is tr's, which is always 0, so a
# failing verification would report success. Capture python's own status.
"$PY" verify.py "$LOG" > build/verify.out 2>&1
RC=$?
tr -d "$CR" < build/verify.out

if [ "$RC" -ne 0 ]; then
    say "RESULT: FAIL - the log above says why"
    exit 1
fi
say "RESULT: PASS"
