# M35 — the bench: how the resident AI grows, and how we know it did

**Status:** specification, not built. Written 2026-12-24 because the owner asked the question the
project exists to answer: *"How is it ever going to grow with knowledge if it only knows its own
machine? I was hoping it would be able to examine and test and grow with what it learns."*
**Depends on:** the lessons store (`anvil-lessons`, hash-chained), the capability table (M21, partly),
the instruments (`anvil-*`), the QEMU guest (the suite), the evaluation rubric (`EVAL.md`, v4).
**Decisions in force:** 21 (interface is an add-on), 24 (the screen is not a dependency),
29 (versioning), 31 (knowledge lives in records, not weights).

## The question this answers

An 8B model's weights cannot grow. So where does an AI's knowledge live, and how do we know it is
getting better rather than merely busier?

**Answer: in records, attached to evidence, scored against tasks.** Not in the model, and not in a
feeling that it seems cleverer.

## The three layers, and only one of them grows

| layer | what it holds | grows? |
|---|---|---|
| **weights** | language and reasoning technique - the ceiling on how well it thinks | no. Fixed until a model is swapped, and the swap is a separate decision |
| **records** | experiments, measurements, lessons - append-only and hash-chained | **yes, forever** |
| **instruments** | what it can observe: this machine, the guest, an allowlisted fetch, a sacrificial disk | yes, with a human grant each time |

That division is the design. It means: improve the *information* freely, improve *thinking* only by
changing model, and never confuse the two. A lesson belongs to the machine, not to the model, so
swapping the model keeps everything learned.

## The loop

    question  ->  hypothesis  ->  bounded test  ->  measurement  ->  lesson

and the lesson is the artefact. One lesson, one claim:

| field | why |
|---|---|
| `claim` | one sentence, specific enough to be wrong |
| `evidence` | the commands run, their output, and any hashes - so it can be re-run by a stranger |
| `falsifier` | **what observation would prove this wrong**. No falsifier, no lesson |
| `scope` | this machine / every x86 board / every legacy virtio device / this kernel |
| `confidence` | `measured` (has evidence) - `inferred` (reasoned, no test) - `anecdote` (seen once) |
| `model` | which model drew it, because a 4B and a 27B will draw different lessons |
| `date`, `seq`, `prev_hash` | the existing chain: a lesson cannot be edited after the fact |
| `retired` | lessons that never predicted anything are retired, not kept |

`scope` is the field that makes growth compound: *"legacy virtio QueueNum is read-only"* is not a fact
about node-0001, it is a fact about the world - and it was learned **on** node-0001.

## The four components

### 1. The bench

A bounded place to test, with the limits enforced by the harness rather than promised by the prompt:

* **the guest** - QEMU with `-snapshot`, no NIC. The default bench, and the only one with no physical
  consequences: a kernel that panics there costs nothing.
* **read-only probes of the host** - `inspect_hardware`, `read_health`, `anvil-where`. Measure, change
  nothing.
* **the sacrificial disk** - one named serial, declared disposable, every write logged. A hard limit:
  any other device is refused by the block layer.
* **allowlisted fetch** - https to `/etc/anvil/fetch-allow.txt`, content logged. Reading, not crawling.

Every experiment declares: what it will touch, how long it may take, what would make it stop. A test
that exceeds its declared bound is a **failed test**, not a longer one.

### 2. The notebook

`anvil-lessons` already exists and is hash-chained and append-only. It gains: `evidence`, `falsifier`,
`scope`, `confidence`, `model`, `retired` - and **search**. Today it is read as "the last four", which
means knowledge does not compound: the fifth-oldest lesson is invisible to every later question.

### 3. The score

The number the owner asked for - *"a quantifiable improvement table, like a carrot in front of the
donkey"*. A fixed task set (the rubric, 13 questions, v4, plus operational tasks the owner actually
asks at the console), scored before and after a batch of lessons. A lesson that does not move the
score, or moves it down, is a finding about the lesson.

The table lives in `BENCH.md`, one row per experiment: date, hypothesis, what was measured, lesson,
score before/after, and whether the lesson has since been used by a later task.

### 4. The review

* **nightly**: a small queue of experiments (3-5), not an open-ended shift. Each writes a lesson or a
  "no conclusion" - and "no conclusion" is a legitimate, recorded result.
* **weekly**: retirement. A lesson whose `falsifier` never fired and which no later task used is
  retired. An accumulating pile nobody uses is not knowledge, it is sediment.

## Rules, because this is the part that goes wrong

1. **Every experiment is logged before it runs**, with its bound. An unlogged test is not evidence.
2. **Nothing counts as learned until it is measured.** "I think it works now" is an anecdote, and
   anecdotes are allowed only if labelled `confidence=anecdote`.
3. **No falsifier, no lesson.** A claim that cannot be wrong teaches nothing.
4. **The agent cannot grant itself an instrument.** New tools come from a human via `request`; the
   capability table is the fence (M21).
5. **A lesson from a single observation is marked as such**, and cannot be cited as settled.
6. **The model is named.** A 4B's lesson and a 27B's lesson are not the same evidence.

## Pass conditions

1. Given a question it cannot answer, the agent forms a hypothesis, runs a **bounded** test in the
   guest, records the measurement, writes a lesson with evidence and a falsifier - and answers the
   question from that lesson.
2. In a **later, separate session**, a related question it was never told about retrieves that lesson
   by search and uses it. (Today: impossible. Knowledge does not compound.)
3. `BENCH.md` shows a score before and after, with at least one improvement attributable to a named
   lesson, and **no regression** on the existing rubric.
4. A deliberately wrong lesson is written, its falsifier fires on the next test, and the lesson is
   **marked wrong rather than kept** - the check has to be able to lose.
5. A lesson that predicts nothing is retired at the weekly pass, with the reason recorded.

## Order of work

1. **Notebook fields and search** (cheapest, unblocks everything else): add `evidence`, `falsifier`,
   `scope`, `confidence`, `model`, `retired`; make lessons retrievable by text, not just by recency.
   *Nothing else works until retrieval does.*
2. **The bench runner**: declare, bound, run, measure, record. Guest first; the host stays read-only.
3. **The score harness**: rubric + the owner's real questions, before/after, written to `BENCH.md`.
4. **The nightly queue**: 3-5 bounded experiments, each ending in a lesson or a recorded "no conclusion".
5. **Retirement**: the weekly pass, and the number of live lessons that have never predicted anything.

## What this deliberately is not

* **Not fine-tuning.** Weights do not move. If they ever do, that is a separate decision with its own
  evidence.
* **Not self-modification.** The agent does not edit the kernel. It tests the kernel, records what it
  learned, and a human ships the change.
* **Not unbounded autonomy.** 3-5 experiments a night, each with a declared bound, is the opposite of
  an agent loose on a machine.
* **Not a crawler.** Reading is narrow, allowlisted, and logged with content.

## What this proves, and does not

**Proves:** knowledge can accumulate in a form that outlives the model, is checkable by a stranger, and
is scored against the tasks the owner actually asks - and that the machine can learn something true
about the *world* while testing itself.

**Does not prove:** that reasoning improves. That is the model, and swapping it is a decision with a
price. What improves here is what the model *knows* and what it is *allowed to look at* - which is the
half of intelligence this machine can build.
