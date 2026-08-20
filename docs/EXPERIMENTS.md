# Experiments

Module 022 — `aqrp.experiments`. The recording layer above everything that computes.

> **Module 022 records research; it does not perform research.**

It answers one question:

> **What was done, by whom, from what, under which configuration — and is the record
> still what it said it was?**

It runs no backtest, measures no metric, perturbs no result, proposes no candidate,
searches no space, fits no model and ranks nothing. It imports none of the modules
whose work it records: every result arrives as a canonical payload the caller
produced, so there is nothing in this package to call. The separation is declared in
`architecture.yaml` under `boundaries:`, machine-checked as a `boundary` violation,
and recorded in
[ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md).

---

## Contents

* [Where it sits](#where-it-sits)
* [Purpose, and what recording is not](#purpose-and-what-recording-is-not)
* [Identity](#identity)
* [The experiment specification](#the-experiment-specification)
* [The run lifecycle](#the-run-lifecycle)
* [Artefacts](#artefacts)
* [The research record](#the-research-record)
* [Lineage](#lineage)
* [Reproducibility](#reproducibility)
* [Comparison](#comparison)
* [Research notes](#research-notes)
* [Tags and metadata](#tags-and-metadata)
* [Retrieval](#retrieval)
* [Storage](#storage)
* [Serialisation](#serialisation)
* [Integrity verification](#integrity-verification)
* [Caching](#caching)
* [The ports protocol](#the-ports-protocol)
* [CLI](#cli)
* [Limitations](#limitations)
* [See also](#see-also)

---

## Where it sits

```text
DATASET (017) → VALIDATION (018) → STRATEGY (016) → BACKTEST (013/014/015)
                                                              ↓
                                                  PERFORMANCE (019)
                                                              ↓
                                                  ROBUSTNESS (020)
                                                              ↓
                                                  OPTIMISATION (021)
                                                              ↓
   ┌──────────────────────────────────────────────────────────┘
   │  describe() → canonical payload
   ↓
EXPERIMENT RECORDS (022)  ──→  ML (023), ORCHESTRATION (024), KNOWLEDGE (025) …
```

The arrow into Module 022 carries **data, not objects**. Modules 013–021 produce
results; a caller calls `describe()` on one and hands the mapping over. Module 022
may import `core`, `utils`, `domain`, `config`, `observability` and `ports`, and
nothing else.

That boundary points **downward as well as upward**, which no other research
boundary in the platform does. Modules 019, 020 and 021 are each permitted the
evaluation layers beneath them because reading completed evidence is their job.
This module is forbidden them because it never reads evidence at all — and because
a recorder that can invoke a search can decide which searches exist, at which point
a study the archive proposed is indistinguishable in every artefact from one a
person planned.

---

## Purpose, and what recording is not

**What it is.** A content-addressed, append-only archive of research: what was
asked, what was configured, what ran, what came out, what went wrong, what people
wrote about it, and what descended from what.

**What it is not.**

| Not this | Why | Where it lives |
| --- | --- | --- |
| Strategy generation or search | The archive must not choose what gets recorded | Modules 016, 021 |
| Optimisation, parameter sweeps | A recorder that can search can select | Module 021 |
| Ranking, scoring, "best" | An ordering over the archive is a selection with no trial count | Nowhere; a person decides and signs a note |
| Machine learning | A fitted model is a research artefact, not a recording mechanism | Module 023 |
| Re-execution of a recorded run | Re-running means invoking the engine, costs, portfolio and possibly a search | Module 024 |
| Autonomous research loops | The witness does not participate | Modules 024–027 |
| Semantic or similarity search | Relevance ranking is ranking | Nowhere in this module |

---

## Identity

Every identifier is a digest of the thing it names. **No clock, no random token, no
process identifier, no machine address.** Identical inputs produce identical
identifiers on any machine, in any year — which is what makes *"have we already run
this?"* a lookup rather than a search.

| Register | Prefix | Derived from |
| --- | --- | --- |
| `ExperimentId` | `xp-` | The objective and the hypothesis, and nothing else |
| `ExperimentVersion` | `xv-` | The question, every configuration section, the seed, the code and environment fingerprints, the input artefacts, the revision, the version superseded |
| `RunId` | `rn-` | The experiment version, the declared attempt ordinal, the input artefacts |
| `ArtifactId` | `af-` | Type, schema version, content digest, producer module and version, parents |
| `RecordId` | `rc-` | The experiment, the version, the run, the entry's content digest, the version ordinal |
| `NoteId` | `nt-` | Type, subject, body, author, sequence |

Two grains for an experiment, on purpose. The **question** is coarse: every run and
every parameter set exploring one objective shares its `xp-`, so *"what have we
tried on this?"* is one lookup. The **version** is exact: change any configuration
and you get a new `xv-`, never an edited one.

**The attempt ordinal is declared, not counted.** Two executions of an identical
specification are distinguished by it and by nothing else. A caller who re-runs the
same script gets the *same* `rn-` back and can see the work is already recorded; a
caller who wants a second trial writes `attempt=2`. A clock in the identity would
have made every re-run a new trial, and the trial count is what every correction
above this layer consumes.

**Timestamps are recorded everywhere and fingerprinted nowhere.** A reader wants to
know a result is four months old; a lookup must not.

**Tags and free-form metadata are outside every identity.** Labelling an experiment
does not create a second experiment.

---

## The experiment specification

`ExperimentSpec` is the complete statement of a piece of research, and it is a
declaration rather than an instruction — nothing executes it.

```python
from aqrp.experiments import ExperimentSpec

spec = ExperimentSpec(
    objective="does the 20/50 cross survive realistic costs on EURUSD?",
    hypothesis="no - the edge is inside the spread",
    dataset_id="eurusd-m1",
    dataset_version="2026-08-01",
    strategy_id="ma-cross",
    strategy_fingerprint="sf-4c1f",
    parameters={"fast": 20, "slow": 50},
    execution={"cost_model": "spread+commission", "slippage_bp": 0.5},
    portfolio={"sizer": "fixed-fractional", "risk_pct": 1.0},
    statistics={"annualisation": "trading-days"},
    robustness={"protocol": "walk-forward", "folds": 6},
    optimization=search_result.describe(),  # Module 021's output, as data
    seed=20260820,
    code_version=CodeVersion(platform_version="0.4.1", revision="a1b2c3d"),
    environment=EnvironmentFingerprint.capture(dependencies={"numpy": "2.1.0"}),
    tags=("eurusd", "walk-forward"),
)
```

Nine configuration sections (`CONFIGURATION_SECTIONS`) are carried, each as a
canonically serialisable mapping: `dataset`, `validation`, `strategy`,
`parameters`, `execution`, `portfolio`, `statistics`, `robustness`, `optimization`.

**Amending means versioning.** `spec.revise(parameters={"fast": 10})` returns a new
specification with the next revision ordinal and this version in `supersedes`. There
is no method that edits one, because the type is a frozen dataclass.

**Nothing here judges.** No verdict field, no score field, no conclusion field.

---

## The run lifecycle

Seven states, one total transition table, five terminal endings:

```text
CREATED ──→ RUNNING ──→ COMPLETED
   │           ├──────→ FAILED
   │           ├──────→ INVALID
   │           ├──────→ CANCELLED
   │           └──────→ PARTIAL
   ├──────────────────→ CANCELLED
   └──────────────────→ INVALID
```

* **`COMPLETED` is reachable from `RUNNING` and from nowhere else.** Not from
  `FAILED` after a retry, not from `PARTIAL` once the rest arrives. Each of those is
  a *new run* with its own attempt ordinal, and the archive holds both.
* **`INVALID` is not `FAILED`.** A run whose *inputs* were unusable is a different
  fact from a run whose *execution* broke, and a study whose runs were mostly refused
  is a different study from one whose runs mostly crashed.
* **`PARTIAL` is terminal.** Whatever the run produced is recorded, and it is not
  recorded as complete.
* **Every ending but `COMPLETED` requires a reason**, enforced at the transition. An
  unexplained failure in an archive is indistinguishable from a lost result.
* **Every transition is recorded** with its reason, actor and timestamp. A refused
  transition raises `LifecycleTransitionError` and changes nothing.

`RunLifecycle` is immutable: each move returns a new value, so the history is
append-only by construction rather than by discipline.

**A run is recorded before it starts.** `tracker.create_run(spec)` writes the run in
`CREATED` before any work happens, so a run that crashes without completing still
leaves evidence that it was attempted. The absence of that evidence is how silent
survivorship bias enters an archive.

---

## Artefacts

Ten categories (`ArtifactType`): `DATASET_MANIFEST`, `VALIDATION_REPORT`,
`BACKTEST_RESULT`, `PERFORMANCE_RESULT`, `ROBUSTNESS_RESULT`,
`OPTIMIZATION_RESULT`, `CONFIGURATION_SNAPSHOT`, `RESEARCH_NOTE`, `LOG`, `GENERIC`.

Each `ArtifactRecord` carries `artifact_id`, `artifact_type`, `schema_version`,
`content`, `content_digest`, `producer_module`, `producer_version`,
`parent_artifact_ids`, `provenance`, `metadata` and `tags`.

**Identical content is one artefact.** Recording the same result twice under the
same type, schema, producer and parents produces one identifier and one stored
record.

**Content alone is not the identity.** The same table of numbers emitted by a
backtest and by a robustness pass means two different things, so the producer is
inside the identity. Merging them would report one measurement where two were taken.

**Large content stays outside.** An artefact whose real payload is gigabytes is
recorded as a *reference* — a path, a URI, a store key — beside the digest the
producing module computed over the bytes. The registry never opens it.

**An artefact is never edited.** A corrected output is a new artefact whose lineage
names the one it supersedes; the wrong one stays in the archive, which is the only
arrangement in which a reader can see that a correction happened.

---

## The research record

`ResearchRecord` is the self-contained ledger entry: the specification, the run, the
reproducibility envelope, every artefact, every note, the lineage between them, the
named result roles, and the version chain.

Seven roles (`RESULT_ROLES`) let a reader find the performance table without knowing
its identifier: `dataset`, `validation`, `backtest`, `performance`, `robustness`,
`optimization`, `configuration`. A role that was never filled is absent — never a
placeholder standing in for a measurement nobody took.

**Append-only, then frozen.** `finalize()` closes the record; every mutating method
then raises `ImmutableRecordError`. There is no `force` and no `unfreeze`.

**A change is a new version.** `revise()` returns version *n+1* naming the record it
supersedes. The original stays exactly as it was, so a reader can see both what was
recorded and what it was corrected to. Overwriting would leave the two
indistinguishable — which is the failure that makes an archive worthless: not that
it is wrong, but that nobody can tell whether it is.

---

## Lineage

```text
Experiment ──produced──→ Run ──produced──→ BacktestResult
                                                 │ measured
                                                 ↓
                                          PerformanceResult
                                                 │ perturbed
                                                 ↓
                                          RobustnessResult

OptimizationResult ──searched──→ Run / Experiment records
```

Nine derivation reasons (`DerivationReason`): `PRODUCED`, `DERIVED`, `MEASURED`,
`VALIDATED`, `PERTURBED`, `SEARCHED`, `CONFIGURED`, `ANNOTATED`, `SUPERSEDED`.

* **Every edge is recorded by a caller.** Nothing guesses a relationship from a
  timestamp, a name or a shared fingerprint. A guessed edge is indistinguishable
  from a stated one, and an audit that cannot tell them apart is not an audit.
* **Acyclic by construction.** An edge that would close a loop is refused with the
  offending path in the exception. Ancestor and descendant traversal are the two
  operations an audit performs first, and a cycle makes both non-terminating.
* **Deterministic.** Neighbours are visited in identifier order and results are
  returned in identifier order — never insertion order, which depends on what a
  process happened to do first.

`LineageGraph` offers `parents`, `children`, `ancestors`, `descendants`, `path`,
`roots`, `leaves`, `orphans`, `cycle` and `has_cycle`.

---

## Reproducibility

`RunManifest` is the envelope. Eleven **required** components
(`REQUIRED_COMPONENTS`):

```text
dataset_id  dataset_version  strategy_fingerprint  parameters  execution
portfolio   statistics       seed                  code_version
environment dependencies
```

and four **recorded but not required** (`RECORDED_COMPONENTS`): `validation`,
`robustness`, `optimization`, `input_artifacts` — a study with no perturbation
protocol and no search is a perfectly ordinary study.

| Level | Meaning |
| --- | --- |
| `EXACT` | Every required component recorded, including a **pinned** code revision from a **clean** tree |
| `PARTIAL` | Some recorded, some missing — and the missing ones are always named |
| `UNKNOWN` | None recorded. Distinguished from `PARTIAL` because collapsing the two flatters the first |

Two details worth knowing. A **dirty working tree is not pinned**, however precise
the revision hash is, because the hash does not describe what ran. And **seed `0` is
a seed**; `None` is not, and the assessment distinguishes them.

`EXACT` is a claim about the **record**, not about the world. It says the archive
holds every input this module knows how to demand. It does not promise the vendor
still serves identical bars, that the pinned wheels still build, or that the same
floating-point sum comes out on other hardware — `REPRODUCIBILITY_NOTE` says so on
every assessment.

**There is no `reproduce()`.** Re-execution belongs to Module 024.

---

## Comparison

`compare_experiments`, `compare_runs` and `compare_records` return typed
`FieldDifference` values — section, dotted path, kind (`ADDED` / `REMOVED` /
`CHANGED`), and both values — in a fixed, total order.

```text
$ aqrp experiment compare xv-1231de… xv-9f04ab…
xv-1231de… -> xv-9f04ab…
  parameters.fast: 20 -> 10
  parameters.slow: 50 -> 100
```

**It never says which is better.** No score, no ranking, no winner, no `best`, no
`argmax`, and nowhere to put one. A metric difference is printed as a difference, at
the same weight as a difference in the cost model, because two studies run under
different costs produced numbers that are not comparable at all.

The argument is the trial count. An ordering computed over every study the archive
happens to hold is a selection over a candidate set with no recorded size, and the
correction that would make it meaningful is exactly what nothing at this layer can
supply. Module 021 records how many candidates a search tried so that a later layer
can correct for having tried them; a leaderboard assembled here would be a search
nobody counted. `COMPARISON_NOTE` is printed on every comparison.

**Absent is not zero.** A field on one side and missing on the other is `ADDED` or
`REMOVED`, never `CHANGED` against an invented default.

---

## Research notes

Seven kinds (`NoteType`): `HYPOTHESIS`, `OBSERVATION`, `INTERPRETATION`,
`LIMITATION`, `DECISION`, `REJECTION_REASON`, `FOLLOW_UP`.

* **A note is always attached** to an experiment, a run or an artefact. A floating
  observation is not evidence, because nobody can tell what was observed.
* **Notes are versioned, never edited.** `revise()` returns a new note naming the one
  it supersedes.
* **Nothing generates a note.** No conclusion is derived from a metric and no
  interpretation is written from a return series. An archive whose interpretations
  were produced by the same process that produced the numbers records one opinion
  twice and calls it corroboration.

`REJECTION_REASON` is the most valuable kind in the archive: it is the only record of
the lines of enquiry that were closed, and an archive that keeps only what was
pursued cannot be audited for the survivorship bias in what was not.

---

## Tags and metadata

Tags are user- or system-supplied strings. They are outside every identity, and
adding one never creates a new version of anything.

**No tag is ever derived from a financial result.** `check_tags` refuses
`RESERVED_TAGS` outright:

```text
best  worst  winner  loser  profitable  unprofitable  promising  top
champion  successful-strategy
```

A tag written by a person is a claim somebody is accountable for. A tag written by a
rule over a P&L is a decision made by the recording layer — and once one exists it
will be filtered on, which makes the archive a leaderboard, which makes retrieval a
selection step. Anything that describes the *study* rather than its *outcome* is
permitted: `walk-forward`, `eurusd`, `q3-review`, `needs-rerun`. A judgement goes in
a `ResearchNote`, with an author.

---

## Retrieval

```python
tracker.get_experiment(xv)
tracker.get_run(rn)
tracker.get_artifact(af)
tracker.get_record(rc)
tracker.list_experiments(tag=...)
tracker.list_runs(experiment_id=..., state=RunState.FAILED)
tracker.list_artifacts(artifact_type=ArtifactType.OPTIMIZATION_RESULT)
tracker.find_by_id(any_identifier)  # → (RecordKind, record)
tracker.find_by_fingerprint(digest)  # → every register, in a fixed order
tracker.find_by_tag("eurusd")
tracker.lineage()
tracker.ancestors(id)
tracker.descendants(id)
tracker.orphans()
tracker.compare_experiments(a, b)
tracker.verify_record(rc)
tracker.verify()
tracker.latest_version(xp)  # explicit, and never a default
```

**Everything is ordered by identifier**, never by recency. A listing whose order
depended on when things were recorded would put the newest work first, which is a
preference this module does not have.

**No semantic search, no similarity ranking, no recommendation.** `latest_version`
exists and must be asked for by name: a default that quietly returned the newest
would make every caller's result depend on when they ran it.

---

## Storage

`RecordStore` is a protocol with five registers — specifications, runs, artefacts,
notes, ledger entries — plus the lineage graph. Each has a `put`, a `get` and a
`list`. **None has an `update` or a `delete`.**

Two implementations ship:

* **`InMemoryRecordStore`** — the reference. Right for a script, a notebook session
  or a test; wrong for anything that must survive a restart.
* **`FilesystemRecordStore`** — one directory per register, one canonical JSON file
  per record, plus `lineage.json`. Chosen over SQLite because the files are readable
  without this platform installed, they diff and merge so an archive can live in
  version control beside the code, and a partial write damages one record rather
  than a database.

**No external database dependency is introduced.** A SQLite, relational or object
store can satisfy the protocol later. A recording layer that required a server to be
running would stop recording whenever the server was down — and the run that broke
because the archive was unavailable is exactly the run that most needed recording.

Both implementations preserve the two invariants: storing identical content is a
no-op; storing different content under a held identifier raises
`DuplicateRecordError` rather than overwriting.

The one apparent exception is `put_run`, which *replaces*: a run legitimately
advances under one identifier. A store cannot tell a legitimate advance from a
rewrite, so the lifecycle table does — it refuses the moves that would constitute
one, and the transition history inside the run is what makes the advance
append-only.

---

## Serialisation

Every public record supports the same four operations:

| Operation | Meaning |
| --- | --- |
| `to_dict()` | The **canonical** form: exactly the fields needed to rebuild, sorted keys, `schema_version` stamped |
| `from_dict()` | The inverse. `from_dict(x.to_dict()) == x` for every record here |
| `describe()` | The **rendered** form: adds identifiers, fingerprints, computed levels, counts |
| `fingerprint()` | The digest of the substance, excluding occasion — timestamps, actors, tags |

`describe()` is deliberately *not* an input to `from_dict()`. A document containing
both the content and its own digest, fed back in, would let a corrupted pair
reconstruct itself.

**Three things are never serialised:** object identity in any form (no memory
addresses, no `repr` of an unknown object, no pickles), unordered structures (every
mapping is emitted with sorted keys, every set as a sorted list), and runtime-only
state.

A payload that cannot be canonically serialised is **refused where it is supplied**,
by `canonical_payload`. The failure it prevents is subtle: an object JSON cannot
represent would otherwise be rendered by its `repr`, which frequently embeds a
memory address, which would make the identifier depend on where the object happened
to live in RAM. That record would look perfectly normal and would never reproduce.

Documents carry `schema_version` (`RECORD_SCHEMA_VERSION`, currently `1.0.0`) and a
version this build does not know is **refused rather than coerced**.

---

## Integrity verification

`verify_artifact`, `verify_run`, `verify_lineage`, `verify_record` and
`verify_archive` return an `IntegrityReport` listing every `IntegrityIssue` found.
Eleven kinds (`IntegrityIssueKind`):

```text
content_digest_mismatch   identity_mismatch      schema_version_mismatch
missing_parent            missing_dependency     lineage_cycle
orphan_record             invalid_transition     immutability_violation
duplicate_identity        unreadable_record
```

**Nothing is repaired. Ever.** A corrupted research record is reported exactly as it
was found and left exactly as it was found. Silently rewriting research history to
make it self-consistent produces an archive that passes every check and records
something that never happened — strictly worse than an archive with a known corrupt
record, because the second can be investigated.

**Every check returns a report rather than raising**; the first problem found is
rarely the worst one. `strict=True` raises `IntegrityViolationError` *after* the
whole pass has run, with the complete report in its context.

The check that matters most is the transition table: a stored history containing
`failed → completed` is exactly the corruption the table exists to prevent, and a
history assembled by something other than this package — a hand-edited file, a
migration, another implementation of the protocol — can contain it.

---

## Caching

`LookupCache` is bounded (LRU, `DEFAULT_CACHE_ENTRIES = 500`), **not global** — one
is constructed and handed to a tracker, exactly as Modules 017, 019, 020 and 021 do
it — keyed by content identity, and **incapable of altering a record**. It stores
immutable values and returns them unchanged. There is no write-through and no way
for a cached value to reach storage, so a hit and a miss are indistinguishable in
everything except how long they took. No identity, digest or traversal depends on
whether the cache was warm.

---

## The ports protocol

`aqrp.ports.experiments.ExperimentStore` was declared in Module 001. Module 022
**does not implement it**, and does not widen it:

* Its `begin_run` takes a record whose `run_id` the *caller* assigned. Accepting one
  would mean storing a run under an identifier that is not a digest of its content.
* Its status vocabulary, `aqrp.domain.enums.ExperimentStatus`, has no `INVALID` and
  no `PARTIAL`, so a run refused for bad inputs and a run that crashed would arrive
  at one value.

Neither the protocol nor the enumeration is edited — both belong to a completed
module. Instead `aqrp.experiments.bridge` provides a one-way **projection**:
`as_port_record(spec, run)` renders a recorded run as the port's envelope, and
`STATUS_MAP` maps `INVALID → FAILED` and `PARTIAL → ABANDONED`. The property that
matters is readable off the table: `COMPLETED` appears on exactly one row, and its
key is `RunState.COMPLETED`.

---

## CLI

```bash
aqrp experiment create --objective "does the 20/50 cross survive costs?" --seed 7 -p fast=20
```

| Command | Does |
| --- | --- |
| `aqrp experiment create` | Records a specification, prints its `xp-` and `xv-`. Runs nothing |
| `aqrp experiment show XV` | Prints one specification |
| `aqrp experiment list` | Lists specifications, in identifier order |
| `aqrp experiment compare XV XV` | Prints differences. Never a verdict |
| `aqrp run show RN` | Prints a run with its lifecycle history |
| `aqrp run list` | Lists runs; `--experiment`, `--state` |
| `aqrp artifact show AF` | Prints an artefact; `--content` for the payload |
| `aqrp artifact verify AF` | Checks digest and identity; non-zero exit on a finding |
| `aqrp lineage show [ID]` | The whole graph, or one record's ancestors and descendants |
| `aqrp record show RC` | Prints a ledger entry |
| `aqrp record verify [RC]` | Verifies one entry or the whole archive. Repairs nothing |

Every command takes `--archive PATH` (default `var/experiments`) and honours the
global `--json`. All are deterministic and scriptable.

There is deliberately no command that runs a backtest, tunes a parameter, ranks a
result or picks a winner. Those are not omissions to be filled in later; they are
the boundary.

---

## Limitations

**Typed access to recorded content is the caller's problem.** Artefact payloads are
opaque mappings here. Someone who wants a `PerformanceResult` object back
reconstructs it with Module 019's own `from_dict`. That is the cost of the boundary.

**Nothing captures provenance automatically.** The code revision, the dirty flag and
the dependency list are supplied by the caller.
`EnvironmentFingerprint.capture()` reads the interpreter version, implementation and
platform tag and nothing else — no hostname, no username, no process, no working
directory, no environment variables. A caller who supplies nothing gets an honest
`UNKNOWN`, not a guess.

**The archive is not concurrency-controlled.** `FilesystemRecordStore` writes one
file per record and refuses to replace differing content, which makes concurrent
writers safe for immutable registers; two processes advancing the *same run* would
race. Recording one run from one process is the supported pattern.

**No garbage collection, no retention policy, no compaction.** An archive grows.
That is intentional for a research record, and a caller with a size problem should
reach for a reference artefact rather than a delete.

**Module 022 shipped as a build-only phase.** Its four test tiers are deferred to
the platform-wide validation pass, as Modules 017–021 were. What exists instead is
37 doctested docstrings holding 116 examples, a machine-checked boundary, and the
21-step manual smoke check recorded in `docs/BUILD_LEDGER.md`. That is not the
same as proved.

---

## See also

* [ADR-0030](adr/0030-experiment-tracking-is-module-022.md) — why experiment
  tracking is Module 022 and the machine-learning layer is 023.
* [ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md) — the
  tenth research boundary.
* [OPTIMIZATION.md](OPTIMIZATION.md) — Module 021, whose results this module records
  and whose search it can never invoke.
* [ROBUSTNESS.md](ROBUSTNESS.md), [STATISTICS.md](STATISTICS.md) — the layers that
  produce the measurements recorded here.
* [ARCHITECTURE.md](ARCHITECTURE.md) — the layer table and the boundary mechanism.
