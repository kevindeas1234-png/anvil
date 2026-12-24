# M27 — the machine can draw on any screen

**Status:** in progress. **Step 1 done (2026-12-24):** the firmware is asked for a linear framebuffer and answers - `video: fb 0xfd000000 1024x768x24 pitch 3072 (probed, not yet activated)` in QEMU, with `evt id=boot.video` recording mode/width/height/bpp/pitch, and the VGA text console still working (suite passes, every hash unchanged).

**Step 2a done (2026-12-24):** the font is in the tree as generated data - `kernel/font8x16.c`, 95 glyphs of 8x16, compiled as its own object. Its generator is `tools/mkfont.py`, which was missing: the file cited a tool that did not exist, so the recipe could not be re-run or checked. The tool now documents the whole recipe (cell, offset, size, threshold) and re-renders; `--check` compares the table with a fresh render and exits **2** when it cannot - no Pillow, or no font file on the machine - rather than reporting a pass it has not earned. On this machine there is no font file, so exit 2 is the current honest state; the table stays the authority until a machine with the font re-runs it. SYMPTOMS row 81.

![BICKIRON's console on a 1024x768 framebuffer](docs/m27-framebuffer.png)

*Captured with `screendump` after the console had scrolled well past a screen: the banner in the
header rows, the step counter `16` top-right, and the panic dump. No serial terminal involved.*

**Step 2 done (2026-12-24): the kernel draws.** `4F02h` now sets mode 0x118 before protected mode, `boot_info +36` records whether the firmware agreed, and `con_putc` puts the same characters into the framebuffer that it used to put into `0xB8000` - 8x16 glyphs from `kernel/font8x16.c`, pixel scrolling, the banner and the step counter on the new screen, and the panic dump unchanged because it already went through `print`. Evidence: `video: fb 0xfd000000 1024x768x24 pitch 3072 (active: the console draws here)` and `set=1` in the log; the capture at 1024x768 shows banner, counter and panic; `-vga none` exercises the other branch and still passes. The VGA text console is kept, not deleted: it is the floor when a machine has no VBE.

**A fault worth carrying from this step:** `build.bat` had never been given the font. It linked without `font.o`, hard-coded `compile store exit=0` into its output, echoed another command's exit code as virtio's, and jumped to a label that does not exist (`goto failed` against `:fail`). The suite was green throughout - nothing referenced the font yet, so nothing could fail. SYMPTOMS row 82.

**One fault worth carrying forward:** a BIOS call does not preserve segment registers. The first version set `ES=0` once for two `INT 10h` calls, and the second wrote its mode block to a garbage address - the kernel then hung at the record store, thousands of instructions from the cause. SYMPTOMS row 80.
**Depends on:** M14 (boot), the VGA text console from 0.1.2.
**Sandbox:** unchanged. `-snapshot`, file-backed images, no NIC.

## The screen is optional, and here is the proof

Decision 24 (owner): **the screen is a human interface, never a dependency.** A display must not be
able to stop BICKIRON booting, storing, recording or being audited. Three rules in `kernel.c` enforce it,
and each one has been *run*, not asserted:

| rule | what it stops | how it is run |
|---|---|---|
| **1. Adopt only what proves it is there** - sentinel written to the first and last byte of the buffer and read back, before paging, where a wild address cannot fault | a firmware that reports a buffer that is not memory, which would let a *display* feature scribble over working memory | `AOS_FB_PROBE_LIE=1 sh test.sh` - the probe is told to fail; log says `console: VGA text - the reported buffer did not read back`; suite **PASS** |
| **2. A fault in a draw kills the screen, not the record** - `in_screen` marks the drawing primitives; the exception handler uses it | a display that faults while printing the fault, taking a double fault and a reset, losing the machine's whole record | `AOS_SCREEN_FAULT=1 sh test.sh` - `#UD` raised inside a draw; **one** boot, one complete panic (`step=6`, `panic: halted`), no reset loop; the suite fails *as designed* |
| **3. An image without it exists** - `AOS_SCREEN=0` | the claim being unverifiable, and a screen dependency creeping back in unnoticed | `AOS_SCREEN=0 sh test.sh` - an image that never draws; log says `console: VGA text - this build has no screen support`; suite **PASS** |

### The runs, side by side

| run | console line in the log | suite |
|---|---|---|
| normal (`sh test.sh`) | `console: framebuffer, drawing here` | PASS |
| no screen code (`AOS_SCREEN=0`) | `console: VGA text - this build has no screen support` | PASS |
| probe refused (`AOS_FB_PROBE_LIE=1`) | `console: VGA text - the reported buffer did not read back` | PASS |
| no VGA device (`-vga none`) | `console: VGA text - no linear framebuffer offered` | PASS |
| screen faults (`AOS_SCREEN_FAULT=1`) | never reached - panic at `step=6` | FAIL, by design, contained |

Between the screen build and the no-screen build, **every device and store hash is identical**:
`rec0 0x23f9753d`, `rec63 0x2976596b`, `superblock 0x661fc21c`, `region 0x50370dfe`,
virtio `sector0 0x206ce5e2`, writeback `0xe161b9c5`, ahci `sector0 0x206ce5e2`. The complete set of
differing lines is two: the `console:` line above, and `eip=` (an address, so it moves when code
moves). That is the machine doing exactly the same work either way.

### Two deliberate non-choices

- **The panic dump still draws on the screen** when the fault did *not* come from it - the capture at
the top of this file is that case. Only a fault raised inside a drawing primitive kills the display.
A blanket "stop drawing on any fault" would have thrown away the most useful screen BICKIRON has on metal.
- **A refused buffer does not ask the firmware to switch back to text.** That would put a BIOS call
into the boot path, and on node-0001 the firmware never returns from those (M24). The console goes
quiet, the serial log carries on, and the boot finishes. A blank screen is a smaller failure than a
hung machine.

## The question this answers

The kernel writes text to `0xB8000` — the VGA text buffer. That works on any machine with a
legacy VGA BIOS, and it is why the banner and the step counter appeared on the B550 at all. It
also stops at 80×25 characters, one colour, and nothing else: no graphics, no fonts we own, no
future.

Can the kernel draw into a framebuffer the firmware chose for it — without a display driver in
the kernel?

## Design: the mode is set in real mode, by the firmware

A graphics mode is not something a kernel should set itself. `INT 10h AX=4F02h` (VBE) asks the
firmware to pick a linear framebuffer mode; `AX=4F01h` reports its address, pitch, size and depth.
Both are real-mode calls, and `stage1` is already in real mode with the BIOS available.

So the mode is chosen before the kernel exists, and `boot_info` gains four fields:

| Field | Meaning |
|---|---|
| `fb_addr` | physical address of the linear framebuffer (0 = no VBE, use VGA text) |
| `fb_pitch` | bytes per scanline |
| `fb_width`, `fb_height` | pixels |
| `fb_bpp` | bits per pixel (expect 32, in RGB order) |

The kernel then owns a *linear memory buffer* and nothing else. No PCI, no GPU programming, no
driver — writing a pixel is a store to memory. That is the entire reason this milestone is
approachable.

## What the kernel has to grow

- **A font.** An 8×16 bitmap for printable ASCII, embedded as a `const` array. About 1 KB of
  image, and it is the only new asset. This is the first time the kernel carries data rather
  than code, which is worth noticing.
- **A blitter.** `fb_putc(x, y, c)` that writes 16 rows of 8 pixels through the pitch, honouring
  32 bpp and the channel order the mode reports.
- **A console that keeps working.** `vga_putc` becomes `con_putc`: framebuffer if `fb_addr` is
  set, VGA text otherwise. The banner, step counter and panic dump must render identically in
  both worlds, or the diagnostics we depend on become conditional on hardware.

## Pass condition

1. On a VBE machine, the banner, step counter and console are legible at 1024×768×24.
   **Met:** the capture in `logs/m27.ppm` shows the banner, the step counter reading 16, and the
   whole panic dump drawn by the kernel. (The spec said 32 bpp; the mode information block said
   24, and the hardware is the authority.)
2. `evt id=boot.video mode=fb width= pitch= bpp= set=` fires, and on a machine without VBE the
   same record fires with `mode=vga`, `set=0` and the text console still works.
   **Met both ways:** `-vga std` gives `mode=fb ... set=1`; `-vga none` gives
   `video: no linear framebuffer - VGA text only`, `mode=vga ... set=0`, and the suite still
   grades PASS. The fallback is a branch that has been run, not a hope.
3. `test.bat` still passes: the screen is a display, not a channel the harness depends on.
   **Met, with three changes named rather than waved through:** the `video:` line and the
   `boot.video` record gained `set=` (by design; `verify.py` requires the field); the panic `eip`
   moved because code was added (nothing pins it); and `evt id=log.flush`'s checksum changed
   because that checksum covers the *console text*, and one of its lines changed. Every store,
   virtio, ahci and block hash is identical, and the full diff between the log before this step and
   after it is those three lines.
4. Panic output renders on the framebuffer, and the step counter survives scrolling there as it
   does in text mode. **Met:** the capture was taken after the console had scrolled through far more
   than a screen of output, and the counter still reads 16 in the top-right corner.

## Order of work

1. `stage1`: VBE mode query and set, fields into `boot_info`, and a marker if it fails. **Done** -
   `4F00h`/`4F01h` in step 1, `4F02h` with `0x4118` (linear, no clear) in step 2; `boot_info +36`
   says whether the switch succeeded, and it stays 0 if the firmware refuses.
2. Font table; blitter; `con_putc` split with the VGA path kept intact. **Done** - see
   `kernel/font8x16.c`, the `fb_*` driver and `con_putc` in `kernel/kernel.c`.
3. Move banner, step counter and panic rendering onto `con_putc`. **Done** - the banner and step
   counter go through `con_text_at`/`con_step`; the panic dump needed no change at all, because it
   already wrote through `print` → `serial_putc` → `con_putc`.
4. Record `video.mode`; extend `verify.py`'s registry. **Done** - `boot.video` gained `set=`, and
   `verify.py` requires it.
5. Screenshot both paths in QEMU (`-vga std` gives VBE) and compare with the text-mode capture.
   **Done** - commands below.

## How to see it, and how to see the other path

```
rem the framebuffer, captured mid-panic
(sleep 5; echo "screendump logs/m27.ppm"; sleep 1; echo quit) | \
  qemu-system-x86_64 -drive format=raw,if=floppy,file=images/anvil.img \
    -drive file=images/testdisk.img,format=raw,if=virtio -snapshot -nic none \
    -display none -serial file:logs/m27screen.log -m 256 -no-reboot -monitor stdio

rem the fallback: no VGA device at all, so the firmware has no mode to give
test.sh   # then edit the QEMU line to add -vga none, or run it by hand
```

The serial log is the evidence either way: `video: fb ... set=1` or
`video: no linear framebuffer - VGA text only`. The screen is a courtesy; the log is the record.

## The font is serviceable, not good - and that is recorded, not hidden

The 8x16 table is a 14-pixel TrueType face thresholded into an 8x16 cell. It is legible at 1024x768
and every glyph is distinct, but it is not a font *designed* on an 8x16 grid: strokes are a single
pixel, diagonals are thin, and the x-height is small for a console. The original VGA fonts look
better for the same cell size because someone drew them for it.

Two honest routes out, in `BACKLOG.md` as M27b: design the 8x16 bitmaps ourselves (no licence
question, a lot of careful drawing), or render from a font file that ships with the recipe. Neither
is done, and neither blocks anything else.

## The licensing boundary this milestone sits on

Decision 21 (owner, 2026-12-24): **the human interface is an add-on with its own licence.** The
kernel keeps MIT and contains only what the hardware needs.

That puts M27 squarely on the kernel side, and limits it: the probe, the blitter, and a text
console for the **banner, the step counter and the panic dump** - diagnostics, which must work on
any machine whether or not anyone bought anything. The moment this milestone starts laying out
panels, drawing chrome, or handling a pointer, it has crossed into the add-on, and the add-on has
its own licence and its own source.

The interface between the two is therefore **part of this milestone's design, not a detail**: a
narrow surface for "put these characters at this cell" and "give me a key" is something the
add-on can call, and nothing more. A kernel that grew a plugin API by accident would make the
licence question unanswerable later - and an add-on that copied kernel code would not be separate
at all, however it was labelled.

## What this deliberately is not

- **Not a GUI.** One font, one colour, no windowing, no mouse. The point is a framebuffer that
  works everywhere, not a desktop.
- **Not a GPU driver.** No acceleration, no modesetting after boot, no EDID.
- **Not a replacement for serial.** The harness still reads COM1; the screen remains a courtesy
  to humans.

## What this proves, and does not

**Proves:** the kernel can put pixels on any machine with a VGA BIOS without writing a single
driver, and the diagnostics survive the change of medium. It also proves the reverse, which matters
more: the kernel, the store and the record are complete and correct with no screen at all.

**Does not prove:** anything about output on a machine with no VBE, a UEFI-only machine, or a
display that needs a native driver. Those stay parked, and the VGA text path stays as the floor.

**And it does not make the screen required.** If everything in this milestone were deleted tomorrow,
BICKIRON would still boot, store, record and verify - `AOS_SCREEN=0` is the standing proof of that, and
it is run with the suite rather than remembered.
