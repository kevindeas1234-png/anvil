# The interface contract — AI base, human plugin, gated access

**Status:** specification. Nothing implemented.
**Depends on:** M20 (records), M21 (capability table). Feeds M27 (display), M28 (input), M30 (storage).

## The objective, in one paragraph

BICKIRON's base is an agent controlling bare components: drivers, memory, storage, no human policy compiled
in. A **human interface is a plugin** — something the kernel serves, not part of it — so the base can boot
headless and still be *usable* when a person attaches one. Access to that plugin is **capability-gated**,
not trusted by default. All of it travels on the USB stick: one image, drivers probing at boot, the plugin
linked in.

That paragraph is the thing not to lose track of. If a decision here conflicts with it, the decision is
wrong.

**It is enforced now, not merely specified** (Decision 24, M27). "The base can boot headless" is a
property of the code in `kernel.c`, and it is checked the way this project checks things: the
framebuffer is written to and read back before it is adopted; an exception raised inside a drawing
primitive kills the screen so the record survives; and `AOS_SCREEN=0` builds an image that never draws
a pixel, with the suite run both ways and every device and store hash compared. A plugin that is
required would not be a plugin.

## What the kernel guarantees, and what it refuses

**Guarantees a plugin:**

- a defined entry point, called once at boot, with no privileges implied by being present
- the services it was *granted*, and nothing else
- a recorded answer for every request — granted, refused, or unavailable
- that its output cannot corrupt kernel state: no pointers into kernel structures, no DMA addresses,
  no port access

**Refuses a plugin:**

- raw port I/O, MMIO, or interrupt vectors — those belong to drivers
- direct calls into `store.c`, `virtio.c`, `kernel.c` internals
- any capability not present in its grant, at any time, including late in a session
- "temporary" or implied permissions: a capability is an entry in a table or it does not exist

## The capability list (v0)

| Capability | Grants | Notes |
|---|---|---|
| `console.write` | append text to the console the plugin owns | never the kernel's panic path |
| `input.read` | read keystrokes routed to the plugin | empty buffer is not an error |
| `storage.read` | read records by index, within a declared range | |
| `storage.write` | write records, within a declared range | refused unless explicitly granted |
| `time.now` | monotonic ticks | |

A capability is a **number plus a bound** — `storage.write` to records 0–4091 is a different grant from
`storage.write` to the whole device, and the kernel enforces the bound, not the plugin's good manners.

## What "secure access" means here, and what it does not

It means **enforcement and a record**:

- the grant table is fixed before the plugin runs, and is not settable by the plugin
- every request is checked; every refusal is recorded as an event (`evt id=cap.deny`)
- the human attaching an interface is not thereby trusted with the machine

It does **not** mean encryption, authentication over a wire, or a threat model against a hostile human at
the console. Those are separate milestones and none of them can be claimed from a capability table. Saying
otherwise is the overclaim this project exists to avoid.

## How it is delivered — now, and later, without changing the contract

**Until M31:** the plugin is a linked module with one exported entry,

```
void plugin_main(const kernel_services *svc);
```

`kernel_services` contains only the granted capability handles. The kernel calls it once, after drivers
have probed. Headless default: with no plugin granted `console.write`, the kernel prints to serial and VGA
and never asks for input. This is the fallback, not the destination.

**From M31 (the destination):** the plugin is a **file on the stick** — `PLUGIN.BIN` on the FAT32 volume —
read by a **read-only FAT32 driver** and jumped into. No linker, no filesystem write, no allocation: read
the file's clusters into memory, verify its hash against the manifest, and call the same `plugin_main`.

Read-only on purpose. FAT **writes** (allocation, directory rewrites, torn updates) are where filesystems
damage themselves, and they buy nothing yet: the log already goes to a **raw** area at LBA 32768. Reading
files is easy; writing them is a different milestone with a different risk profile.

The entry point, the services struct and the grant table stay identical across all three stages, so a
plugin written today is the plugin that loads tomorrow.

## Where it sits on the stick

```
LBA 0            boot sector
LBA 2048         kernel and drivers
LBA 32768        the log area (M24, raw sectors)
FAT32 volume     PLUGIN.BIN, driver bundles, configuration — read-only from BICKIRON
```

One image on purpose: there is no filesystem to put a second one in, and the contract is what has to
survive the change, not the packaging.

## Pass condition

1. A plugin granted only `console.write` can print, and **fails loudly** if it tries `storage.write`.
2. A refusal is recorded as an event, with the capability named.
3. With no plugin granted any capability, the kernel still boots, still records, and never blocks on input.
4. The same plugin source links into the image and — later — loads from storage, with no change to either.

## What this deliberately is not

- **Not a userspace.** There is no isolation, no address space, no privilege ring. A plugin runs in ring 0
  and a bug in it is a kernel bug. That is a limitation to state, not a design to admire.
- **Not a security boundary against the human.** An interface on the machine's own console cannot be
  protected from someone holding the machine. The gate is for *software* — drivers, plugins, and later an
  agent — not for people.
- **Not a GUI toolkit.** Text, a cursor, and keystrokes.

## The one sentence to keep

**The agent owns the machine; a person attaches an interface; the kernel decides what that interface may do,
and writes down every refusal.**
