# M32 — the machine watches its own drives

**Status:** specification. Phase A can be built now. Phase B is blocked on M30 (AHCI).
**Depends on:** M20 (event records), M29 (journal), M31 (FAT32 read) for Phase A; M30 (AHCI) for Phase B.
**Sandbox:** unchanged.

## The question this answers

A disk fails in two ways. The slow way announces itself weeks in advance — sectors stop being
readable, the drive remaps them, the count climbs. The fast way has no warning at all: a controller
dies, a head touches a platter, and the machine is gone mid-write. BICKIRON can do nothing about the
second. What it can do about the first is *notice*, and say so early enough for a human or an agent
to move data while moving is still possible.

A warning is only worth having if it is *specific*. "A disk may be failing" is noise and trains
people to ignore it. "sda / serial Z6ENHZC2 / role ANVIL-DATA — attribute 197 went 0 → 12 in 36
hours" is information. The whole job is producing the second and never the first.

## Division of labour — this is the design, not a detail

**The kernel records. The AI concludes.**

The kernel samples the drive and writes honest, verifiable records. It does not decide that a drive
is dying, because a heuristic hidden inside a kernel is a rule nobody can read, audit or argue with
— and the charter of this project is that claims must be checkable. Thresholds, trends and verdicts
belong to the agent, in user space, where every one of its actions is already logged by the kernel's
own execve hook.

## Phase A — know the history without touching the drive

The health record is a file. The host records it; AOS reads it through M31's read-only FAT32 reader,
verifies the chain, and treats a broken chain as an event in its own right.

Format: one sample per line, append-only, hash-chained like the M29 journal.

```
disk.sample seq=41 serial=Z6ENHZC2 role=ANVIL-DATA at=2026-12-22T15:10:00Z
  attr5=0 attr187=0 attr188=0 attr197=0 attr198=0 attr10=0 attr194=34 attr199=0
  smart=passed prev=0x1a2b3c4d hash=0x5e6f7a8b
```

Anything the reader cannot verify is reported as unverifiable rather than believed. **Absence is an
error, never a blank** — the same rule as `verify.py` and the M29 journal.

What this buys, with no new driver: BICKIRON can answer "how has this machine's storage behaved?" — a
question that today only the operating system underneath it can answer.

## Phase B — take the samples from the metal (M30)

Through AHCI, four ATA commands are enough:

| Command | Purpose |
|---|---|
| `IDENTIFY DEVICE` (0xEC) | model, serial, firmware, rotation, nominal capacity |
| `SMART READ DATA` (0xB0, feature 0xD0) | the 512-byte attribute table |
| `SMART RETURN STATUS` (0xB0, feature 0xDA) | the drive's own pass/fail opinion |
| `EXECUTE OFF-LINE IMMEDIATE` (0xD4, feature 0x00) | a short self-test, bounded and abortable |

Constraints that will shape the code: one command at a time per port, the task-file dance, a 30 s
ceiling with a defined timeout path, and no SMART call anywhere on the boot path. A machine that
refuses to boot because a disk declined to answer a health question has made itself less reliable,
not more.

## What predicts failure, and what does not

Stored as raw values **and** whatever normalisation the vendor implies. Never compared across models.

| Attribute | Meaning | Read it as |
|---|---|---|
| 5 | reallocated sectors | **rate of change**, not the count. A stable 32,000 can run for years; 8 → 22 in a week is dying |
| 197 / 198 | pending / uncorrectable | the closest thing to an early warning of data loss |
| 187 | reported uncorrectable | data has already been lost — a floor, not a forecast |
| 10 | spin retry | mechanical; terminal |
| 194 / 190 | temperature | accelerated wear; cheap to fix |
| 199 | UDMA CRC | **the cable**, almost always — not the disk |
| 188 | command timeout | controller, cable or power |
| NVMe | percentage used, available spare, media errors | different physics, different metrics |

Rules that follow:

- A rising **199** or **188** is a cable or connector finding, and must say so. Reporting it as disk
  failure is how a $6 cable becomes a $200 drive and a false lesson.
- A single sample proves nothing. **Two samples are a fact, one sample is an opinion** — rates over
  at least a day, and no alert from a single reading.
- Absolute counts never alert on their own. Only change does.
- **SMART is not a crystal ball.** Drives die with clean attributes every day. Prediction buys time;
  it never replaces a second copy. The alert text must never imply certainty.

## The alert

An alert is an event with a fixed shape, so that nothing downstream has to interpret prose:

```
disk.alert seq=47 serial=W3T3PKP0 role=BICKIRON-SCRATCH severity=watch
  reason=attr5_growth attr5=32280 delta=+14 window=36h
  advice="expected on this disk: it is the declared sacrificial target"
```

Rules the alert must obey:

1. **Serial and role, always.** Never "a disk". A human acting on an alert must be able to put a hand
   on the right piece of metal, and the serial is what is printed on it.
2. **The evidence travels with the claim** — the numbers, the window, the attribute.
3. **Severity is derived from rate**, and `watch` is a different word from `failing` on purpose.
4. **It goes three places**: the journal (the machine's memory), the agent (so it can act), and a
   human-facing channel (the plugin in INTERFACE.md). Nothing relies on someone happening to read a
   log.

## Acceptance

- **Ground truth exists.** node-0001 holds a genuinely failing disk (serial `W3T3PKP0`, attribute 5
  at 32,280, `FAILING_NOW`) and a healthy one (`Z6ENHZC2`). The logic is tested against a real
  decaying drive rather than a mock, and against a healthy drive that must stay silent.
- A sample chain with one line removed is reported as broken, not as a shorter history.
- An alert without a serial is a test failure.
- A healthy disk with an odd single reading produces no alert.
- `199` growth is reported as a cable finding, not a disk failure.

## Never

- Never block the boot path on a health check.
- Never claim certainty, and never word an alert as a prediction of failure.
- Never alert on an absolute count with no history behind it.
- Never compare raw attribute values between different models.
- Never write to a disk in order to test it — reading is enough, and on a dying drive every write
  risks the data that is still readable.

## Where the prototype lives

node-0001, built 22 Dec 2026, ahead of this spec: an hourly sampler writing per-serial CSVs to
`ANVIL-DATA/health/`, a reporter that speaks in rates, and a `drive_health` tool on the resident
agent. That implementation is the reference behaviour this milestone internalises — and the reason
the first week of real history will already exist by the time Phase B can be written.
