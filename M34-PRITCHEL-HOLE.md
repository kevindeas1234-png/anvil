# M34 — the pritchel hole: how a human interface attaches to BICKIRON

**Status:** specification, not built. **Route A was chosen by the owner on 2026-12-24 (Decision 32):** a
loader and an ABI, so a program that is not the kernel can run on BICKIRON and draw through a
documented surface. Routes B and C stay in this file because the reasoning behind rejecting them is part
of the decision, not noise to be tidied away.

*(The original line read: "A design fork is open and needs the owner — three routes, costed below.")* **A design fork is open and needs the owner** — three routes,
costed below. Everything else in this file is settled.
**Depends on:** M27 (screen), M28 (keyboard), the record (the serial log).
**Decisions in force:** 21 (the interface is a separately licensed add-on), 23 (there is no second
human interface), 24 (the screen is not a dependency), 29 (BICKIRON 1.0).

## The question this answers

Today there are two consoles and neither is *on* BICKIRON:

* the **kernel's own console** — characters, a prompt, `help`/`mem`/`heap`/`ticks`, on the machine's
  own screen (M27/M28). Diagnostics, not a desktop.
* **Pritchel** — the panel console, 1,029 lines of Python and Tk, running on **Debian beside**
  BICKIRON, drawing on X. It shows the node's state, speaks answers aloud, runs the hand-work buttons.

So "the desktop" exists, and it is not BICKIRON's. What would it take for a person's interface to attach
to the kernel itself, without the kernel growing one by accident and without the licence boundary
(Decision 21) dissolving?

## What the kernel can already offer an interface

| capability | state |
|---|---|
| put a glyph at a cell, in any colour slot, on a real screen | **exists** — `fb_glyph`, 8x16, 24bpp, pixel scrolling |
| know a key was pressed, and which | **exists** — IRQ1 ring, scancode set 1, shift/caps |
| say what the machine is doing, machine-readably | **exists** — the event records on the serial log |
| run a program that is not the kernel | **does not exist** |
| protect the kernel from that program | **does not exist** |

The last two are the whole problem, and they are the reason this milestone is a fork rather than a task.

## The fork

### Route A — a loader and an ABI

Load a compiled program from the medium, give it memory, protect the kernel from it, and expose the
calls above as a documented surface.

* **What it buys:** a real userspace, and a desktop that can be developed without touching the kernel
  again. It is also the honest foundation for anything else that will ever run on this machine.
* **What it costs:** ELF loading, a memory model, a syscall/section mechanism, and a fault story.
  That is not a weekend; it is the next three milestones, and each one has to be verified as carefully
  as the store was.
* **What it breaks:** nothing, if done properly. This is the route with no compromises, and no free lunch.

### Route B — Pritchel boot-loaded, not linked

Compile the interface as its own image, load it from the medium at boot, hand it a framebuffer and a
key queue, let it draw. It is a *component*, separately licensed, loaded rather than linked, so the
kernel image stays MIT and stays small.

* **What it buys:** a human interface on BICKIRON itself, in the smallest number of new concepts.
* **What it costs:** the interface must be **rewritten in C or Zig** — Tk cannot come along, and no
  part of Python can. The panels would be redrawn by hand.
* **What it breaks:** Decision 23's "ported, not rewritten". That promise was about not having *two
  interfaces*; a reimplementation in another language is still one interface, one behaviour, one set of
  panels — but it is new code, and pretending otherwise would be exactly the kind of claim this project
  refuses to make.

### Route C — the interface stays off the metal, and the hole is a protocol

Do not run anything on BICKIRON. Document the surface it *already* offers — the event records and the
serial line — as the pritchel hole, and let Pritchel (Python, wherever it runs) be the only interface.
BICKIRON boots headless, records everything, and answers a person who attaches a console.

* **What it buys:** almost free; it is nearly what exists today, with the protocol written down and
  versioned instead of being "whatever the log says". It matches `INTERFACE.md`'s own words: *"a human
  interface is a plugin — something the kernel serves, not part of it — so the base can boot headless
  and still be usable when a person attaches one."*
* **What it costs:** the machine's own screen never shows the panels. A person at the metal gets the
  kernel console, not the desktop, until something else runs there.
* **What it breaks:** nothing.

## What I recommend

**Route C now, Route A next, Route B only if A stalls.**

* **C** is a week of writing, not building: it makes the existing records a documented, versioned
  interface, and it is the honest description of what already works. It also gives Route A something to
  be compatible *with*.
* **A** is the real answer to "a desktop on BICKIRON", and it is the only one that does not eventually
  have to be thrown away. Its first slice can be small: load one image, run it, let it print through the
  pritchel hole, verify it cannot touch the store.
* **B** is the shortcut that looks cheapest and costs the most later — it puts interface code inside the
  machine's boot path, which is the shape of every fault in `SYMPTOMS.md` that involved the screen.

## Route A, in slices

A is three milestones of work, so it is sliced. Each slice stands alone, is verifiable, and leaves the
machine worth having even if the next one never happens.

### A1 — load one image and call it

Reserve an LBA range on the boot medium for a separate program (the way the kernel is loaded today - no
filesystem needed yet), load it, jump to it in ring 0, and have it make **one** documented call:
`panel_cell(x, y, ch, attr)`. It draws a line and returns.

* **Pass:** an image that is not the kernel draws one line at 1024x768, returns cleanly, and the kernel
  carries on to its shell. The suite passes with *and* without the image present (Decision 24).
* **Why first:** it proves the whole shape - separation on the medium, a load, a call, a return - before
  any of the hard parts.

### A2 — a fault inside it must not cost the machine

Give the loaded program its own page tables (or at least a bounded region and a fault handler that
returns to the kernel), so a wild store in interface code is a **stopped program**, not a dead machine.

* **Pass:** a deliberately faulty image loads, faults, and the machine prints the reason, unloads it, and
  reaches its own shell - the same injection discipline as `AOS_SCREEN_FAULT`.

### A3 — the ABI itself

The five calls in the table below (`panel_cell`, `panel_clear`, `panel_cursor`, `key_next`,
`record_poll`), documented and **versioned** like the store format, with a written list of what a program
may assume.

* **Pass:** a program written against the document alone - no kernel source read - draws text, reads a
  key and reads the records. Anything it needed that is not in the document is a finding.

### A4 — Pritchel's first panel, on BICKIRON

The add-on's first panel, drawn through the ABI. **Not Tk** - Tk cannot come, so the panels are redrawn:
one interface, one behaviour, new code underneath (Decision 23 tested, not quoted).

* **Pass:** the node's own screen shows one live panel drawn by a separately licensed program running on
  the kernel, with the kernel still able to boot without it.

### What A needs that does not exist yet

* a **memory story** - paging is one flat identity map today; A2 is where that changes
* a **program header** on the medium (name, load address, size, ABI version, checksum) - the store
  already does this for records, so the pattern is established
* an **ABI version identifier**, separate from the project version and the store format: three numbers,
  each counting a different thing, is Decision 29 applied forward

## The surface itself, whichever route

A short list is the point of the milestone. Nothing else is promised:

| call | what it means |
|---|---|
| `panel_cell(x, y, ch, attr)` | put one character at one cell, in one of a small number of colour slots |
| `panel_clear(attr)` | fill the console region, leaving the header rows alone |
| `panel_cursor(x, y)` | where the machine is typing |
| `key_next(timeout_ms)` | the next key, or "nothing" — never blocks forever |
| `record_poll()` | the machine's own records, in order, so an interface shows what happened rather than inventing it |

And what an interface may **not** have: no port I/O, no MMIO, no direct store access, no interrupt
vectors, no writable view of kernel memory. Those belong to drivers and to the kernel, and an interface
that needs them is a driver.

## Pass condition

1. A program that is not the kernel draws the four panels at 1024x768 and reads a key, through the
   documented calls only.
2. It links against no kernel source file, and the licence header on it is not MIT.
3. The kernel boots and the full suite passes with the interface **absent** — Decision 24, unchanged.
4. With the interface present but broken (a fault in its draw, or a missing image), the machine still
   boots, records, and reaches its own console.
5. Every call it used is in this document; anything it needed that is not documented is a finding.

## Order of work

1. Write the protocol for Route C down (`evt` records + the console region), version it, and have the
   existing console consume it by document rather than by custom. **No new code in the kernel.**
2. Decide Route A's first slice: one image loaded from the medium, one call, one key, verified.
3. Only then: a loader, memory protection, and the rest.

## What this is not

* **Not a GUI toolkit.** No windows, no widgets, no mouse, no compositor. Four panels of text.
* **Not a second interface.** One set of panels, one behaviour, one record — Decision 23.
* **Not a way to put interface code in the kernel.** The kernel serves; it does not host.

## What this proves, and does not

**Proves:** a person's interface can attach to BICKIRON without the kernel growing one, and the
boundary between MIT kernel and separately licensed interface is a real, documented line rather than a
good intention.

**Does not prove:** that anything graphical will ever live on this machine. If Route A is never taken,
"the desktop" stays what it is today: a very good console *beside* a very small kernel — which is
honest, and is not the same thing as a desktop *on* it.
