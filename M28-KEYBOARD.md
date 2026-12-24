# M28 — the machine can hear a keyboard

**Status:** implemented 2026-12-24. `kernel/keyboard.c`, IRQ1 in `irq_handler`, the shell reading two
producers, and `tools/human-check.py` to grade the result by typing at it.

![BICKIRON ready for a person: the prompt, the typed line, the record, the answer, and the prompt again](docs/human-prompt.png)

*Typed on the machine's own keyboard through QEMU's `sendkey`, echoed on its own screen, answered,
and waiting for the next command. No serial terminal and no second computer involved.*
**Depends on:** the IRQ gates from 0.2.x (all sixteen vectors), the serial shell.
**Sandbox:** unchanged, plus QEMU `sendkey` for automated typing.

## The question this answers

On the B550 there is no COM port, so the shell currently exists but cannot be reached: input
comes from serial only, and metal has none. The record shows it — the shell prints `bickiron>` and
then the deliberate fault fires, because nothing was ever typed.

Can a person type into BICKIRON on real hardware, using nothing but what the firmware and the
keyboard controller already provide?

## Design: PS/2 first, and no trampoline

The tempting route is BIOS `INT 16h`, which needs the real-mode switch and would put input behind
the same unfinished machinery as M24. The keyboard controller is simpler and already reachable:

- **IRQ1** is already gated (all sixteen IRQ vectors are installed since the spurious-IRQ7 fix),
  and `irq_handler` already records any IRQ that is not the timer. IRQ1 currently shows up there
  as an unexpected interrupt — so the plumbing exists and is proven.
- The handler reads **port `0x60`** (scancode), translates **set 1** make/break codes to ASCII,
  and feeds a small ring buffer. Break codes (bit 7 set) are dropped except for modifier state.
- The shell reads from that ring buffer instead of polling COM1.

No BIOS, no real mode, no new dependency. And it is testable without a human at the console:
QEMU's monitor can inject keystrokes with `sendkey a`, so the whole path can be exercised by a
script in CI.

## What the kernel has to grow

- **A scancode table.** Set 1 → ASCII, unshifted and shifted. About 128 entries, `const` data.
- **A ring buffer** (64 bytes) filled from the IRQ handler and drained by the shell. Single
  producer, single consumer, no locking needed beyond disabling interrupts around the index.
- **Two input sources.** Serial and keyboard both feed the shell. The prompt must not care which
  one produced the character, and both must echo identically.
- **A record.** `evt id=input.key code= ascii=` for the first N keys, so a metal run proves what
  was received rather than what was hoped for.

## Pass condition

1. On metal, typing at the boot prompt shows characters and the shell answers. **Not yet run on
   metal** - it is the same path QEMU exercises, but the boards with a keyboard are the node and the
   B550, and neither has been typed at since this was built. Says so rather than implying more.
2. In QEMU, `sendkey` in a test script produces identical characters in the log. **Met** -
   `py tools/human-check.py` types `help` and the log shows `bickiron> help`, the answer, and
   `evt id=input.line keys=4 hex=68656c70`, whose hex decodes to exactly what was sent.
3. IRQ1 stops appearing as an *unexpected* interrupt. **Met** - IRQ1 has its own branch in
   `irq_handler` and takes its own EOI; no `evt id=irq n=1` is produced.
4. No regression: `test.bat` passes with no keyboard attached at all. **Met** - the graded suite is
   byte-identical, and a machine with no keyboard simply never fills the ring.

## Ready means waiting, not finishing

The self-test tail - ten ticks, a deliberate `#UD`, a halt - is the harness's, not the machine's. In a
person-facing build all three are compiled out, so the boot ends where it should: at a prompt, with
the cursor after it. `AOS_SELFTEST=0` is that build; the default keeps the tail for the suite. One
`#if`, no fork, and both are run every session.

## The record changed shape, and why

The spec asked for `evt id=input.key code= ascii=` per keystroke, emitted from the handler. Built
that way first, it does not survive contact: the handler runs *inside* whatever the shell is
printing, so a record lands after `bickiron>` or after the echoed character, and the log gets lines like
`hevt id=input.key ...`. A record whose own line is broken cannot be checksummed on the host, so it
disappears from verification without saying anything - the evidence fails silently, which is the
worst outcome available. Observed, not theorised: SYMPTOMS row 84.

So the record is written by the **shell**, when a line is submitted, at column zero:

    bickiron> help
    evt id=input.line seq=20 keys=4 hex=68656c70 chk=0x87ebeb22
    commands: help, mem, heap, ticks, exit

The echoed characters above it are the readable copy; the hex is the checkable copy, encoded so a
space or a quote cannot break the field it sits in. Registered in `verify.py` as
`input.line: keys, hex`.

## The install-time split: two builds, both tested

"When installed it needs to open ready for a human user to use" (owner, Decision 25) means the
machine must **stay** at the prompt: no idle timeout, and no deliberate fault at the end of the boot.
That is `AOS_SELFTEST=0` - the same kernel, with the self-test tail and the tick printing compiled
out, graded by `tools/human-check.py` instead of `verify.py`:

```
AOS_SELFTEST=0 sh test.sh human      rem build the image a person boots
py tools/human-check.py --shot       rem type at it with QEMU sendkey, read the screen
```

The graded build (`AOS_SELFTEST=1`, the default) keeps the tick test and the fault test, because
those are how the kernel proves the rest of itself. Neither build is a fork: one `#if` decides the
tail, and both are exercised every session.

## Order of work

1. Scancode table and translation function. **Done** - `map_plain`/`map_shift`, set 1, US.
2. IRQ1 handler: read `0x60`, translate, push to ring, EOI. **Done** - `kbd_isr`, called from
   `irq_handler`; the PIC now unmasks IRQ0 *and* IRQ1 (`0xFC`) and `kbd_init` drains whatever the
   firmware left in the controller's output buffer before the mask lifts.
3. Shell: read from the ring buffer; serial and keyboard merged. **Done** - `kbd_ready()`/
   `kbd_getc()`, with the prompt indifferent to which produced the character.
4. Records, plus `verify.py` registry entries. **Done, in the changed shape above** - `input.line`
   (`keys`, `hex`) rather than per-key, for the reason given.
5. QEMU `sendkey` test, then metal. **Done in QEMU** (`tools/human-check.py`); **metal not yet** - see
   pass condition 1.

## What this deliberately is not

- **Not USB HID.** USB needs a host-controller stack (xHCI/UHCI) — thousands of lines. PS/2 via
  the 8042 controller works on every board that has CSM, which is every board that can boot us.
- **Not a line editor.** No history, no cursor keys, no editing beyond backspace.
- **Not a TTY abstraction.** One buffer, two producers, one consumer. A real line discipline is
  a later milestone and should be argued for on its own merits.

## What this proves, and does not

**Proves:** a person can use BICKIRON on hardware with no serial port, and the input path is
verifiable by script rather than by photograph.

**Does not prove:** anything about USB keyboards, laptops with no PS/2, or keyboards whose
controller expects set 2. When a machine reports otherwise, that becomes a data point in the PCI
inventory and a reason — not a guess.
