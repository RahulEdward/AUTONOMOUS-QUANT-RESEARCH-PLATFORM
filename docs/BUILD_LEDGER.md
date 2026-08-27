# Build ledger

One section per completed module, written at its close and not revised
afterwards: this is the account of what was built, not a description of the
current state. For that, see [`PROJECT_STATUS.md`](PROJECT_STATUS.md).

* [Module 001 — Foundation & Architecture](#module-001--foundation--architecture)
* [Modules 002 and 003 — Domain Models & Configuration Engine](#modules-002-and-003--domain-models--configuration-engine)
* [Modules 004 and 005 — Logging Framework & Database Layer](#modules-004-and-005--logging-framework--database-layer)
* [Modules 006 and 007 — Market Data Loader & Data Quality Engine](#modules-006-and-007--market-data-loader--data-quality-engine)
* [Modules 008 and 009 — Market Session Engine & Resampling Engine](#modules-008-and-009--market-session-engine--resampling-engine)
* [Modules 010 and 011 — Contract Roll & Corporate Actions Engine & Feature Engineering Engine](#modules-010-and-011--contract-roll--corporate-actions-engine--feature-engineering-engine)
* [Module 012 — Indicator Engine](#module-012--indicator-engine)
* [Module 013 — Backtest Engine Core](#module-013--backtest-engine-core)
* [Module 014 — Execution & Transaction Cost Models](#module-014--execution--transaction-cost-models)
* [Module 017 — Research Dataset Engine](#module-017--research-dataset-engine)
* [Module 018 — Data Validation & Quality Engine](#module-018--data-validation--quality-engine)
* [Module 019 — Performance Statistics Engine](#module-019--performance-statistics-engine)
* [Module 020 — Strategy Validation & Robustness Engine](#module-020--strategy-validation--robustness-engine)
* [Module 021 — Optimisation Engine](#module-021--optimisation-engine)
* [Module 030 — MT5 Integration & Market Connectivity](#module-030--mt5-integration--market-connectivity)
* [Module 031 — SDK & Public Platform Interface](#module-031--sdk--public-platform-interface)

---

# Standing constraint — the research boundary around Module 013

Recorded 2026-08-12, before Module 013 opened. This is not a ledger entry: no
module closed. It is here because the ledger is what a future reader consults to
learn what a module was allowed to be, and this constraint was binding on Module
013 from before its first line.

**Module 013 is a trustworthy backtesting infrastructure layer and nothing
else.** It executes exactly the one strategy and the one configuration it is
handed and returns a deterministic, auditable result. It does not discover,
generate, optimise, mutate, evolve, rank or select strategies; does not search a
parameter space, tune a hyperparameter, run a walk-forward or a Monte Carlo
selection, or apply ML to strategy discovery; and never silently changes a
parameter, a rule, a stop, a target, a sizing decision, a cost assumption or a
trade. N strategies are N calls, made by a caller that records what it tried.

Those capabilities are real and planned. They belong to Modules 016 and 018–025,
which sit **above** the engine and call into it. The reason for the separation is
auditability rather than tidiness: selection bias introduced by a search that was
not recorded cannot be corrected afterwards, because the information needed to
correct it was never written down.

Enforced rather than requested. `architecture.yaml` gained a `boundaries:`
section — a prohibitive rule that overrides what the permissive layer table
allows — and the first boundary forbids `engine` from importing `strategies`,
`optimization`, `validation`, `ml`, `experiments`, `research`, `knowledge`,
`memory` and `agents`, plus every package owned by a module numbered after 013.
A breach is a `boundary` violation and fails
`python scripts/check_architecture.py`, `aqrp architecture check`, pre-commit, CI
and `tests/architecture/test_research_boundary.py`, which proves the guard can
fail as well as pass.

Recorded in
[ADR-0017](adr/0017-the-backtest-engine-evaluates-and-does-not-search.md), with
the full statement, the enforcement mechanism and the completion checklist in
[`BACKTEST.md`](BACKTEST.md). Module 013's own ledger entry, when it is written,
must record how each item on that checklist was verified.

---

# Module 001 — Foundation & Architecture

A record of what Module 001 delivered, why each piece exists, and how it was
verified.

* **Module:** 001 — Foundation & Architecture
* **Version:** 0.1.0
* **Closed:** 2026-08-03
* **Status:** COMPLETE — every acceptance gate verified

---

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| Platform source (`src/aqrp`) | 96 | 10,781 |
| Tests (`tests/`) | 19 | 2,382 |
| Documentation (`*.md`) | 22 | 2,412 |
| Configuration, packaging, CI, Docker | 19 | 1,664 |
| **Total** | **156** | **17,239** |

Thirty-five top-level packages under `src/aqrp`: eleven implemented by this
module, twenty-four declared, documented and reserved for later modules.

---

## 2. Deliverables

### 2.1 Architecture

| Artefact | Purpose |
|---|---|
| `architecture.yaml` | Eleven layers, their permitted dependencies, and the roadmap module owning each package |
| `aqrp/architecture/contract.py` | Parses and self-validates the contract; rejects a table whose dependencies point upward |
| `aqrp/architecture/checker.py` | AST-based verifier: layer violations, import cycles (Tarjan), undeclared and missing packages |
| `scripts/check_architecture.py` | Standalone entry point for hooks and CI, no install required |
| `tests/architecture/` | The contract as ordinary tests |

*Why.* An architecture that lives only in a document is wrong within a quarter.
Making it executable means a structural breach fails the build in the same way
as a broken assertion. See
[ADR-0001](adr/0001-layered-architecture-with-an-executable-contract.md).

### 2.2 Kernel — `aqrp.core` (layer 0)

| Module | Delivers |
|---|---|
| `errors.py` | `PlatformError` taxonomy; codes derived from class names; structured context; JSON form |
| `result.py` | `Ok`/`Err` for expected failure; `collect` (fail-fast) and `partition` (batch) |
| `clock.py` | `Clock` protocol; system, frozen and simulation implementations; naive datetimes refused |
| `identifiers.py` | Time-sortable occurrence ids and content-derived ids; path-traversal-safe validation |
| `determinism.py` | `SeedScope`: uncorrelated child seeds derived from one recorded root |
| `lifecycle.py` | Ordered start-up, reverse shutdown, roll-back on failure, aggregated stop errors |
| `container.py` | DI container: three lifetimes, cycle detection with the path, sealing |
| `registry.py` | Generic name-to-implementation registry with freeze |
| `events.py` | Synchronous, deterministic event bus with MRO-based delivery |
| `types.py`, `constants.py` | Shared type vocabulary and platform constants |

*Why.* Every subsystem needs an error type, a notion of "now", a way to be
wired and a way to be shut down. Providing them once, with no dependencies,
keeps them usable from anywhere — including from the configuration and logging
subsystems that everything else depends on.

### 2.3 Utility — `aqrp.utils` (layer 1)

`paths` (root discovery, containment checks, atomic writes), `timeutils`
(UTC-only, explicit-unit durations), `hashing` (BLAKE2b fingerprints for values,
files and file sets), `serialization` (JSON/YAML with platform type
conventions), `text`, `collections`, `imports`, `decorators`.

*Why.* Without a shared utility layer, three subtly different deep-merge
implementations end up deciding configuration precedence differently.

### 2.4 Domain — `aqrp.domain` (layer 2)

`Timeframe` (parses `M15`, `15m`, `15min`, `H4`, `4 hours`, `D1`, `MN1` into one
comparable value), `Instrument` (contract specification, tick quantisation via
`Decimal`, price-to-money conversion), `Bar` and `BarSeries` (invariants enforced
at construction), and the closed trading enums.

*Why.* Bars as dictionaries means `"1h"` and `"H1"` become two cache keys for
one dataset, and a bar whose open lies outside its range reaches an optimiser
and produces a plausible, wrong answer.

### 2.5 Configuration — `aqrp.config` (layer 3)

Seven-layer precedence chain with recorded provenance and a fingerprint; a typed
model with `extra="forbid"` and `frozen=True`; three closed profiles;
production-only invariants enforced by the model; secret references resolved to
`SecretStr`.

*Why.* See [ADR-0003](adr/0003-layered-configuration-with-a-typed-frozen-model.md).

### 2.6 Observability — `aqrp.observability` (layer 4)

Five channels routed to dedicated sinks plus an error sink; JSON Lines and human
formatters; ambient context on `contextvars`; single-owner idempotent
configuration; metrics registry with a bounded-memory histogram; timing that
records to both metrics and the performance channel and promotes slow operations
to `WARNING`.

*Why.* "Why did this take nine hours?" is asked about every long run, and logs
alone answer it poorly.

### 2.7 Ports and infrastructure (layers 5 and 7)

`DocumentStore`, `BlobStore`, `BarRepository`, `InstrumentRepository`,
`ExperimentStore` — Protocols whose *guarantees* (half-open ranges, no
look-ahead, idempotent deletes) are part of the contract. Filesystem adapters
and the `Workspace` that owns the runtime output tree.

*Why.* This is the inversion point that lets a study be tested against an
in-memory repository holding twelve bars.

### 2.8 Extensibility, composition, interfaces (layers 8–10)

Plugin contract with entry-point and explicit-module discovery, dependency
ordering, API-version checking and a recorded registry; `create_application` and
the explicit dependency graph in `wiring.py`; the `aqrp` CLI with `version`,
`paths`, `doctor`, `config`, `plugins` and `architecture` command groups, each
supporting `--json`.

### 2.9 Engineering

Four-tier test suite; layered dependency declarations with lock files;
pre-commit gate; GitHub Actions CI across Linux, Windows and macOS; scheduled
benchmarks; multi-stage Docker image running as a non-root user; Compose stack;
`scripts/validate_foundation.py`; the full document set, five ADRs and three
text diagrams.

---

## 3. Verification

Every gate was executed on the final tree.

| Gate | Result |
|---|---|
| `ruff format --check .` | 139 files unchanged |
| `ruff check .` | All checks passed |
| `mypy` (strict) | No issues in 96 source files |
| `scripts/check_architecture.py` | 96 modules, 196 internal imports, **0 violations** |
| `pytest -m "not performance"` | **483 passed**, 11 deselected |
| Branch coverage | **86.40%** (gate: 85%) |
| Configuration | All three profiles resolve, validate and fingerprint distinctly |
| Docstring examples | Every example in the package executes and matches |

---

## 4. Decisions recorded

| ADR | Decision |
|---|---|
| [0001](adr/0001-layered-architecture-with-an-executable-contract.md) | Layered architecture with an executable contract |
| [0002](adr/0002-time-and-randomness-are-injected.md) | Time and randomness are injected, never ambient |
| [0003](adr/0003-layered-configuration-with-a-typed-frozen-model.md) | Layered configuration with a typed, frozen model |
| [0004](adr/0004-explicit-dependency-injection-without-auto-wiring.md) | Explicit DI without auto-wiring |
| [0005](adr/0005-split-configuration-and-observability-layers.md) | Split the platform layer into configuration and observability |

---

## 5. Defects found during construction

Recorded because they are the evidence that the gates work.

**The architecture checker rejected a real design flaw.**
`aqrp.observability.logging.setup` imported `aqrp.config.models`, which the
original single `platform` layer forbade between siblings. The import was
legitimate — the logging topology is built from validated configuration — so the
contract was wrong. Resolved by splitting the layer, in the direction the
dependency actually runs. The alternative, relaxing the rule, would also have
permitted the reverse import and the start-up deadlock it implies.
([ADR-0005](adr/0005-split-configuration-and-observability-layers.md))

**Path fields nobody configured were never resolved.** The loader resolved only
the path keys a layer had mentioned, so a deployment omitting the `paths` section
kept the model's *relative* defaults and would have written relative to the
process working directory — which differs between a shell, a notebook and a
scheduler. Found by a unit test asserting that resolved paths are absolute.

**Generated identifiers failed the platform's own validator.** Run identifiers
embedded an uppercase timestamp (`...T141530Z...`) while the identifier pattern
required lowercase. Found by a test asserting that a generated id is valid. Fixed
by lowercasing the timestamp rather than by widening the pattern: identifiers
become path segments, and a case-insensitive filesystem would otherwise treat two
textually distinct identifiers as one file.

**Storage keys aliased.** `a//b` and `/absolute` normalised to the same path as
`a/b` and `absolute`, so two textually distinct keys mapped to one document — an
aliasing bug that surfaces as a silent overwrite months later. Redundant
separators are now refused.

---

## 6. Deliberately not built

Stated so that their absence is a decision rather than an omission.

**No trading logic.** No engine, indicators, strategies or statistics. Module
001 is the foundation; building capability on an unenforced structure is what
this module exists to prevent.

**No database implementation.** The `database` package is declared and reserved.
The filesystem adapters are the zero-dependency baseline and remain the
reference against which Module 002's implementations will be tested.

**No HTTP server.** `api.*` configuration exists and is validated because the
delivery layer's shape is fixed from the start; the server itself is Module 020.

**No metrics exporter.** Collection is in the platform layer; export depends on
what a deployment runs and belongs to Module 021.

**Twenty-four packages contain no implementation.** Each carries a scope
statement, its planned public surface and its binding boundary rules. They exist
so the architecture checker can enforce that the set on disk matches the
contract, and so a later module starts from a stated scope rather than a blank
directory.

---

# Modules 002 and 003 — Domain Models & Configuration Engine

Delivered together, in one pass, because the second depends on the first.

* **Modules:** 002 — Core Types & Domain Models; 003 — Configuration Engine
* **Version:** 0.2.0
* **Closed:** 2026-08-04
* **Status:** COMPLETE — every acceptance gate verified

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| Platform source (`src/aqrp`) | 118 | 19,463 |
| Tests (`tests/`) | 22 | 3,959 |
| Documentation (`*.md`) | 27 | 3,093 |

Growth over Module 001: +22 source files and +8,682 source lines; +3 test files
and +1,577 test lines; +5 documents.

**46 domain models. 21 enumerations. 8 new configuration modules.**

## 2. Module 002 — deliverables

### 2.1 The model foundation

`aqrp/domain/base.py` gives every model one implementation of the six things all
forty-six need: validation at construction (`_normalise` then `_validate`),
dictionary and JSON round-tripping, **type-directed** deserialisation, generated
JSON Schema 2020-12, content fingerprinting, and versioned envelopes with a
migration hook.

*Why type-directed.* A field annotated `datetime` comes back aware; one
annotated `Decimal` comes back exact rather than as a lossy float. Without it a
stored record round-trips *approximately*, which is indistinguishable from
correct until someone compares two fingerprints.

*Why frozen dataclasses rather than pydantic.* A bar series holds hundreds of
thousands of `Bar` instances and Module 008 will build them in an inner loop.
See [ADR-0007](adr/0007-frozen-dataclasses-for-domain-models.md).

### 2.2 The models

| Group | Models |
|---|---|
| Market structure | `Exchange`, `Market`, `Session`, `SessionSchedule` |
| Market data | `Tick`, `Quote`, `Spread`, `Candle` (alias of `Bar`) |
| Execution | `OrderRequest`, `Order`, `OrderResult`, `Position`, `Trade` |
| Research inputs | `Signal`, `EntrySignal`, `ExitSignal`, `Indicator`, `Feature`, `FeatureVector`, `StrategyRule`, `Strategy`, `StrategyTemplate` |
| Research outputs | `Experiment`, `ExperimentResult`, `OptimizationJob`, `OptimizationResult`, `Checkpoint`, `ValidationResult`, `WalkForwardResult`, `MonteCarloResult`, `BootstrapResult` |
| Measurement | `PerformanceMetrics`, `RiskMetrics`, `TradeStatistics`, `Portfolio` |
| Knowledge and artefacts | `Dataset`, `DataQuality`, `ResearchSession`, `KnowledgeRecord`, `FailureRecord`, `Report`, `ReportSection`, `Chart` |

Plus the Module 001 primitives — `Instrument`, `Timeframe`, `Bar`, `BarSeries` —
retrofitted onto `DomainModel` without changing their construction behaviour,
validation or error types.

*Design decisions worth recording:*

**Specifications, not implementations.** `Indicator`, `Feature` and `Strategy`
describe; they do not compute. That is what lets a recorded experiment state
exactly which rule produced it and rebuild that rule years later without the
original code object.

**Look-ahead made checkable.** `Feature.is_leak_free` and
`Signal.is_same_bar_executable` turn "does this rule read the future?" into a
property the validation layer reads, rather than something a reviewer must spot.
`Strategy` refuses to assemble with a leaking input feature, so a leak cannot
reach an optimiser.

**`Candle` is `Bar`.** The vendor-facing name is an alias, not a parallel class
with a second set of invariants to keep in step.

### 2.3 Enumerations

Twenty-one closed vocabularies, all `StrEnum`. Several carry behaviour that
exists so it is written once rather than branched on at every call site:
`Side.sign`, `RiskLevel.rank` (because `StrEnum` sorts lexically, which puts
"high" below "low"), `SignalType.side`, `ExitReason.is_strategy_driven`,
`PriceField.is_known_only_at_close`, `ValidationStatus.is_acceptable`.

## 3. Module 003 — deliverables

| Module | Delivers |
|---|---|
| `manager.py` | `ConfigManager`: cache, explicit reload, change subscribers, strict validation |
| `cache.py` | Caching keyed on the mtime and size of every consulted file, present or absent |
| `validator.py` | Semantic checks as a graded report; a remedy on every finding |
| `registry.py` | Typed per-module and per-plugin sections, validated eagerly |
| `versioning.py` | Schema version, migration chain, refusal to read a newer file |
| `environment.py` | Advisory detection of CI, containers, notebooks |
| `providers.py` | `SecretProvider` protocol; environment, file and composite implementations |
| `encryption.py` | The encryption seam |

*Design decisions worth recording:*

**Reload is manual and transactional.** The new configuration is fully resolved
and validated before it replaces the old one, so a failed reload leaves a
running process intact. There is no file watcher: swapping configuration
mid-run would change a study's parameters halfway through.

**The cache keys on file state, not a clock.** A time-to-live serves a stale
answer for however long its window is, and the whole reason to read
configuration is to know what is currently true. "Absent" is part of the key, so
a profile overlay that has just been created invalidates the entry computed
without it.

**Encryption ships no cryptography.** `encryption.py` provides the contract, a
no-op that reports `encrypts = False`, and a refusal to read an encrypted value
while that no-op is installed. Bundling a primitive would give the appearance of
protection and bind every future deployment to it.

**Modules register sections rather than editing `PlatformConfig`.** A
configuration model that every module edits becomes a merge conflict and a place
where one module's typo breaks another's start-up. An unclaimed `modules.*`
subtree is refused, because it is almost always a misspelling and ignoring it
would leave the intended settings silently unapplied.

## 4. Verification

| Gate | Result |
|---|---|
| `ruff format --check .` | clean |
| `ruff check .` | All checks passed |
| `mypy` (strict) | No issues in 118 source files |
| `scripts/check_architecture.py` | 118 modules, 325 internal imports, **0 violations** |
| `pytest -m "not performance"` | **1061 passed**, 11 deselected |
| Configuration | All five profiles resolve, validate and fingerprint distinctly |
| Docstring examples | Every example in the package executes and matches |

## 5. Decisions recorded

| ADR | Decision |
|---|---|
| [0006](adr/0006-renumber-the-roadmap-for-domain-models-and-configuration.md) | Renumber the roadmap; add the research and benchmark profiles |
| [0007](adr/0007-frozen-dataclasses-for-domain-models.md) | Frozen dataclasses, not pydantic, for the domain model |

## 6. Defects found during construction

**A model and its own round trip fingerprinted differently.**
`Instrument(contract_size=100_000)` leaves an `int` in a `float`-declared field.
Equality and hashing were unaffected — Python compares them numerically — but the
serialised forms differed (`100000` against `100000.0`), so a model and the same
model rebuilt from its own payload produced different digests. That would have
broken the duplicate detection an optimiser relies on. Found by the model sweep,
not by a hand-written test.

**The first fix was in the wrong place.** Widening at construction cost 50% on
`Bar` construction (1,400 ns → 2,100 ns), measured by the existing benchmark.
Moved to `to_dict`, where serialisation is rare and construction is hot; back to
1,600 ns.

**`Dataset.fingerprint` shadowed an inherited method.** A field named
`fingerprint` collided with `DomainModel.fingerprint()`. Caught by `mypy`.
Renamed to `content_fingerprint`, which is also the more accurate name: it
digests the *data*, while the inherited method digests the *descriptor*.

**`super()` does not work in a subclassed slots dataclass.**
`@dataclass(slots=True)` returns a new class object, so the `__class__` cell that
zero-argument `super()` closes over no longer names the class in the instance's
MRO, and `EntrySignal._validate` raised `TypeError` at construction. Subclasses
now call the parent hook by name. Found by the doctest suite.

## 7. Deliberately not built

**No indicator, strategy or metric *computation*.** Those are Modules 006, 011
and 012. Module 002 delivered the vocabulary they will speak.

**No configuration file watching.** See above.

**No cryptographic implementation.** See above.

**`TradeStatistics.from_trades` is the only computation in the domain.** It is a
plain tally, included so the model is usable and testable now; the statistical
suite — annualisation, risk-adjusted ratios, confidence intervals — is Module
012's.

---

# Modules 004 and 005 — Logging Framework & Database Layer

Delivered together because the second logs through the first, and because a
persistence layer built before its own observability is a persistence layer
nobody can diagnose.

* **Modules:** 004 — Enterprise Logging Framework; 005 — Database Layer
* **Version:** 0.3.0
* **Closed:** 2026-08-04
* **Status:** COMPLETE — every acceptance gate verified

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| Platform source (`src/aqrp`) | 143 | 34,638 |
| Tests (`tests/`) | 28 | 9,841 |
| Documentation (`*.md`) | 27 | 5,708 |

Growth over 0.2.0: +25 source files and +15,175 source lines; +6 test files and
+5,882 test lines; +2,615 documentation lines.

**Six log channels. Nineteen tables. Seventeen repositories.**

## 2. Module 004 — deliverables

### 2.1 What was already there

Module 001 built the topology: five channels, JSON Lines and human formatters,
context variables, `configure_logging` as the single owner. Module 004 did not
redesign any of it. Everything below is additive, and every previously valid
configuration still validates.

### 2.2 The `TRACE` level

The standard library stops at `DEBUG`. There is a real category of output too
voluminous for `DEBUG` and still worth capturing occasionally — per-bar
decisions, per-trial parameter sets, per-statement SQL. At `DEBUG` it makes
`DEBUG` unusable; omitted, it makes a subtle bug undiagnosable.

`TRACE` is registered at numeric 5, idempotently, on import. `trace()` is a
**free function**, not a method patched onto `logging.Logger`: monkey-patching
the standard library's class would affect every logger in the process, including
those belonging to packages that never asked for the level, and would conflict
silently with any other package doing the same.

`level_from_name` is the single place a name becomes a number, and it *refuses*
an unrecognised name. Falling back to a default would silently change how much a
deployment records.

### 2.3 Asynchronous delivery

`AsyncLogHandler` puts the file sinks behind one drain thread. The producer pays
a bounded-queue put and returns; formatting and I/O — including the
multi-millisecond stall of a rollover — happen elsewhere.

Three decisions:

**The queue is bounded.** An unbounded queue converts a logging backlog into
unbounded memory growth, turning a noisy run into an out-of-memory kill.

**A full queue drops and counts.** Blocking would reintroduce exactly the stall
the handler removes. The drop count is reported by `aqrp doctor`, because silent
loss makes a log untrustworthy as evidence.

**Only the file sinks are queued.** The console is what an operator watches to
decide whether to interrupt a run; buffering it would make it lag the thing it
describes.

A failing sink cannot kill the drain thread. That would silently stop *all*
logging, including the records describing whatever caused the failure.

### 2.4 Rotation, compression, retention

Size or midnight-**UTC** daily rotation. UTC deliberately: local-time boundaries
move twice a year and cannot be merged across hosts in different zones.

Compression runs on a short-lived background thread — a 256 MiB production log
takes seconds to gzip, and doing that inline would stall whichever thread
triggered the roll.

### 2.5 Logger factory and manager

`LoggerFactory` makes logger creation injectable, so a component asks for a
logger instead of importing a module-level function, and a plugin host can
namespace a plugin's loggers beneath its own without the plugin cooperating.

`LoggerManager` exists because **`logging` has no undo**. Every level and filter
it applies is recorded against the prior state, so `reset` restores it. Without
that, a test that raises a level leaks it into every test that follows, and a
long-lived worker accumulates overrides until nothing logs at all.

It also refuses a numeric level outside `[0, CRITICAL]`. `setLevel(-5)` is
accepted by the standard library and then behaves as `NOTSET` — a silent
misconfiguration.

### 2.6 Middleware

Four records around a unit of work, with one spelling of every field: started
(`DEBUG`), completed (`INFO`, with a duration), failed (`ERROR`, with the
exception and the duration *up to* the failure), and the exception re-raised
unchanged.

A successful operation past `slow_threshold_ms` is promoted to `WARNING`. A slow
success is the failure mode nobody has an alert for; it is how a nightly sweep
quietly becomes a weekly one.

Without this, each of forty call sites grows the same eight lines and they drift
apart in field names — and nothing catches it, because every spelling is a valid
string.

### 2.7 Resource sampling

CPU time, utilisation, thread count and, where the platform can measure it,
memory.

**No new dependency.** Cross-platform resident-set measurement needs `psutil`,
and a research platform that pulls in a native extension to decorate a log line
has made a bad trade. What the standard library can establish is reported;
everything else is **omitted**, not zeroed. A fabricated zero reads as "this run
used no memory", which is worse than an honest absence, and `aqrp doctor`
reports which measurements are available so a gap is explained rather than
assumed broken.

`ru_maxrss` is in kilobytes on Linux and *bytes* on macOS. Getting that wrong
misreports memory by a factor of 1024 — the kind of quiet error that makes an
operator distrust the whole instrument.

### 2.8 Crash reports

Two hooks: `sys.excepthook` and `threading.excepthook`. The second matters more
than it looks — a sweep's workers dying silently while the main thread waits
forever is a real failure mode that otherwise leaves no trace at all.

Both **chain** to whatever was installed before them. Replacing a host
application's reporter is how a platform silently disables an operator's
tooling.

`KeyboardInterrupt` is passed through untouched. An operator pressing Ctrl-C has
not experienced a crash, and reporting it would train everyone to ignore the
reports.

Reporting is best-effort: raising from inside an exception hook replaces the
original traceback with the reporter's own, destroying exactly the information
the operator needed.

### 2.9 The audit and database channels

Audit records previously shared the application log, which meant an audit trail
could be lost to a level change. It now has its own sink.

The database channel is new and **disabled by default**: at `TRACE` it
out-volumes the rest of the platform combined, and it is only read while
diagnosing a database problem. Production enables it at `INFO` — when a shared
store misbehaves at 03:00, the statements are the evidence, and they cannot be
collected after the fact.

## 3. Module 005 — deliverables

### 3.1 The shape

| Component | Owns | Lines |
|---|---|---:|
| `dialects` | The only knowledge that SQL differs between backends | ~700 |
| `engine` | Connections, pooling, retry, execution, statistics, health | ~800 |
| `session` | Transaction boundaries — the *only* place one begins or ends | ~500 |
| `repository` | Every persistence operation, implemented once | ~850 |
| `repositories/` | Seventeen tables' worth of specific queries | ~1,400 |
| `schema` | Nineteen tables, declared as data | ~550 |
| `migrations` | Numbered, checksummed, applied in one transaction | ~430 |
| `query` | Filters, sorting, pagination, search — as values | ~390 |
| `maintenance` | Backup, restore, vacuum, integrity, pruning | ~480 |
| `records`, `retry` | Domain↔record mapping; transient-failure policy | ~490 |

### 3.2 Why no ORM

Recorded in full in
[ADR-0008](adr/0008-hand-rolled-persistence-with-a-json-payload-column.md). The
weight-bearing argument: the platform already has frozen domain models with
explicit serialisation and invariants (ADR-0007). SQLAlchemy's declarative
models would be a *second* set of classes describing the same concepts, and the
two would drift the first time someone edited one and not the other. What was
needed was a *mapping*, not a rival modelling language.

The cost — roughly two thousand lines the platform now maintains — is real and
was accepted. What it buys is a persistence layer readable in an afternoon, in
which changing how pagination works is a one-line edit.

### 3.3 Why one repository and seventeen subclasses

CRUD, bulk write, streaming, filtering, sorting, pagination, search, duplicate
detection and integrity verification are implemented once. A concrete repository
declares a table, an identifier, and the few queries specific to it — about
forty lines.

Those specific queries are the point. `TradeRepository.for_run` is not sugar
over a generic select: it is where the platform records that trades are read in
entry-time order, backed by the composite index that makes it cheap. A caller
writing the query by hand would get the order right by luck and the index by
accident.

### 3.4 Why transactions belong to use cases

An experiment finishing writes an experiment row, several hundred trades, a
metrics row and a validation row. Committing those separately means a crash
halfway leaves a database claiming a *completed* experiment with two thirds of
its trades — worse than no record, because nothing downstream can tell it apart
from a real one.

Every repository inside a unit shares its connection. There is no path by which
a repository write escapes its caller's transaction.

Rollback is on `BaseException`, not `Exception`: a `KeyboardInterrupt` mid-write
must not leave a half-applied unit committed.

Retry is at the **transaction** boundary, never per statement. A deadlock aborts
the whole transaction, so replaying one statement would apply it against a
transaction that no longer exists.

### 3.5 The payload rule

> Anything filtered, sorted, joined or aggregated on gets a real column.
> Everything else lives in the payload.

Research output is not stable — a metrics bundle gains a field every few weeks.
A column per field would need a migration for each and would be mostly null. The
rule keeps the schema stable while research evolves, at the documented cost that
payload fields cannot be filtered on.

### 3.6 Migrations

Numbered from 1, applied in order, the whole run in one transaction — a failure
halfway leaves the database at the version it started from.

Each is recorded with a **checksum** of its statements, normalised for
whitespace so reformatting is not a content change. A later mismatch means a
migration was edited after being applied somewhere, which is the commonest way a
team's databases silently diverge. `aqrp doctor` reports it as a failure.

A database **newer** than the code is refused rather than opened. Old code
writing to a migrated schema is how silent corruption starts: the writes
succeed, the new columns stay null, and nothing notices for weeks.

### 3.7 Backups that are backups

`sqlite3.Connection.backup`, not a file copy. Copying a SQLite file while a
connection is open produces a file that looks fine and is corrupt — the WAL
holds committed pages the main file has not received.

Restore refuses a live database, verifies the snapshot *before* touching
anything, and moves the replaced file aside rather than deleting it. A restore
is performed under pressure and occasionally from the wrong snapshot.

### 3.8 SQL injection, handled structurally

Identifiers pass through `quote_identifier`, which **rejects** anything outside
`[A-Za-z0-9_]` rather than escaping it. Every identifier here is a compile-time
constant, so a strange one means a bug, and quoting it would hide the bug behind
an injection surface.

Every caller value is a bound parameter. `S608` is suppressed for the package —
and replaced by something stronger: `tests/architecture/test_database_contract.py`
parses the source and fails on any interpolation into SQL that is not a
validated identifier or a dialect constant. The rule is silenced because a
better check took over, not because it was inconvenient.

## 4. Verification

| Gate | Result |
|---|---|
| `ruff format --check` | clean |
| `ruff check` | All checks passed |
| `mypy --strict` | No issues in 143 source files |
| `check_architecture.py` | 143 modules, 470 internal imports, **0 violations** |
| `pytest -m "not performance"` | **1,513 passed** |
| `pytest` (all tiers) | **1,538 passed** |
| Branch coverage (gate 85%) | **88.09%** |
| Docstring examples | Every example executes and matches |

Six new test files, 3,896 lines: unit tests for both modules, an integration
suite that writes and reads a complete research run, concurrency and stress
cases, performance benchmarks, and a structural test that reads the database
package's source.

## 5. Defects found during construction

**`Repository.stream` could not see its own transaction.** It borrowed a second
connection, so a caller that had just written rows inside a unit of work
streamed back the state before them. Found by an integration test, not by
reasoning. The docstring had *documented* the behaviour as a trade-off, which
made it worse: a repository method that cannot see its own transaction is a
trap, not an optimisation. Now opens its cursor on the unit's connection.

**Bulk insert rejected the ordinary case.** `add_all` required every record to
carry identical keys. A batch where some rows omit an optional column is not a
mistake — optional columns are optional — and the strictness turned a correct
caller into a failure. Now writes the union of the columns supplied. What is
still caught is a *required* column missing, and the message names the field
rather than the constraint.

**A required column omitted entirely slipped past validation.** `to_storage`
only inspected the columns it was asked for, so a record with no `name` at all
never had `name` checked and failed at the driver with a constraint message. A
pre-check now runs first, so the error names what the caller forgot.

**"Most recent" was not deterministic.** `latest()` and
`latest_version()` ordered on `created_at` alone, which is not a total order for
rows written in one batch — they share a timestamp. Both now tiebreak on the
monotonic surrogate key. Found by a test that registered two strategy versions
and got the wrong one back.

**Snapshot verification guarded the wrong call.** `_verify_snapshot` wrapped
`sqlite3.connect` in its error handling, but SQLite reads no header until a
statement runs. A junk file therefore passed verification, and the live database
was moved aside before the failure surfaced — leaving the deployment with
neither copy. The open and the first statement are now guarded together.

**The integrity check propagated the failure it was meant to report.** On a
corrupted file, a repository read raised and the whole check died — reporting
nothing about the twelve tables after it. That is precisely when an operator
needs the full picture. Each repository is now swept independently and an
unreadable table is recorded as a finding.

**A normal start-up looked like an error.** `Database.schema_version` caught the
failure of querying a table that does not exist yet, but the error *counter* had
already been incremented, so every fresh database reported one error in its
health report. A health report that shows an error for the normal case teaches
operators to ignore the counter.

**A stale editable install shadowed the package.** `python -c "import aqrp"`
resolved to an unrelated project at a former path. `pytest` was unaffected
(`pythonpath = ["src"]`), so the test suite never saw it; ad-hoc verification
did. Not a defect in this code, but recorded because it silently invalidates any
manual check run outside pytest.

## 6. Deliberately not built

**No PostgreSQL connection testing.** The dialect is complete and its generated
SQL is compared against SQLite's, but no driver is installed in the verification
environment. `connect` fails with a clear error naming the package to install
rather than an obscure `ImportError`. Recorded as a known limitation rather than
presented as tested.

**No queryable payload.** PostgreSQL's `JSONB` operators would support filtering
inside the payload and SQLite's would not. A query that works on one backend and
not the other is worse than one that works on neither.

**No foreign keys.** Tables refer to each other by indexed domain identifier;
orphans are found by a sweep. Bulk-load ordering and partial archives were worth
more than database-level enforcement. SQLite's `foreign_keys` pragma is
nevertheless *on*, so that a future declared key is enforced rather than
silently ignored.

**No object-relational mapping of the domain models.** `records.py` converts
between them explicitly. Nothing reads a domain model from the database
automatically, because no module yet needs to.

**No log shipping, no metrics export, no alerting.** Module 025 owns
monitoring. What Module 004 delivered is output a shipper can consume: JSON
Lines, one object per record, with a stable field vocabulary.

---

# Modules 006 and 007 — Market Data Loader & Data Quality Engine

* **Modules:** 006 — Enterprise Market Data Loader; 007 — Data Cleaning & Data
  Quality Engine
* **Version:** 0.4.0
* **Closed:** 2026-08-05
* **Status:** COMPLETE — every acceptance gate verified

Built together because they are two halves of one boundary. The loader asks
whether a *row* can become a bar, and can see only that row. The quality engine
asks whether a *series* is sound, and can only answer given the distribution. A
bar eight standard deviations from its neighbours is a valid row and a
suspicious series; a single module would have had to judge rows against a
distribution it had not finished computing.

---

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| `src/aqrp/data` | 15 | 7,667 |
| `src/aqrp/quality` | 11 | 4,444 |
| `src/aqrp/domain/chunks.py` | 1 | 737 |
| `aqrp data` CLI group | 1 | 466 |
| Tests | 5 | 4,239 |
| Documentation (DATA, QUALITY, ADR-0010, ADR-0011) | 4 | 793 |
| **Total** | **37** | **18,346** |

Two packages moved from declared to complete: `data` (layer 7) and `quality`
(layer 6).

---

## 2. Module 006 — deliverables

**Source detection (`detection.py`).** `SourceFormat`, `Compression`,
`SourceDialect`, `detect_format`, `detect_encoding`, `detect_dialect`,
`open_text`, `iter_zip_members`.

Magic bytes are consulted before extensions, because a vendor who gzips in place
and forgets to rename produces a file whose extension is a confident lie. The
delimiter is chosen by splitting a sample with a quote-aware splitter and
counting the resulting fields — counting raw characters makes a quoted
`"ACME, Inc"` look like an inconsistent file. The decimal mark is classified per
cell, so `1,10000` in a semicolon-delimited European export reads as 1.1 and not
as 110,000.

Every decision lands in `SourceDialect.evidence` as a sentence a human can
disagree with: *"',' splits 100% of rows into 6 fields"*.

**Column roles (`columns.py`).** Fourteen roles, matched by exact alias, then by
prefix for aliases of three characters or more, then by position. A one-letter
alias never matches by prefix — `o` would claim `openinterest`.

`ColumnMapping` refuses at construction if a required OHLC role is missing, if
two roles claim one column, or if there is no temporal role at all. That refusal
is the module's most valuable single line: without it, a misread file produces a
million bars with a zero close and no error anywhere.

**Timestamps (`timestamps.py`).** Thirty patterns plus epoch seconds through
nanoseconds, inferred once from a sample rather than per row — inferring per row
would be slow and would let a file change convention halfway through unnoticed.

Day-first versus month-first is settled where the sample contains a day above
twelve and **reported as ambiguous** where nothing settles it. Only fixed
timezone offsets are accepted; a named region is refused with a message naming
module 008, because applying DST from a guess shifts bars by an hour twice a
year and looks exactly like a vendor fault.

**Readers (`readers/`).** `BarReader` is one method that yields chunks. None of
the three implementations has a "load it all" mode, and that is deliberate: a
method returning a list is a method someone will call on a 40 GB file, and the
out-of-memory kill will be blamed on the machine.

- `DelimitedReader` — text of any dialect, with the eleven-kind rejection log.
- `ColumnarReader` — Parquet and Arrow IPC, streaming on read *and* write.
- `RelationalReader` — SQLite opened read-only by URI (a reader that could write
  is a reader that will eventually corrupt a vendor's file), PostgreSQL by DSN.

**Load pipeline.** `resolve_spec` produces a `LoadSpec` carrying everything
inferred, with `assumptions` (the full audit) kept separate from `concerns` (the
actionable subset). `DataLoader` streams, materialises, loads many sources
across threads, and loads a directory. `ChunkCache` is sized in bytes.
`CheckpointStore` writes atomically and binds each checkpoint to the spec
fingerprint plus the source's size and modification time. `DatasetProfiler`
measures in one pass with Welford's parallel form and reservoir sampling.

**`BarChunk` (`domain/chunks.py`).** Six NumPy arrays, ~48 bytes per bar against
~250 for a `Bar` object — 4.5 GB versus 25 GB at a hundred million bars. Placed
in the domain layer rather than in `data`, for reasons recorded in
[ADR-0011](adr/0011-the-columnar-chunk-is-a-domain-type.md).

---

## 3. Module 007 — deliverables

**Findings (`findings.py`).** Twenty-six kinds in three severities. Occurrences
are capped at twenty per finding while the count is not, so a corrupt file
cannot produce a report larger than the data. A finding whose count is zero is
never recorded — otherwise every report carries thirty entries saying "nothing
here", and nobody reads the two that matter.

**Rules (`rules/`).** Eleven, in four families, each declaring when it does not
apply. Three of those declarations are the interesting ones:

- `continuity` does not run on a series with no discoverable cadence, because a
  gap is undefined without one — which is how tick data avoids being reported as
  one long gap.
- `daylight_saving` does not run on hourly or longer bars, because a
  spring-forward and a dropped bar are the same single missing hour and nothing
  in the timestamps can separate them.
- `price_anomaly` does not run on a near-constant series, where an eight-sigma
  test finds only floating-point noise.

Statistics are measured once from a sample of the whole series, not per chunk. A
rule computing its own standard deviation per chunk judges each chunk against
itself, so a chunk that is *entirely* anomalous looks normal.

**Cleaning (`cleaning.py`).** Six operations, each switchable, and an `AuditLog`
that records what each one did, to how many rows, and why. Two choices carry
weight:

- **Alignment rounds down, never to nearest.** Rounding to nearest moves a bar's
  open *after* prices the bar already contains — a look-ahead bias introduced by
  a cleaning step, which is the worst possible place to introduce one.
- **Interpolation is off, capped at 1% and flagged.** Every interpolated bar is
  a price that was never traded. The report says `CONTAINS INVENTED DATA` for as
  long as it exists.

Missing bars are never filled. Absent data is not wrong data, and a gap that
survives cleaning and is still reported is the honest outcome.

**Scoring (`scoring.py`).** Anything fatal forces zero rather than deducting —
any scheme where enough clean data outvotes one impossibility eventually lets
one through. Deductions are proportional to the share of bars affected, because
ten thousand missing bars in ten million is a 0.1% gap and in twenty thousand it
is a broken dataset. Confidence scales the deduction. Expected gaps and a
mismatched file name cost nothing.

---

## 4. Verification

| Gate | Result |
|---|---|
| `ruff format --check .` | 239 files already formatted |
| `ruff check .` | All checks passed |
| `mypy` (strict) | No issues in 170 source files |
| `scripts/check_architecture.py` | 170 modules, 619 internal imports, 0 violations |
| `pytest -m "not performance"` | 1,947 passed |
| `pytest` (all tiers) | 2,002 passed |
| Branch coverage | 88.53% overall; 90.10% for `data` + `quality` |

**End to end on synthetic data.** A clean weekend-observing FX series scores
100.0 with only informational weekend-gap findings. The same series with six
injected faults reports 4 fatal, 16 warning and 72 informational findings, is
NOT USABLE, and scores 0.0. After cleaning it returns 99.7 and is usable, with
the residual gap still reported.

**Ten formats, one series.** CSV, MetaTrader 5 (tab, split date and time,
`<TICKVOL>`), European semicolon with comma decimals, TradingView epoch,
headerless positional, gzip, zip, Parquet, Arrow IPC and SQLite each produce the
identical 480-bar series and each scores 100.

**Measured throughput.** Delimited load ~85,000 bars/s; Parquet ~3,200,000
bars/s; quality analysis ~3,000,000 bars/s. Streaming a million rows peaks at
24.3 MiB against the 48 MB the materialised series would cost.

---

## 5. Decisions recorded

* [ADR-0010](adr/0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md)
  — the roadmap renumbered to 30 modules, and why ADR-0009's suggestion to drop
  the ordinals was rejected.
* [ADR-0011](adr/0011-the-columnar-chunk-is-a-domain-type.md) — `BarChunk` in
  the domain layer, and the two bugs that followed from its arrays being real
  NumPy arrays.

---

## 6. Defects found during construction

Every one was found by a test written for these modules, in code these modules
introduced. None required a change to a previously completed module.

**Sub-second gaps truncated to zero seconds.** `RuleContext.intervals_seconds`
floor-divided nanosecond gaps, and `OrderingRule` reads a zero gap as *the same
instant*. A perfectly ordered tick file therefore reported every bar after the
first as a fatal duplicate timestamp and scored zero — the module's headline
support for tick data was broken by an integer division. `intervals_nanoseconds`
is now the primitive; `intervals_seconds` rounds it, and its docstring says what
a zero means.

**`max_rows` honoured only at chunk boundaries.** `LoadOptions(max_rows=500)`
with the default chunk size read 65,536 rows and returned all of them. The
documented purpose — "for sampling a large file without reading it" — was
exactly what it did not do. The budget now shrinks the chunk.

**The chunk cache served a rewritten file.** `_source_changed` allowed a
one-second mtime tolerance, added to stop a load finishing in the same second as
the write from invalidating itself. That concern was unfounded — the recorded
mtime comes from a `stat` at read time, so an unchanged file compares equal to
itself — and the tolerance was exactly wide enough to serve stale bars for the
life of the process. Now compared exactly, and against the size as well, because
a whole-second mtime granularity hides a same-second rewrite.

**A truncated ZIP raised `zipfile.BadZipFile`** through the loader. A damaged
archive still begins with the ZIP magic bytes, so it reaches `open_text` looking
like an archive and fails only when the central directory turns out to be
missing. An operator saw an unhandled library exception instead of "this file is
damaged, and here is which one".

**A missing OHLC column named no file.** `infer_mapping` works on headers alone
and cannot know where they came from; an operator loading two hundred sources
needs to know which one has no close column. `resolve_spec` now attaches the
path.

**`PriceAnomalyRule` fired on a synthetic ramp.** A series whose returns vary by
a millionth of a basis point has a positive standard deviation, so
`has_distribution` was true and the curvature at one bar exceeded eight sigma.
The floor is now absolute rather than merely non-zero.

**An architecture violation caught by the checker, not by review.** `quality`
(layer 6) imported `aqrp.data.chunks` (layer 7). The fix was to move the type,
not to weaken the contract — see ADR-0011.

**`BarChunk` equality raised.** A frozen dataclass generates equality as a tuple
comparison, and comparing NumPy arrays yields an array, so every comparison of
two chunks raised `ValueError: the truth value of an array ... is ambiguous`.

**The delimiter detector ignored quoting**, so one quoted field containing a
comma dropped agreement to 50% and the file was refused as unreadable.

**The UTC-assumption warning fired on every load.** A signal that always fires
is not a signal, so `LoadSpec` now separates `assumptions` from `concerns`.

**Weekend gaps counted as missing bars**, permanently penalising every
Monday-to-Friday instrument for being one.

**`analyse_stream` was a `raise NotImplementedError`** — a placeholder that
violated the standing quality gate, caught before the module was declared
complete.

---

## 7. Performance work

The delimited read is row-wise by design. `pandas.read_csv` and `pyarrow.csv`
are both faster and neither can keep going past a malformed row while recording
*which* row and *why*; their error modes are "raise" or "coerce to NaN", and a
hundred million rows with an unknown number silently turned into NaN is worse
than a slower read.

So the cost was paid down without giving up the diagnosis. Profiling the read of
a 200,000-row file showed three hot spots, all of them per-row work that did not
need to be:

| Change | Why it was costing |
|---|---|
| Resolve column indices once at construction | `ColumnMapping.index` ran five times per row, each a dictionary lookup plus a raise-check |
| Fast path to `float` for dot-decimal sources | `_number` ran up to six `str.replace` calls per cell even when the cell was already a plain number |
| Parse fixed-width timestamps by slicing | `datetime.strptime` re-parses the format string and builds a `struct_time` on every call |

**~36,000 → ~85,000 bars/s**, a 2.4× improvement, with the fast paths written so
that anything they cannot handle falls through to the general path. The
timestamp slicer rejects a sign, surrounding space and non-ASCII digits — all of
which `int` accepts and `strptime` does not — so it is strictly narrower than
the parser it stands in for, never more permissive.

**One benchmark asserted a wall-clock ratio and had to be corrected.** The
parallel-loading tests compared serial against threaded elapsed time and gated
on it. Both passed in isolation and one failed inside the full acceptance run,
where the suite competes with itself for cores — which is precisely the failure
this module's own docstring warns against, written into the module anyway. A
ratio between two threading modes measures the machine's load at that instant,
not this code. Both tests now assert what a lock in the wrong place would
actually break — that the threaded path returns the same series as the serial
one — and print the ratio for the trend. The threshold was not loosened; it was
removed, because it was measuring the wrong thing.

---

## 8. Deliberately not built

**No named-region timezones.** `Europe/London` is refused with a message naming
module 008. Accepting it would mean guessing at DST, and a guess that is wrong
for one hour twice a year produces duplicate and missing bars indistinguishable
from vendor faults. The quality engine detects a DST discontinuity and
deliberately does not repair it.

**No exchange calendars.** Holiday and session findings are inferred from the
data's own shape. The platform does not know that the LSE closes at 16:30, and
`session_hours` must be declared rather than looked up.

**No time-series store.** The former module 006 was to include one; ADR-0010
moves it to 008, where the calendar it needs also lives. A converted Parquet or
Feather file is the storage format until then — adequate, and not an indexed
store with a retention policy.

**No PostgreSQL connection testing.** The path is written and its failure modes
are covered, but no server exists in the verification environment. Recorded as a
limitation rather than presented as tested — as it was for module 005.

**No bid/ask-only tick support.** OHLC columns are required. A tick export
shaped as `O=H=L=C=price` loads; a two-column bid/ask file does not, because the
platform's bar is an OHLC bar and synthesising one from a quote would be a
modelling decision made silently inside a reader.

**No parallelism within a single source.** A delimited file cannot be split
without first knowing where its rows begin, which means reading it. Parallelism
is across sources only, and the measured figures say plainly that it pays on
columnar and database reads and is roughly a wash on text, where the decode
holds the GIL.

---

# Modules 008 and 009 — Market Session Engine & Resampling Engine

* **Modules:** 008 — Market Session Engine; 009 — Resampling Engine
* **Version:** 0.5.0
* **Closed:** 2026-08-07
* **Status:** COMPLETE — every acceptance gate verified

Built together because the second cannot exist without the first and the first
is incomplete without the second. A resampler that produces daily bars has to
decide where a day begins, which is a session question; a session engine that
cannot express "the London session's daily bar" leaves the most useful thing it
knows unreachable. Kept as two modules because the dependency is strictly
one-directional — resampling needs sessions and no session needs a resampler —
and merging them would have hidden that behind a package boundary.

---

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| `src/aqrp/sessions` | 8 | 6,354 |
| `src/aqrp/resampling` | 9 | 3,675 |
| `aqrp sessions` CLI group | 1 | 402 |
| Configuration sections | - | 154 |
| Tests | 4 | 2,758 |
| Documentation (SESSIONS, RESAMPLING, ADR-0012) | 3 | 879 |
| **Total** | **25** | **14,222** |

Two packages moved from declared to complete, both in layer 6: `sessions` and
`resampling`.

---

## 2. Module 008 — deliverables

**Timezones (`zones.py`).** `TimeReference`, `TimeZoneContext`, `resolve_zone`,
`utc_offset`, `is_dst`, `combine`, `localise`, `dst_transitions`,
`next_dst_transition`, `DstTransition`, `TransitionKind`, `AmbiguityPolicy`,
`NonexistentPolicy`.

The IANA database does not expose its transition table through the standard
library, so a year is scanned: day by day first, then bisected within the day
that changed. About four hundred offset lookups per year against the half
million an exhaustive minute-by-minute scan would need.

Fixed offsets are accepted alongside region names because most MetaTrader server
clocks are not any IANA region, and refusing to name one leaves every such
deployment converting by hand.

**The two ill-defined local times.** Under PEP 495 *both* an ambiguous and a
nonexistent local time have different offsets between the two folds, so the
offsets alone do not separate them — what does is whether the value survives a
round trip through UTC. Getting that wrong was the module's first defect and is
recorded in §6.

Both shifting policies move the wall clock by the *width of the gap* rather than
to the nearest surviving instant. Shifting an open forward to the first instant
that exists and a close back to the last one would silently change the session's
length on one day a year; moving both by the gap preserves it.

**Calendars (`calendars.py`).** Four rule shapes, five weekend observances,
thirteen venues. Holidays are rules and not tables because a table has an end and
a rule answers for 2031.

The NYSE 2026 list the rules generate matches the published calendar exactly,
including the Saturday Independence Day observed on Friday 3 July — and
including the correct *absence* of the 3 July early close, which is suppressed
because that date is already a full closure.

Every calendar's `notes` states what it omits. The lunar holidays at `XHKG` and
`XSES` are the largest gap and are named rather than approximated: a Lunar New
Year computed from a solar rule would be wrong in a way that looks authoritative.

**Definitions (`definitions.py`).** `SessionDefinition`, `SessionWindow`, seven
kinds, the four macro FX sessions, the overlap, the transition, four kill zones,
the Asian range, and builders for equity, futures and crypto catalogues.

Each macro session is quoted in its own centre's zone rather than in UTC. That is
what makes the London-New York gap four hours for the three weeks between the US
and European transitions and five hours outside them — which is real, and which a
UTC-quoted convention would have hidden.

The kill zones are shipped as **labels, not claims**. The platform marks the
windows so a study can condition on them and says nothing about whether
conditioning on them pays.

**Catalogues (`catalogue.py`).** `SessionCatalogue`, `ExchangeProfile`, eleven
venue profiles, and a builder per asset class. `catalogue_for_asset_class`
refuses an exchange-traded class without a venue rather than picking a default:
there is no such thing as "the equity session", because Tokyo's and New York's
share no hour of the day.

**The engine (`engine.py`).** `SessionEngine`, `SessionState`, `TradingWeek`.
Windows are generated on demand and cached by date, because a twenty-year study
asks about seven million instants and about five thousand days.

Nothing consults the wall clock. Every method takes the instant it is asked
about, because an engine that read "now" from the system would answer differently
during a backtest than during a replay of it.

**Vectorised labelling (`metadata.py`).** `session_masks`, `session_labels`,
`session_features`, `local_dates`.

For one session, the windows over a series' span form a sorted, non-overlapping
sequence of half-open intervals; `searchsorted` on the opening instants gives
every bar its candidate window in one call. Local dates use the same shape
against the zone's transitions. Both are exact — there is no bucketing anywhere
in either.

`-1` rather than `nan` for the closed bars, because these arrays are compared
constantly and `nan` compares false with itself, which silently drops every
closed bar from a filter written the obvious way.

**Profiles (`profiles.py`).** The shipped convention and the measured behaviour
are two separate statements, and `disagreements` compares them. A non-empty
result is a finding about the instrument rather than a fault: a pair whose Tokyo
session is its most active one exists.

---

## 3. Module 009 — deliverables

**Legality (`timeframes.py`).** Three timeframe classes and one predicate.
`require_resample` names which of the three reasons applies, because "cannot
resample" without one sends the reader to the source.

Weeks do not nest into months and are refused. A month is not a whole number of
weeks, and aggregating one into the other would put a bar's first days in one
month and its last in another.

**Boundaries (`boundaries.py`).** `fixed_plan`, `calendar_plan`, `session_plan`,
all producing the same `BoundaryPlan`. Separating the grouping from the reduction
is what lets one kernel serve all three: the kernel never learns what a month is.

A day is not 86,400 seconds. The local date is computed first, the grouping is
done on that, and only then is each group's opening instant converted back to
UTC — which is why a New York day is 23 hours on the spring-forward Sunday and
25 on the fall-back, and why dividing the epoch would have been an hour out of
phase for six months at a time.

**Aggregation (`aggregation.py`).** Five `reduceat` calls per conversion, plus
auxiliary columns by declared policy. `BarChunk` was deliberately *not* extended
to carry spread and tick volume: the domain type stays fixed and the extra
columns travel alongside it, so Module 006's public API needed no change.

A column with no declared policy is refused. Choosing one silently is how a
column that should have been summed gets averaged, and the result looks plausible
at every scale.

**The rule (`rules.py`).** Everything about a conversion in one frozen value, so
that a conversion is reproducible from a record rather than from the arguments
someone happened to pass. `describe()` is what gets written down.

**Four execution modes (`engine.py`).** Vectorised, chunked, streaming and
parallel, all producing identical bars. The chunked mode's whole design is the
carry: a chunk almost never ends on a bucket boundary, so its last bucket is held
back rather than emitted. The streaming mode emits a bar only once it cannot
change, because a system that acted on a bar that later changed acted on
information it did not have.

**Provenance and validation (`metadata.py`, `validation.py`).** Per-bar source
count, expected count, completeness and gap flag; six invariants checked against
the input that produced the output.

Completeness is measured against the **bucket's own duration**, which is the
only definition right in every case the engine produces. Arriving at that took a
failing test — see §6.

---

## 4. Verification

| Gate | Result |
|---|---|
| `ruff format --check .` | 250 files already formatted |
| `ruff check .` | All checks passed |
| `mypy` (strict) | No issues in 188 source files |
| `scripts/check_architecture.py` | 188 modules, 721 internal imports, 0 violations |
| `pytest -m "not performance"` | 2,321 passed |
| Branch coverage | 95.72% for `sessions` + `resampling` |

**Sessions against published calendars.** The London open holds 08:00 local
across all four 2026 transition dates in Europe/London; the NYSE regular session
holds 09:30 local and 390 minutes across both US transitions; the NYSE 2026
holiday set matches the published one exactly; the London-New York gap is four
hours between the two hemispheres' spring transitions and five outside them.

**The two labelling paths agree.** A test walks a half-week of thirty-minute
bars comparing the vectorised label against the scalar engine's, bar for bar. It
found a real disagreement during construction (§6).

**Resampling accuracy.** OHLCV matched against an explicit Python loop; volume
and extremes conserved across every fixed target; 23- and 25-hour local days;
28-, 29-, 30- and 31-day months; weeks starting on Monday and on Sunday;
session-anchored days of exactly 540 bars for a nine-hour session.

**The four modes agree at scale.** Chunked against vectorised at chunk sizes 7,
13, 60, 97 and 1,000, and again at a million bars with 65,536-row chunks;
streaming bar-by-bar against vectorised; parallel against serial at 1, 2 and 4
workers.

**Measured throughput**, on an idle workstation, taking the lower of two runs
that agreed within about 20%. Session labelling ~830,000 bars/s across eleven
sessions; masks ~7,300,000 bars/s; local dates ~16,000,000 bars/s; resampling
~23,000,000 bars/s at ten million bars; ticks ~17,500,000 bars/s. The same suite
measures three to four times slower alongside the rest of the performance tier,
which is why the assertions are floors an order of magnitude below these.

---

## 5. Decisions recorded

* [ADR-0012](adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)
  — the roadmap renumbered to 32 modules, why the session engine is an XL rather
  than the M it was scoped as, why resampling is a module rather than a helper,
  and why the ordinals survive a fourth renumbering.

---

## 6. Defects found during construction

Every one was found by a test written for these modules, in code these modules
introduced. None required a change to a previously completed module.

**Ambiguous and nonexistent local times were confused.** The first
implementation classified by comparing the offsets of `fold=0` and `fold=1` and
treating a difference as ambiguity. Under PEP 495 *both* cases differ between
folds, so every nonexistent time was silently resolved as if it were ambiguous:
02:30 on the US spring-forward Sunday returned 02:30 EST, a wall clock that does
not exist. The round trip through UTC is what separates them, and it now runs
first.

**The vectorised and scalar labelling paths disagreed for four hours a day.**
The scalar path chose the primary label with `min((duration, name))`; the
vectorised fold kept the first window of the narrowest duration it saw, in
catalogue order. Where London and New York are both open and equally long — every
weekday afternoon — one said `london` and the other said `tokyo`. The fold now
iterates in name order, which makes a tie resolve identically by construction
rather than by coincidence. Found by the test that compares the two paths bar for
bar, which is the only reason it was found at all.

**Completeness marked every session bar partial.** The expected source count came
from the *target timeframe's* nominal length, so a nine-hour London session
daily bar expected 1,440 one-minute bars and got 540 — 37.5% complete, and
`partial=DROP` discarded the entire series. A New York spring-forward day and an
exchange half day failed the same way. The expectation now comes from the
bucket's own duration, which is right in all four cases at once. A flag that
fires on every unusual day is a flag nobody reads.

**The validator folded dropped buckets into their neighbours.** When the partial
policy discarded a bar, the checks reduced over the *surviving* buckets' offsets.
`reduceat` reads each segment as running to the next offset, so the bucket before
a dropped one absorbed its bars and the check compared the engine's correct
answer against an expectation nothing produces. Every reduction now runs over the
whole plan and is filtered afterwards.

**A session anchored on a Sunday-opening window never occurred.** The Asian range
was first defined 19:00-00:00 New York, whose local weekday is Sunday for the
week's first occurrence — and the FOREX calendar treats Sunday as a weekend, so
the occurrence was dropped. Requoting it in London time (00:00-07:00) puts its
local weekday inside Monday-Friday and needs no special case. A definition whose
local weekday falls outside its calendar's trading week produces nothing, silently.

**The futures day model produced a zero-length phase.** `futures_definitions`
assumed the daily halt was interior to the trading day, so CME's 17:00 open with
a 16:00-17:00 halt gave an overnight phase from 17:00 to 17:00. The halt is
actually the gap *between* one day's close and the next day's open, so it is not
modelled as a phase at all; what is modelled is the boundary between the
electronic overnight phase and the pit-hours day session, which is a real
difference in depth.

**A whole-day window collapsed to zero minutes.** `crypto_day` was expressed as
00:00 to 00:00:00.000001, which does not cross midnight and is therefore zero
minutes long. A `full_day` flag now states the intent explicitly, so a definition
whose two times are *accidentally* equal is still refused.

**A kill zone closing at midnight was refused.** The midnight-crossing test used
the `full_day` flag rather than comparing the two times, so a 20:00-00:00 window
computed its close on the same local day and failed validation. Reachable by
every one of the four shipped kill zones.

**Nesting was over-strict for calendar targets.** `can_resample` required a fixed
source to divide an *hour*, which refused 4h→1w and 4h→1mo — both perfectly
sound. The condition is that the source divides a *day*. Whether it also aligns
with a non-UTC midnight cannot be known without the zone, so the engine checks
the actual bucket opens at execution and records a note; no source bar is ever
split, so totals are conserved either way.

---

## 7. Performance work

Nothing here needed optimising after the fact, because the shape was chosen for
it. Two decisions did the work.

**Labelling is a binary search, not a scan.** The naive design asks the engine
about every bar. Seven million bars against eleven sessions is seventy-seven
million interval comparisons plus the timezone conversions inside them — minutes
of wall time per study, which means it is never done and the study proceeds
unlabelled. Expressing it as `searchsorted` over a few thousand window boundaries
makes it a second, and the cost is now independent of the number of bars in a way
it was not.

**Local dates are computed from transitions, not per bar.** Converting seven
million timestamps through `zoneinfo` one at a time is the dominant cost in every
naive implementation of a calendar resample. A zone's transitions over twenty
years are about forty instants; `searchsorted` against them gives each bar its
offset, and adding it turns the timestamp into a local wall clock. Measured at
~16,000,000 bars/second.

The one place a Python loop survives is per *bucket* rather than per bar:
converting each distinct local bucket start back to a UTC instant. A twenty-year
minute series has seven million bars and five thousand daily buckets, so the loop
runs five thousand times and does not appear in the profile.

---

## 8. Deliberately not built

**No lunar or lunisolar holidays.** `XHKG` and `XSES` ship their solar-dated
closures and say so. Computing Lunar New Year needs a Chinese calendar
implementation; approximating it would produce a date that is wrong and looks
authoritative, which is worse than a documented gap.

**No product-specific exchange calendars.** One calendar per venue. CME's
complexes differ on Good Friday and on the holiday-eve closes; the conservative
full closure is used and the difference is recorded.

**No broker-specific CFD hours.** A CFD is a contract about an instrument traded
somewhere else, so its hours are the underlying's minus whatever the issuer
withholds. The platform models the underlying's and records that the issuer's may
be narrower. Inventing a schedule would be a fiction the results could not be
corrected for.

**No `BarChunk` extension for spread and tick volume.** Adding columns to a
completed module's domain type would have been a public API change for every
consumer of it. Auxiliary columns travel alongside instead, with a declared
aggregation each — which is strictly more general, because it also carries open
interest, VWAP and anything a vendor invents next.

**No parallelism within one series.** A series cannot be split without first
deciding where its buckets fall, which is the work. The chunked mode is the
answer for one large file and produces identical bars.

**No gap filling.** A resample that finds no source bars for an interval emits no
bar for it, and flags the next bar as following a gap. Synthesising a flat bar
would invent prices that were never traded, which is the same decision Module 007
made about missing bars and for the same reason.

**No timezone database bundling.** The platform uses the system's IANA data
through `zoneinfo`. Bundling `tzdata` would pin every deployment to whatever
release shipped with the platform, and a jurisdiction that changes its
daylight-saving dates — as several have recently — would be silently wrong until
the platform was upgraded.

---

# Modules 010 and 011 — Contract Roll & Corporate Actions Engine & Feature Engineering Engine

* **Modules:** 010 — Contract Roll & Corporate Actions Engine; 011 — Feature
  Engineering Engine
* **Version:** 0.6.0
* **Closed:** 2026-08-08
* **Status:** COMPLETE — every acceptance gate verified

Built together because the second consumes the first and neither is worth much
alone. A feature computed on an unadjusted equity series measures a 50% split as
a return; a perfectly adjusted series with no features on it is a chart. Kept as
two modules because the dependency is strictly one-directional — the feature
engine consumes prepared series and nothing in the preparation engine needs a
feature — and because their completion criteria are different in kind: one is
proved by a round trip, the other by a truncation sweep.

---

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| `src/aqrp/instruments` | 11 | 7,492 |
| `src/aqrp/features` | 25 | 9,932 |
| `src/aqrp/timeseries` (declared) | 1 | 44 |
| `aqrp instruments` and `aqrp features` CLI groups | 2 | 380 |
| Configuration sections | - | 173 |
| Tests | 4 | 2,530 |
| Documentation (INSTRUMENTS, FEATURES, ADR-0013, ADR-0014) | 4 | 1,128 |
| **Total** | **47** | **21,679** |

Two packages moved from declared to complete — `instruments` (new, layer 6) and
`features` (layer 6) — and one new package, `timeseries` (layer 7), is declared
and reserved.

**89 features in 12 families. 13 corporate-action kinds. 7 roll triggers.**

---

## 2. Module 010 — deliverables

**Contracts (`contracts.py`).** `ContractMonth`, `FuturesContract`,
`ContractSeries`, `ContractSpecification`, `ContractQuotes`, three expiration
rule shapes and six shipped roots.

Expirations are **rules**, for the reason Module 008 gives about holidays: a
table has an end and a rule answers for 2031. Every rule resolves against a
`TradingCalendar`, because "three business days before" is meaningless without
one and a fallback to weekdays would be wrong on every expiry adjacent to a
holiday — which is a large fraction of them, since exchanges site expirations
near month boundaries and month boundaries attract holidays.

`roll_deadline` is the module's most load-bearing single line: first notice for
a physically settled contract, last trading day for a cash-settled one. Gold's
first notice falls a *month* before its last trading day, so a roll rule
measured from expiry would take delivery of a hundred ounces, and one expression
now serves both kinds of contract.

**The adjustment algebra (`adjustment.py`).** One factor type —
`adjusted = raw × ratio + offset` — and everything in the package produces it. A
2-for-1 split, a dividend, a Panama roll and a ratio roll differ only in which
of the two coefficients they set, so nothing downstream branches on what
happened, and a history carrying a split *and* a roll is corrected in one pass
with one audit trail.

Composition is a suffix recurrence — `R[i] = r_i·R[i+1]`,
`O[i] = o_i·R[i+1] + O[i+1]` — evaluated once over the factors and read per bar
with one `searchsorted`. Cost is independent of the number of factors and of the
length of the series.

Direction belongs to the *series*, not to a factor. `forward()` changes the
method and rewrites nothing, so there is exactly one place the arithmetic can be
wrong rather than two that agree until the first mixed history.

**`AdjustedSeries` refuses a repeat.** A split applied twice halves the history
again and produces a chart that is entirely ordinary. It is the one failure in
the subject with no symptom at all, so it is prevented structurally: the type
carries the fingerprint of everything applied and raises.

**Rolls (`rolls.py`).** Seven requested triggers and an eighth outcome. One
vocabulary for both, so a calendar in which most events read `deadline` is
visibly a calendar whose rule is doing nothing.

A confirmation window fires on the **last** bar of the confirming run rather
than the first: a rule confirmed over three bars has not been confirmed until
the third, and rolling on the first uses information the rule did not have.

Every rule has a deadline. A liquidity trigger that never fires is a real case —
a thin back month on a holiday-shortened week — and without the deadline it
produces a series that holds crude oil into delivery.

**Continuous series (`continuous.py`).** A parallel `int32` column indexes each
bar's contract: four bytes a bar rather than a fifty-byte string, and the
difference between a series that can answer "was this signal on the contract
about to expire?" and one that cannot.

**Corporate actions (`actions.py`, `equities.py`, `identity.py`).** Thirteen
kinds in three groups — five change the price, three change the identity, two
end it, and the rest are vocabulary. `action_id` digests what an action *does*
and excludes provenance, so one split from two vendors is one action and two
records that disagree both survive.

The reference price is the last close **strictly before** the ex-date, because
the entitlement detaches between that close and the ex-date's open. Using the
ex-date's own open understates every correction by roughly the yield: small per
event, and cumulative over eighty quarters.

Ratios are the default for distributions. Eighty quarters of dividends on a
stock that was $3 in 1998 is more than $3, so a difference-adjusted equity
history reaches zero and goes below it; a ratio adjustment multiplies and cannot.

**Audit and validation (`audit.py`, `validation.py`).** What was **not** done is
as prominent as what was. A pipeline that corrects nine dividends and silently
skips the tenth produces a series with one uncorrected step and a report saying
nine; `SkippedAction` carries the reason and `is_usable` is false while any
remain.

Nine checks, of which `positivity` is deliberately a warning: a
difference-adjusted history below zero is the documented cost of the method, and
refusing would silently force every caller onto ratios.

**The pipeline (`pipeline.py`).** `PreparationSpec` records the policy, the roll
rule, the action schedule's digest and the source series' digest. Two runs
producing different numbers must differ in something the spec records; if they
do not, the spec is what is wrong, which is a bug with a location.

---

## 3. Module 011 — deliverables

**Kernels (`kernels.py`).** Twenty-eight primitives, and two shapes chosen per
operation. Additive reductions from cumulative sums, so a 500-period mean costs
what a 5-period one does — measured at 20.2 against 25.3 million bars/second.
Order statistics from `sliding_window_view`, which is a stride trick and costs
no memory.

Three decisions carry the numerical weight:

*Variance is centred before it is accumulated.* The textbook `E[x²] − E[x]²`
form on a price series around 4000 subtracts two numbers agreeing to ten
significant figures and leaves about six bits of answer. A test asserts the
right answer at a price level of 1e7, which the uncentred form fails outright.

*Non-finite values are counted separately.* One `nan` inside a raw cumulative sum
poisons every subsequent value, so a single missing bar — or the warm-up of a
lagged input, which is a missing bar by construction — would turn the rest of a
column to `nan` and look like a broken kernel rather than a gap in the data.

*The exponential mean is a blocked closed form.* The recurrence expands to a
weighted sum; factoring out `d^t` turns it into one `cumsum`, blocked so the
reciprocal weights stay finite. Exact to 4.4e-16 against an explicit loop over
200,000 bars, and about fifteen million bars a second.

**Specifications, frames and the registry.** A feature is a fingerprinted
*recipe*: a column of numbers cannot be checked, rebuilt or compared with
another study's column of the same name. Parameters are normalised into sorted
pairs, so two equivalent specifications are equal and not two cache entries for
one computation, and names are derived — `volatility.atr` at 14 becomes
`volatility_atr_14`.

`register_feature` is the **only** path, and the shipped catalogue uses it.
A deployment's own feature is fingerprinted, ordered, warmed up, validated and
cached identically because there is no second path.

**The graph (`graph.py`).** Warm-up composes **along the chain**: a 20-bar
z-score of a 14-bar average is not meaningful for 33 bars, not 20. Taking the
maximum instead — the cheap alternative — feeds a model thirteen rows computed
from a partial window, which nothing downstream can detect. The pipeline then
records the larger of the declared and the *measured* warm-up, because a
declaration is a claim and a `nan` prefix is a measurement.

Unsatisfied inputs, duplicate column names and cycles are refused at plan time,
which is why a four-minute run does not fail at minute three.

**The catalogue.** Eighty-nine features in twelve families. Six volatility
estimators rather than one, because each has a different blind spot: Parkinson
is five times more efficient and blind to gaps, Rogers-Satchell is the only
range estimator unbiased under drift, and Yang-Zhang handles both at the cost of
the longest warm-up. Time is encoded cyclically — hour 23 and hour 0 are one
hour apart, and a model given the integers sees them as twenty-three apart.

Nothing claims a parameterisation is standard. That is Module 012's, and
ADR-0014 records the commitment that it will bind to these kernels rather than
reimplement them.

**Look-ahead is structural.** `LABEL` is the only forward-looking kind, `leaks`
is derived from the kind rather than from a flag an author can forget, labels are
excluded from `to_matrix()` by default, and `transform.lag` refuses a negative
shift. Then the check nothing else can make: the suite computes **every**
registered feature over a series and over a truncated prefix and requires the
overlap to agree. It runs on 84 features, and its control case — a label, which
must disagree — is asserted too.

**Three execution modes.** Vectorised and level-parallel are identical;
streaming is identical for every bounded-window feature. The exception is named
rather than hidden: `unbounded_features` lists the exponential and expanding
ones, whose streamed values converge geometrically instead. Naming them is the
honest alternative to a guarantee that quietly does not hold.

---

## 4. Verification

| Gate | Result |
|---|---|
| `ruff format --check .` | clean |
| `ruff check .` | All checks passed |
| `mypy` (strict) | No issues in 226 source files |
| `scripts/check_architecture.py` | 226 modules, 924 internal imports, **0 violations** |
| `pytest -m "not performance"` | **2,664 passed**, 5 skipped |
| `pytest -m performance` | **88 passed** (15 of them these modules') |
| Branch coverage (gate 85%) | **88.80%** overall; **91.38%** for `instruments`, **87.80%** for `features` |
| Docstring examples | Every example executes and matches |

**Round trips.** A random schedule of six factors — mixed ratios, offsets and
volume ratios — applied to a 400-bar series recovers the printed prices to
1e-12 relative, over five seeds. Every continuous series built in the suite
reconstructs its per-contract source prices exactly.

**The stitch is gapless.** `validate_continuous` compares the adjusted close of
the last bar on each outgoing contract against what the incoming contract's
close becomes under the remaining factors, for both adjustment methods, at every
roll.

**No look-ahead.** 84 features swept against a truncated series; a label
asserted to disagree, so the sweep is known to be capable of failing.

**The modes agree.** Parallel against serial on six features at 500,000 bars;
streaming against whole-series on four features at 4,000 bars with 512-row
chunks; both bar for bar.

**End to end.** Four quarterly ES contracts written as CSV, loaded through the
Module 006 loader, judged usable by the Module 007 quality engine, rolled,
stitched, adjusted under three methods, validated, and featurised — with the
three methods asserted to *disagree*, because that disagreement is the reason
the stitch is recorded on the series rather than recomputed.

**Measured throughput**, on an idle workstation.

| Operation | Rate |
|---|---|
| `rolling_mean`, window 5 / 500 | ~25.3 M / ~20.2 M bars/s |
| `rolling_std`, window 100 | ~9.3 M bars/s |
| `rolling_slope`, window 20 | ~29.4 M bars/s |
| `ewm_mean`, span 20 | ~15.3 M bars/s |
| `percentile_rank`, window 20 | ~14.6 M bars/s |
| `rolling_median`, window 20 | ~2.5 M bars/s |
| Four features × 1M bars | ~10.9 M values/s |
| Whole catalogue, 77 columns × 1M bars | ~4.9 M values/s |
| Streaming 2M bars | ~4.1 M bars/s, peak frame 1.5 MiB |
| Parallel, 4 workers vs 1 | 1.57× (recorded, not asserted) |
| Cache, cold vs warm | 145 ms → 6 ms |
| Adjust / invert 1M bars | ~19.1 M / ~18.4 M bars/s |
| Stitch 8 contracts, 2M bars | ~3.7 M bars/s |

---

## 5. Decisions recorded

* [ADR-0013](adr/0013-split-the-instrument-lifecycle-module.md) — the
  instrument-lifecycle module split from the time-series store; why one module
  cannot span layers 6 and 7; why the store is numbered 033 and not 011.
* [ADR-0014](adr/0014-features-before-indicators.md) — feature engineering
  precedes the indicator engine; the boundary between them is *convention*
  rather than computation; and the commitment that Module 012 will bind to
  these kernels rather than reimplement them.

---

## 6. Defects found during construction

Every one was found by a test written for these modules, in code these modules
introduced. None required a change to a previously completed module.

**A leading `nan` poisoned an entire column.** `rolling_sum` accumulated a raw
cumulative sum, so one non-finite value made every subsequent window `nan` — not
just the windows containing it. Any lagged or differenced input, whose warm-up
*is* a leading `nan` by construction, therefore produced an all-`nan` feature.
Found by the round trip through `transform.lag`. The non-finite entries are now
counted separately, so a window that does not contain one is unaffected.

**The Wilder average seeded itself from that `nan`.** The recursion started at
index 0 whatever was there, so `momentum.relative_strength` — whose input is a
price *change*, undefined at the first bar — was `nan` for its entire length.
Found by the catalogue sweep asserting every feature computes *something*, which
was added for exactly this class of failure. The recursion now starts at the
first finite observation.

**The median absolute deviation was a rolling median of a rolling deviation.**
Both medians must be taken over the *same* window; composing them instead
measures a different quantity and is `nan` for the first `2(w−1)` bars, because
the inner median's warm-up falls inside the outer window. The arithmetic moved
into a `rolling_mad` kernel where the reason is recorded.

**The streaming mode did not match the whole-series one, and the module
docstring claimed it did.** An exponential average has infinite memory, so no
finite overlap reproduces it exactly. The claim was the defect, not the code:
`unbounded_memory` is now declared on the five affected definitions,
`unbounded_features` lists them, and the guarantee is stated as holding for
bounded windows. A test asserts the exception converges geometrically rather
than pretending it does not exist.

**The roll detector produced no event when both contracts' histories ended
together.** Correct behaviour — there is no later bar to move onto — but the
first fixture had every contract sharing one span, which is not what a vendor
supplies. The fixture was wrong, and it was hiding the deadline path entirely.
Rewritten so each contract runs to its own expiry, which is also what made the
integration suite exercise a real roll.

**A back-month series rolled on its own liquidity.** The first `depth`
implementation read the trigger from the pair being rolled, so a depth-1 series
waited for the *back* month's own crossover — a quarter late, by which time it
had become the front month. The trigger is now read on the front pair and the
series moves the pair `depth` contracts along.

**`_check_roll_continuity` compared against a tautology.** It adjusted the
outgoing price and compared it with the adjusted outgoing price, so it passed
whatever the factors said. Comparing against what the *incoming* price becomes
under the remaining factors is the check that has content.

**A dataclass field named `scores` defaulted to `None` and was patched in
`__post_init__` with `object.__setattr__`.** It type-checked only with an
`ignore`, which is the signal that the design is wrong. Replaced with a
`default_factory`.

**Three benchmark fixtures were dated in the future**, which the Module 006
loader correctly refuses. The loader was right; the fixtures now live where real
data lives.

**One benchmark asserted a throughput floor and had to have it removed.** The
whole-catalogue measurement - 77 columns over a million bars, about sixteen
seconds on an idle machine - passed in isolation at 4.8 million values per
second and failed inside a full-tier run competing with two other pytest
processes, at a floor already ten times below the measured figure. It is the
longest single measurement in the suite and therefore the one most exposed to
whatever else the host is doing, so the floor was measuring the machine rather
than the code.

Module 006 reached the same conclusion about its parallel-loading benchmark and
recorded the rule this repeats: *the threshold was not loosened, it was removed,
because it was measuring the wrong thing*. What the test asserts now is what an
algorithmic regression would actually break - every declared column is produced,
and every one is a full-length series - and the rate is printed for the trend.

---

## 7. Performance work

Nothing needed optimising after the fact, because two shapes were chosen for it
and one was corrected during construction.

**Additive reductions are cumulative sums.** The naive design reduces over a
sliding window, which is `O(n·w)`: a 500-period mean over ten million bars is
five billion additions and about eight seconds. As a cumulative sum it is 400
milliseconds and independent of the window, which is the difference between a
parameter sweep and an overnight job. The benchmark asserts the independence
directly, at windows 5, 50 and 500.

**The exponential mean was a Python loop and is not.** A million-bar loop is
roughly a second per column, and the catalogue has five columns that need one.
Expanding the recurrence into a scaled `cumsum` — blocked so the reciprocal
weights do not overflow — is 65 milliseconds, and *exact*: the recurrence is
first order, so a block seeded with the previous block's last value produces the
same numbers as an unbroken run, measured at 4.4e-16 over 200,000 bars.

**The regression slope is a convolution, not a solve.** The design matrix is the
same for every window, so the normal equations reduce to one `np.convolve`. A
`polyfit` per bar is roughly four hundred times slower and gives the same
answer.

**Parallelism is across features and levels, never within a column.** A single
column is one NumPy reduction; splitting it means deciding where its windows
fall, which is the work. Measured at 1.57-1.63× on four workers over six
features, which is recorded and not asserted - a wall-clock ratio measures the
machine's load at that instant, and Module 006 has the scar to prove it. So does
this module now: the one benchmark here that *did* assert a rate over a long
measurement failed under contention and had its threshold removed, for the same
reason and by the same reasoning (§6).

---

## 8. Deliberately not built

**No time-series store.** Split into Module 033 by ADR-0013 rather than dropped:
roll policy is a layer-6 judgement and a store is a layer-7 adapter, and one
module cannot span both because layer 6 may not import layer 7.

**No vendor corporate-action readers.** `ActionSchedule` is the platform's
shape. A reader for a particular vendor's format is an adapter, and putting one
here would tie the arithmetic to whoever supplied the data.

**No conversion factors or cheapest-to-deliver.** `ZN` ships its dates; the
basket mechanics of a deliverable bond future are a subject of their own.

**No named indicators.** RSI(14) and the Bollinger bands are conventions with
reference values to match, and that is Module 012's completion criterion, not
this one's. Module 011 ships the computations they will be bound to and claims
nothing about which window is right.

**No incremental feature update.** A pipeline computes a whole series at once; a
live engine updates one bar at a time. The incremental path belongs with the
conventions that need it.

**No cross-sectional ranking across a universe.** Two series produce a relative
strength; a rank against three thousand instruments needs the universe, which is
a research-orchestration concern.

**No model-based feature selection.** Recursive elimination and permutation
importance need a fitted model and belong to Module 020. A half-version here
would give the platform two answers to one question.

**No feature persistence.** The cache is in-process and bounded in bytes. A
feature store on disk is a store, and stores are Module 033's.

---

# Module 012 — Indicator Engine

* **Module:** 012 — Indicator Engine
* **Version:** 0.7.0
* **Closed:** 2026-08-11
* **Status:** COMPLETE — every acceptance gate verified

Built alone, because its completion criterion is unlike any other module's and
would have been diluted by sharing one. Every other module here is proved by an
internal consistency argument — a round trip, an invariant, a comparison between
two of its own execution modes. This one is proved against something *outside*
the platform: a convention that exists in published literature, and a number a
reader can derive with a pencil and disagree with.

---

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| `src/aqrp/indicators` | 17 | 6,929 |
| `src/aqrp/features` (additive) | 4 | +226 |
| `aqrp indicators` CLI group | 1 | 370 |
| Tests | 5 | 2,650 |
| Fixture (`tests/fixtures/indicator_reference.json`) | 1 | 728 |
| Documentation (INDICATORS, ADR-0015, ADR-0016) | 3 | 927 |
| **Total** | **31** | **11,830** |

One package moved from declared to complete: `indicators` (layer 6).

**38 indicators. 54 output columns. 6 categories. 5 new kernels in Module 011.**

---

## 2. Deliverables

### 2.1 The contract (`contract.py`)

An indicator is not a function that turns bars into numbers. A function cannot
be listed, searched, validated, serialised, cached or trimmed, and it cannot
tell a study whether it reads a future bar. So an indicator is a *definition* —
name, version, category, parameter schema, outputs with per-output warm-up and
dtype, look-ahead class, streaming semantics, declared reuse, formula and
reference — plus the computation, and the two travel together.

**A definition is a declaration; a binding is a decision.** Binding validates one
parameterisation and is what everything downstream carries, which is why an
invalid parameter set fails at `bind` rather than four minutes into a run, and
why a recorded study can carry the decision without the code.

**The version is the *convention's*, not the code's.** It changes when the
numbers change — a different seeding rule, a different default — and not when an
implementation is tidied, because what a recorded study needs to know is whether
its values would be reproduced.

**The declared look-ahead class is checked against the computation family.**
Module 011 derives `leaks` from the feature kind rather than from a flag an
author can forget, so an indicator claiming to be causal while registering as a
label is refused at construction rather than described one way by the registry
and another by the frame its values land in.

### 2.2 The bridge (`registry.py`, ADR-0015)

Every indicator registers its computation *in Module 011's registry*, under the
reserved factory family `indicator`. `IndicatorRegistry` wraps `FeatureRegistry`
rather than paralleling it.

Five things Module 011 already does are things an indicator set needs — ordering
by dependency, composing warm-up along a chain, keying a cache on a recipe and
an input, executing vectorised/parallel/streamed, and validating a frame. Each
is between one hundred and four hundred lines, each is tested, and each has a
subtlety that took a defect to find. A second copy of any of them would agree
with the first until one was fixed.

The adapter is where the whole edge lives, and three lines of it matter: the
feature's `defaults` are the schema's, so Module 011 refuses a misspelled
parameter at plan time as well as at bind time; the feature's `warmup` is the
bound indicator's, so Module 011's graph composes it with everything downstream;
and the compute function **binds before it computes**, so there is no path to a
computation with unchecked parameters.

What falls out for free is composability. `z-score of an RSI`, `EMA of an ATR`,
`RSI of a derived feature` and `indicator → feature → indicator` are ordinary
pipeline entries rather than special cases, because each is a dependency edge
between two columns and that is what the graph already resolves.

### 2.3 The conventions (`smoothing.py`)

The single most load-bearing file in the module, and it holds one idea.

An exponential average is a recurrence, and a recurrence needs a seed. Module
011's kernels seed from the **first finite observation** — pandas'
`ewm(adjust=False)` — which is right for a feature: no minimum history, a value
at every bar, no claim about which window is standard. Every published technical
indicator seeds from the **simple mean of the first `period` observations**.

The two disagree, materially and for a long time. At a fourteen-period Wilder
decay the seed still carries about `(13/14)^n` of the answer — a quarter of it
after fifty bars. An RSI seeded either way is a plausible oscillator; only one of
them is RSI.

`sma_seed` replaces the first `period` observations with their mean, at the
position of the *last* of them, and leaves everything after untouched. Module
011's recursion starts at the first finite observation and seeds itself from it,
so feeding it that series **is** the published convention — expressed without a
second recursion existing anywhere in the platform.

The same trick handles a leading gap. A true range is undefined at the first bar,
a directional movement at the first two; marking those `nan` and letting the seed
form over the first `period` *defined* observations is what makes a
fourteen-period average true range start at bar fourteen rather than bar
thirteen, which is where every reference implementation starts it.

### 2.4 Warm-up, derived (`warmup.py`)

Two operations generate every warm-up in the catalogue: chained stages **add**,
parallel branches take the **longest**. MACD's signal line is
`chain(longest(exponential(fast), exponential(slow)), exponential(signal))` —
33 bars at the published defaults, and not 26.

Three statements generate the rest: a simple average of `n` values is defined
from the `n`-th bar, an average seeded from a simple mean inherits that warm-up,
and a quantity needing a previous bar starts one bar later.

The suite asserts something stronger than "the declaration is safe". For all 54
columns at their published defaults, the declared warm-up is **exactly** the
index of the first finite value. A declaration larger than the truth discards
usable data; one smaller feeds a model rows computed from a partial window, and
only the second is invisible. Away from the defaults the declaration is a bound
rather than an identity, and it holds in the direction that matters.

### 2.5 The catalogue

Thirty-eight conventions across trend, momentum, volatility, channel, volume and
price. The bands, the directional indicators and the signal lines are **outputs**
rather than entries — `adx.plus_di`, `bollinger_bands.percent_b`, `macd.signal` —
because an upper band registered separately would compute its own middle line,
which is the same arithmetic written twice.

Two conventions are *bindings* rather than implementations: the close-to-close
return and the log return are Module 011's `returns.simple` and `returns.log` at
a stated horizon, and call the registered feature rather than recomputing it.
That is the strongest available form of the no-duplication rule.

Conventions settled and documented, each because implementations disagree:
population dispersion for Bollinger; a Donchian channel that includes the current
bar; an Aroon window of `period + 1` bars with ties resolving to the most recent;
an annualisation factor that is a stated parameter rather than a guess; a
session-anchored VWAP; and a vanishing denominator that is `nan` rather than 0,
50 or 100 — because all three of those are values a study would read as
information, and one is the value the indicator takes at its most extreme.

### 2.6 The incremental path (`streaming.py`, ADR-0016)

`IndicatorStream` keeps the last `warmup + 1` bars and recomputes the indicator
over them. There is one implementation of every indicator, and the incremental
path calls it.

The alternative — thirty-eight per-indicator update rules — is `O(1)` per bar and
is thirty-eight second implementations of arithmetic that already exists, each
able to drift from its vectorised twin in exactly the way a differently seeded
Wilder average drifts. The standing gate on duplicate implementations forbids it,
and this is the case the gate exists for.

For a bounded window the replayed value is not approximately the whole-series
value, it **is** it — asserted for all 29 exact indicators to 1e-12 over three
hundred bars. The cost is stated rather than hidden: about 140 microseconds a
bar, three orders of magnitude slower per bar than the vectorised path and three
orders of magnitude faster than any live feed delivers.

`StreamingSemantics` names three guarantees rather than one boolean, because the
three shipped shapes give three different ones: `EXACT` for a bounded window,
`CONVERGENT` for an exponential recursion whose residual decays geometrically in
the buffer length, and `ANCHORED` for a running total whose *level* depends on
where the buffer began and does not converge at all.

### 2.7 Five kernels added to Module 011

Added where the kernels live rather than where the callers do, which is the whole
point of ADR-0014:

`rolling_weighted_mean` (WMA and HMA), `rolling_argmax` and `rolling_argmin` —
*where* an extreme sits rather than what it was, which Aroon needs and which
searching for the extreme's value would get wrong whenever it repeats —
`rolling_mean_deviation` — the `L1` spread about the *mean*, distinct from
`rolling_mad`'s spread about the median, and the denominator a commodity channel
index divides by — and `cumulative_sum`, which completes the
`cumulative_max`/`cumulative_min` family and replaced an inline `np.cumsum` that
was already in `volume.on_balance`.

`FeatureRegistry.unregister` was added for symmetry: a registry that can only
grow makes a test that registers one definition leak it into every test that
follows.

---

## 3. Verification

| Gate | Result |
|---|---|
| `ruff format --check .` | clean |
| `ruff check .` | All checks passed |
| `mypy` (strict) | No issues in 243 source files |
| `scripts/check_architecture.py` | 243 modules, 1,035 internal imports, **0 violations** |
| `pytest -m "not performance"` | **3,068 passed**, 5 skipped |
| `pytest -m performance` | **103 passed** (15 of them this module's) |
| Branch coverage (gate 85%) | **89.47%** overall; **99.37%** for `indicators` |
| Docstring examples | Every example executes and matches |

**Two independent references, and both can fail.** Twenty-four of the thirty-eight
conventions are compared against explicit `O(n·w)` loops transcribed from the
published definitions, over a random four-hundred-bar series, to 1e-9. All thirty-eight are
compared against a forty-bar analytic fixture — the close is the integers 1 to 40
— whose forty-nine expectations are each derived by hand and carry the derivation
in one sentence. The controls are asserted too: an EMA seeded Module 011's way
must *disagree* with the published one, and a Bollinger band on the sample
estimator must disagree with the population one.

**No look-ahead.** All thirty-eight swept against a truncated series; a
deliberately forward-looking indicator asserted to disagree, so the sweep is
known to be capable of failing.

**Every mode agrees.** Vectorised against level-parallel on six indicators at
60,000 bars; chunked against whole-series at 1,000 bars with 137-row chunks;
bar-at-a-time against vectorised for all 29 exact indicators at 300 bars, to
1e-12. The two that are not exact are named by `inexact_indicators` and their
convergence is asserted to improve with the buffer rather than assumed.

**Every declared warm-up is exact.** 54 columns at their published defaults,
declared value equal to the measured `nan` prefix in every one; and never below
the measured value at the smallest legal parameterisation or at five times the
default, across two seeds.

**No duplicated arithmetic.** An architecture test parses the catalogue's source
and fails on a call to any of twelve NumPy reductions; a second resolves every
declared `reuses` entry against the registry or the module it names.

**End to end.** A vendor CSV loaded through Module 006, judged usable by Module
007, resampled by Module 009 and computed through four routes — the indicator
pipeline, a bare feature pipeline naming the same factories, the chunked stream
and the bar-at-a-time stream — with the same values arriving at the end of each.

### Measured performance

| Operation | Rate |
|---|---|
| `sma` × 1M bars | ~29,500,000 bars/s |
| `sma`, period 20 / 200 | ~22,000,000 / ~20,200,000 bars/s |
| `ema` / `atr` / `cci` / `rsi` / `adx` × 1M bars | ~10.8 / ~8.2 / ~5.0 / ~4.8 / ~2.2 M bars/s |
| Bollinger bands, 5 outputs × 1M bars | ~26,300,000 values/s |
| Three-indicator chain × 1M bars | ~13,300,000 values/s |
| Whole catalogue, 54 columns × 1M bars | ~10,500,000 values/s (5.2 s) |
| Streaming 2M bars, peak frame | ~2,600,000 bars/s, 2.5 MiB |
| Parallel, 4 workers vs 1 | 1.14× (recorded, not asserted) |
| Cache, cold vs warm | 539 ms → 0.5 ms |
| Bar-at-a-time, 20-bar buffer | ~140 µs/bar |

The window-independence is the figure that matters: a 200-period average costs
about 9% more than a 20-period one rather than ten times more, because the kernel
underneath it is Module 011's cumulative-sum form. That property is inherited
rather than reimplemented, which is the module's whole thesis expressed as a
number.

---

## 4. Decisions recorded

| ADR | Decision |
|---|---|
| [0015](adr/0015-indicators-are-bound-features.md) | An indicator is a feature with a bound parameterisation |
| [0016](adr/0016-the-incremental-path-is-a-bounded-replay.md) | The incremental path is a bounded replay, not a per-indicator recurrence |

Both were the decisions `PROJECT_STATUS.md` recorded as waiting for this module —
where the incremental path lives, and what a reference actually is.

---

## 5. Defects found during construction

Every one was found by a test written for this module. None required a change to
a previously completed module's behaviour.

**The first catalogue had no way to express "this output has no warm-up".**
Every output declared a warm-up function, and the six conventions defined at the
first bar wrote `lambda bound: 0`, which the linter correctly flagged as an
unused argument six times. The fix was to name it — `warmup.immediate` — which
also made "this output has no warm-up" a statement in the catalogue rather than
a literal a reader has to interpret, and put the six conventions making that
claim one grep apart.

**The session-anchored VWAP subtracted the wrong total for the first session.**
The anchor index was computed as "the bar before this session started", which is
`-1` for the first session — and NumPy's negative indexing made that the *last*
element of the running total, so the first session's VWAP was computed against
the whole series' turnover. The docstring had rationalised it. Fixed by
prefixing the cumulative totals with a zero, so a session's total is one
subtraction whatever the session is; without the prefix the first session needs
its own branch, and the branch is where the off-by-one would live.

**TEMA's fixture entry asked for a value the series could not produce.** A
twenty-period triple exponential average has a warm-up of 57 bars and the
analytic fixture is 40 bars long, so the expectation was `nan` against a derived
40.0. The fixture was wrong, not the code — but it is recorded because it is
exactly the failure the *rest* of the fixture exists to catch, arriving from the
other direction.

**Two module labels in the architecture diagram had been swapped since ADR-0014.**
`M11[011 Indicator Engine] --> M16` and `M12[012 Feature Engineering] --> M16`
survived the transposition of the two modules eight days earlier. Found while
updating the diagram rather than by a test, which is the honest account: the
architecture checker verifies imports and the contract, and nothing verifies a
Mermaid label.

**`IndicatorRegistry.lines` could not be annotated.** The contract asks for a
`list` accessor, which shadows the builtin inside the class body and makes
`list[str]` resolve to the method. Caught by mypy. Fixed with a module-level type
alias rather than by renaming an accessor the contract asks for.

---

## 6. Deliberately not built

**No per-indicator incremental recurrence.** ADR-0016.

**No separate indicators for bands, signal lines or directional indicators.**
They are outputs, addressable by name, carrying their own metadata. Registering
`bollinger_upper` separately would compute its own middle line.

**No configuration section.** The package's declared boundary is pure computation
over bars — no I/O, no configuration and no clock — so every indicator is
testable against a hand-written twelve-bar fixture. The execution options a
caller varies (workers, cache size, dtype) belong to Module 011's `features`
section, because they are properties of the pipeline that executes both. The
entry-point note in `PROJECT_STATUS.md` suggested registering an
`IndicatorsConfig`; the package's own binding boundary statement, written when it
was declared, says the opposite, and the boundary won.

**No candlestick patterns and no chart geometry.** Those are classifications
rather than published numeric conventions, and their reference implementations
disagree with each other about what a hammer is. A convention this module cannot
prove is a convention it should not claim.

**No trading rules or thresholds.** An overbought level is a strategy's decision.
The catalogue reports the number; Module 016 decides what to do about it.

**No indicator persistence.** The cache is in-process and bounded in bytes. A
store on disk is Module 033's subject, as it is for features.

**No third-party reference library.** Matching TA-Lib would have been the
shortest path to "matches a reference implementation", and it would have made a
runtime dependency out of a test fixture and pinned every future value to
whatever that library does next. Explicit loops written from the published
formulas, plus a series whose answers are closed-form, are re-runnable by a
reader in ten years with no dependency at all.

---

# Module 013 — Backtest Engine Core

A record of what Module 013 delivered, why each piece exists, and how it was
verified.

* **Module:** 013 — Backtest Engine Core
* **Version:** 0.8.0
* **Closed:** 2026-08-12
* **Status:** COMPLETE — every acceptance gate verified

---

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| `aqrp/engine` | 21 | 10,402 |
| Tests | 8 | 4,900 |
| Decision records | 1 | 130 |
| **Total** | **30** | **15,232** |

Trading logic executes. A strategy is called once per bar with a view of the
market it cannot read past, its orders become live on the next bar, they are
matched against that bar, costed, and settled into an account whose identities
are checked at every instant.

---

## 2. Deliverables

### 2.1 The look-ahead defence

| Artefact | Purpose |
|---|---|
| `view.ReplayCursor` | One mutable integer per run. Everything else reads it; nothing else changes it |
| `view.SeriesView` | A column readable only up to the cursor. Offsets are relative and non-positive |
| `view.MarketView` | One instrument's bars, exposing no route to the underlying chunk |
| `view.ColumnViews` | Indicator and feature columns, by name, through the same cursor |

*Why.* Every other way of preventing look-ahead is a convention, and conventions
fail silently in the direction that makes results better. There is no spelling
for "the next bar": a positive offset raises `LookaheadError` naming the offset
and the bar the loop had reached. Bounding a read costs one integer comparison,
which is why the safe path is also the fast one and no study has a reason to
reach around it.

### 2.2 The contracts the engine consumes

`protocols` declares `Strategy`, `StrategyLifecycle`, `ExecutionModel`,
`SpreadModel`, `SlippageModel`, `CommissionModel`, `PositionSizer` and
`RiskControl`. Modules 014 and 016 will satisfy them structurally.

*Why here rather than in `ports`.* Layer 5 may name only kernel, utility and
domain types, and a `Strategy` protocol's method receives a `StrategyContext` —
a mutable, single-bar-lifetime object. Filing it in `ports` would force that
object down into the immutable domain layer, where it would type-check and be
wrong. See [ADR-0018](adr/0018-the-engine-declares-the-protocols-it-consumes.md).

### 2.3 The loop

`engine.BacktestEngine` — advance, expire, match, protect, observe, mark,
decide, queue. The ordering is the module's semantics: every alternative anyone
proposes moves the result in the same direction, and it is not the conservative
one.

### 2.4 Execution, costs, sizing and risk

| Artefact | Purpose |
|---|---|
| `execution.touch_price` | The gap rule, written once for every stop, limit and protective level |
| `execution.resolve_intrabar` | The four intrabar policies |
| `execution.ImmediateExecutionModel` | The reference model: order-type semantics, gaps, activation timing |
| `costs` | Three spreads, five slippage models, four commission shapes |
| `sizing`, `risk` | Four sizers, five risk controls, applied between the strategy and the book |

*Why reference implementations rather than a catalogue.* A protocol with no
implementation cannot be tested and an engine with no cost model cannot run.
Module 014 owns latency, queue position, liquidity-driven partial fills and
venue rejections, and will implement these same protocols.

### 2.5 Positions, accounting and the ledgers

`positions` keeps one net position per instrument and **two** average entry
prices: the actual one, costs included, which cash profit is computed from; and
the reference one, before costs, which `Trade` records. Without both, a trade
whose entry price already contained the slippage would subtract it twice, and
the engine's cash and the domain model's arithmetic would disagree by exactly
the friction.

`accounting` states one model — balance is settled cash, equity is balance plus
unrealised, margin is notional over leverage — and asserts its identities on
every mark rather than at the end.

`ledger` holds the order, fill and trade ledgers and a preallocated columnar
equity curve. Rejections are recorded, not dropped: a strategy whose orders
never survive must look different in a result from one that never signals.

### 2.6 Reproducibility

`reproducibility.RunManifest` is built **before** the first bar. It hashes the
dataset over its bytes rather than its filename, records the strategy's identity
and version, every policy, every model's fingerprint, the seed and the engine
version — and excludes the interpreter and NumPy versions from the fingerprint
while still recording them, so upgrading a machine does not break every
comparison across the upgrade.

---

## 3. Decisions

**The protocols live here.**
[ADR-0018](adr/0018-the-engine-declares-the-protocols-it-consumes.md), with
three rejected alternatives: a new layer-5 package, plain callables, and reusing
the domain's `Strategy` model.

**Precomputed indicators are the default, and both modes are recorded.** The
question `PROJECT_STATUS.md` left open. Precomputed is fast and safe because the
cursor bounds the read; streamed is eleven times slower and safe for a reason
that needs no argument about the computation. The run's manifest says which was
used, so two results are never silently compared across the difference.

**A strategy submits intents, not orders.** The context holds no reference to
the book, the positions or the account. Sizing and risk are applied by the
engine between the two, so nothing a rule can do routes around a limit.

**An explicit size wins over the sizer.** A rule that says "two contracts" means
two; the sizer decides only when the rule proposes nothing.

---

## 4. Verification

| Gate | Result |
|---|---|
| Format, lint, types | clean; `mypy --strict` over 263 files |
| Architecture | 263 modules, 1,168 imports, 0 violations |
| Tests | 3,435 passed, 5 skipped (non-performance tier) |
| Coverage | 91.54% for `aqrp.engine`; 89.79% overall against an 85% gate |
| Benchmarks | 11 measurements, linearity asserted |

**The arithmetic** is pinned by 23 reference tests in which every expected
figure is derived by hand from the fixture's prices, in a comment — a reference
test whose expected value came out of the engine is a test that the engine
agrees with itself.

**Look-ahead** is tested twice over. The API refuses a positive offset at every
entry point that returns a price. The truncation invariant — a run over the whole
series and a run over a prefix agree at every shared instant — is checked at four
cut points over equity, balance, trades and the strategy's own observations. And
a control that *must* break it, a rule normalising against the mean of the whole
series, is asserted to break it: a detector never observed failing detects
nothing.

**The adversarial suite** feeds the engine `nan` prices, inverted bars, duplicate
timestamps, zero volume, zero range, missing bars, insolvency, impossible
orders, extreme sizes, negative prices, adjustment steps and a clock change, and
asserts it refuses each by name. A second group looks for ways the engine could
produce a *falsely profitable* result — a gapped stop filling at its level, an
ambiguous bar resolved favourably, a trail reading the bar that tests it, a
spread charged once on a round trip — and asserts the pessimistic behaviour in
each case.

### What the suite found

Five defects, all of which produced plausible numbers:

* orders submitted in the same bar bypassed the position and margin limits,
  because each was checked against a book in which none of the others existed
  yet;
* a constant return series reported a Sharpe ratio of 8.7e16, because a standard
  deviation of 1e-18 is not zero;
* an order below the venue's minimum was recorded as "zero quantity", because
  the size grid rounded it away before the minimum was checked;
* a resting exit order whose position had already been closed by a stop filled
  into an empty book and *opened* a position in the exit's direction - a short
  where the strategy had asked to flatten a long. Reduce-only is now re-checked
  at fill time, not only at submission;
* `TimeInForce.DAY` behaved as `GTC`, because nothing ever set an expiry index.

And two quadratic paths, both of which produced *correct* results: the order
book re-sorted every order the run had ever produced on every bar, and settling
an order scanned every fill in the run to find its own legs. No correctness test
can see either. The scaling benchmarks found them, and now assert linearity
directly — 10.2x for 10x the bars, 3.8x for 4x the orders.

### Measured performance

| Operation | Rate |
|---|---|
| Flat replay | ~30,000 bars/s |
| One position held throughout | ~26,000 bars/s |
| Trading, 5,000 trades over 100,000 bars | ~18,000 bars/s |
| Two precomputed indicators | ~25,000 bars/s |
| Trade processing | ~3,100 trades/s |
| One million bars | 34.7 s |
| Five million bars | 183.7 s, 191 MiB of equity columns |
| Equity curve | 40 bytes/bar |
| Streamed vs precomputed indicators | 11x |

---

## 5. The research boundary held

Module 013's boundary was declared at 0.7.1, before the module started. It was
still enforced when the module closed, and the suite now checks it in both
directions: `engine` imports nothing from the search modules or from any package
owned by a module numbered after 013; and no public name in the package promises
a search, `run_backtest` takes one request and returns one result,
`BacktestRequest` carries one strategy and no parameter space, and
`BacktestEngine` has exactly one public method.

The stop-condition checklist is verified item by item in
[BACKTEST.md §12](BACKTEST.md#12-completion-checklist).

---

## 6. What Module 014 inherits

* `ExecutionModel`, `SpreadModel`, `SlippageModel` and `CommissionModel`, with
  reference implementations to extend rather than replace;
* `MatchResult` and `ExecutionContext` — a closed set, so a model that could
  reach the whole replay cannot exist;
* the cost fingerprint in the run manifest, so a re-costed order stream is a
  distinguishable backtest;
* a fill path that already separates the reference price from the executed one,
  which is what makes re-costing possible without re-running the loop.

---

# Module 014 — Execution & Transaction Cost Models

A record of what Module 014 delivered, why each piece exists, and how it was
verified.

* **Module:** 014 — Execution & Transaction Cost Models
* **Version:** 0.8.0 (unreleased)
* **Closed:** 2026-08-13
* **Status:** COMPLETE — every acceptance gate verified

---

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| `aqrp/execution` | 17 | 5,708 |
| Tests | 7 | 4,461 |
| Decision records | 2 | 311 |
| `docs/EXECUTION.md` | 1 | 462 |
| **Total** | **27** | **10,942** |

Trading logic is now realistically costed. An order is matched under liquidity,
latency and time-in-force rules; every fill is decomposed into nine separate
cost lines; and the whole recorded stream can be re-priced under a different
broker without re-running the strategy.

---

## 2. Deliverables

### 2.1 The catalogue

Eight component families, each a separate composable object with one
responsibility and its own fingerprint. Nothing is a monolith, and swapping one
provably leaves the others unchanged.

| Family | What Module 013 shipped | What Module 014 added |
|---|---|---|
| Spread | fixed, proportional | per symbol, per time of day, from recorded quotes |
| Slippage | fixed, tick, proportional, uniform draw | volatility-aware, volume-aware, seeded stochastic |
| Impact | — | baseline, linear, square-root law |
| Commission | per order, per unit, on notional | per symbol, tiered, floored over any model |
| Fees | — | fixed, per unit, on notional; named and categorised |
| Liquidity | one crude participation cap | five constraints and a composite |
| Latency | — | zero, fixed bars, quantised duration |
| Time in force | expiry only | remainder policy per TIF |

The reference execution model composes liquidity, latency, time-in-force rules
and a gap policy, and **reproduces `ImmediateExecutionModel` exactly under its
defaults** — asserted for eight order shapes against four bar shapes. That
equivalence is what makes it a drop-in replacement rather than a second,
competing set of fill rules, and it is why the module reuses Module 013's
`touch_price` instead of re-deriving the gap arithmetic.

### 2.2 The cost breakdown

Nine figures per fill, none of them netted: reference price, executable price,
fill price, spread cost, slippage cost, impact cost, gross price impact,
commission, fees (each named and categorised), total cost and net execution
value.

`gross_price_impact` is computed from the two *prices*; `price_cost` from the
three *components*. The two must agree, and a test asserts it across sides and
sizes. A component applied with the wrong sign is the one class of cost bug that
produces plausible numbers, and nothing else in a breakdown would look wrong.

### 2.3 Re-costing

The headline deliverable, and the reason Module 013 records a reference price
beside every executed price. A recorded order stream is re-priced under a
different cost model without re-running the strategy. The stream's digest hashes
the *decisions* — orders, sizes, instants, reference prices — and nothing else,
so two reports carrying the same digest demonstrably priced the same run.

`RecostReport.difference` **refuses** to subtract two reports over different
streams. That number is not a cost difference, and reporting it as one is the
specific mistake the method exists to prevent.

### 2.4 The remainder decision

The one decision `PROJECT_STATUS.md` left open for this module. An unfilled
remainder follows the order's time in force, keeps its original terms and its
place in the book, and is never re-priced.

Re-pricing was the plausible alternative and was rejected on a boundary argument
rather than a realism one: some venues do re-price, but re-pricing a resting
order is a decision the strategy did not make. The order ledger would show a
limit order and the fill would show a price the limit did not permit.

**A cancelled remainder can never fill, and that is enforced twice.** Module 013
expires an IOC one bar after activation, which is sufficient under the default
fill timing and *not* under `SAME_BAR_CLOSE`, where the engine runs a second
matching pass at the same replay index — an immediate-or-cancel order would fill
twice on one bar at two prices. The execution model therefore refuses any
already-partly-filled order under a `CANCEL` policy, independently of the
engine's sweep. Both paths are tested.

---

## 3. Decisions

### 3.1 Two Module 013 seams, and the first later-module change

[ADR-0019](adr/0019-module-014-extends-two-module-013-seams.md).
ADR-0018 predicted that nothing in Module 013 would need to change. It was right
about seven protocols and wrong about two details of the eighth.

`CommissionModel.commission` received no symbol and no side, so a per-instrument
schedule and a regulatory fee levied on sales alone were inexpressible — while
the spread and slippage protocols already received both. Two **optional**
arguments were added, forwarded only to a model whose signature declares them.

The mechanism was the decision. Calling with the arguments and catching
`TypeError` was rejected outright: a `TypeError` raised *inside* a model would
be caught by the same handler, reinterpreted as "this model does not want the
symbol", and the model called again without it — returning a different,
plausible number. A cost bug that changes a figure and raises nothing is the
worst failure mode in this package.

This is the first time a later module has required a change to an earlier one.
It is additive, a commission model written before this release is called exactly
as it was, and a test asserts that with a model carrying the old signature.

### 3.2 Fees and impact ride existing channels

Also ADR-0019. Module 013 carries three cost buckets and asserts its accounting
identities against them on every bar; Module 014 has five components. Rather
than add a fourth and fifth bucket — and with them a fourth term in the balance
identity and a fourth reconciliation — market impact joins slippage and fees
join commission, both through transparent composites.

Nothing is lost because every model here is a pure function of the fill, so the
five-way split is recomputed exactly by `breakdown`. An integration test asserts
that the engine's three buckets equal the breakdown's five over a whole run,
with each of the five separately non-zero so the check is capable of failing.

The cost is real and is stated: `result.costs()` shows commission including fees
and slippage including impact. Recovering the split takes one call to `recost`.
The alternative was changing the accounting layer to carry information already
recoverable, and Module 015 owns that layer and will change those identities
anyway.

### 3.3 The remainder policy

[ADR-0020](adr/0020-a-partially-filled-remainder-follows-its-time-in-force.md),
summarised in §2.4.

---

## 4. Verification

| Claim | How |
|---|---|
| The arithmetic is right | 89 reference tests, every expected figure derived by hand from the fixture's prices in a comment |
| It reproduces Module 013 | 8 order shapes × 4 bar shapes, matched against `ImmediateExecutionModel` |
| The breakdown is self-consistent | `gross_price_impact` (prices) equals `price_cost` (components), across sides and sizes |
| Three buckets reconcile with five | over a whole run, each component separately non-zero |
| Costs are symmetric | buy vs sell across 3 prices × 3 sizes; winning and losing long vs short; a mirrored series end to end |
| Re-costing holds decisions fixed | stream digest equal, cost digest different, totals different, recorded fills byte-identical |
| A cancelled remainder never fills | on the same bar, under same-bar timing, against unlimited liquidity |
| Determinism | two runs identical; a seeded model reproduces across runs and through re-costing; 5 components each change the digest |
| Invalid states rejected | 109 adversarial tests |
| A stale reduce-only order cannot open a position | proved end to end: a resting exit whose position a stop already closed is refused, and the account stays flat |
| Nothing silently repaired | every refusal is a typed error naming the parameter |
| It stays in its lane | boundary declared, checked, and verified against the source from both directions |

**Gate results at close.** `ruff format --check` clean; `ruff check` clean;
`mypy --strict` no issues in 279 source files; architecture 279 modules, 0
violations; `pytest -m "not performance"` 3,859 passed; all tiers 3,985 passed;
coverage 90.21% overall against an 85% gate, with the `execution` package above
99%.

### 4.1 What the benchmarks found

A defect no correctness test could see. The composition wrappers were calling
`inspect.signature` **per fill** rather than per run — quietly undoing the
decision ADR-0019 had just made and documented. Every number the module produced
was correct throughout.

Resolving the signature once at construction, as `CostModel` already did, moved
the full five-component breakdown from 26,000 to 125,000 fills/s, the forwarding
path from 31,000 to 639,000 calls/s, and a million-fill re-costing from 69 s to
18 s. A benchmark now guards it, and the cost layer adds 1.02× to a full engine
run.

This is the second time in two modules that writing the performance tier found a
real defect the correctness tier could not. The pattern is worth naming: tests
that check *what* the code computes cannot see decisions about *when* it
computes it, and those decisions are exactly what documentation asserts and
nothing verifies.

---

## 5. The research boundary held, and gained a sibling

Module 014 declares its own boundary. It is not a copy of Module 013's: this
module sits *between* the engine and every research module, so it is the layer a
search would reach *through* — and because a cost model can turn a losing rule
profitable without touching a single price, it is the more attractive place to
reach.

`execution` imports nothing from `portfolio`, `strategies`, `optimization`,
`validation`, `ml`, `experiments`, `research`, `knowledge`, `memory` or
`agents`, nor from any package owned by a module numbered after 014. The suite
checks the other direction too: no public name promises a search, a signal or a
forecast; `recost` takes a recorded stream and never a strategy; and the package
never names `on_bar`, `run_backtest` or `BacktestEngine` — verified from the
parsed syntax tree rather than the file text, so a docstring explaining what the
module is for cannot trip it and an aliased call cannot hide from it.

`ExecutionContext` was **not** widened. Its field set is asserted to be exactly
what Module 013 declared. Module 014 asked for no new access to the replay and
got none.

---

## 6. What Module 015 inherits

* `CostBreakdown` and `recost` — a nine-line decomposition per fill, and the
  machinery to produce it for a whole recorded run;
* `aqrp.execution.fees.UNAVAILABLE` — the four holding costs this module states
  it cannot model, because each accrues on a bar where nothing trades. Overnight
  financing, borrow cost, dividend adjustments and roll financing are 015's, and
  they are the reason a per-bar accrual hook is the first thing it will need;
* the fourth cost bucket ADR-0019 deliberately deferred, to be added alongside
  the accounting identities Module 015 is already changing;
* `PositionSizer` and `RiskControl`, still reference implementations — the same
  position the cost protocols were in before this module opened.

---

# Module 015 — Portfolio Accounting & Risk

A record of what Module 015 delivered, why each piece exists, and how it was
verified.

* **Module:** 015 — Portfolio Accounting & Risk
* **Version:** 0.8.0 (unreleased)
* **Closed:** 2026-08-15
* **Status:** COMPLETE — every acceptance gate verified

---

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| `aqrp/portfolio` | 22 | 9,199 |
| Tests | 7 | 4,487 |
| Decision records | 1 | 126 |
| `docs/PORTFOLIO_RISK.md` | 1 | 773 |
| **Total** | **31** | **14,585** |

Trading logic now executes, is realistically costed, **and is bounded**. An
order intent is checked against portfolio-level limits before it can be
submitted; the portfolio's state moves from fills rather than from orders; and
every refusal carries the rule that produced it, the current value, the
projected value and the configured limit.

---

## 2. Deliverables

### 2.1 The pipeline, in the order it runs

```
ORDER INTENT -> evaluate() -> APPROVED -> EXECUTION -> FILL -> apply() -> mark()
                    |
                    +-- rejected: a RiskDecision is recorded, nothing changes
```

Two properties of that ordering carry most of the module's value.

**Risk is evaluated on the projected portfolio.** Current state plus proposed
order equals projected state, and the limits are applied to the third of those.
A book at 80% of its exposure limit passes every check that reads the current
state, and so does the order that takes it to 110%. A rule reading only the
current state permits its own limit to be exceeded exactly once — per limit, per
run — and that is a defect no correctness test on the *current* state can see.

**Only a fill moves the portfolio.** An order that was approved and never
executed changes nothing. A portfolio updated from submissions would report
exposure it does not have, and every limit checked against it would be checked
against a position that never existed.

### 2.2 Two position models, never mixed

| | Netting (default) | Hedging |
|---|---|---|
| Positions per instrument | one | any number, either side |
| A buy against a short | reduces it | opens a leg, unless the fill is an exit |
| Two opposing legs | impossible | net 0, gross 2 |
| Margin on a hedge | one position's | **both legs'** |
| Close order | by quantity | oldest leg first (FIFO) |
| Reversal | close + open, one trade | refused |

Both satisfy one `PositionLedger` protocol, and both delegate the position
arithmetic to Module 013's `EnginePosition` — the volume-weighted averages, the
proportional apportionment of entry costs, the completed trade. Re-deriving that
here would have created a second implementation of the one calculation the
platform must not have two of.

The hedging model's defining ambiguity is resolved in one place: a buy against a
short can open a second leg *or* close the first, and the data does not say
which, so `FillEvent.is_exit` — which Module 013 already records on every fill —
decides it. A book that guessed would silently turn every scale-in into a
scale-out.

### 2.3 Accounting, reused rather than rewritten

`aqrp.engine.accounting.Account` holds the cash. Its three identities are
asserted on every mark by the same code that asserts them inside a backtest:

```
equity  = balance + unrealised
balance = initial + realised - commission + external_cash
free    = equity - used_margin
```

What Module 015 added is the vocabulary above it — portfolio value, used
capital, available capital — and one term a backtest does not need. A live
account takes deposits, and folding one into realised profit would make it a
winning trade to every statistic downstream, so `external_cash` is tracked
separately and `net_pnl` subtracts it explicitly.

The integration suite reconciles equity, realised profit, commission, spread,
slippage, used margin, trade count and trade identifiers against a real Module
013 run. Nothing is redefined; a portfolio that disagreed with the engine
feeding it fails at the snapshot rather than in a report a week later.

### 2.4 Thirteen limits, plus two that are not policies

Each is an independent object carrying its own unit, current value, projected
value and configured limit. Two are always applied: the **margin** check, which
is arithmetic rather than policy — an order consuming more margin than exists is
rejected by a venue, not by a risk committee — and the **complete valuation**
check, because a limit tested against a total that is missing a position is not
a limit.

The evaluation order is a table (`RULE_ORDER`), not a chain of conditionals, and
an architecture test walks it against `RiskLimits`. A limit added to the
configuration without a rule to enforce it fails the build. That is the one
failure mode of a risk configuration nobody notices, because its symptom is that
everything passes.

Every rule applies to **risk-increasing orders only**. A reduction moves every
limit in the safe direction, and a rule refusing one would trap the position
that caused the breach. Non-increasing orders are still evaluated and still
appear in the decision's record, marked as passing with the reason.

### 2.5 Four risk states, and what a halt does not do

`NORMAL -> WARNING -> RESTRICTED -> HALTED`, a deterministic function of the
snapshot and the limits with no hysteresis, no timer and no memory. Two
portfolios with equal snapshots and equal limits are in the same state, always.
Hysteresis would have been defensible and would also have made the state depend
on the path taken to reach it.

Only the two *loss* limits halt. Everything else restricts, because a book that
is too concentrated needs to be *reduced*. A halt refuses additions and never a
protective exit, and Module 013's rule that a close is never refused for margin
is preserved.

A **reversal counts as risk-increasing**, because it ends with exposure the
other way. Classifying it by its first half would let a halted portfolio flip
from long to short, which is not what "stop increasing risk" means to anyone who
wrote the limit. The classification comes from the arithmetic, never from the
caller's `reduce_only` claim.

### 2.6 An audit trail that answers the question asked three weeks later

Every decision carries the order as proposed, the snapshot it was evaluated
against, the projected portfolio, one result per rule evaluated — with rule
name, unit, current value, projected value, limit, headroom and utilisation —
the verdict, and when refused, which rule refused it and by how much. There is
no code path that returns "risk failed".

Nothing on a decision is a live reference. A decision holding a handle to the
book would change its own history every time the next fill arrived, and an audit
trail whose past changes is not an audit trail.

### 2.7 What is *not* fabricated

Seven things this module could plausibly have invented and does not:

| | What it does instead |
|---|---|
| A correlation with too little data | reports unavailable, with the count and the requirement |
| An exchange rate | names the instrument in `unvaluable` and refuses new risk |
| A sector from a ticker | aggregates under `unknown`, visibly, as its own bucket |
| A stop for an unprotected order | reports the risk as unmeasurable, never zero |
| A contract size for an unknown instrument | refuses the fill |
| A valid value for an invalid limit | refuses the configuration |
| A repair for a duplicate or stale event | refuses the event |

An identity matrix for missing correlation would have been the most flattering
assumption available, and a study reading it could not tell it from a
measurement. A stop-based risk of zero for an unprotected book is the single
most flattering mistake a risk report can make.

---

## 3. Decisions

**[ADR-0021](adr/0021-the-engine-notifies-a-portfolio-observer.md) — the engine
notifies a portfolio observer.** `RiskControls.check` already provided the gate;
what was missing was the book. `RiskContext` carries account aggregates only: no
per-instrument breakdown, no clock, and no notification that a fill happened, so
four of the thirteen limits could not be enforced inside a run.

Three alternatives were rejected. Widening `RiskContext` with a timestamp, a net
exposure and a per-symbol mapping would have fixed three of the four and left
`max_daily_loss` silently measuring something else — a day's loss measured from
"the first order of the day" reads differently depending on when the strategy
chose to trade, which is not a limit. Having the strategy forward fills through
`on_fill` would have made the portfolio's correctness depend on the strategy
cooperating, which is the exact inversion the risk layer exists to prevent.
Post-run reconstruction alone measures perfectly and enforces nothing, so a run
could not be stopped by its own drawdown limit; it is retained as a *second*
path rather than the only one.

The seam is one protocol with two hooks, one defaulted request field and two
call sites. An observer is told, never asked: the engine ignores every return
value, and a test reads the engine's own source to prove it.

**A third architecture boundary, around `portfolio`.** Not a copy of the other
two. Module 014's argument is that a cost model chosen to flatter a result
leaves no trace in an equity curve. Module 015's is sharper: a *limit* widened to
admit the trade it was about to refuse leaves no trace anywhere at all — the run
becomes indistinguishable from one that was never near its limits.

**One limitation refused rather than papered over.** `RiskContext` carries no
stop loss, so `max_order_risk` and `max_portfolio_risk` cannot be evaluated for
an order inside a run. `PortfolioRiskControl` **refuses to be constructed** with
either configured, naming the reason and pointing at the standalone path.
Silently passing every order through a limit that could not be measured was the
alternative, and it is the failure mode this platform is built to avoid.

---

## 4. Verification

`ruff format --check` clean; `ruff check` clean; `mypy --strict` clean over 300
source files; `check_architecture` 300 modules, 1,387 internal imports, 0
violations; `pytest -m "not performance"` 4,352 passed; all tiers 4,491 passed;
coverage 90.43% overall against an 85% gate, with `portfolio` at 92.79%.

| Suite | Tests | What it establishes |
|---|---:|---|
| `test_portfolio.py` | 266 | Configuration, events, both position models, the identities, exposure, margin, drawdown, the day boundary, order classification, every limit, the states, sizing, valuation, correlation, the audit trail, reproducibility |
| `test_portfolio_reference.py` | 70 | Seventeen fixtures whose every expected value was derived by hand |
| `test_portfolio_adversarial.py` | 55 | Attempts to bypass a limit or corrupt the accounting, plus the look-ahead suite |
| `test_portfolio_pipeline.py` | 39 | Agreement with a real Module 013 run, with Module 014's execution models, and with a replay of the finished result |
| `test_portfolio_boundary.py` | 42 | The boundary, from both directions, and the ADR-0021 seam pinned |
| `test_portfolio_benchmarks.py` | 13 | Throughput and measured linearity |
| Docstring examples | 54 | Every example in the package executes and matches |

### 4.1 The reference fixtures

Seventeen portfolios, each small enough that its arithmetic fits in the comment
above the assertion, and each comment stating the *calculation* rather than the
result. A single long and a single short; multiple instruments; a partial fill;
a reversal; the exposure, leverage, margin, daily-loss, drawdown and
concentration limits; a risk-reducing order during a halt; portfolio
correlation; risk-per-trade sizing; currency conversion; duplicate rejection;
deterministic replay.

The rule the file obeys: no expected value in it came out of the code under
test. All seventy assertions passed on the first run, which is the outcome that
makes the fixtures worth having — the implementation and the hand arithmetic
agreed without either being adjusted to the other.

### 4.2 What the adversarial suite tried

Splitting one order into five to slip past a cap (refused at the fourth, where
the cap is reached). Trading a second instrument to evade a limit on the first.
Claiming `reduce_only` on an order that increases. Laundering a halt with a
zero-size order. Reversing out of a halt. Rewinding the drawdown peak with a
stale mark. Crediting the account with a negative commission. Closing more than
is held in a hedged book. Marking at `nan`, at infinity and at zero. Reaching
zero and negative equity. Editing a decision, a snapshot or a limit after the
fact.

Each is refused, and each refusal names what it refused.

### 4.3 The look-ahead suite

The portfolio's defence differs from Module 013's and needed its own tests. The
engine's is structural — there is no spelling for "the next bar" — while the
portfolio is *handed* events and could, in principle, keep one and use it early.
So the suite feeds a future fill, a future price, a future deposit and a future
exchange rate, and asserts that every figure recorded at the earlier instant is
the one that was computable then.

`HistoricalRates` is the sharpest case: it returns the last rate observed **at
or before** the instant asked for, which is one comparison and the whole
defence. A source that interpolated between the surrounding two would give the
portfolio a number that did not exist yet, and the equity curve it produced
would be smoother and better than the truth.

### 4.4 What the benchmarks found

A defect no correctness test could see, for the third module running. The
snapshot was rebuilt eagerly on every fill, which made the per-fill path
**O(open positions)** — for a figure that, in the common case, nobody reads. A
run of a hundred thousand fills across a hundred instruments paid for a hundred
thousand snapshots to answer no question.

Building it lazily and caching it made the per-fill path O(1), and
`test_applying_fills_is_flat_in_the_book_size` is the regression benchmark that
stops it coming back. The pattern is now named three times over: tests that
check *what* the code computes cannot see decisions about *when* it computes it.

Measured, on an idle development workstation: 97,700 fills/s over 100,000 fills
across 50 instruments; 43,500 fills/s over a million; 10,300 risk checks/s with
seven limits configured; 6,300 marks/s. The 1M figure is 2.2x the 100K figure
per unit of work — garbage-collector pressure from the 250,000 immutable trade
records the run accumulates, not a super-linear path.

---

## 5. The research boundary held, and gained a third sibling

`portfolio` imports nothing from `strategies`, `optimization`, `validation`,
`ml`, `experiments`, `research`, `knowledge`, `memory` or `agents`, nor from any
package owned by a module numbered after 015. The suite checks the other
direction too: no public name promises a search, a signal or a forecast; the
package never names `on_bar`, `run_backtest`, `BacktestEngine` or
`validate_strategy` — verified from the parsed syntax tree rather than the file
text; `evaluate` takes one order and returns one decision; no rule may return a
permitted size; and `SizingRequest` is asserted to carry no history, which is the
structural guarantee against a martingale rather than a promise not to write one.

`RiskContext` was **not** widened. Its field set is asserted to be exactly what
Module 013 declared, and a test asserts it still carries no stop loss — which is
the premise of the refusal `PortfolioRiskControl` makes at construction. If a
field is ever added there, ADR-0021's argument has to be revisited, and this is
where that is noticed.

---

## 6. What Module 016 inherits

* `PortfolioEngine.evaluate` and `ProposedOrder` — the standalone risk path,
  where a strategy that declares its stops gets `max_order_risk` and
  `max_portfolio_risk` enforced. Carrying stops through to the portfolio is how
  016 closes the gap ADR-0021 named, and it should close it by *declaring* them
  rather than by widening `RiskContext`;
* `PortfolioRiskControl` — one object filling the gate and observer roles, ready
  to be attached to any request 016 builds;
* four sizing models consuming an explicit `SizingRequest` that carries no
  history. A parameter space over a sizing fraction belongs to 016 and 019; the
  sizer itself must stay a pure function;
* `RiskDecision` and `RiskAuditTrail` — a per-order record complete enough to
  re-derive the verdict without the portfolio that made it, which is what a
  strategy comparison needs when two rules differ only in what they were
  allowed to do;
* the four holding costs Module 014 named and Module 015 could not accrue.
  `CashEvent` can express them; neither module has a hook that fires on a bar
  where nothing trades, and that hook is still unowned.

---

# Module 016 — Strategy Engine

A record of what Module 016 delivered, why each piece exists, and how it was
verified.

* **Module:** 016 — Strategy Framework
* **Version:** 0.8.0 (unreleased)
* **Closed:** 2026-08-15
* **Status:** COMPLETE — every acceptance gate verified

---

## 1. What was built

| Area | Files | Lines |
|---|---:|---:|
| `aqrp/strategies` | 25 | 7,015 |
| Tests | 8 | 3,207 |
| Decision records | 2 | 198 |
| `docs/STRATEGIES.md` | 1 | 515 |
| **Total** | **36** | **10,935** |

A trading idea can now be **written down**. A rule declares its universe, its
typed parameters and the indicators and features it reads; the platform computes
its warm-up, builds exactly those columns, restricts what it can see, derives an
identity a stored result can be reconstructed from, and turns what it concludes
into an order intent that Modules 013, 014 and 015 then own entirely.

---

## 2. Deliverables

### 2.1 The pipeline, in the order it runs

```
BARS -> declared columns -> DecisionContext -> decide() -> Signal
     -> SignalTranslator -> OrderIntent -> resolve sizing (015)
     -> StrategyContext.submit -> Module 013 sizing, venue terms, risk controls
     -> Module 015 limits -> Module 014 costs -> FILL -> on_fill -> on_position_update
```

Module 016 owns the first four arrows and stops. It calls
`StrategyContext.submit` and nothing after it.

### 2.2 A declaration, from which four things follow

`StrategySpec` holds the universe, the bound parameterisation and the declared
`Dependencies`. From it the platform derives, without another line being
written:

* the **warm-up**, composed as the longest of every declared indicator's, the
  features' composed warm-up and the rule's own history requirement — never a
  constant an author wrote beside a two-hundred-period average;
* the **columns a run builds**: exactly those, no more (which would cost time on
  every bar) and no fewer (which would fail on the first decision);
* the **restriction**: a column not declared is unreadable, and so is an
  instrument not declared;
* the **identity**: a digest over the rule, its code version, its
  parameterisation, its universe and *the version of every indicator convention
  it reads*. A change to what "RSI(14)" means therefore changes the strategy
  rather than silently changing its results.

### 2.3 The signal/intent split, expressed as a type

`SignalStrategy.decide` returns a `Signal` and **cannot emit an order**: it is
handed the context but the framework, not the rule, turns a conclusion into a
request. That is what lets two rules with identical signals be compared and one
rule be run at two sizings unedited.

`TargetPositionTranslator` states the policy exhaustively in eleven rows. Two of
them are decisions rather than conveniences: a **reversal is two intents**, so
the new position's size is not a function of the old one; and **`EXIT` is
terminal** for its instrument on the bar it is issued, so a rule cannot open and
close inside one bar and produce a round trip that never existed at a tradeable
price.

### 2.4 Sizing as a request, resolved through Module 015

Five bases — deferred, fixed quantity, fixed notional, percent of equity,
risk-per-trade — mapped onto Module 015's four sizers by a module that contains
**no arithmetic at all**, asserted by parsing its syntax tree. The result is a
*proposal*: the venue's terms, Module 013's risk controls and Module 015's
thirteen limits all still apply. A size Module 015 declines to compute is
recorded as a decline with its reason and never substituted.

`DEFERRED` is the default, deliberately: the single largest determinant of a
backtest's headline return must not be a framework default nobody chose.

### 2.5 State that a snapshot can actually capture

Five typed stores and a regime label, serialising to canonical JSON with a
digest over the payload, the identity **and** the index — so a snapshot cannot
be re-labelled without invalidating itself. Restoring refuses an edited payload,
a relabelled index, or a snapshot from a different configuration.

There is no module-level mutable object in the package, no class attribute that
accumulates and no cache keyed on anything a rule can reach.

### 2.6 A journal for the refusal nobody else records

Module 013 records what happened to the orders that reached the book; Module 015
records what its rules refused. Neither can record an intent that was **declined
before submission** — most often because the requested sizing basis had nothing
to work with. `StrategyJournal` does, with the reason.

It is bounded: counts are exact whatever the run's length, storage stops at a
stated capacity, and `journal_capacity=0` counts without storing. A
five-million-bar run cannot be surprised by the memory.

### 2.7 Four reference rules, which are fixtures

Buy-and-hold, a moving-average crossover, a rate-of-change momentum rule and an
RSI mean-reversion rule with a cooldown. Each exercises a part of the framework
the others do not, at published conventional parameters, naming no instrument.
**No profitability is claimed, implied or measured**, and an architecture test
asserts both the disclaimer's presence and the absence of the words
`outperform`, `alpha` and `expected return`.

---

## 3. Decisions

**[ADR-0022](adr/0022-the-engine-calls-the-fill-hook-it-declares.md) — the
engine calls the fill hook it declares.** Module 013 has declared
`StrategyLifecycle.on_fill`, documented it and recorded it in every run manifest
since it shipped, and never called it. A strategy implementing the hook got a
manifest entry asserting something untrue and no notifications at all. Three
alternatives were rejected: routing feedback through `PortfolioObserver` would
falsify ADR-0021's "told, never asked" invariant; inferring fills from position
snapshots loses two legs in one bar and loses the fill *price* entirely;
deleting the hook removes the capability rather than the discrepancy. The seam is
one method — `StrategyContext.refresh_positions`, which updates the position
snapshots and deliberately does *not* re-mark the account — and three guarded
lines in `_settle_fill`.

**[ADR-0023](adr/0023-a-strategy-is-declared-not-discovered.md) — a strategy is
declared, not discovered.** The fourth boundary, and the first whose argument
differs in kind rather than in degree from ADR-0017's. Modules 014 and 015 could
distort *how a rule was measured*; a strategy layer that could reach a search
module could distort *what the rule is*, and a rule selected from ten thousand
candidates is indistinguishable in every artefact from a rule somebody wrote
down. A search would also be *easy* to grow here: the module already holds a
typed bounded parameter schema, a registry and a translator, and enumerating any
of them is a few lines.

**One decision not taken.** `ParameterSchema` was reused from Module 012 rather
than reimplemented, at the cost of an inner error message that says "indicator".
Duplicating a validated declaration to fix a string would have been the worse
trade, and the wart is stated in `STRATEGIES.md §20` rather than hidden.

---

## 4. Verification

### 4.1 The hand-derived fixture

Twelve closes whose two-bar and four-bar means are exact halves and quarters of
small integers, with the whole table written into the test's docstring. It fixes
the warm-up bar, the nine conclusions, the three bars that emit anything, the
single first entry, both reversals as a close-then-entry pair, the close being
sized at exactly what is held, and the bracket at 11.7 and 15.6 from a close of
13.0. Every figure was computed on paper before the code ran.

### 4.2 Two implementations, deliberately not sharing a line

The catalogue's three indicator-reading rules are cross-checked over a 120-bar
series against explicit loops written in the test from the published formulas —
a second simple mean, a second rate of change and a second Wilder average seeded
from a simple mean. A fourth test bridges them, asserting the platform's own
column agrees with the explicit mean, so the signal agreement cannot be two
implementations of the wrong thing.

### 4.3 The look-ahead suite

Four defences, tested separately. The bounded view refuses a positive offset and
names it. The universe refuses an undeclared instrument's prices *and* its
position. The declaration refuses an undeclared column and lists what was
declared. The truncation invariant runs every reference rule over the whole
series and over a prefix at four cut points and asserts every shared decision
matches — and `WholeSeriesRule`, which normalises against a statistic of the
whole file while reading nothing beyond the cursor, is asserted to **fail** it.

Three further tests assert that no public member of `DecisionContext` returns
the engine context, that none is named `submit`, `buy`, `close` or `book`, and
that a rule reaching for either raises through the engine's typed wrapper naming
the bar.

### 4.4 What the adversarial suite tried

A conclusion that is not a `Signal` — including `None` from a branch that forgot
to return, a bare `True`, and `nan`. An infinite, `nan`, zero and negative size.
A duplicate intent identifier. An intent attributed to another strategy, or
stamped with a stale instant. Conflicting instructions on one order. A tampered
snapshot payload, a relabelled index, and snapshots from another parameterisation
and another universe. An edited frozen specification. Duplicate and out-of-order
timestamps. A declared instrument missing from the run. Emission before the
warm-up bar. Same-bar fill timing. An intent from `finalize`. Every one ends in a
typed error naming what was wrong, or in a recorded decline with a reason.

Six feedback shapes were exercised through real runs: a full fill, a partial fill
under a Module 014 liquidity constraint, a venue rejection from a minimum size, a
Module 015 risk rejection, an intent declined before submission, and a rule with
no hook at all.

### 4.5 What the benchmarks found

24,000 decisions/s with no dependencies and 10,500 with two declared indicators;
a 100,000-bar replay at ~9,700 bars/s, a million-bar replay at ~9,200, and five
million decisions at ~21,000/s in 238 seconds. The indicator integration
overhead is 2.23× the dependency-free path — a slot lookup and a float read per
column, which is what reading a precomputed column should cost. Two instruments
cost 1.67× one.

Scaling is measured: ten times the bars costs 9.9× on the decision path and
10.1× on the whole replay, and the cost is linear in the number of intents. The
journal's storage is bounded at 300,000 bars while its counts stay exact.

No quadratic path was found. Two would have been easy to write and are not: the
decision context is built once per run rather than once per bar, and the journal
is bounded rather than unbounded. Both are asserted, because neither would show
up in a correctness test.

---

## 5. The research boundary held, and gained a fourth sibling

`strategies` imports nothing from `optimization`, `validation`, `ml`,
`experiments`, `research`, `knowledge`, `memory` or `agents`, nor from any
package owned by a module numbered after 016. The suite checks the other
direction too: no public name in the package promises a search — the forbidden
list now includes `score`, `grid`, `trial`, `candidate` and `population` as well
as ADR-0017's verbs; `run_strategy` takes one rule and returns one
`StrategyRun`; `StrategyParameters` exposes no `neighbours`, `variants`,
`sample`, `perturb`, `grid` or `space`; and `StrategyRegistry`'s public surface
is exactly seven names, with no ordering but its keys'.

Five tests assert the package reimplements nothing below it, read from the parsed
syntax tree: no `cumsum`, `convolve`, `rolling`, `ewm` or `sliding_window_view`;
no `TradingCalendar`, `HolidayRule` or `easter_sunday`; no arithmetic at all in
`sizing.py`; no `charge_commission` or `realise`; and no `half_spread`,
`slippage`, `commission`, `match` or `with_fill`.

Seven tests pin ADR-0022's seam: the engine calls exactly four strategy hooks, in
the order book → observers → strategy, with the positions refreshed first and the
account deliberately not re-marked, behind a membership test so a rule without
the hook pays nothing.

---

## 6. What Module 017 inherits

* `BacktestResult` and `StrategyRun` — a result and the strategy's own journal
  beside it. A statistics layer reporting only the first would make a rule whose
  every order was declined look like a rule that never signalled;
* `StrategySpec.identity` — a fingerprint over the rule, its version, its
  parameters, its universe and its dependencies' versions, already in every run
  manifest's metadata. It is the key a study's records join on;
* `StrategyJournal.counts()` and `reasons()` — exact whatever the run's length,
  and the only record of an intent that never became an order;
* the reference catalogue — four rules whose behaviour is fixed by a
  hand-derived table, which is what a statistics suite wants to test its own
  metrics against;
* the multi-output feature question: a Module 011 feature producing several
  columns is declared once per column with an alias, because `FeatureSpec` does
  not publish its output names. Closing that is Module 011's call, not 016's.

---

# Module 017 — Research Dataset Engine

* **Module:** 017 — Research Dataset Engine
* **Closed:** 2026-08-16
* **Status:** COMPLETE as a **build-only phase** — implementation, documentation
  and architecture record delivered; the module's own behavioural test suite is
  deliberately deferred to the platform-wide validation pass. See §8.

---

## 1. Why this module exists, and why it is numbered 017

Everything below this module answers a question about **one series**: is this row
a bar, is this series sound, when was the market open, what does this bar look
like at a coarser timeframe, what is this instrument's history after a split,
what is a fourteen-period RSI of it, what would this rule have done.

Everything above it asks a question about **a body of evidence**: does this hold
out of sample, which parameterisation survives, what did the model learn, what
did the study conclude.

A dataset is the join, and four separate modules need the same one. Validation
splits it chronologically and must prove nothing crossed the boundary; the ML
layer needs its labels separated from its predictors and its splits purged;
experiment tracking records which data produced a result and refuses a re-run
whose data no longer matches; research orchestration runs studies whose only
shared substrate is the data.

Without a module owning it, those four build four alignments, four missing-data
policies, four warm-up accountings and four feature/label conventions — all
plausible, none comparable, and every disagreement between them invisible in
every artefact the platform produces.

The ordinal followed from that. A dataset engine depends on Modules 006, 008,
009, 010, 011 and 012, and Modules 019, 021, 022 and 023 depend on it. Both
halves have to read as "a smaller number, then a larger one", so appending it —
the placement ADR-0013 chose for the time-series store, which nothing depends on
— was not available. It was inserted at 017 and the seventeen `planned` modules
above it moved to 018–034. **No completed module was renumbered, renamed, merged
or removed.** Recorded in
[ADR-0024](adr/0024-the-research-dataset-engine-is-module-017.md).

---

## 2. What was built

| Area | Files | Lines |
|---|---:|---:|
| `src/aqrp/datasets` | 14 | ~5,500 |
| `aqrp dataset` CLI group | 1 | ~330 |
| Documentation (DATASETS, ADR-0024, ADR-0025) | 3 | ~1,000 |

One package moved from *not declared at all* to complete: `datasets`, in layer 6.
It is the first package the platform has added since Module 001 declared
thirty-five of them.

**Fourteen modules:**

`spec` — `DatasetSpec` and the five specifications it composes:
`MissingDataSpec`, `AlignmentSpec`, `SessionSpec`, `AdjustmentSpec` and
`SplitSpec`, plus `IndicatorRequest` and `LabelSpec`. This is the value a study
records.

`identity` — `DatasetIdentity` and `derive_identity`. Two questions, answered
separately.

`columns` — `DatasetSchema` and `ColumnSpec`. What every column is, and
therefore what may be done with it.

`source` — `DatasetSource`, `AuxiliarySource`, `SourceIdentity`,
`InMemorySource`. Four protocol members and no vendor named anywhere.

`alignment` — `AlignedPanel`, `AlignmentReport`, `align_series`,
`apply_missing_policy`, `forward_fill`.

`enums` — `ColumnRole`, `MissingPolicy`, `AlignmentPolicy`, `WarmupPolicy`,
`SplitRole`.

`warmup` — `WarmupAccount`: three starts, two ends.

`splits` — `SegmentSpec`, `SplitSpec`, `DatasetSplit`, `SplitPlan`.

`builder` — `BuildOptions`, `DatasetBuilder`, `build_dataset`.

`dataset` — `Dataset` and `DatasetView`.

`manifest` — `DatasetManifest` and `ResearchSnapshot`.

`cache` — `DatasetCache`, `CacheStatistics`, `cache_key`.

`access` — `window`, `iter_windows`, `DatasetCursor`, `row_of`.

`errors` — five typed failures.

---

## 3. The decisions that shaped it

### 3.1 Two identities, because "which dataset" and "which build" are two questions

`dataset_id` is derived from the configuration alone — the specification, the
schema it produced, and the source's identity. Two builds a year apart from one
recipe share it, which is what makes it usable as a cache key and as a foreign
key in a record.

`dataset_version` incorporates the content digest and the engine's own version.

The split exists for the one change no configuration digest can detect. A vendor
who restates six months of history leaves the symbols, the timeframe, the
coverage and every recipe untouched. The identifier is unchanged; the version is
not; and that difference is the only place the restatement is visible anywhere in
the platform.

Neither reads a clock. `created_at` is on the manifest and excluded from every
fingerprint — an identity derived from a timestamp makes every rebuild a
different dataset, which is the opposite of what an identity is for.

### 3.2 Feature and label separated in three places, not one

A declaration-time check is not enough, because the failure it guards against —
a model matrix quietly containing its own target — is the single most expensive
mistake in this subject and it produces plausible numbers rather than an error.

So: the specification refuses a `LABEL`-family factory under `features` and
requires one under `labels`, checked against Module 011's registry before a bar
is read; every column's `is_forward_looking` is *derived* from its
`ColumnRole` rather than passed as a flag an author could forget; and
`Dataset.view` raises `LabelLeakError` if a label is named without
`allow_labels=True`. `training_view()` is the one method whose name says what it
returns.

The builder adds a fourth, quieter guard: `_role` assigns `LABEL` to anything
whose registered family is forward-looking **whatever the declaration said**, so
a label that somehow reached the frame is still described as one.

### 3.3 No default missing-data policy, and one policy that can invent

`MissingDataSpec.policy` is a required argument. A study that has not decided
what to do about a gap has not decided what its dataset is, and inferring
"probably forward-fill" produces a number describing a dataset nobody chose.

`FORWARD_FILL` is the only policy that can put a value in a cell the market never
produced, and it is fenced accordingly: it *must* name the columns it applies to
(a blanket fill is not expressible), it may *never* name a price column, every
value it produces is counted per instrument and column, and every rendering of
the dataset says `CONTAINS INVENTED DATA` — the same words Module 007's cleaning
audit uses, because it is the same claim.

`max_missing_fraction` refuses a build whose policy rewrote more of the sample
than the study permits. "The policy worked" and "the policy rewrote a third of the
sample" are the same outcome to every downstream consumer.

### 3.4 The grid is a set operation, never a generated calendar

Union, intersection or one named instrument's instants — each a NumPy set
operation over the instruments' own timestamps. A generated calendar would invent
an instant on every holiday the platform's rules do not know about, and the
invented row would then be a gap in every instrument.

Every instrument carries a `present` provenance column. That is what makes a
`nan` readable: an absent bar and a bar whose price was genuinely `nan` are
different facts, and nothing else separates them.

A source series must be **strictly** increasing. Two bars at one instant make
`searchsorted` ambiguous, and an ambiguous alignment silently picks one.

### 3.5 Warm-up is an account, not a trim

Three starts and two ends, recorded whatever the policy does to the frame. The
policy decides which rows *survive*; the account decides what a reader is *told*.
A dataset that trimmed its warm-up without recording how many rows it removed has
a coverage that cannot be compared with anything.

`widest_columns` answers "which feature is eating my sample?", which is otherwise
a manual scan of two hundred entries. `is_usable` answers the question that
catches the commonest feature-engineering failure — a window longer than the
sample — which otherwise produces a frame of `nan` rather than an error.

### 3.6 A split that would leak is refused

The purge removes rows from the end of a segment; the embargo removes rows from
the start of the next. Both are measured in **bars**, because a label's horizon
is, and a purge narrower than the horizon would leave exactly the leakage it
exists to remove.

A labelled dataset declaring a split whose purge is narrower than its label
horizon **raises**. Not a warning: those training rows carry labels computed from
bars inside the following segment, the model fitted on them has seen the
evaluation period, and nothing in the resulting equity curve, metric or report
shows it.

Fractions are of rows, not of elapsed time: a calendar year of a thinly traded
instrument holds a fraction of a liquid one's observations, and a study splitting
by elapsed time ends up with a test segment holding a tenth of the sample it
intended.

### 3.7 The cache keys on the live source, not the declared one

A specification names a source and may or may not know its revision; the source
that answered the read always does. Keying on the declaration would let a
vendor's restatement be served from a cache built before it.

There is no module-level cache. A cache shared by every caller in a process has
contents that depend on what else the process happened to do, which makes a
build's cost — and, when a key is imperfect, its result — depend on execution
order.

### 3.8 A manifest and a snapshot, because a name is not self-explaining

The manifest is enough to rebuild the dataset. The snapshot adds the resolved
definition behind every computed column, including each indicator convention's
**version** — because a specification names `rsi` at period 14 and, if the
convention changes, a manifest alone would describe a dataset that can no longer
be reproduced.

---

## 4. What was reused rather than rebuilt

The module's whole claim is that it composes and does not compute:

| Needed | Taken from |
|---|---|
| Reading bars | a protocol; `InMemorySource` for assembled series |
| Splits, dividends, thirteen action kinds | Module 010's `prepare_equity`, unchanged |
| Every feature, indicator and label | one Module 011 `FeaturePipeline` resolved through Module 012's registry |
| Dependency ordering, composed warm-up, column cache, leak check | the same pipeline — they exist once, not twice |
| Multi-timeframe alignment without look-ahead | Module 011's `TimeframeView.align_to` |
| Calendars, sessions, open/closed labelling | Module 008's `session_labels`, vectorised |
| The columnar block every stage moves | Module 006's `BarChunk` (a Module 002 domain type) |
| Canonical hashing, content identifiers, UTC coercion | Modules 001–002 |

There is no rolling arithmetic, no calendar, no adjustment factor and no
indicator recurrence anywhere in the package.

---

## 5. The research boundary gained a fifth sibling — and a new shape

`datasets` may not import `engine`, `execution`, `portfolio`, `strategies`,
`statistics`, `optimization`, `validation`, `ml`, `experiments`, `research`,
`knowledge`, `memory` or `agents`, nor any package owned by a module numbered
after 017.

Forbidding the four layers *below* is what makes this boundary a different shape
from ADR-0017's and ADR-0023's, and it is the half that matters most. Consider
what a dataset engine already holds: a feature catalogue, a warm-up account that
says which features are costing sample, a missing-data report that says which
instruments have gaps, an alignment policy that changes the sample size by a
factor of two, and a split resolver. Four lines could drop the features whose
warm-up costs the most rows, choose the alignment that yields more of them, pick
the timeframe with the most complete data, or move a boundary so no segment is
uncomfortably short. None of those *looks* like a research module. All of them
are one — and a dataset engine that could reach the engine or the strategy
framework could evaluate a rule while building, at which point the four
heuristics stop being heuristics and become an optimiser with a real objective.

The argument is the sharpest of the five and worth stating once more: Modules
013–016 could distort how one rule is expressed or measured. A dataset decides
what the world **was** for every rule measured on it, so a chosen sample
contaminates not one result but every result computed on it — including the
validation gate that was supposed to catch a chosen rule.

Recorded in [ADR-0025](adr/0025-a-dataset-is-constructed-not-searched.md).

The module deliberately keeps every number a search would want.
`WarmupAccount.widest_columns` names the feature eating the sample,
`AlignmentReport.completeness` says how holed the panel is, and the split plan
says what the purge removed. Those are reported precisely so that the module
*above* can make the choice with a record.

---

## 6. Nothing in Modules 001–016 changed

No seam was opened, no protocol widened, no default altered, no signature
extended. The 4,710-test suite that existed before this module passes unchanged;
the suite now reports 4,725, and the fifteen additions are this package's own
doctests.

The only edits to completed modules were **docstring and comment corrections**
where prose named a renumbered module — `Module 020` for the REST API becoming
`Module 028`, `Module 033` for the time-series store becoming `Module 034`, and
so on. Several of those references were already stale before this module started.
No executable line in any completed module changed.

---

## 7. Verified

| Gate | Result |
|---|---|
| `ruff format --check .` | 464 files already formatted |
| `ruff check .` | All checks passed |
| `mypy --strict` | No issues in 340 source files |
| `scripts/check_architecture.py` | 340 modules, 1,664 internal imports, **0 violations** (layer, boundary, cycle, package) |
| `pytest -m "not performance"` | **4,725 passed**, 5 skipped, 153 deselected |
| Docstring examples | Every example in the package executes and matches |

Exercised end to end by hand, against real data and a real file:

* union, intersection and reference alignment across two instruments with
  different cadences;
* `REJECT` raising on a holed panel; `DROP_ROWS` removing and counting;
  `FORWARD_FILL` producing five values in a named auxiliary column and reporting
  `CONTAINS INVENTED DATA`;
* a forward fill declared for `close` refused at construction;
* a label factory declared under `features` refused at construction;
* a five-bar label horizon with a two-bar purge refused at build;
* a label requested in a decision-time view refused at read;
* `TRIM` removing exactly the composed warm-up and recording it;
* an equity split applied through Module 010 and recorded in the snapshot;
* the cache serving a second identical build and reporting one hit;
* two builds of one specification producing identical identifiers, identical
  versions and identical content digests;
* all four CLI commands against a 400-bar CSV, in table and `--json` form.

---

## 8. Deliberately not built

**The module's own test suite.** This was a stated build-only phase. The unit,
integration, adversarial, look-ahead and performance suites — the four tiers
every completed module before this one shipped with — are deferred to the
platform-wide validation pass that runs once the remaining modules exist. What
exists today is sixteen doctested examples that execute and match, an
architecture contract that passes, and the manual end-to-end exercise in §7.
**That is not the same as proved**, and this entry says so rather than letting a
future reader infer from the ledger's usual shape that it was.

Recorded here because the ledger is what a future reader consults to learn what a
module was allowed to be, and the honest answer for this one is: complete in
implementation, unverified by its own suite, by decision.

**Streaming construction.** A build aligns every instrument and computes the
whole feature graph, so its peak memory is the size of the dataset. Every *read*
of a built dataset is bounded — views, chunks, cursors and time windows are all
NumPy views. A study whose dataset does not fit narrows the specification, which
correctly produces a *different* dataset with a different identity.

**Continuous futures inside the builder.** A `DatasetSource.read` returns one
series and `prepare_continuous` needs one `ContractQuotes` per contract. The
equity path runs inside the builder; the futures path runs outside it and its
result is handed in through `InMemorySource`. The adjustment is recorded either
way.

**A vendor adapter.** No MT5, TradingView, Yahoo, Polygon, Binance or NSE
appears anywhere in the package, and none will: `DatasetSource` is the boundary
and adapters live in layer 7.

**Persistence.** A dataset is returned in memory with a manifest beside it.
Writing one to the store is Module 022's, exactly as the engine leaves its result
in memory.

**Anything that chooses.** No feature selection, no timeframe search, no
indicator search, no label search, no split search, no ranking, no model
selection, no research orchestration. See §5.

---

## 9. What Module 018 and Module 019 inherit

* **Module 018 (statistics)** inherits nothing new from here and should not: a
  statistic is a function of a `BacktestResult`, and a dataset is what produced
  the run rather than what measures it.
* **Module 019 (validation)** inherits the split abstraction whole.
  `SplitSpec`/`SplitPlan` already resolve deterministically against a real
  timeline, already apply a purge and an embargo at the correct ends, already
  refuse a purge narrower than a label horizon, and already report what they
  removed. Combinatorial purged cross-validation, walk-forward windows and nested
  schemes are Module 019's to *build on* that, not to reimplement.
* **Module 021 (ML)** inherits the feature/label separation and the
  `training_view` / `view` distinction, which is the shape a fit and an inference
  respectively need.
* **Module 022 (experiment tracking)** inherits `DatasetIdentity` and
  `ResearchSnapshot`. The identity is the key an experiment record joins on, and
  the snapshot is what makes "re-run this and refuse if the data moved" a
  comparison rather than a hope.

---

# Module 018 — Data Validation & Quality Engine

Closed 2026-08-18. Owns `aqrp.validation`. Depends on 007, 008, 010, 011, 012,
017. Recorded in [ADR-0026](adr/0026-data-validation-is-module-018.md).

## 1. What it answers, and what it refuses to answer

One question: **can this dataset be trusted for the intended research purpose?**

It does not answer whether a strategy is profitable, does not search for a
strategy or a dataset, does not rank anything, does not optimise anything, and
does not repair anything. Every one of those was available and every one was
refused, for the reason §5 records.

## 2. Why the module exists at all

Every defect it catches produces a *plausible* result rather than an error. A
high below its own low is an ordinary bar. A duplicate timestamp is an ordinary
row. An unapplied stock split is an ordinary fifty per cent move. A label that
reached the feature set is an ordinary column. A purge one bar narrower than the
label horizon is an ordinary set of segments. In each case the build completes,
the schema is right, the row count is plausible, the equity curve is smooth and
the metrics are believable — and the answer is wrong in a way nothing downstream
of the data can detect, because the information needed to detect it was
destroyed at the point the dataset was built.

## 3. What was built

Twelve modules and a `checks` sub-package of fourteen, 77 rules.

* **enums** — six closed vocabularies. `Severity` (`PASS` < `WARNING` < `ERROR`
  < `FATAL`) defines all four comparison operators rather than two, because
  `StrEnum` inherits `str`'s ordering and a partial override silently compares
  the *words*: `"warning"` sorts above `"fatal"`, and a gate written
  `severity >= blocking` would block on everything. That was a real defect,
  caught by the first end-to-end exercise.
* **findings** — `ValidationFinding`: rule identifier, severity, category,
  dataset identity, instrument, column, expected condition, observed value,
  occurrence count, first twenty rows, instants, missing-data kind, confidence,
  metadata. Ordered by a canonical key that excludes discovery order.
* **settings** — every threshold in the package, in one value that fingerprints.
* **profiles** — five named policies selecting rules **by category**, promoting
  severities upward only, each declaring the severity at which the gate blocks.
* **config** — a profile plus *explicit* deviations, with a deterministic
  `config_id`.
* **rules** — the contract (`ValidationRule`, `RuleSpec`, `RuleContext`) and a
  non-global `RuleRegistry` whose digest over every rule's version is what
  "rule versions" means in an identity and a cache key.
* **checks** — fourteen families: schema, timestamps, prices, volume, missing,
  anomalies, sessions, instruments, adjustment, features, warmup, labels,
  splits, provenance.
* **identity / report / cache / engine** — the identifiers, the verdict and its
  gate, the bounded LRU store, and the small validator that selects, runs,
  grades and assembles.
* **CLI** — `aqrp validate dataset | schema | report | rules | profiles`,
  human and JSON, exiting non-zero when the gate refuses.

## 4. The five decisions worth recording

**A finding is a typed record, not a sentence.** The alternative — a list of
formatted strings — is the design that makes a validation report something only
a person can read, and the platform is driven by schedulers at least as often as
by people. Everything else follows: filtering, counting, gating, storing,
branching.

**Severity and category are separate axes.** "Show me every leakage finding
whatever its severity" and "show me every fatal whatever its kind" are both
questions a report must answer, and one field cannot answer both. `DATA_LEAKAGE`
and `ANOMALY` are additionally broken out on the report, for opposite reasons: a
leakage finding buried among four thousand weekend gaps has not been reported,
and an anomaly counted among the errors has been over-reported.

**An anomaly is evidence, never a verdict.** Every distribution-based rule
reports at a warning, under its own category, with a confidence below 1.0 and
with the threshold that produced it in the finding's metadata. A twelve-sigma
return is what an index does when a war starts; a validator that refused it
would refuse exactly the days a study most wants to keep.

**A hole is classified before it is counted.** Expected, suspicious or invalid,
decided against the calendar the dataset declared — through Module 008, never
through a calendar this package invented. With no declared market, *nothing* is
expected, because inventing one to make the report quieter would invent the very
fact the report exists to state.

**A rule that cannot judge is skipped, not passed.** A session rule on a dataset
that names no exchange has confirmed nothing. It is recorded in
`report.skipped_rules` with its reason, so the difference between "checked and
sound" and "nobody could check" survives into the record rather than being
flattened into a clean report.

## 5. The boundary, and why it is the sharpest yet

Module 017's boundary exists because a dataset chosen to suit an answer
contaminates every result computed on it. Module 018's exists because a
*validator* tuned to suit an answer contaminates the one mechanism that was
supposed to catch that.

Concretely: every rule in this package has a threshold, and every threshold could
be moved. If the package could import `statistics`, `engine` or `portfolio`, a
sweep of "which gap-fraction threshold maximises the Sharpe of the surviving
datasets?" is a fifteen-line script — and its output is indistinguishable, in
every artefact the platform produces, from a threshold somebody wrote down in
advance.

So `architecture.yaml` declares `validation-judges-data-not-profitability`,
forbidding `engine`, `execution`, `portfolio`, `strategies`, `statistics`,
`robustness`, `optimization`, `ml`, `experiments`, `research`, `knowledge`,
`memory`, `agents` and every package owned by a later module. A breach is a
`boundary` violation and fails `python scripts/check_architecture.py`,
`aqrp architecture check`, pre-commit, CI and `tests/architecture/`.

The corollary held in the build: **no default threshold in this package was
chosen by measuring anything.** They are picked to be quiet — an eight-sigma
move, a twenty-bar constant run, a twenty-five per cent step — so that the
handful of positions a person should look at surface, and so that the numbers
are arguable rather than authoritative.

## 6. What the ordinal cost

Module 018 was inserted where the dependency graph puts it — above 017 and below
everything that draws a conclusion — which meant renumbering the planned tail
018–034 to 019–035 and moving the planned robustness module off the `validation`
package it had reserved.

No completed module was renumbered, merged or removed. Every module that moved
was `planned`. The package rename is a clarification and not a concession: the
former Module 019 validates a *result*, this validates a *dataset*, both were
called "validation", and only one could own the name. `src/aqrp/robustness/` now
carries the reserved stub. Recorded in
[ADR-0026](adr/0026-data-validation-is-module-018.md).

## 7. How it was exercised

Not by its own suite — see §8. What was actually run:

* the package imports and registers 77 distinct rules with no identifier
  collision;
* a clean 517-row daily dataset with an RSI indicator and a purged three-way
  split validates under all five profiles, producing 0, 0, 1, 1 and 1 findings
  respectively — the one being `WARMUP.SEGMENT_CONTAMINATED`, which is correct:
  under a `MARK` warm-up the training segment does begin inside the warm-up;
* a deliberately corrupted 182-row series — an inverted bar, a negative close, a
  negative volume, a 150% step — produces exactly the expected five fatals
  (`OHLC.HIGH_BELOW_LOW`, `OHLC.HIGH_BELOW_BODY`, `OHLC.LOW_ABOVE_BODY`,
  `PRICE.NEGATIVE`, `VOLUME.NEGATIVE`) and four anomaly warnings, and
  `require_valid()` raises `DatasetRejectedError` naming five blocking findings
  under `standard` and ten under `strict`;
* two runs of the same dataset and configuration produce identical report
  identifiers and identical fingerprints;
* `validate_range` produces a different identity and the correct row window;
* the CLI's five commands run, and `validate dataset` exits non-zero on refusal;
* `ruff format`, `ruff check`, `mypy --strict` and the architecture contract are
  all clean, and `tests/architecture` passes at 259 tests.

## 8. Deliberately not built

**The module's own test suite.** This was a stated build-only phase, the second
in a row. The unit, integration, adversarial and performance tiers are deferred
to the platform-wide validation pass that runs once the remaining modules exist.
What exists today is the doctested examples, a passing architecture contract and
the manual exercise in §7. **That is not the same as proved**, and this entry
says so rather than letting a future reader infer otherwise from the ledger's
usual shape.

**Anything that corrects.** No sorting, no de-duplication, no repair, no cast,
no fill. A validator that quietly sorted a series would produce a dataset that
passed and a manifest that no longer described the file it was built from, and
the next build — which did not sort — would disagree with the first for no
visible reason. Correction is Module 007's, with an audit trail.

**A second implementation of anything.** No calendar, no adjustment factor, no
rolling window, no indicator recurrence, no dataset construction. Every one is
asked of the module that owns it.

**A streaming validation engine.** `validate_range` narrows the row window and
stands down the whole-dataset rules; `combine()` folds several range reports
into one. That is a clean boundary for a future incremental implementation, not
an incremental implementation.

**Persistence.** A report is returned in memory. Writing one to the store is
Module 023's.

## 9. What Modules 019+ inherit

* **Module 019 (statistics)** inherits the gate: a statistic computed on a
  dataset that did not pass is a number with a footnote nobody reads, so the
  intended call order is `validate(...).require_valid()` before anything is
  measured.
* **Module 020 (robustness)** inherits the leakage vocabulary and the
  `DATA_LEAKAGE` category, and should use them rather than inventing a second
  one. Its own gates are about *results*; the data half is already answered.
* **Module 022 (ML)** inherits the feature/label separation checks, which run
  after a frame exists and therefore catch what a declaration-time check cannot.
* **Module 023 (experiment tracking)** inherits `ValidationIdentity`. A report
  identifier is derived from the dataset's identity and version, the profile,
  the configuration and the rule versions — so "this run was validated, under
  this policy, against this build" is a join rather than a claim.
* **Module 024 (research orchestration)** inherits `require_valid()`. Nothing
  reaches a report without passing it, and the gate fails closed by default
  rather than by convention.

---

# Module 019 — Performance Statistics Engine

Closed 2026-08-18. Owns `aqrp.statistics`. Depends on 013, 014 and 015.

## 1. What it answers, and what it refuses to answer

**What did this result do?** One question, 137 numbers, and nothing else.

It does not decide whether the result is *good*. It does not rank two results,
does not select a best metric, does not search a parameter space, does not choose
a benchmark, a period, a subset or a grouping, and does not modify the result it
is handed. Every one of those is a decision, and this module's whole value is that
it makes none of them.

## 2. Why that matters more here than anywhere below it

Modules 013–016 each carry a boundary, and each protects against a layer choosing
something. This one protects against a layer choosing *the number*.

Every correction the platform will ever apply above this line — a deflated Sharpe
ratio, a probability of backtest overfitting, a multiple-testing adjustment — is
arithmetic on a statistic produced here, and each of them corrects for the number
of *trials*. None of them can correct for a trial in the choice of statistic. A
metric selected because it flattered the run it describes is indistinguishable in
every artefact from a metric somebody wrote down in advance, and it silently
invalidates every correction stacked on top of it.

There is a second failure this module exists to prevent, and it is more common
than the first. Two numbers quoted under one name are routinely not comparable:

* the same hourly return series annualised at 252 rather than 8 760 reports a
  Sharpe ratio 5.9 times too large, and nothing in the number says so;
* a downside deviation divided by the sample size and one divided by the shortfall
  count differ by `sqrt(n/k)`;
* a profit factor counting break-even trades as wins and one counting them as
  losses differ, and both conventions are published.

Every one of those differences is larger than most differences between strategies.

## 3. What was built

Twenty-two modules and a `catalogue` sub-package of ten, 137 metrics, and a CLI
command group.

**The three statuses.** `DEFINED`, `UNDEFINED` (every input was there and the
mathematics has no answer) and `NOT_APPLICABLE` (an input the metric declares was
never in the source). Both negatives carry a reason. A report that rendered them
as `0.00` would say the same thing about a strategy that never lost, a strategy
with no trades and a strategy nobody measured.

**Undeclared annualisation.** `AnnualisationBasis.UNDECLARED` is the default and
every annualised metric is `UNDEFINED` while it holds. There is no 252, 365 or
8 760 in the package that is not attached to a constructor a caller invoked by
name. The risk-free rate goes the other way: it defaults to zero and *records*
that it did, because zero is a convention and absence is not.

**The whole drawdown path.** Every peak-to-peak episode reconstructed with its
trough, its recovery and whether it recovered at all; the aggregates read that
reconstruction rather than re-scanning the curve. `drawdown.average` is
episode-weighted and `pain_index` is observation-weighted, under different names,
because they are different statistics.

**Trade statistics from trade records.** Never from the sign of bar returns, which
counts bars rather than decisions. Break-even is its own count. Streaks are in
closing order. `trade.max_decline` is in currency, because a cumulative P&L path
starts at zero and a fractional drawdown of it reports something enormous and
plausible.

**Recorded economics, never re-modelled.** Costs are sums of lines the source
already recorded. Market impact and venue fees are `NOT_APPLICABLE` on a bare
`BacktestResult` — which nets them into its fill prices — and become measurable
only when Module 014's `CostBreakdown` records are supplied. A warning says so on
every result that lacks them.

**Exposure in three tiers, each declared.** The recorded column supports time in
market, gross exposure and leverage. The trade ledger supports long/short shares,
turnover and concentration, by mapping entry and exit instants onto the
observation timeline — a reconstruction from data the source *does* hold, stated
as such in every definition. Intraday exposure and the exposure of a position
never closed are in neither tier and stay `NOT_APPLICABLE`.

**Caller-supplied breakdowns.** Long/short (skipping a side never traded),
groupings over a closed set of *recorded trade attributes* rather than callables,
and calendar grains down to the hour — with `SESSION` taking labels the caller
supplied, because a session boundary belongs to a venue calendar this module does
not own.

**Reproducibility.** `config_id`, `metric_set_id` and `result_id`, each derived
from inputs alone. The source's *column digest* is in the key as well as its
identifier, because two results that share an identifier and hold different
numbers are the one confusion an identifier cannot prevent.

## 4. The five decisions worth recording

**1. The namespace and the category are separate axes.** `risk.sharpe` sits in the
`risk` namespace because that is where a reader looks, and in the `RISK_ADJUSTED`
category because that is how it is computed. One field cannot answer both — the
same argument ADR-0026 records for keeping a finding's severity apart from its
category. The registry checks the namespace against a closed set at registration.

**2. `Direction` is a namespace of string constants, not an enumeration.** An
enumeration invites a branch, and a module that could branch on "higher is better"
could sort by it. That is the ranking the boundary forbids, so the type does not
support it.

**3. A metric is declared as data.** 137 class bodies would be four thousand lines
in which the interesting part — the expression — is one line in twelve, and a
reader comparing two definitions would be comparing two pages. `define()` returns
a `FunctionMetric` that satisfies the same contract, holds no accumulating state,
and fingerprints identically. `Metric.spec()` became an instance method for it.

**4. The "not applicable" check happens once, in the analyser.** A metric declares
its inputs; the analyser checks them against the source before calling it. A
hundred and thirty-seven metrics each writing the same guard would produce a
hundred and thirty-seven phrasings of one sentence.

**5. Nothing averages a ratio.** A portfolio Sharpe is not the mean of the daily
Sharpes. Period, side and group statistics all recompute from the underlying
series; the one genuinely additive aggregation — the cost ledger — sums recorded
lines and names which lines it summed.

## 5. The research boundary gained a seventh sibling — running the other way

Six boundaries forbid a module the layers *above* it, and two of them (017, 018)
additionally forbid the evaluation layers *below*. Module 019 is the first that is
**permitted** everything below it — the engine, the cost models, the portfolio —
because a completed result is precisely what it reads. Its prohibition runs only
upward: `robustness`, `optimization`, `ml`, `experiments`, `research`, `knowledge`,
`memory`, `agents`, and every package owned by a module numbered after 019.

Recorded in
[ADR-0027](adr/0027-performance-statistics-measure-and-do-not-rank.md), declared
in `architecture.yaml`, and machine-checked as a `boundary` violation.

## 6. Nothing in Modules 001–018 changed

No source file in a completed module was modified. Two additive changes only:

* `src/aqrp/interfaces/cli/main.py` mounts the new command group — the same
  one-line registration every module before it made;
* `tests/architecture/test_contract.py` extends the completed-module prefix
  assertion from `[1..18]` to `[1..19]`. That assertion is the contract's own
  record of how far the platform has been delivered, and Modules 017 and 018 each
  updated it the same way.

## 7. How it was exercised

Not by its own suite — see §8. What was actually run:

* the package imports and registers **137 metrics** with no identifier collision
  and every namespace inside the declared set;
* a real 4,000-bar minute backtest (`examples/05_backtest_a_strategy.py`, 84
  trades, −18.9% net) measured end to end under a 525,600-periods-per-year
  convention and a 2% constant rate: **121 defined, 3 undefined, 13 not
  applicable** — the three undefined being drawdown metrics whose episode never
  recovered, the thirteen not applicable being the benchmark family;
* the same run measured twice produces identical `result_id` and identical
  `fingerprint()`, hot and cold, with and without a cache;
* the cost report shows commission, spread and slippage as numbers and market
  impact as `UNDEFINED` with "supply Module 014 cost breakdowns" — the case this
  module exists to keep honest;
* a misaligned benchmark produces a warning naming both lengths and no comparison,
  rather than a resampled one;
* an undeclared annualisation makes `risk.sharpe` `NOT_APPLICABLE` while
  `return.cumulative` stays defined;
* five edge cases behave as documented — empty (137 not applicable), one
  observation (return metrics undefined), flat (Sharpe undefined, volatility
  `0.0`), ruin (return series truncated with a warning, drawdown still computed
  over the whole curve), and a `nan` in the curve (every return-derived metric
  undefined, with a count);
* the result round-trips through JSON with all 137 values;
* the four CLI commands run, and `--annualise` refuses an unknown convention;
* `ruff format`, `ruff check`, `mypy --strict`, the architecture contract
  (404 modules, 2,049 internal imports, 0 violations), `tests/architecture`
  (259 passed) and the 34 docstring examples are all clean.

## 8. Deliberately not built

**The module's own test suite.** A stated build-only phase, the third in a row.
The unit, integration, adversarial and performance tiers are deferred to the
platform-wide validation pass. What exists today is the doctested examples, a
passing architecture contract and the manual exercise in §7. **That is not the
same as proved**, and this entry says so rather than letting a future reader infer
otherwise from the ledger's usual shape.

**Any deflation or correction.** No deflated Sharpe ratio, no probability of
backtest overfitting, no multiple-testing adjustment. Each needs the trial count,
which is Module 020's to record — and a correction computed by the layer being
corrected is not a correction.

**Any significance verdict.** Standard errors and confidence intervals are offered
and are off by default; nothing declares a strategy significant, and nothing
branches on an interval.

**Any autocorrelation correction.** Annualisation is the square-root-of-time rule
throughout, and every metric that uses it says so. A Newey-West or variance-ratio
correction is a modelling choice, and one applied silently is a number nobody can
reproduce.

**A second implementation of anything.** No cost model, no calendar, no session
labelling, no trade model, no benchmark construction, no resampling. Each is asked
of the module that owns it, or refused.

**Persistence.** A result is returned in memory. Writing one to the store is
Module 023's.

## 9. What Modules 020+ inherit

* **Module 020 (robustness)** inherits a measurement it cannot influence. Its
  corrections mean something only because the statistic was not itself a trial,
  and that is what the boundary buys.
* **Module 021 (optimisation)** inherits `PerformanceResult` as its objective's
  input, and the rule that an objective must name its metric by the stable
  identifier — which is therefore recorded and auditable.
* **Module 023 (experiment tracking)** inherits `PerformanceIdentity`. "This result
  was measured, under these conventions, by these metric definitions" becomes a
  join rather than a claim.
* **Module 028 (reporting)** inherits `MetricSpec.unit`, `MetricSpec.direction` and
  the three statuses — everything a renderer needs and nothing it could sort by
  without saying so.
* **Everything above** inherits the two rules that make a comparison legitimate:
  a convention is declared or the metric is undefined, and a missing number is
  never a zero.


---

# Module 020 — Strategy Validation & Robustness Engine

Closed 2026-08-19. Owns `aqrp.robustness`. Depends on 013, 014, 016, 017, 018
and 019.

## 1. What it answers, and what it refuses to answer

**Does this result's performance stay credible when the assumptions, the sample,
the costs, the execution conditions and the regime are varied in the ways the
caller specified?** One question, 21 checks, fifteen dimensions.

It does not decide which strategy is best. It does not search for a profitable
strategy, optimise a parameter, rank a universe, select a winner, or run a
strategy at all. Every one of those is a decision, and this module's whole value
is that it makes none of them.

## 2. Why that matters more here than anywhere below it

Modules 013–019 each carry a boundary, and each protects against a layer choosing
something. Module 013 could only choose *what* to evaluate; Module 016 could
choose what a rule *was*; Module 019 could choose *which number to report*.

This layer can choose **the test itself** — and that is worse, because the
artefacts are identical:

* "the result survives +50% slippage" and "+50% is the largest multiplier it
  survives" produce the same table;
* "remove the top 5 winners" and "remove however many winners it takes to break
  this" produce the same table;
* "these three date windows" and "the start date that looked best" produce the
  same table.

There is no downstream analysis that can recover the difference, because the
information needed to recover it was never written down. So the module is built so
that the second half of each pair is **not expressible**, and the recorded
provenance carries what code cannot check.

## 3. What was built

Eighteen modules and a `perturbations` sub-package of seven, 21 checks, and a CLI
command group.

**Three derivation primitives, and nothing else touches the data.** A masked view
(windows, segments, regimes, sessions, exclusions), a trade-reconstructed path
(influence, sides, instruments, reordering) and a cost-adjusted curve
(multipliers). Every one returns a new object; the source `BacktestResult`,
`PerformanceResult`, `StrategySpec` and dataset are untouched by every code path.

**The mask policy is named, not assumed.** A masked selection leaves disconnected
blocks and the return between them happened *outside* the selection.
`DROP_SPANNING` keeps the selected observations and lets the gap-crossing return
contribute zero, so the derived curve's returns are exactly the source's returns
inside the selection; `HOLD_FLAT` keeps the whole timeline and holds equity flat
outside it. Both are in the configuration and in the identity. There is no forward
fill and no interpolation, deliberately: both invent the observations whose absence
the test is asking about.

**A reconstructed curve is compared against a reconstruction.** Withholding a trade
invalidates the recorded curve, so a path is rebuilt — and the comparison reference
is the baseline rebuilt *the same way*, carried on `DerivedView.reference` and
recorded on `ScenarioResult.reference_is_baseline`. Without this the reconstruction
is reported as the perturbation, and on a strategy holding positions for weeks the
reconstruction is the larger of the two.

**Costs through Module 014 or not at all.** The re-costing path re-prices the
recorded order stream under a caller-supplied model, holding decisions fixed; both
re-costings carry one `stream_digest`, so the report can *assert* that rather than
claim it. The multiplier path scales only what the source recorded — a `Trade`
records commission and slippage and nothing else, and a bare `BacktestResult` nets
impact and venue fees into its fill prices, so those scenarios are **skipped**
saying so rather than scaling a zero.

**Four statuses and none of them is a pass.** `EVALUATED`, `SKIPPED`, `UNDEFINED`,
`FAILED`, each with a reason, each counted separately, none hidden. A threshold on
a metric a scenario could not measure is `UNDEFINED` too.

**Reproducibility.** `rc-`, `sc-`, `rx-` and `rr-` identifiers, each from inputs
alone. The baseline is *inside* the scenario identity, because "slippage × 2" is
not an identity: the same perturbation over two results is two different scenarios.

## 4. The six decisions worth recording

**1. There is no scenario-generator API, and that is the mechanism.** No `sweep`,
`grid`, `range`, `product`, `expanding` or `split`. Nine multipliers means nine
`PerturbationSpec` values the caller wrote, and all nine appear individually. *A
scenario the caller did not write down cannot exist.* The inconvenience is the
feature.

**2. An applier cannot reach a measurement.** `RobustnessContext.measure` exists
for the analyser; no applier calls it. This is what makes decision 1 enforceable by
the shape of the call graph rather than requested in a docstring — a perturbation
that cannot see a number cannot be chosen to produce a good one.

**3. Parameter sensitivity takes completed results, not parameters.** This module
cannot run a strategy, so a parameter scenario is a result the caller produced,
registered by name and labelled with the values that produced it. A robustness
engine that could run a strategy under a parameter it chose is one step from a grid
search, and a grid search whose evaluations are not all recorded is exactly what
Module 021 exists to build *with* recording.

**4. Provenance is in the fingerprint, and `UNDECLARED` is not `PREDEFINED`.** The
same window declared predefined and declared data-dependent are two different
pieces of evidence; a cache serving one for the other would erase the distinction
the field exists to record. A caller who says nothing gets "unknown", and the
result warns how many such scenarios it holds. The flattering default was available
and was not taken.

**5. No robustness score, and no default threshold.** A score can be sorted, and a
layer that sorts strategies is a selection mechanism; worse, its weights are free
parameters chosen by whoever picks them, after seeing the scenarios. And there is
no Sharpe ratio that is good for every strategy at every horizon, so a published
default pass mark would be quoted as though there were. The summary counts; the
reader judges.

**6. Reordering is a control, not a stress test.** Its purpose is to prove that
order-*independent* statistics do not move. The trades are never re-stamped — that
would create a record whose exit precedes its entry — and only the order in which
P&L accumulates onto the baseline's own instants moves. Verified on the real run:
`trade.count`, `trade.profit_factor` and `trade.expectancy` are identical under
reversal to floating-point precision, while the path-dependent Sharpe moves.

## 5. The research boundary gained an eighth sibling

Six boundaries forbid a module the layers above it, and two of them (017, 018)
additionally forbid the evaluation layers below. Module 019 was the first
permitted everything below it; Module 020 is the second, and for the same reason —
completed evidence is precisely what it reads. Its prohibition runs only upward:
`optimization`, `ml`, `experiments`, `research`, `knowledge`, `memory`, `agents`,
and every package owned by a module numbered after 020.

Recorded in
[ADR-0028](adr/0028-robustness-validates-and-does-not-search.md), declared in
`architecture.yaml`, and machine-checked as a `boundary` violation.

## 6. What changed outside the new package

No source file in a completed module was modified. Three additive changes only:

* `src/aqrp/interfaces/cli/main.py` mounts the new command group — the same
  one-line registration every module before it made;
* `architecture.yaml` marks Module 020 complete, widens its declared dependencies
  from `[16, 19]` to `[13, 14, 16, 17, 18, 19]` (the module reads the source
  result, the cost models, the strategy identity, the dataset identity, the
  validation findings and every metric), and adds the eighth boundary;
* `tests/architecture/test_contract.py` extends the completed-module prefix
  assertion from `[1..19]` to `[1..20]`. That assertion is the contract's own
  record of how far the platform has been delivered, and Modules 017, 018 and 019
  each updated it the same way.

## 7. How it was exercised

Not by its own suite — see §8. What was actually run:

* the package imports and registers **21 checks** with no identifier collision,
  spanning all fifteen families and eleven perturbation kinds;
* the real 4,000-bar minute backtest from `examples/05_backtest_a_strategy.py`
  (84 trades, −18.9% net) analysed end to end under a 525,600-periods-per-year
  convention across **seven experiments and fourteen scenarios**: 13 evaluated,
  1 skipped, 0 undefined, 0 failed, 117 comparisons;
* the one skip is the honest one — `impact x 2` skipped because the source never
  recorded market impact, rather than scaling a zero and reporting no change;
* **determinism**: the same baseline, configuration and experiments produce
  identical `result_id` and identical `fingerprint()` across two analysers, and
  across a freshly built context with a cold measurement memo;
* the measurement memo cost **13 measurements for 14 scenarios**, and the result
  cache reported `hits=1, misses=1` over two identical analyses;
* the **order-sensitivity control passes**: `trade.count`,
  `trade.profit_factor` and `trade.expectancy` are unchanged under reversal to
  floating-point precision, while the path-dependent Sharpe moves — which is
  exactly what the control exists to demonstrate;
* three explicit thresholds produced **18 passed, 17 failed, 4 undefined** across
  39 evaluations, and the four undefined were reported as such rather than as
  passes;
* the result round-trips through JSON with all fourteen scenarios and both
  standing limitations embedded in the document;
* the four CLI commands run, `analyze` refuses to invent a default scenario set,
  and `--annualise` and `--provenance` both refuse an unknown name;
* `ruff format`, `ruff check`, `mypy --strict` (27 files), the architecture
  contract (430 modules, 2,232 internal imports, 0 violations),
  `tests/architecture` (259 passed), the 25 docstring examples, and the whole
  non-performance suite (**4811 passed**, 5 skipped) are all clean.

## 8. Deliberately not built

**The module's own test suite.** A stated build-only phase, the fourth in a row.
The unit, integration, adversarial and performance tiers are deferred to the
platform-wide validation pass. What exists today is the doctested examples, a
passing architecture contract and the manual exercise in §7. **That is not the
same as proved**, and this entry says so rather than letting a future reader infer
otherwise from the ledger's usual shape.

**Any correction, deflation or significance claim.** No deflated Sharpe ratio, no
probability of backtest overfitting, no permutation test, no combinatorial purged
cross-validation, no multiple-testing adjustment, no p-value. Each is a
distributional claim quoted downstream as a fact, and each needs a trial count that
is trustworthy only if the trials were not themselves selected — which is what this
module now produces and nothing before it did. Deferred to a module built on top of
this one; `MULTIPLE_TESTING_NOTE` states the limitation in every result document.
Recorded in [ADR-0028](adr/0028-robustness-validates-and-does-not-search.md) §5.

**Walk-forward's re-fitting half.** The mechanism is here — chronological segments,
rolling windows, out-of-sample measurement. What is absent is the part that
re-fits a parameter on each fold, because that is a search.

**Any scenario generator.** Not an oversight and not a later convenience. §4.1.

**Any score.** §4.5.

**Any second implementation of anything.** No metric definition, no cost model, no
calendar, no session labelling, no regime detector, no trade model, no validator.
Each is asked of the module that owns it, or refused.

**Persistence.** A result is returned in memory. Writing one to the store is
Module 023's.

## 9. What Modules 021+ inherit

* **Module 021 (optimisation)** inherits the trial count, aggregated per question
  by a layer that did not choose the trials — which is the precondition for every
  correction it will need, and the thing the boundary buys.
* **Module 022 (ML)** inherits the segment model and the rule that a segment
  measured after a parameter was chosen on it is not out-of-sample however it is
  labelled.
* **Module 023 (experiment tracking)** inherits `RobustnessIdentity` and
  `Provenance`. "This result was tested, under this policy, by these scenarios,
  which were specified in advance" becomes a join rather than a claim.
* **Module 028 (reporting)** inherits `ScenarioResult` — every row independently
  inspectable, with its execution path, its reference and its warnings — and the
  rule that a skipped scenario is rendered, never dropped.
* **Everything above** inherits the two rules that make a robustness claim
  legitimate: a scenario is specified before it is run, and a test nobody could
  run is never a test something passed.

---

# Module 021 — Optimisation Engine

Closed 2026-08-19. Owns `aqrp.optimization`. Depends on 013, 014, 015, 016, 017,
018, 019 and 020.

## 1. What it answers, and what it refuses to answer

**Which of the configurations the caller declared satisfy the constraints the
caller declared, and how do they rank under the objectives the caller declared?**
One question, two search methods, six selection policies, and a complete record of
everything that was tried.

It does not decide what to search over, what "better" means, what a constraint
should be, how much to spend, or whether the winner means anything. Every one of
those is a decision, and this module's value is that it makes none of them while
recording all of them.

## 2. Why this module is different from the eight before it

Modules 013–020 each carry a boundary whose first clause is "this layer does not
search". Module 021 is the layer those clauses were pointing at. It is the first
module that is *allowed* to search, so its boundary cannot be "do not search"; it
has to be **do not search without a record, and do not search with anything you did
not declare**.

That is a harder thing to enforce, because the dishonest version of every
capability here is the same capability:

* "these four periods" and "the four periods that worked" produce the same grid;
* "maximise Sharpe" and "maximise whichever metric flattered the winner" produce
  the same objective;
* "at least thirty trades" and "at least however few trades it takes to admit this
  one" produce the same constraint;
* "two hundred candidates" and "stop at the candidate that looked best" produce the
  same budget;
* "measured on validation" and "measured on test" produce the same number.

Module 020 solved its version of this by making the dishonest half *inexpressible*.
That technique does not transfer wholesale: a search must be able to enumerate and
sample, which is exactly what Module 020 forbade. So the defence here is different
in kind — everything the search may do is a value the caller declared and
fingerprinted, everything the search actually did is in the result, and the one
case where inexpressibility *does* apply is the one that matters most: an objective
naming a held-out segment is refused when the specification is built.

## 3. What was built

Nineteen modules, a `searchers` sub-package of three, and a CLI command group.

**The search space is a value, and it never widens.** Five parameter kinds, each
with a stable identifier, an explicit domain, an optional published default,
activation conditions, a declared provenance (Module 020's vocabulary, reused) and
a fingerprint. Conditional parameters are cycle-checked at construction, ordered
topologically with ties broken by identifier, and enumerated only inside the
branches where they are active — so a space with two conditional branches
enumerates six configurations rather than the eighteen the product would suggest,
and every one is reachable. A grid has no refinement pass, no zoom and no
bisection; a real interval with no step is refused for enumeration rather than
discretised at a resolution nobody chose.

**Random search records how its randomness was made.** An explicit seed and an
explicit candidate budget are both required. Each draw has its own generator, from
`derive_seed(seed, "optimization", "random", space_id, n)` rather than from one
generator advanced *n* times — so candidate *n* is the same whether it was drawn
first or four-hundredth, a parallel run draws what a sequential one does, and a
resumed study continues the same sequence. The RNG is named on the result, along
with the derivation expression, the draw count and the distinct count.

**Direction is declared, never inferred.** Module 019 publishes a `direction` on
every metric and says in its own docstring that nothing branches on it. Nothing
branches on it here either. `ObjectiveSpec` has no constructor that omits a
direction.

**Constraints are judged apart from objectives.** A candidate is `SUCCESS` or
`INFEASIBLE`; objective values are recorded either way; every violation carries its
reason in words rather than a boolean; and a metric the run could not measure never
satisfies a constraint. There is no penalty coefficient anywhere in the package.

**The held-out segment is out of reach structurally.** Module 017's own
`SplitRole.is_selection_surface` — written for precisely this purpose — decides. Under the
default `FORBIDDEN` policy a held-out segment is not measured at all; under
`REPORT_ONLY` it is measured and marked held out on every record and in every
serialisation; under `ALLOWED` every result carries a warning saying the reported
figure is in-sample. An objective, constraint or stopping threshold naming such a
segment raises `HeldOutAccessError` **when `OptimizationSpec` is constructed**.

**Nothing is discarded.** Duplicates are `SKIPPED` with that as their reason;
configurations a strategy refuses are `INVALID` carrying the rule's own refusal;
evaluations that raise are `ERROR` with their stage and classification; timeouts are
`TIMEOUT`. One failure never ends a run unless fail-fast was configured.

**Reproducibility.** `ss-`, `oc-`, `cd-`, `ev-` and `or-` identifiers, all from
inputs alone. `candidate_id` excludes the searcher and the run deliberately: one
configuration is one candidate however it was reached, which is what makes a
cross-run cache possible.

## 4. The six decisions worth recording

**1. The evaluator is never shown an objective.** `CandidateEvaluator.measure`
receives metric *identifiers* — no direction, no threshold, no weight, no policy.
This is Module 020's "no applier can see a measurement" rule turned around and
applied one layer up: a component that could see which way "better" runs is a
component that could be written to produce it. The engine reads objectives and
constraints off the measurements afterwards, and it is the only thing that sees
both halves.

**2. The refusal is at specification time, not at run time.** A held-out access
error raised after four hundred candidates would be a report of a mistake that had
already happened — the test segment would have been looked at. Raising it when the
specification is built means the mistake cannot occur, which is worth the slightly
surprising fact that constructing a value can fail.

**3. There is no proprietary score, and the weighted one records its arithmetic.**
The only composite is a weighted sum of direction-signed values under weights the
caller supplied, and `ScalarScore` carries the expression term by term:
`1 x (+risk.sharpe=1.42) + 2 x (-drawdown.maximum=0.0113)`. Equal weighting is not
assumed when weights are missing — the run is refused, because weights are the whole
content of a scalarised trade-off.

**4. `RETURN_ALL_FEASIBLE` returns everything and names no winner.** The
selection's `best` is an empty string under it, and under `PARETO_FRONTIER` too: a frontier's
first entry is first only because it was generated first, and returning it as "the
best" would manufacture a preference the caller deliberately did not express.

**5. Cache hits are excluded from the result's fingerprint.** A run served entirely
from a cache did exactly what the run that filled it did. Including the hit count
would make two results that agree on every number disagree on their identity, which
is the one thing a cache must not cause.

**6. Threads, not processes, and results in submission order.** A process pool would
require every caller's strategy factory to be picklable — a constraint on other
people's code this module has no standing to impose. Submission-order reassembly is
what makes width a scheduling decision rather than a research one, and it was
verified rather than asserted: the same run at width 1 and width 4 produces an
identical candidate table and an identical selection.

## 5. The research boundary gained a ninth sibling

`aqrp.optimization` may not import `ml`, `experiments`, `research`, `knowledge`,
`memory` or `agents`, nor any package owned by a module numbered after 021. Like
Modules 019 and 020 it *is* permitted everything below it, because orchestrating
those layers is its job.

The prohibition on `ml` is the one doing real work. Bayesian optimisation is the
obvious next searcher, and it is a fitted surrogate model with its own
hyper-parameters, its own seed and its own failure modes. A search layer that could
import a model could grow one inside itself, and a candidate proposed by a model
nobody recorded is indistinguishable in every artefact from one an enumeration
reached. The ask/tell protocol exists so Module 022 can add it there instead.

Recorded in
[ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md), declared
in `architecture.yaml`, and machine-checked as a `boundary` violation.

## 6. What changed outside the new package

No source file in a completed module was modified. Five additive changes:

* `src/aqrp/interfaces/cli/main.py` mounts the new command group — the same one-line
  registration every module before it made;
* `architecture.yaml` marks Module 021 complete, widens its declared dependencies
  from `[16, 19, 20]` to `[13, 14, 15, 16, 17, 18, 19, 20]`, and adds the ninth
  boundary;
* `tests/architecture/test_contract.py` extends the completed-module prefix
  assertion from `[1..20]` to `[1..21]` — the contract's own record of how far the
  platform has been delivered, updated the same way by Modules 017 through 020;
* `docs/ARCHITECTURE.md`'s module dependency graph was regenerated from
  `architecture.yaml`. It had been stale since the ADR-0026 renumbering — it showed
  the optimiser at 020 and omitted 017 entirely — and the new Module 021 section
  would otherwise have contradicted a diagram on the same page;
* `docs/PROJECT_STATUS.md`'s module table was regenerated from the contract for the
  same reason.

## 7. How it was exercised

Not by its own suite — see §8. What was actually run:

* the package imports, exports 91 names, and registers **2 searchers** and **137
  available objective metrics**;
* a real 3,000-bar minute series split into train / validation / test segments with
  a 32-bar purge, searched by grid over a 16-configuration space of the catalogue's
  `ma_crossover`: **16 generated, 16 evaluated, 12 successes, 4 invalid**, 100%
  coverage, `search_exhausted`;
* the four invalid candidates are the honest ones — `fast >= slow` is refused by
  Module 016's own parameter constraint, and each is recorded `INVALID` carrying
  that rule's refusal rather than crashing the run;
* **12 held-out measurements** were taken under `REPORT_ONLY` and none of them
  reached an objective, a constraint or the selection;
* **determinism**: two runs over one specification and one context produce identical
  `result_id`, identical `fingerprint()` and identical selection;
* **parallelism**: the same run at `max_parallel=4` produces an identical candidate
  order and an identical selection to the sequential one;
* **caching**: two identical runs sharing one cache report 36 hits and 36 stores,
  and the cached run's fingerprint is identical to the run that filled it;
* **random search**: two runs at one seed produce identical candidates; the record
  carries the RNG name, the derivation expression, 7 draws for 6 distinct
  candidates, and `max_candidates` as the termination reason;
* **the held-out refusal fires** at specification time, naming the segment, the
  role, the purpose and the access policy;
* **both required gates refuse before the first candidate** — a missing Module 018
  report and a Module 020 policy with no experiments;
* a truncated grid reports `max_candidates`, 44.4% coverage and a warning saying the
  domain was not covered;
* multi-objective: a Pareto frontier of 1 of 9 feasible, a weighted winner with its
  expression recorded, and a lexicographic ordering under declared priorities;
* a random search with no candidate budget is **refused**;
* with no selection policy the run returns 9 feasible candidates and `best` is
  `None`;
* the result round-trips through JSON (22 KB for 2 candidate records) with both
  standing limitations embedded;
* the four CLI commands run, `describe` resolves and enumerates without touching
  data, and `run` performs a real search over a registered strategy and a CSV
  series;
* `ruff format`, `ruff check`, `mypy --strict` (25 files), the architecture contract
  (454 modules, 2,396 internal imports, 0 violations), `tests/architecture` (259
  passed), the 49 docstring examples, and the whole non-performance suite (**4834
  passed**, 5 skipped) are all clean.

## 8. Deliberately not built

**The module's own test suite.** A stated build-only phase, the fifth in a row. The
unit, integration, adversarial and performance tiers are deferred to the
platform-wide validation pass. What exists today is the 49 doctested examples, a
passing architecture contract and the manual exercise in §7. **That is not the same
as proved**, and this entry says so rather than letting a future reader infer
otherwise from the ledger's usual shape.

**Any correction, deflation or significance claim.** No deflated Sharpe ratio, no
probability of backtest overfitting, no family-wise adjustment, no p-value. This
module produces the trial count every one of those needs — and it is the *large*
one, because this is where the trials actually happen — and computes none of them.
A correction whose trial count comes from the same code that chose the trials is not
a correction; ADR-0028 §5 made that argument for Module 020 and it applies with more
force here.

**Any machine learning.** No surrogate model, no Bayesian optimisation, no
reinforcement learning, no learned acquisition function, no embedding, no feature
learning. §5.

**Any proprietary score.** §4.3.

**Any domain widening.** No refinement, no zoom, no bisection, and no method
anywhere that returns a different domain from the one it was given. Not an oversight
and not a later convenience.

**Any default that decides the study.** No default objective, no default direction,
no default constraint, no default selection policy, no default seed.

**Per-candidate timeout enforcement.** Nothing here can interrupt a running backtest,
so the wall-clock budget is checked between candidates and the limitation is stated
on the budget rather than implied by its name.

**Persistence.** A result is returned in memory; `candidates_reference` is the field
a caller who stored them elsewhere fills in. Writing one to the store is Module
023's.

**Any second implementation of anything.** No metric definition, no cost model, no
equity curve, no perturbation, no threshold, no split. Each is asked of the module
that owns it, or refused.

## 9. What Modules 022+ inherit

* **Module 022 (ML)** inherits the ask/tell seam — a surrogate searcher implements
  one protocol and gets budget enforcement, identity derivation, caching, failure
  handling, parallel reassembly and recording unchanged — and the rule that a
  segment measured after a parameter was chosen on it is not out-of-sample however
  it is labelled.
* **Module 023 (experiment tracking)** inherits five identities computable *before*
  a run starts, which is what makes a study resumable and a record joinable rather
  than merely storable.
* **Module 024 (research orchestration)** inherits nested validation as *structure*:
  outer test, inner optimisation and validation selection are segments with roles,
  not a mode, and the held-out refusal applies at every level.
* **The inferential layer, whenever it arrives**, inherits the number it exists to
  correct: how many candidates were tried, how many were distinct, how many
  objective and constraint evaluations were made, under which protocol, from which
  seed — none of which can be reconstructed afterwards from a table of the best
  results.
* **Everything above** inherits the rule that makes an optimisation claim legitimate:
  a search is evidence about a search, and the record of what was tried travels with
  the winner.

---

# Module 022 — Experiment Tracking & Research Records

Closed 2026-08-20. Owns `aqrp.experiments`. Depends on 001, 002, 003 and 004 —
and, deliberately, on nothing above them.

## 1. What it answers, and what it refuses to answer

**What was done, by whom, from what, under which configuration — and is the record
still what it said it was?**

It answers that and nothing else. It runs no backtest, measures no metric,
perturbs no result, proposes no candidate, searches no space, fits no model, ranks
nothing and re-executes nothing. **Module 022 records research; it does not
perform research.**

The refusals are not restraint. They are the module's only load-bearing property:
every mechanism in the nine boundaries below this one — the declared search space,
the recorded trial count, the perturbation specified in advance, the held-out
segment placed structurally out of reach — assumes something outside the research
loop is keeping the record. This is that something, and a witness that
participates is not one.

## 2. Why this module is different from the twenty-one before it

Every module from 013 to 021 carries a boundary of the shape *this layer may do X
and may not do Y*, where Y is what a layer with X's access would naturally grow.
Module 022 has no X. It computes nothing about markets at all.

So its failure mode is not inaccuracy. It is **participation**, and the path to it
is short and entirely reasonable at every step:

* the natural signature for "record an optimisation result" is
  `record(result: OptimizationResult)`;
* that needs `from aqrp.optimization import OptimizationResult`;
* which is an import edge from the archive to the search engine;
* after which `tracker.rerun(experiment_id)` is a small, useful, obviously-wanted
  method;
* and a study the archive proposed, ran and then wrote down is indistinguishable,
  in every artefact it produces, from a study a person planned.

The defence had to be structural rather than advisory, because the docstring
saying "do not do this" is the thing that fails first. So the module imports none
of the packages whose work it records. Every result arrives as a canonical
payload — `describe()` on the far side, a mapping on this one — which leaves
nothing here to call.

Three smaller versions of the same failure got the same treatment. A comparison is
one function away from a leaderboard, so there is no scoring surface anywhere in
the comparison type. A tag derived from a P&L is a verdict issued by the recording
layer, so ten of them are refused by name at the point of tagging. And a
`reproduce()` method is orchestration wearing a recording layer's clothes, so what
ships is an assessment of whether the inputs were recorded, and not a way to run
them.

## 3. What was built

Twenty modules and a CLI command group of five sub-applications.

**Six identity registers, every one a digest of content.** `xp-` for a research
question, `xv-` for a specification of it, `rn-` for an execution, `af-` for an
artefact, `rc-` for a ledger entry, `nt-` for a note. No clock, no random token,
no process identifier, no machine address reaches any of them. Timestamps are
recorded on nearly every record and fingerprinted on none, so an identifier can be
computed *before* the thing it names exists — which is exactly when a caller needs
it, to ask whether the work is already done.

**Two grains, because two different questions are asked.** The question identity
covers the objective and the hypothesis and nothing else, so every run exploring
one objective shares it and "what have we tried on this?" is a lookup. The version
identity covers all nine configuration sections, the seed, the code and
environment fingerprints, the input artefacts, the revision ordinal and the
version superseded — so changing anything yields a new version and never an edited
one. Tags and free-form metadata are outside both: labelling an experiment must
not create a second experiment.

**The attempt ordinal, declared rather than counted.** It is the only thing
separating two executions of an identical specification. A caller re-running the
same script gets the same `rn-` back and can see the work is recorded; a caller
who wants a second trial writes `attempt=2`. A clock in the run identity would
have made every re-run a new trial, and the trial count is what every correction
above this layer consumes.

**A seven-state lifecycle with a total transition table.** `CREATED`, `RUNNING`,
`COMPLETED`, `FAILED`, `INVALID`, `CANCELLED`, `PARTIAL`. All five endings are
terminal — they name no destination at all — and `COMPLETED` is reachable only
from `RUNNING`. Not from `FAILED` after a retry, not from `PARTIAL` once the rest
arrives, not from `INVALID` once the inputs are fixed; each of those is a new run
with its own ordinal, and the archive holds both. Every ending but `COMPLETED`
requires a reason, enforced at the transition rather than checked afterwards.

Two members exist because `aqrp.domain.enums.ExperimentStatus` could not express
them and was deliberately not widened. `INVALID` is a run whose *inputs* were
unusable, which is a different fact from a run whose *execution* broke — a study
whose runs were mostly refused is a different study from one whose runs mostly
crashed. `PARTIAL` is a run that produced some of its declared outputs and not the
rest, and it is terminal in its own right, because the alternative is putting an
incomplete result into the archive under the one label meaning nothing is missing.

**An append-only record that freezes.** `ResearchRecord` accumulates artefacts,
notes and lineage edges while it is open; `finalize()` closes it, and every
mutating method then raises. There is no `force` and no `unfreeze`, because the
value is a frozen dataclass — the immutability is the type's, not a policy. A
correction is `revise()`, which returns version *n+1* naming the record it
supersedes and leaves the original exactly as it was.

**Ten artefact categories, content-addressed.** Identical content under the same
type, schema, producer and parents is one artefact stored once. Content *alone* is
not the identity: the same table of numbers emitted by a backtest and by a
robustness pass means two different things, and merging them would report one
measurement where two were taken. Large payloads are recorded as references
alongside whatever digest the producing module computed over the bytes; the
registry never opens one.

**Lineage that is stated, acyclic and deterministic.** Nine derivation reasons.
Nothing infers an edge from a timestamp, a name or a shared fingerprint — a
guessed edge is indistinguishable from a stated one, and an audit that cannot tell
them apart is not an audit. An edge that would close a loop is refused with the
offending path in the exception, because ancestor and descendant traversal are the
two operations an audit performs first and a cycle makes both non-terminating.
Neighbours are visited in identifier order and results returned in identifier
order, never insertion order.

**A reproducibility envelope with eleven required components** and a three-level
assessment. `EXACT` requires every one of them, including a code revision that is
*pinned* — recorded, from a clean tree, because a dirty tree is not reproducible
from its revision however precise the hash is. `PARTIAL` always names what is
missing. `UNKNOWN` is distinguished from `PARTIAL` because collapsing them
flatters the first. Seed `0` is a seed and `None` is not, and the assessment tells
them apart.

**Comparison that describes.** Typed differences with a section, a dotted path, a
kind and both values, in a fixed total order. No score, no ranking, no winner, no
`best`, no `argmax`, and nowhere to put one.

**Seven note types, versioned and never generated.** Including
`REJECTION_REASON`, which is the most valuable kind in the archive: the only
record of the lines of enquiry that were closed. Nothing here derives a conclusion
from a metric.

**A `RecordStore` protocol with two implementations** — dictionaries, and a
directory of canonical JSON files — and no external database dependency. Neither
has an `update` or a `delete`.

**Verification over eleven kinds of corruption that repairs nothing**, and a
bounded, non-global lookup cache that cannot alter what the archive says.

## 4. The seven decisions worth recording

**1. Results arrive as payloads, not objects.** The cost is real: artefact
payloads are opaque here, so this module offers no typed accessor into a
`PerformanceResult`. The benefit is that there is nothing in the package to call,
and that records written today still read under a build where those classes have
changed shape. Recorded in ADR-0031 §2.

**2. The boundary points downward as well as upward.** Modules 019, 020 and 021
are each permitted the evaluation layers beneath them because reading completed
evidence is their job. This one is denied them because it never reads evidence at
all. It is the only boundary in the platform shaped this way, and `optimization`
is on the forbidden list *specifically* — even though recording an
`OptimizationResult` is one of the module's central jobs — because recording what
you are handed and being able to ask for one are different capabilities.

**3. `COMPLETED` is reachable from exactly one state.** The transition table is
data, it is total, and the five endings name nothing. This is the single
corruption nothing downstream could detect, so it is the one thing the type system
prevents outright.

**4. An incomplete envelope is recorded, not refused.** The planned criterion said
the opposite: "a run whose envelope is incomplete is refused rather than
recorded". Inverting it was deliberate. Refusing to record an incomplete run is
how an archive loses exactly the runs that went wrong — and the runs that went
wrong are the ones survivorship bias is made of. What ships instead is a
`PARTIAL` or `UNKNOWN` reproducibility level that names every missing component,
so the incompleteness is *visible* rather than absent.

**5. There is no `Reproducer`.** The planned surface named one. Re-executing a
recorded run means loading its dataset, building its strategy, running the engine
under its cost model and portfolio, measuring it, and possibly repeating a search
— which is Module 024's job description reached from the other direction. ADR-0031
§4.

**6. Ten tags are refused by name.** `best`, `worst`, `winner`, `loser`,
`profitable`, `unprofitable`, `promising`, `top`, `champion`,
`successful-strategy`. A tag written by a person is a claim somebody is
accountable for; a tag written by a rule over a P&L is a decision made by the
recording layer, and once one exists it will be filtered on, which makes retrieval
a selection step. A caller with a judgement writes a note, with an author.

**7. `aqrp.ports.experiments.ExperimentStore` is not implemented and not
widened.** Its `begin_run` takes a caller-assigned `run_id`, which would break
content-derived identity; its status vocabulary cannot express `INVALID` or
`PARTIAL`. Both belong to a completed module. What ships instead is a one-way
projection in `bridge.py` whose `STATUS_MAP` has `COMPLETED` on exactly one row.
ADR-0031 §6.

## 5. The research boundary gained a tenth sibling

`recording-does-not-perform-research`, module 22, package `experiments`,
forbidding every application package that computes anything — `quality`,
`sessions`, `resampling`, `instruments`, `features`, `indicators`, `engine`,
`execution`, `portfolio`, `strategies`, `datasets`, `validation`, `statistics`,
`robustness`, `optimization`, `ml`, `research`, `knowledge`, `memory`, `agents` —
and every package owned by a later module. Twenty-nine packages, against a
layer table that would otherwise permit thirty-one.

The claim in the module docstring — "may import kernel, utility, domain,
configuration, observability and ports, and nothing else" — is therefore
*enforced* rather than asserted: the contract's own arithmetic leaves exactly
`core`, `utils`, `architecture`, `domain`, `config`, `observability` and `ports`.

What is left — kernel, utilities, domain, configuration, observability, `ports` —
is exactly enough to fingerprint a payload, validate it and store it, and not
enough to produce one.

## 6. What changed outside the new package

Small, and all of it registration.

* `architecture.yaml`: Module 022 is now Experiment Tracking & Research Records,
  `complete`, owning `experiments`, depending on 001–004; the machine-learning
  layer moved to 023; Modules 025 and 028 had their dependency on the old ordinal
  corrected; the tenth boundary was declared.
* `tests/architecture/test_contract.py`: the completed-prefix assertion extended
  from `[1..21]` to `[1..22]`. **The only pre-existing test touched.**
* `src/aqrp/interfaces/cli/main.py`: five sub-applications mounted.
* Three live references to "Module 022" meaning the ML layer — in
  `architecture.yaml`'s Module 021 boundary reason, in `ARCHITECTURE.md` and in
  the optimisation CLI's `list-searchers` footer — now say 023. Historical
  references inside accepted ADRs, the changelog and earlier ledger entries were
  **left alone**: those are records of what was decided at the time, and ADR-0030
  is where the renumbering is explained.
* Two ADRs added: 0030 (the ordinals) and 0031 (the boundary).

## 7. How it was exercised

Not by its own suite — see §8. What was actually run:

* the package imports and exports **77 names**;
* the **21-step manual smoke check** from the module brief, end to end against a
  filesystem archive: spec → identity → run → `CREATED`→`RUNNING` → a
  `BacktestResult`, a `PerformanceResult` measured from it, a `RobustnessResult`
  perturbed from that, and an `OptimizationResult` supplied by Module 021 → a
  6-edge lineage over 7 nodes → completion → retrieval from a *re-opened* archive
  → traversal → comparison → JSON round trip → integrity → refusals. **21/21
  passed**;
* **determinism across processes**: a specification rebuilt field-for-field in a
  second tracker, with its parameter mapping built in the opposite order and with
  different tags, metadata and provenance, produced an identical `experiment_id`,
  an identical `experiment_version` and — through a second `create_run` — an
  identical `run_id`. An artefact rebuilt with its content keys in a different
  order produced an identical `af-`;
* **round trip**: `ResearchRecord.from_json(record.to_json())` returns an equal
  record with an identical fingerprint and re-serialises byte-identically, over a
  12.8 KB document holding a specification, a run, four artefacts, a note and six
  lineage edges;
* **reproducibility**: a fully-specified study assessed `EXACT` at 11 of 11
  required components; the same study with the seed removed assessed `PARTIAL`
  naming `seed`;
* **integrity**: `verify_archive` over the completed study reported 14 checks and
  0 issues; a record whose `record_id` was replaced by hand was reported as
  `identity_mismatch` and left exactly as found;
* **five invalid mutations refused**: attaching an artefact to a finalised record,
  attaching an output to an ended run, `failed → completed`, recording an artefact
  against a run whose ledger entry has closed, and an experiment with a blank
  objective;
* **two lineage refusals**: an edge closing a cycle, reported with the six-node
  path that closes it, and a self-edge;
* **tags**: `check_tags(["best"])` refused, with the reserved list and the
  suggested alternative in the error context;
* the **CLI**: `experiment create` recorded a specification into a fresh archive
  and printed its two identifiers, `experiment list` tabulated it, `lineage show`
  reported an empty graph honestly, and `record verify` reported the archive
  intact;
* `ruff format --check .` (611 files), `ruff check .`, `mypy --strict` (**475**
  source files), the architecture contract (**475** modules, **2,544** internal
  imports, **0 violations**), `tests/architecture` (259 passed), the **37**
  doctested docstrings (holding 116 examples) across the package's 21 files, and
  the whole non-performance suite (**4855 passed**, 5 skipped) are all clean.

## 8. Deliberately not built

**The module's own test suite.** A stated build-only phase, the sixth in a row.
The unit, integration, adversarial and performance tiers are deferred to the
platform-wide validation pass. What exists today is 37 doctested docstrings
holding 116 examples, a passing architecture contract and the 21-step manual
exercise in §7. **That is not the same as proved**, and this entry says so rather
than letting a future reader infer otherwise from the ledger's usual shape.

**Re-execution of a recorded run.** Module 024's. What ships is an assessment of
whether the inputs were recorded, and the honest word `EXACT` for a *record* that
is complete rather than a *result* that is guaranteed to recur.

**Any ranking, scoring or selection surface.** No `best`, no `sort_by_metric`, no
`--rank` flag, no leaderboard. An ordering computed over every study an archive
happens to hold is a selection over a candidate set with no recorded size, and the
correction that would make it meaningful is exactly what nothing at this layer can
supply.

**Automatic provenance capture beyond the interpreter.**
`EnvironmentFingerprint.capture()` reads the Python version, the implementation
and a platform tag. It does not read the hostname, the username, the process, the
working directory or the environment variables — they leak, they change every run,
and somebody would eventually put one in an identity, at which point the same
experiment recorded on two machines would be two experiments. The revision, the
dirty flag and the dependency list are supplied by the caller, and a caller who
supplies nothing gets an honest `UNKNOWN`.

**Concurrency control.** One file per record and a refusal to replace differing
content makes concurrent writers safe for the immutable registers; two processes
advancing the *same run* would race. Recording one run from one process is the
supported pattern, and a store that needed more can implement the protocol.

**Retention, compaction and deletion.** An archive grows. That is intentional for
a research record, and the answer to a size problem is a reference artefact rather
than a delete.

**A relational implementation of `RecordStore`.** The protocol exists so one can
be added; adding a database dependency to the layer whose job is to keep recording
when things break was the wrong default.

## 9. What Modules 023+ inherit

* **Module 023 (ML)** inherits the recording layer its own completion criteria
  demand — seed, feature fingerprint and data window are the reproducibility
  envelope, already defined — instead of building a private second archive and
  reconciling it afterwards. That inversion is why the ordinals were swapped
  (ADR-0030).
* **Module 024 (research orchestration)** inherits two obligations this module
  deliberately declined: re-execution, and any decision about which recorded study
  to pursue. It also inherits an archive where a study that broke, was refused or
  finished half-done is visible as such.
* **Module 025 (knowledge base)** inherits `REJECTION_REASON` notes and the
  lineage graph — the two things a contradiction detector needs and the two things
  that cannot be reconstructed after the fact.
* **Module 028 (reporting)** inherits the run manifest to embed in every report,
  and a `describe()` on every record that is already JSON-ready and
  deterministically ordered.
* **The inferential layer, whenever it arrives**, inherits somewhere to look up
  the trial counts Modules 020 and 021 publish, joined to the studies that
  produced them.
* **Everything above** inherits the rule that makes the archive worth having: the
  layer that keeps the record does not take part in the research, and a record
  that changed after the fact is a new version standing beside the old one rather
  than in place of it.

---

# Module 023 — Research Orchestration Engine

**Closed 2026-08-20.** Owns `aqrp.research`. Depends on Modules 020, 021 and 022.
Renumbered from 024 by [ADR-0032](adr/0032-research-orchestration-is-module-023.md);
the boundary is [ADR-0033](adr/0033-orchestration-executes-a-plan-and-does-not-discover-one.md).

## 1. What it is

The layer that turns "run this study" into one auditable operation.

Before it, everything the platform can do it can do one call at a time. A person
wanting to build a dataset, validate it, resolve a strategy, replay it, measure it,
perturb it and record the lot writes a script — unreviewed, unfingerprinted,
unbudgeted, uncheckpointed, recording nothing about its own order of operations, and
thrown away. Every property the ten modules beneath it were built to have stops at
that script's boundary.

Module 023 makes the script a document: a `ResearchPlan` with an identity derived from
its content, a graph with one canonical order, a budget, seeds, stopping conditions,
artefact requirements, and a complete record written as a consequence of running rather
than as a discipline somebody remembers.

**Module 023 orchestrates research; it does not discover research.**

## 2. Why this module is different from the twenty-two before it

Module 022's failure mode was *participation*: a recorder that could call the thing it
witnesses. Module 023's is the mirror image and is harder to see coming, because this
module is *supposed* to call everything.

It is the first module in the platform that can reach every other one. That is exactly
the position from which an autonomous research loop grows, and it grows without anyone
deciding to build one. ADR-0033 §Context sets out the six-step path in full; the short
version is that a leaderboard added "just for reporting" is one step from a rule that
proposes the next candidate, and at that point the platform has a searcher whose trial
count nobody recorded.

So the boundary here is not about import edges. At least six of the thirteen forbidden
capabilities need no import at all — building a parameter grid is a nested loop, and
ranking is `sorted(..., key=...)`. It had to be enforced by something that inspects
capability, which is why `guard.py` exists and why it is written to be *run* rather than
believed.

## 3. What was built

Twenty-four modules in `aqrp.research`, plus one CLI group.

**The declaration.** `objective`, `plan`, `step`, `stage`, `stopping`, `budget`,
`policy`, `seeds` — a `ResearchPlan` carrying the objective, dataset and version,
validation requirements, strategy source, parameter source, execution, portfolio,
statistics, robustness and optimisation configuration, stages, dependencies, budget,
seeds, stopping conditions and artefact requirements. `REQUIRED_SECTIONS` maps every
stage kind to the sections it needs; a plan missing one is refused before anything runs.

**The identity register.** `identity` — five registers, `rp-` question, `pv-`
specification, `rs-` step, `rr-` run, `sg-` stage. No clock and no parallelism in any
digest.

**The graph.** `graph` — five refusals and one canonical order, Kahn's algorithm with an
ascending step-name tie-break.

**The machines.** `state`, `run` — two total transition tables where `COMPLETED` is
reachable only from `RUNNING` and no terminal state is ever left.

**The execution.** `orchestrator`, `executor`, `handlers`, `context`, `adapters` — the
scheduler, the reused Module 021 in-order executor, the name-to-handler registry, what a
handler is given and returns, and the ten adapters onto Modules 013–022.

**The record.** `artifacts`, `lineage`, `result`, `checkpoint`, `reproducibility`,
`tracking` — artefact sets, the parent→stage→child lineage graph, the aggregated
result, self-verifying checkpoints, the three-level reproducibility assessment, and the
projection into Module 022.

**The boundary.** `guard`, `errors`, `enums`, `versions` — thirteen forbidden
capabilities checked at three moments, ten typed failures, ten closed vocabularies, and
the module-version register that reaches every run identity.

## 4. The decisions worth recording

**A stage identity covers the upstream outputs it consumed.** This one decision pays for
resume, for retries and for the parallel/sequential equivalence at once. A completed
stage whose inputs are unchanged is the same work and may be reused; a stage whose inputs
changed is different work and is rerun. Resume is therefore a consequence of identity
rather than a policy applied on top of one, which is why it cannot stitch together halves
of two different studies.

**The tie-break is the step name, not the declaration order.** Reordering two independent
lines of a plan document must not change the recorded order of a study. Names are unique
within a plan, so the tie-break is total and there is never a coin to flip.

**Execution mode and worker width reach no identity; the failure policy does.** The first
two change *when* work happens; the third changes *which stages run*. `identity_payload()`
on `ResearchPolicy` is where that line is drawn, once, so nothing else has to remember it.

**A stage may read only the outputs of steps it declared a dependency on.** Refused in
`StageGraph._check_inputs`. Without it, a value could influence a stage with no edge
recording it, and the lineage would be a complete-looking account of an incomplete truth.

**Live objects travel keyed by artefact identity.** A dataset cannot be a JSON payload and
a fingerprint over a `repr` embeds a memory address. `ResearchObjectStore` keys objects by
the identity of the artefact that records them, so an object is reachable only through
something that is recorded, fingerprinted and in the lineage. There is no key a stage can
invent.

**Clock-derived keys are split out of foreign payloads, not stripped.** Several modules'
`describe()` includes a timestamp. Left in an artefact payload it reaches the digest and
two identical runs disagree about their identities. `stable_payload()` moves the top-level
volatile keys into artefact *metadata*, which is outside every identity. Both halves are
recorded, on the same artefact; nothing is discarded. This one was found by the smoke
check rather than by design — the first two runs of the same plan produced different
fingerprints, and the reason was `elapsed_seconds` inside a backtest summary.

**Budget exhaustion is recorded, not raised.** Raising on the last stage of a nine-hour
study would throw away the eight hours in front of it. A budget-driven abandon is recorded
as `BUDGET_EXHAUSTED` and never as a cancellation, because the two call for entirely
different responses.

**Seed derivation delegates to Module 001.** The first implementation here was a private
keyed digest with a 63-bit range. It failed on the first real backtest, because the
platform's RNGs accept 32 bits and `core.determinism` already says so. The fix was not to
change the modulus but to delete the derivation and call the kernel's, under a
`research/stage` namespace. A second answer to a question the kernel has already answered
would have drifted.

**An optional step does not block `COMPLETED`, and is still recorded as failed.** The plan
said the study could finish without it. Nothing says it succeeded.

## 5. The research boundary gained an eleventh sibling

`orchestration-executes-a-plan-and-does-not-discover-one`, module 23, packages
`[research]`, `must_not_import: [ml, knowledge, memory, agents]`,
`forbid_later_modules: true`.

Its shape is Module 021's rather than the eight below it: what it forbids is not calling a
research module — orchestrating them is the job, and it is permitted every evaluation and
research layer beneath it — but *originating* the research. The prohibition on `ml` is
doing real work rather than restating the ordinal, and ADR-0033 §4 says why.

The guard adds what the import checker cannot see: `check_plan` at plan time,
`check_optimization_stage` at every Module 021 dispatch, and `verify_no_search_surface`
over this package's own public surface. The third is exposed as `aqrp research verify` and
is proven to fail on `select_best_candidate`.

## 6. What changed outside the new package

* `architecture.yaml` — Modules 023 and 024 swapped; orchestration's dependency on `ml`
  dropped; the dependent ordinals of Modules 025, 027, 029 and 033 corrected; the eleventh
  boundary declared.
* `docs/adr/0032-…` and `docs/adr/0033-…` — new.
* `tests/architecture/test_contract.py` — the completed-module prefix assertion extended
  from `[1..22]` to `[1..23]`. **The only pre-existing test changed.**
* `src/aqrp/interfaces/cli/main.py` — the `research` group mounted.
* `src/aqrp/ml/__init__.py` — its docstring said "Module 021", which predated two
  renumberings; now 024.
* `src/aqrp/optimization/{__init__,enums,searchers/__init__,searchers/base}.py` — four
  passages deferring surrogate search to "Module 022" updated to 024. ADR-0030 §Consequences
  committed to updating them to 023 and missed them; ADR-0032 §4 renews the commitment and
  this discharges it.
* `docs/ROADMAP.md`, `docs/PROJECT_STATUS.md`, `docs/ARCHITECTURE.md`, `CHANGELOG.md`,
  `README.md`, `docs/index.md`, `mkdocs.yml` — Phase V rewritten and the new module
  recorded.

**No completed module's behaviour changed.**

## 7. How it was exercised

No test suite was written: Module 023 shipped as a build-only phase by instruction, and
its four tiers are deferred to the platform-wide validation pass.

What stands in for them:

* **58 doctested examples** across the package, run by `pytest --doctest-modules`.
* **A 51-assertion manual smoke check** covering all thirteen steps of §21 of the module
  brief, run against the real modules — a real Module 013 backtest over 40 bars and a real
  Module 019 measurement, not fixtures:

  1. the DAG executes — a seven-stage pipeline completes;
  2. dependency ordering is topological and the results are in canonical order;
  3. stage fingerprints are deterministic;
  4. re-running produces identical run identity, result fingerprint, lineage fingerprint
     and artefact identities;
  5. width 4 and width 1 agree on state, order, every stage fingerprint and every artefact
     identity, and the plan version is unchanged by the mode;
  6. a failed *optional* stage yields `COMPLETED` with the failure recorded, and the
     dependent runs and is told the input was unavailable;
  7. a failed *required* stage skips its dependent, the run is `PARTIAL`, and upstream
     outputs survive;
  8. budget exhaustion stops new work at exactly the ceiling, names the dimension and
     preserves what completed;
  9. checkpoint→resume reruns nothing completed, names what it reused, round-trips its
     digest, and refuses a revised plan with `CheckpointIncompatibleError`;
  10. cancellation ends `CANCELLED`, records the reason, preserves completed artefacts and
      skips the rest with a reason;
  11. lineage has no orphans, no cycle, and holds both consumption and production edges;
  12. Module 021 is refused three ways — stage without section, section without stage, and
      a non-`OPTIMIZATION` stage naming an optimisation operation;
  13. no hidden generation — 1,249 public names inspected, the guard proven to fail, and a
      parameter *range* in a plan refused.

  Plus ten further checks: the four graph refusals, branch execution with no invented
  fourth, a plan-declared stopping condition firing and being named, a complete Module 022
  record verifying clean, `EXACT` and `PARTIAL` reproducibility, plan JSON round-trip, and
  an explicitly configured retry succeeding on its second attempt.

  **51/51 passed.**

* **`pytest -m "not performance"`** — 4883 passed, 5 skipped.

Three real defects were found by the smoke check and fixed: artefacts were stamped with
their producing step *after* the handler saw them (so a handler could not key an object
store by an identity that would survive), the seed range exceeded what the platform's RNGs
accept, and a clock reading nested in a backtest summary reached an artefact digest.

## 8. Deliberately not built

**A verdict.** The planned entry said this module would "produce a report with a verdict".
It does not, and that is no longer a criterion. A verdict is a judgement about a result
formed by the layer that also chose what to run — the one thing ADR-0033 forbids. The
module produces a complete, ordered, unranked account; Module 028 renders it, and a person
reads it against the success criteria the plan recorded before the work.

**Ranking, even for display.** The alternative worth naming, because it sounds harmless. A
ranking that exists is a ranking that will be used to decide, and the decision will be made
by the layer that writes the record.

**Parameter-range expansion in a plan.** The single most convenient thing this module could
do, and precisely a search: the expansion decides how many trials there are, and the layer
doing it is not the layer that records them.

**Persistence for live objects.** `ResearchObjectStore` is in-process. A resume in a new
process reuses a completed stage's artefact but not the object behind it. Persisting large
objects is a storage concern belonging below this layer.

**Process or distributed execution.** A process pool would require every handler, factory
and configuration to be picklable, which a caller's factory frequently is not. The executor
protocol is open; nothing else changes.

**Pre-emptive cancellation.** Cancellation is cooperative. Killing a thread leaves a
half-written artefact and no way to tell that is what happened.

## 9. What Modules 024+ inherit

* **Module 024 (ML)** inherits an orchestrator that exists, so a training pipeline is a
  declared stage with a seed, a budget, a lineage and a record — rather than a second
  orchestration mechanism grown inside `ml`. It is registered through `StageRegistry`, so
  `aqrp.research` still does not import it, and ADR-0033 forbids it permanently.
* **Module 025 (knowledge base)** inherits complete run lineage joined to Module 022's
  archive, and the honest trial counts that make a contradiction detectable.
* **Module 027 (autonomous agents)** inherits the thing it needs and the thing it must
  respect: a plan executor that will run whatever is written down, and a boundary saying
  the *proposing* lives in 027 where it is visible. An agent will still hand this module a
  plan that says what it is going to run before it runs it.
* **Module 028 (reporting)** inherits a `ResearchResult` whose `describe()` is JSON-ready,
  deterministically ordered and already carries the manifest, the lineage, the budget
  consumption and the reproducibility assessment.
* **Module 029 (REST API)** inherits a CLI whose every command already emits machine-
  readable JSON and a meaningful exit code.
* **Everything above** inherits the rule that makes the layer worth having: the thing that
  runs the research does not decide what the research is.

---

# Module 024 — ML Engine

**Closed 2026-08-21.** Owns `aqrp.ml`. Depends on Modules 017 and 018.
Boundary: [ADR-0034](adr/0034-modelling-computes-and-does-not-search.md).

## 1. What it is

Deterministic, leakage-safe supervised learning over caller-supplied datasets and
caller-supplied specifications. It assembles a design matrix, refuses the ways
information leaks into it, fits one fully specified model, measures it on every
partition separately, and produces an immutable artefact that restores without
deserialising code.

**Module 024 provides ML infrastructure; it does not do research.**

## 2. Why this module is different from the twenty-three before it

It is the first module in the platform that *fits* anything.

Every module before it computes something determined by its inputs. A feature is a
function of bars. A backtest is a replay. A metric is arithmetic. A perturbation is a
stated scenario applied. None of them has parameters chosen by looking at data.

A model does. That is what a model is, and it moves the risk.

The nine boundaries below this one are all versions of one argument: a layer that can
reach *upward* into research can choose what it evaluates. That applies here too and is
not the dangerous part. The dangerous part runs **downward** and is specific to a fitting
layer: if `aqrp.ml` could import `aqrp.engine`, `aqrp.statistics` or `aqrp.robustness`,
a feature set, a hyperparameter or a decision threshold could be chosen because of what
it did to a P&L — and every artefact would look identical. Same dataset identity, same
seed, same recorded configuration, same fitted parameters. Nothing would say the
configuration was reached by looking at the answer.

So the boundary is shaped like Modules 017 and 018 — denied the evaluation layers
beneath it — rather than like Modules 019 to 021, which are permitted them because
reading completed evidence is their job. This module never reads completed trading
evidence at all: its target is a Module 017 `LABEL` computed from bars, not a P&L
computed from a strategy.

## 3. What was built

Twenty modules in `aqrp.ml`, including a five-module `models` subpackage.

**The contract.** `enums` (ten closed vocabularies), `errors` (eleven typed failures),
`identity` (six registers), `schema` (`FeatureSchema`, `TargetSchema`), `protocols`
(six protocols and a factory type).

**The data.** `data` (`SupervisedFrame`, `FramePreparation`, `build_frame`), `leakage`
(seven structural checks), `folds` (three chronological schemes plus an explicit escape
hatch), `transforms` (five transforms and a fit-on-train pipeline).

**The models.** `models/base` (the shared checks), `models/baseline`, `models/linear`
(OLS, ridge, lasso), `models/logistic`, `models/tree`, `models/registry`.

**The run.** `spec` (`ModelSpec`), `request` (`FitRequest`, `PredictRequest`),
`pipeline` (the seven stages), `result` (`FitResult`, `PredictionResult`), `budget`
(six ceilings), `cache` (bounded, LRU, keyed on the fit identity).

**The record.** `artifact` (`ModelArtifact` plus two stores), `evaluation` (fifteen
metrics with three statuses), `explain` (model-native only).

**The boundary.** `guard` (twelve forbidden capabilities, three enforcement points).

## 4. The decisions worth recording

**The fit identity is computable before the solver runs, and the artefact identity is
not.** `FitId` covers everything that decides what the parameters will be; `ArtifactId`
additionally covers the parameters themselves. Keeping them apart means two artefacts
sharing a fit identity and differing in artefact identity *prove* the solver is
non-deterministic — a fact worth being able to discover rather than one an identity
should paper over.

**Column order is in the feature schema identity and in nothing else.** A design matrix
is positional. A prediction whose schema does not match the fitted one is refused rather
than reordered: reordering silently would be the helpful thing and the wrong one, because
it would hide that the caller's pipeline changed.

**Leakage reuses Module 017's vocabulary rather than restating it.** `ColumnRole.LABEL`,
`ColumnSpec.horizon` and `DatasetSplit`'s purge and embargo counts already exist and
already mean something. A second leakage framework with its own opinion about what a
label is would be a second answer to a settled question, and the two would drift.

**The target-in-features check compares fingerprints as well as names.** A feature that is
a renamed copy of the target has a different name and the same Module 017 fingerprint.
Name-only checking is the version that passes.

**Every tie-break is written down, because a tree is made of tie-breaks.** Features in
schema order, thresholds ascending, ties to the lower feature index then the lower
threshold. Without a stated rule a tree is not reproducible — and the usual
implementations take whichever split the loop reached first, which depends on
floating-point comparison order.

**Four things are refused that most libraries return.** A rank-deficient design matrix
(the minimum-norm solution is one of infinitely many and depends on the algorithm).
Perfectly separable classes in an unpenalised logistic fit (the likelihood has no
maximum). A missing value at fit time under a policy that did not permit one. A prediction
matrix whose columns differ from the fitted schema at matching width.

**A metric returns a status, not a number, when a number would mislead.** `UNDEFINED` and
`NOT_APPLICABLE` are kept apart because a data problem and a category error have different
remedies, and returning `0.0` for either is how a nonsense figure reaches a report and
stays there.

**The training partition is measured alongside the held-out ones.** A training figure
beside a held-out one is how overfitting becomes visible; omitting it hides the comparison
a reader most needs.

**Hyperparameters are recorded as *resolved*, not as typed.** `ModelSpec.resolved()` asks
the built model what it is actually configured with, so the identity covers what was used.
Getting this right surfaced a real defect — see §7.

**No external ML library.** Six models in numpy. The dependency policy requires a written
justification per direct dependency, and "so the model count is higher" is not one. The
`FittableModel` seam is open, and an adapter reports `UNKNOWN` determinism because nothing
here can vouch for another library.

## 5. The research boundary gained a twelfth sibling

`modelling-computes-and-does-not-search`, module 24, packages `[ml]`,
`must_not_import: [engine, execution, portfolio, strategies, statistics, robustness,
optimization, experiments, research, knowledge, memory, agents]`,
`forbid_later_modules: true`.

The prohibition on `optimization` is worth naming: the optimiser is exactly the module a
caller reaches for when they want several configurations tried. An import edge would let
the layer that fits a model also decide which models exist, and the trial count — the
input to every multiple-testing correction the platform applies — would be produced by the
layer with the most reason to under-report it. The dependency runs the other way.

The guard adds what the import checker cannot see: at least six of the twelve forbidden
capabilities need no import at all. Building a hyperparameter grid is a nested loop;
ranking two models is `sorted(..., key=...)`; tuning a threshold is a for-loop over
`np.linspace`.

## 6. What changed outside the new package

* `architecture.yaml` — Module 024 marked `complete`; its dependencies corrected from
  `[11, 20]` to `[17, 18]`; the twelfth boundary declared.
* `docs/adr/0034-modelling-computes-and-does-not-search.md` — new.
* `tests/architecture/test_contract.py` — the completed-module prefix assertion extended
  from `[1..23]` to `[1..24]`. **The only pre-existing test changed.**
* `docs/ROADMAP.md`, `docs/PROJECT_STATUS.md`, `docs/ARCHITECTURE.md`, `docs/ML.md`,
  `docs/index.md`, `README.md`, `mkdocs.yml`, `CHANGELOG.md` — the new module recorded.

**No completed module's behaviour changed. No CLI group was added** — Module 024 is
infrastructure consumed by Modules 021 and 023, not an operator-facing capability, and a
`aqrp ml fit` command would be an invitation to run models by hand outside a recorded
study.

## 7. How it was exercised

No test suite was written: Module 024 shipped as a build-only phase by instruction, and
its four tiers are deferred to the platform-wide validation pass.

What stands in for them:

* **71 doctested examples** across the package.
* **A 51-assertion manual smoke check** in thirteen groups: the seven-stage pipeline
  recovering known coefficients; deterministic identities and clock-free fingerprints;
  all seven leakage refusals demonstrated firing on constructed violations; the
  standardiser demonstrably learning the *training* mean rather than the full-sample
  mean; missing-value policies; every model family fitting and restoring; artefact
  round-trip and tamper detection; wrong-column prediction refused; the three fold
  schemes and the absence of K-fold; three budget ceilings; the guard including its own
  ability to fail; explanations carrying their caveats; and cache keys that do not cross
  a dataset version or a configuration. **51/51 passed.**
* **`pytest -m "not performance"`** — 4,908 passed, 5 skipped.

**Three real defects were found by the smoke check and fixed.**

*Resolved hyperparameters did not round-trip.* `LinearRegression.hyperparameters()`
reported a descriptive `penalty` field that its constructor does not accept, so
`ModelSpec.resolved()` produced a specification that could not rebuild its own model. The
same bug in reverse affected the baseline and the tree, whose factories take `task` and
whose `hyperparameters()` omitted it — a classification baseline would have been rebuilt
as a regression one. Fixed by making `hyperparameters()` mean exactly "the constructor
arguments", which is what a round trip requires.

*Perfect separation was not always detected.* The logistic fit only refused when the
coefficient norm passed a divergence threshold, and separable data does not always get
there within the iteration ceiling — it simply stops converging. A non-converged fit
returned as though finished is a model reporting certainty it has not earned. Fixed by
checking the separation itself: if every training observation is predicted correctly to
within `1e-6`, the fit is refused with the remedy named.

*A budget breach was recorded as `FAILED` rather than `REFUSED`.* The enum's own docstring
lists "a budget already exhausted" under `REFUSED`, and the two call for different
responses — a failure is retried, a refusal is re-specified.

A fourth finding was **not** a defect: the smoke fixture's second feature was a linear
function of the first, and the rank-deficiency refusal fired correctly. The fixture was
changed, not the check.

## 8. Deliberately not built

**Any hyperparameter search.** Grid, random, Bayesian, evolutionary, successive halving.
The recording is the hard part, not the searching — Module 021 is large mostly *because*
recording every candidate, including the duplicates and the failures, is where the
difficulty lives. A second, smaller implementation here would either duplicate that or
skip it, and the version that skips it is the one that would get written.

**Model selection or ranking.** `check_no_selection` refuses to be handed more than one
result. Blunt on purpose: it makes the property one somebody has to delete code to
violate.

**Feature selection.** A lasso zero is a consequence of a declared penalty. Reading those
zeros and refitting on the survivors is a second fit conditioned on the first, over a
subset chosen from the same data.

**Threshold tuning.** A classification threshold is a declared hyperparameter. Moving it
until F1 peaks is a one-dimensional search, usually not thought of as one.

**Permutation importance, SHAP, partial dependence.** Each is a second computation over
data, and *which* data is the question — training measures memorisation, held-out reads
the held-out set. Choosing is a research judgement.

**Multiclass logistic regression.** Deferred rather than approximated: a one-vs-rest
wrapper fits several models when asked for one, which makes a fit count in a budget wrong.
The tree already supports multiclass.

**Ensembles.** Bagging, forests, boosting. Each fits many models, needs a seed, and has a
different budget footprint.

**Weighted tree impurity.** Supplying weights the tree would ignore is *refused* rather
than silently accepted.

**The surrogate-model search that ADR-0029 §6 deferred to "the machine-learning layer".**
It is not delivered here and is no longer a criterion of this module. A surrogate proposes
the next configuration from what the last one scored — that is searching, and ADR-0034
forbids this layer to do it. It belongs in Module 021 as a searcher that happens to fit a
model, using this module's contracts. That is a correction to a deferral, recorded here so
the next reader of ADR-0029 does not go looking for it in `aqrp.ml`.

## 9. What Modules 025+ inherit

* **Module 021 (optimisation)** gains its natural client. A caller wanting eight
  configurations tried hands eight specifications to the optimiser, which records all
  eight — one more line than a loop here would have been, and the line that makes the
  trial count exist.
* **Module 023 (orchestration)** can run a modelling stage without an import edge: stages
  dispatch through a name-to-handler registry, so an `aqrp.ml` handler is registered by
  the caller and `aqrp.research` still does not import `aqrp.ml`.
* **Module 025 (knowledge base)** inherits artefacts that carry their own dataset identity
  *and version*, so "was this model fitted before or after the restatement?" is answerable
  from the artefact alone.
* **Module 027 (autonomous agents)** inherits a modelling layer that will fit whatever it
  is handed and decide nothing — which is what makes an agent's choices attributable to
  the agent.
* **Everything above** inherits the rule that makes a fitted number worth quoting: the
  layer that fits the model does not choose which model to fit.

---

# Module 025 — Knowledge Base

**Closed 2026-08-21.** Owns `aqrp.knowledge`. Depends on Modules 022 and 023.
Boundary: [ADR-0035](adr/0035-knowledge-is-stored-and-not-concluded.md).

## 1. What it is

Deterministic, provenance-first storage and retrieval for what a research programme has
learned: observations, results, hypotheses, assumptions, decisions, definitions,
methodology, limitations and citations. It keeps the kinds apart, derives every identity
from content, makes every version immutable, records where each claim came from, holds
contradictions as contradictions, and answers exact, structural, deterministically
ordered queries.

**Module 025 stores knowledge; it does not conclude anything.**

## 2. Why this module is different from the twenty-four before it

It is the first module in the platform that stores a **claim**.

Every module before it stores a *measurement*. A backtest result is what the replay
produced. A performance table is arithmetic over it. A robustness report is a stated
perturbation applied. An experiment record is a payload the caller handed over. None of
them says anything is *true*; each says what happened when a specified thing was run.

"Feature X carries no signal after costs" is different. It is a claim about the world,
made by a person, on evidence, and it can be wrong. That changes the shape of the risk,
and it changes it in a direction none of the twelve boundaries below this one addresses.

The eleven research boundaries beneath it all argue the same thing: *a layer that can
reach upward into research can choose what it evaluates.* That applies here too, and the
architecture contract handles it — `aqrp.knowledge` imports no application package at
all. But it is not the dangerous case.

The dangerous thing a knowledge base does needs **no import**. It concludes something
from the records it already holds, and there are exactly three doors:

1. **Relevance.** The moment retrieval returns "the best matches first", the base decides
   which of the things it holds a researcher sees. Two people ask the same question, get
   the same set in a different order, act on the first three results and reach different
   conclusions — and nothing in any artefact records that an ordering was chosen for
   them. Embeddings and semantic search are the same door with a model behind it: the
   answer now depends on a model version nobody recorded.
2. **Conflict resolution.** The base *will* hold contradictions. Writing a rule to pick a
   side is trivial — prefer the recent, prefer the larger sample, prefer more supporting
   evidence, compute a confidence from the count. Each is defensible somewhere and wrong
   elsewhere, and each, once encoded, is applied silently to every disagreement the base
   ever holds. The reader sees one claim and never learns there were two.
3. **Automatic labels.** A base that could compute a quality label would eventually
   promote a claim to `VERIFIED` because enough evidence accumulated. At that point
   "verified" means "the arithmetic was satisfied", nobody can be asked what they
   checked, and the label — which exists precisely to separate checked from unchecked
   work — means nothing.

All three are worse than ordinary research bias, because they leave no trace. An
over-fitted strategy at least has a suspicious equity curve. A base that quietly ranked,
quietly resolved and quietly promoted produces records that look exactly like records a
careful person wrote.

## 3. What was built

Nineteen modules under `src/aqrp/knowledge/`:

* **errors** — eleven typed failures. `KnowledgeSpecError`, `ProvenanceError`,
  `RelationError`, `ImmutableKnowledgeError`, `QualityLabelError`, `KnowledgeQueryError`,
  `KnowledgeNotFoundError`, `DuplicateKnowledgeError`, `SnapshotError`,
  `KnowledgeStorageError`, `ForbiddenCapabilityError` — separated because the correct
  response to each differs;
* **enums** — thirteen closed vocabularies. `KnowledgeType` (ten members, no `OTHER` and
  no `GENERIC`), `KnowledgeStatus` (five, none of which erases), `KnowledgeQuality` (six
  labels, none computed), `ProvenanceOrigin`, `ProvenanceStage`, `SourceKind`,
  `EvidenceKind`, `RelationKind` (ten, carrying `is_acyclic`, `is_symmetric` and
  `incompatible_with`), `ConflictState` (two, and **no `RESOLVED`**), `ActorKind`,
  `SortField` (nine, and **no `RELEVANCE`**), `SortDirection`, `TextMatch` (four literal
  comparisons);
* **identity** — nine registers, each a digest of what it names, **with no clock in any
  of them**: `ki-` item, `kv-` version, `ks-` source, `kf-` reference, `ke-` evidence,
  `kp-` provenance, `kr-` relation, `kc-` collection, `kn-` snapshot. Plus
  `duplicate_key`, which is content **plus** provenance, and `normalise_label`, which
  collapses whitespace and folds case and does nothing else;
* **serialization** — the canonical-form helpers, written once so the rules are not
  implemented nineteen times;
* **source** — `KnowledgeSource` (inside the platform) and `KnowledgeReference` (outside
  it), kept apart because a source can in principle be resolved and a citation cannot.
  Identifiers are opaque and never parsed;
* **evidence** — `KnowledgeEvidence` with a fingerprint over the payload that was
  actually read, so a reader three years later can ask whether the artefact still says
  what it said. No strength, weight, confidence or threshold anywhere;
* **provenance** — `KnowledgeProvenance` answering the contract's eight questions, with
  four refusals at construction and the ordered source → artefact → observation →
  finding → item chain checked to be non-descending;
* **item** — `KnowledgeItem` (the logical claim) and `KnowledgeVersion` (one immutable
  statement of it), with six successor methods that each produce revision *n+1* and edit
  nothing;
* **relations** — `KnowledgeRelation` and `KnowledgeRelationGraph`, with five refusals
  and deterministic traversal;
* **conflicts** — `KnowledgeConflict` and `detect_conflicts`, symmetric throughout;
* **collection** — `KnowledgeCollection`, immutable by membership so a citation of one
  keeps meaning what it meant;
* **query** — `KnowledgeFilter` (twenty-two fields), `KnowledgeQuery`,
  `KnowledgeResult`, `TextCriterion`, `RelationCriterion`, `apply_order`,
  `latest_by_item`;
* **index** — `KnowledgeIndex`, thirteen inverted maps, returning a **superset** and
  never an answer;
* **cache** — `KnowledgeQueryCache`, bounded, store-owned, keyed on query fingerprint
  plus content stamp plus schema and engine versions;
* **store** — the `KnowledgeStore` Protocol plus `InMemoryKnowledgeStore` and
  `FilesystemKnowledgeStore`, the latter delegating every rule to the former so the two
  cannot drift;
* **snapshot** — `KnowledgeSnapshot` with two digests, one logical and clock-free, one
  byte-level;
* **document** — the file-level import/export surface over the snapshot format, refusing
  an unknown key;
* **guard** — fifteen forbidden capabilities, forty-one forbidden name fragments and four
  checks wired into the write, content, query and import paths;
* **__init__** — 89 exported names.

## 4. The decisions worth recording

**A version is immutable, so a status change is a new version.** `retract`, `archive`,
`supersede`, `activate` and `relabel` each produce revision *n+1* carrying the **same
content fingerprint** as the version they follow. That is the honest encoding: retracting
a claim does not change what the claim said, it changes whether anybody stands behind it.
A reader three years later sees both facts, separately, with the author of each. The
alternative — a mutable status field — would have made the module's central promise a
convention.

**Tags and categories are in the version identity, departing from Module 022.** That
module's rule is that a digest never covers a tag, because adding a label to an experiment
must not create a second experiment. The reasoning does not carry over: there, tags
annotate a study that exists independently of them; here the version *is* the record and
it is immutable, so the only alternative would be a store that edits a stored version in
place when somebody re-files it. Re-tagging produces revision *n+1* with an identical
`content_fingerprint`, and still groups with its predecessor under `duplicate_key`.

**A half-populated `UNKNOWN` provenance is refused.** `UNKNOWN` is a legitimate and often
correct answer, and it must mean *this is not known*. One carrying sources, artefacts or
half a chain is a guess wearing the label for absence, and it is worse than either honest
alternative because it reads as though somebody checked.

**Symmetric relations hash their endpoints sorted.** Recording a disagreement from both
sides is the normal thing for two researchers to do. Without this the base would report
twice as many contradictions as it holds, and every count downstream would be wrong.

**`ConflictState` has no `RESOLVED`.** A conflict is `OPEN` while both sides are `ACTIVE`
and `DORMANT` once somebody retracted, superseded or archived one — both structural facts
about the graph. "Resolved" is a judgement about which side was right, and an opinion
recorded by the archive is one nobody can attribute.

**Nothing counts evidence.** There is deliberately no method returning how many pieces of
evidence support each side. A caller handed two numbers compares them, and a comparison of
evidence counts is a verdict reached by arithmetic nobody chose.

**Detection is enumeration, not inference.** `detect_conflicts` materialises the
`contradicts` edges somebody recorded. It does not read two pieces of content and decide
they disagree, because that means deciding what they mean.

**The index returns a superset, never an answer.** A query answered with the index and one
answered by scanning return identical results in identical order. An index that could
decide would be a second implementation of matching, and the two would eventually disagree
about a record nobody was looking at.

**The snapshot carries two digests.** The logical one is over identifiers, all of which
are content-derived and clock-free, so the same state fingerprints identically after a
restore. The byte-level one is over the full documents including timestamps, because the
logical one deliberately ignores metadata and a document whose `created_at` was edited
afterwards would otherwise pass. Identity and integrity are different properties.

**The export format *is* the snapshot format.** Two serialisations of one thing drift, and
the second is always the one forgotten when a field is added.

## 5. The research boundary gained a thirteenth sibling

`knowledge-stores-and-does-not-conclude`, declared in `architecture.yaml`, citing
[ADR-0035](adr/0035-knowledge-is-stored-and-not-concluded.md), with
`forbid_later_modules: true` and a `must_not_import` list naming **every** application
package. `aqrp.knowledge` imports `aqrp.core` and `aqrp.utils` and nothing else from the
platform.

It is the widest boundary in the platform and the one whose real subject the import
checker cannot see. Forbidding the application layer stops the base *running* research; it
does nothing about the base *concluding*, which needs no import. That half lives in
`aqrp.knowledge.guard` and runs at four moments: `check_quality_label` on every write,
`check_content_is_data` on every version, `check_ordering_is_declared` on every query, and
`verify_no_search_surface` on demand across the package's own public names.

## 6. What changed outside the new package

* `architecture.yaml` — Module 025 set to `complete`; the thirteenth boundary added; a
  comment recording that the declared dependency on 022 and 023 is realised through
  identifiers rather than imports.
* `tests/architecture/test_contract.py` — the completed-module prefix assertion extended
  from `[1..24]` to `[1..25]`. **The only pre-existing test changed.**
* `src/aqrp/knowledge/__init__.py` — the placeholder docstring replaced. It said "Module
  024", which predated the ADR-0032 swap.
* Documentation: `docs/KNOWLEDGE.md` (new), `docs/adr/0035-...` (new), `ROADMAP.md`,
  `PROJECT_STATUS.md`, `ARCHITECTURE.md`, `CHANGELOG.md`, `README.md`, `docs/index.md`,
  `mkdocs.yml`.

No source file of Modules 001–024 was modified.

## 7. How it was exercised

Module 025 shipped as a **build-only** phase. What was actually run:

| Check | Result |
|---|---|
| `ruff format --check .` | 689 files already formatted |
| `ruff check .` | All checks passed |
| `mypy` (strict) | No issues in 547 source files |
| `python scripts/check_architecture.py` | 547 modules, 3,002 internal imports, **0 violations** |
| `pytest tests/architecture` | 259 passed |
| `pytest --doctest-modules src/aqrp/knowledge` | 69 passed |
| `pytest -m "not performance"` | **4,926 passed**, 5 skipped, 153 deselected |
| Manual smoke check | **106/106 assertions passed** across 18 groups |

The manual smoke check covered: content-derived and clock-free identity (a statement
built twice 10 ms apart yields one `version_id` with two `created_at` values); a changed
`dataset_version` producing a different version with an unchanged content fingerprint;
the five provenance refusals; immutable versioning with a retraction preserving content
and the original still readable; draft-only removal; the relation refusals including a
refused cycle and a refused `supports`-beside-`contradicts`; symmetric edges recorded
once; conflict detection with `OPEN` and `DORMANT` states; evidence fingerprints
detecting a changed artefact and never claiming a match when absent; query repeatability;
**index and full scan returning identical lists in identical order**; a descending sort
being the exact reverse of the ascending one; window counts; literal text matching;
provenance and relation filters; duplicate grouping with nothing merged and near-matches
kept apart; unattributed `VERIFIED` refused and attributed `VERIFIED` accepted; callable
and object content refused; snapshot capture, restore and re-capture producing an
identical fingerprint and identifier; a tampered digest refused; round-trip over all
eight record types; byte-stable export; an unknown document key refused; the filesystem
store matching the in-memory one and surviving a reopen; cache bounding and stamp keying;
and the guard failing on ten forbidden names.

**Build verification is NOT equivalent to full behavioural proof.** The unit, integration,
adversarial and performance tiers for this package are **deferred** to the platform-wide
validation pass, exactly as for Modules 017–024.

## 8. Deliberately not built

**Semantic search, embeddings, vector storage, similarity, learned relevance.** Forbidden
by name. Each turns "what does the base hold about X?" into a judgement about what X
*means*, made by a model nobody recorded, whose answer changes when the model changes.

**Relevance ranking of any kind, including by recency.** Recency is a research judgement
dressed as a default: a 2019 finding on 40,000 bars is frequently better evidence than a
2025 finding on 800. A caller who wants recency asks for `SortField.CREATED_AT`, and then
the ordering is in the query and visible in the record.

**A confidence or truth score.** The most tempting of the three doors. It would produce a
number that looks objective, is trivially gamed by recording the same run twice, and would
be quoted in reports as though somebody had assessed it.

**Automatic duplicate merging.** `duplicate_key` groups; nothing merges. Merging would
discard one of two sets of source references, and two independent observations of one
phenomenon are worth more than one observation asserted twice.

**Automatic tagging and summarisation.** Both write into a record on the author's behalf,
and a tag or summary nobody wrote is indistinguishable afterwards from one somebody did.

**Stemming, tokenising and synonym expansion in text search.** The first step onto the
ranking road.

**A CLI surface.** Module 024 shipped without one and so does this. A knowledge base is
written to by the layers above it, and a command surface invented before Modules 026 and
027 exist would be a guess at what they need.

**Validation that a referenced identifier exists.** The boundary forbids the imports it
would take. This is a real limitation, stated in `docs/KNOWLEDGE.md` §15, and the right
trade: a dangling reference is visible to anyone who looks, whereas a research layer
reachable from the archive is not.

## 9. What Modules 026+ inherit

* **Module 026 (long-term memory)** inherits the write path — `revise`, `retract`,
  `KnowledgeProvenance` with `DERIVED` — so consolidating a memory into knowledge is a
  call rather than a second mechanism. It also inherits a gap it must fill itself: its
  criterion says retrieval is "relevance-ranked", and Module 025 supplies neither the
  ranking nor a place to put one. That is deliberate. A relevance function belongs where
  it can be named, versioned and recorded, not inside the store where it would silently
  reorder every reader's view.
* **Module 027 (autonomous agents)** inherits a base that records what an agent asserted,
  with the agent named as author, and that will never quietly upgrade an agent's
  unverified claim into a verified one. An agent's conclusions stay attributable to the
  agent.
* **Module 028 (reporting)** inherits `KnowledgeCollection`, whose membership is in its
  identity, so a report citing one cites a set of statements that cannot change
  afterwards.
* **Everything above** inherits the rule that makes a stored claim worth citing: the layer
  that holds the evidence does not decide what it shows.

---

# Module 026 — Memory Engine

**Closed 2026-08-22.** Owns `aqrp.memory`. Depends on Module 025.
Boundary: [ADR-0036](adr/0036-memory-remembers-and-does-not-decide.md).

## 1. What it is

A persistent, provenance-aware layer for what a research programme has *been through*:
what is being worked on now, what happened during a run, what was learned, what was
decided, what failed, what worked, what is still unresolved, and what the system's own
state was. It keeps eleven memory types apart from five groundings, derives every identity
from content, makes every recording immutable, bounds working memory, expires from a
supplied state, consolidates by five explicit operations, keeps an append-only ledger, and
answers exact, structural, deterministically ordered retrieval.

**Module 026 remembers and recalls; it does not decide anything.**

## 2. Why this module is different from the twenty-five before it

Module 025 was the first module that stored a **claim**. This is the first module that
sits between the research layers and something that will *act* on what it holds.

Module 027 is autonomous agents. An agent asks "what do we already know, what have we
already tried, what did we decide?" and acts on the answer. That makes this the most
dangerous storage module in the platform, and for a reason that has nothing to do with
what it can import: **a memory engine is the natural home for exactly the machinery a
research platform must not have.**

Five doors, all of which open by themselves if nobody nails them shut:

1. **Relevance.** The obvious design for a memory layer feeding an agent is "return the
   most relevant memories" — semantic search, embeddings, a learned scorer. Every version
   of it means the engine decides what the agent sees. Two agents asking the same question
   get different sets; the answer changes when the model is retrained; and nothing in any
   artefact records that a selection was made. **The roadmap's own planned criterion asked
   for this**, and §15 of the module contract withdraws it in as many words.
2. **Deciding what to remember.** A bounded working set has to drop things. The moment the
   rule for *which* is anything but a declared priority and a declared ordinal, the engine
   is choosing what a programme may recall — and the memories it drops are, by
   construction, the ones nobody notices are missing.
3. **Inference laundering.** An inference and an observation can have identical content.
   "The split leaked labels" is a different record depending on whether somebody read the
   fold report or guessed. A store that let the grounding be edited, defaulted or upgraded
   would quietly convert guesses into observations.
4. **Automatic conclusions.** An episode is a sequence of events with an obvious
   temptation attached: read the events, write the lesson. A generated lesson is
   indistinguishable in an archive from a written one, and it will be cited as though a
   person stood behind it.
5. **Reading a success as a result.** One step from "these are the things that work" to a
   ranking, and one more to a strategy.

## 3. What was built

Twenty-seven modules under `src/aqrp/memory/`, 15,290 lines:

* **errors** — fifteen typed failures. The base class is `MemoryEngineError` rather than
  `MemoryError`, because that name is a builtin the interpreter raises when it runs out of
  RAM and shadowing it would let one `except` clause catch both an exhausted heap and a
  record with a blank label;
* **enums** — sixteen closed vocabularies, and the mapping of §2's eleven names onto two of
  them is stated in the module docstring because it is the first thing to check the module
  against its contract;
* **identity** — thirteen registers, each a digest of what it names, **with no clock, no
  random token, no process id and no hostname in any of them**, and the schema version
  folded into every one;
* **serialization** — the canonical-form helpers plus `check_known_keys`, the unknown-key
  refusal §23 requires;
* **scope** — the ordered path, checked broad-to-narrow, with global as the empty path;
* **source** — `MemorySource` and `MemoryReference`, kept apart because "where did this
  come from?" and "what does this point at?" are different questions;
* **provenance** — four refusals at construction;
* **retention** — six kinds, `RetentionState`, `RetentionDecision`, `eviction_key`,
  `plan_bounded_expiry`;
* **records** — the five structured records §§11–13 require;
* **item** — `MemoryItem` and `MemoryVersion`, eleven successor methods;
* **episode** — `MemoryEpisode` and `EpisodeEvent`;
* **ledger** — `MemoryLedger` and `MemoryEvent`, append-only;
* **query** — `MemoryFilter` (twenty-five fields), `MemoryQuery`, `MemoryResult`,
  `TextCriterion`, `ReferenceCriterion`, `apply_order`, `latest_by_item`;
* **index** — thirteen inverted maps returning a superset;
* **cache** — bounded, store-owned, five-part key;
* **policy** — `MemoryPolicy`, fingerprinted into the cache key and the snapshot;
* **working** — `WorkingMemory`, bounded, returning everything it evicts;
* **consolidation** — `MemoryConsolidator` and `ConsolidationOutcome`;
* **conflicts** — `MemoryConflict` and `collect_conflicts`;
* **retrieval** — `MemoryRetrieval`, one named method per dimension;
* **context** — `MemoryContext`, `ExcludedMemory`, `assemble_context`;
* **snapshot** — `MemorySnapshot` with two digests;
* **document** — the file-level surface over the snapshot format;
* **store** — the Protocol plus `InProcessMemoryStore` and `FilesystemMemoryStore`;
* **knowledge_link** — `KnowledgeRef`, `knowledge_source`, `promote_to_knowledge`. **The
  only module in the package that imports `aqrp.knowledge`**;
* **guard** — nineteen forbidden capabilities, forty-nine name fragments, one permitted
  name, five checks;
* **`__init__`** — 123 exported names.

## 4. The decisions worth recording

**Grounding is in the version identity.** `OBSERVED` and `INFERRED` content can be word for
word identical, so the grounding is the only thing separating an observation from a
conclusion somebody drew. Putting it in the identity means changing it cannot be an edit:
it is a new version, produced by a method called `reground` that requires a reason, and
`check_grounding` — called by the store on every write — refuses `OBSERVED` unless the
record names an author **and** a source. §2 says never silently turn an inference into an
observation; there is no code path that could.

**Global is the empty path, not a keyword.** A `GLOBAL` scope segment is refused because
there is nothing for it to name. So "is this memory global?" has exactly one answer, and
§5's guarantee is checkable rather than conventional.

**Scope widening is asked for by name.** A retrieval matches the exact scope unless the
caller passes `include_ancestors` or `include_descendants`, both of which appear in the
query fingerprint and in an assembled context's recorded selection policy. A lookup that
walked upward on its own would violate §5 on every query, invisibly, forever — and it is
the single most plausible way this module could have failed by accident.

**The declared sequence is in the version identity, and the clock is not.** `sequence` is a
counter the *caller* maintains — §8's "explicit recency". Two recordings of the same content
at two points in a session are two recordings, and a store that collapsed them would lose
the fact that the same observation was made twice. A caller who keeps no counter leaves it
at zero and gets identical identifiers, which is §6's promise intact.

**An episode's identity excludes its events, departing from Module 025's collections.**
There, membership-in-identity is what lets a report cite "the collection as it stood".
Here it would be fatal: memories recorded at the start of a run carry the `episode_id`, and
if appending changed the identifier they would point at an episode that no longer existed
by the end. Membership is fingerprinted separately by `event_digest`.

**References live on the version, not in a separate graph.** One mechanism rather than two
registers, and it buys a property a graph cannot have: a captured version can never be
separated from what it says about other memories. The cost — a dangling memory reference is
*reported* rather than refused at write time — is stated in `docs/MEMORY.md`, and the reason
is that a recorder streaming an episode writes memories that reference each other in
whatever order the run produced them.

**Expiry never reads a clock.** `RetentionState` carries the moment, the ended sessions,
the ended runs and the bounded plan, all supplied. A sweep replayed against the same state
expires exactly the same memories on any machine in any year. A sweep that called
`datetime.now()` for itself would give a different answer on every replay, and the
difference would be invisible: the expired set would simply be larger.

**One eviction rule, used twice.** `(priority.rank, sequence, version_id)` governs both
working memory and the bounded retention kinds. Two rules would eventually disagree about
one memory, and the disagreement would surface as a memory that expired in one place and
not the other.

**Nothing is dropped silently.** Every working-memory operation that removes a memory
returns it as an expired version carrying the reason. A bounded set that discarded its
overflow would be the one place in the module where "nothing disappears" stopped being
true — and it is the place where it would matter most.

**A recall is a ledger event, and its position is in its identity.** §16 exists so nothing
influences a later decision invisibly. Recalling the same memory twice happened twice, and
a ledger that collapsed the two would under-report how often a memory influenced a
decision.

**A context records what it excluded, with reasons from a closed vocabulary.** Seven
reasons, every one structural, and **none of them "not relevant enough"**. The limit
exclusion is a count rather than a list: the query never returned those memories, and
asking again would be a second question — but a context of ten drawn from forty is a
different object from one drawn from ten, and a reader must be able to tell.

**`ConflictState` has a third member and it is a record, not a verdict.** §19 asks for a
resolution status and forbids this module reaching one. `RESOLVED_ELSEWHERE` is refused
unless it names who resolved it and against what, so what is stored is somebody else's
judgement rather than this module's.

**Stated confidence is text.** §3 requires confidence metadata where explicitly supplied.
A float would invite an average, then a comparison, then a threshold — and a threshold is
a decision. "high, but one run only" can be read by a person and cannot be arithmetic'd by
anybody. It is the one name permitted past the guard's fragment list.

**Promotion into knowledge requires an author for a witnessed label.** Falling back to the
memory's own author would attribute a *verification* to whoever happened to write the
working note. Found by the smoke check and fixed before close.

## 5. The research boundary gained a fourteenth sibling

`memory-remembers-and-does-not-decide`, declared in `architecture.yaml`, citing
[ADR-0036](adr/0036-memory-remembers-and-does-not-decide.md), with
`forbid_later_modules: true` and a `must_not_import` list naming every application package
**except `knowledge`**.

That exception is the first application-to-application import edge in the platform and it
is deliberate: §20 says to use Module 025 for durable references and §9 says not to build a
second knowledge store, and both are satisfied by calling it. The edge is confined to
`aqrp.memory.knowledge_link` — one module — so the whole dependency is auditable by reading
one file, and it runs one way: Module 025's own boundary forbids it `memory`.

The half the import checker cannot see is enforced by `aqrp.memory.guard`, at five moments:
`check_grounding` on every write, `check_classification_is_declared` on every import,
`check_content_is_data` on every version, `check_ordering_is_declared` on every query, and
`verify_no_inference_surface` on demand across the package's own public names.

## 6. What changed outside the new package

* `architecture.yaml` — Module 026 renamed and set to `complete`; the fourteenth boundary
  added; a comment recording that the dependency on Module 025 is a real, confined import
  edge.
* `tests/architecture/test_contract.py` — the completed-module prefix assertion extended
  from `[1..25]` to `[1..26]`. **The only pre-existing test changed.**
* `src/aqrp/memory/__init__.py` — the placeholder docstring replaced. It described a
  package with relevance ranking and consolidation-by-summary, and it was numbered
  "Module 025", which predated the ADR-0032 swap.
* Documentation: `docs/MEMORY.md` (new), `docs/adr/0036-...` (new), `ROADMAP.md`,
  `PROJECT_STATUS.md`, `ARCHITECTURE.md`, `CHANGELOG.md`, `README.md`, `docs/index.md`,
  `mkdocs.yml`.

No source file of Modules 001–025 was modified.

## 7. How it was exercised

Module 026 shipped as a **build-only** phase. What was actually run:

| Check | Result |
|---|---|
| `ruff format` | all files formatted |
| `ruff check src/aqrp/memory` | All checks passed |
| `mypy` (strict) | No issues in 27 source files |
| `python scripts/check_architecture.py` | 573 modules, 3,164 internal imports, **0 violations** |
| `pytest tests/architecture` | 259 passed |
| `pytest --doctest-modules src/aqrp/memory` | **174 passed** |
| `pytest -m "not performance"` | **4,952 passed**, 5 skipped, 153 deselected |
| Manual smoke check | **169/169 assertions passed** across 21 groups |

The manual smoke check covered: content-derived and clock-free identity, with a recording
built twice 10 ms apart yielding one `version_id` and two `created_at` values; grounding,
retention and sequence each proven to be *in* the identity; scope paths refused when they
run backwards, when a segment names nothing, and when two segments share a rung; exact
scope matching, with ancestors and descendants reached only when asked; an unwitnessed
`OBSERVED` refused and `reground` preserving the content fingerprint; the four provenance
refusals; retraction preserving content with the original untouched; promote and demote
refusing to do each other's job; deterministic expiry with the same state producing the
same expired set in two stores, and the expired original still readable; working-memory
eviction by priority with a deterministic tie-break, everything evicted returned, and
`clear` returning rather than dropping; episode ordering by declared ordinal rather than
insertion, identity surviving appends, `event_digest` changing, and a second close refused;
the five structured records with their required fields, including a success record carrying
the contract's own warning; merge refused on a near-match and on a single member,
promotion refused with no content, derivation refused with no sources, and archival refused
on a live memory; ledger contiguity, two identical recalls recorded as two events, no
removal method, and a round trip preserving the fingerprint; retrieval repeatability, a
descending sort as the exact reverse, window counts, `tags_any` against `tags_all`, a
free-form ordering refused, and **index and full scan returning identical lists**; context
assembly with a retracted memory excluded by reason, a limit recorded as a count, and a
recall on the ledger; conflicts enumerated from recorded edges only, one disagreement
recorded from both sides counted once, and both sides rendered identically; snapshot
capture, restore and re-capture producing an identical fingerprint and identifier, with a
tampered digest refused; byte-stable export, a full round trip, and an unknown document key
refused; a filesystem store reopened on the same directory with versions, episodes, ledger
position and state fingerprint all identical; draft-only removal with a referenced draft
refused; the knowledge seam, with an unattributed `VERIFIED` refused; the guard walking
1,833 names and failing on all ten probes while passing the one permitted name; callable
and object content refused; and the cache stamp moving on both a write and a policy change.

**Build verification is not equivalent to full behavioural proof.** Module 026's test tiers
are deferred to the platform-wide validation pass, as Modules 017–025 were.

## 8. Known limitations

Recorded in full in [MEMORY.md](MEMORY.md) §20. The ones worth repeating here:

* **Referenced identifiers cannot be validated.** The boundary forbids the imports that
  would let it, and a source naming `xp-nonexistent` is stored.
* **Dangling memory references are reported, not refused.** `dangling_references()` lists
  them; refusing at write time would make the store unusable for a streaming recorder.
* **There is no relevance, and callers who want one must build it above.** That is the
  point, not a gap.
* **The ledger grows without bound.** No compaction, deliberately.
* **An episode value is replaced rather than versioned.** Its events are immutable and the
  ledger records every memory written during it, so nothing about what happened is lost.
* **The filesystem store loads everything into memory** and rewrites the ledger directory
  on every write.
* **No CLI.**

## 9. What Modules 027+ inherit

* **Module 027 (autonomous agents)** inherits the thing it actually needs:
  `assemble_context`, which returns a recorded view of memory — inclusions, exclusions with
  reasons, the selection policy and the store's fingerprint — and writes a `RECALLED` event
  per included memory. An agent whose reasoning rests on an assembled context can be
  audited; one that queried the store directly cannot. It also inherits a gap it must fill
  itself, and the same gap Module 025 handed to this module: **there is no relevance
  function**. That is deliberate, and the argument is one turn stronger here than there — a
  relevance function belongs where it can be named, versioned and recorded in the run
  manifest, which is the agent layer, not the layer it reads from.
* **Module 027 also inherits `ActorKind.AGENT`**, so an agent's memories are attributable to
  the agent by name, and `MemoryGrounding.INFERRED`, which is what an agent's conclusions
  are and what they stay: claiming `OBSERVED` needs a witness, and the guard asks for one.
* **Module 028 (reporting)** inherits `MemoryContext`, whose identity covers what was
  included *and* excluded, so a report citing one cites a view that cannot change
  afterwards.
* **Everything above** inherits the rule that makes a recalled memory worth acting on: the
  layer that holds the record does not decide what a reader sees.

---

# Module 026 — Memory Engine, ADR-0037 extension

**Closed 2026-08-24.** Extends `aqrp.memory` in place. Depends on nothing new.
Recorded in
[ADR-0037](adr/0037-the-memory-engine-vocabulary-is-extended-not-replaced.md).

## 1. What this was

A revised memory-engine contract arrived on 2026-08-24, headed **"Module 027 — Memory
Engine"**. It is recognisably the same contract Module 026 was built against — the same
prohibitions, the same insistence on provenance, immutability, deterministic recall and
explicit retention — renumbered, with a handful of clauses the delivered module did not
fully satisfy.

**It was not built as Module 027.** In this platform Module 027 is *Autonomous Research
Agents*, and the revision itself forbids the memory engine an agent loop (rev. §3, rev.
§25). Renumbering a completed module was rejected — no completed module in this platform
has ever been renumbered, and the rule is why a reference written in 2026 still resolves in
2029. Building a second memory package was rejected on the revision's own terms: rev. §1
forbids duplicating identity, provenance and serialisation primitives, and a second memory
package would do all three at once while doubling every refusal the guard enforces.

So the revision was implemented as an **extension of Module 026**. The argument in full is
in ADR-0037.

## 2. The audit that came first

Before anything was written, the delivered module was checked clause by clause against the
revision. Eight gaps were real:

| Revised clause | Before | Gap |
|---|---|---|
| rev. §4 — contract names | 13 of 17 | `MemoryIdentity`, `MemoryLink`, `MemoryRecall`, `MemoryAnnotation` |
| rev. §4 — memory types | 6 of 11 | `EXPERIENCE`, `OBSERVATION`, `HYPOTHESIS`, `REJECTION`, `LIMITATION` |
| rev. §6 — experience | absent | no record for what was tried and how it came out |
| rev. §7 — failure fields | 7 of 15 | kind, triggers, component, artifact, severity, resolved, resolution, recurrence |
| rev. §9 — rejection | absent | no record, no kind vocabulary |
| rev. §13 — relationships | 3 of 10 roles | five roles, acyclicity, duplicate-conflict checking |
| rev. §29 — forbidden names | 49 fragments | `optimal`, `profitab`, `recommend`, `winner` |
| rev. §15 — retention states | 4 of 4 | *none — already satisfied* |

Everything else the revision requires was already delivered and was left alone:
deterministic clock-free identity, immutable versioning, provenance, deterministic recall
with explicit ordering, retention states, snapshots, canonical JSON, the
backend-independent store, knowledge and research integration through opaque identifiers,
and the machine-enforced boundary.

## 3. What was added

* **`src/aqrp/memory/relations.py`** — new. `MemoryLink`, `INCOMPATIBLE_ROLE_PAIRS`,
  `collect_link_conflicts`, `check_no_conflicting_links`, `check_links_acyclic`, and a
  deterministic `_find_cycle` that walks nodes and successors in sorted order so the same
  graph always reports the same cycle.
* **`enums.py`** — five `MemoryType` members (eleven → sixteen); five `ReferenceRole`
  members plus `CONFIRMS` as an **alias of `SUPPORTS`**; `ReferenceRole.is_acyclic`;
  `RejectionKind`.
* **`records.py`** — eight fields on `FailureRecord`, all defaulted; `RejectionRecord`;
  `ExperienceRecord`.
* **`identity.py`** — `LINK_ID_PREFIX` (`mn-`), `RECALL_ID_PREFIX` (`mr-`),
  `link_identity`, `recall_identity`, `MemoryIdentity`.
* **`item.py`** — `MemoryAnnotation`, with `MemoryVersion.annotation_fingerprint`
  delegating to it so the digest has one definition.
* **`retrieval.py`** — `MemoryRecall`, with `MemoryRecall.of(result)`.
* **`errors.py`** — `MemoryRelationError`.
* **`guard.py`** — four fragments: `optimal`, `profitab`, `recommend`, `winner`.

## 4. The decisions worth recording

**`CONFIRMS` is an alias, not a sixteenth role.** The revision names `confirms`; the
vocabulary already had `SUPPORTS`, meaning the same thing. Two members meaning "bears out"
would put two names on one relation, and a store holding both would answer "what confirms
this?" differently depending on which name the author picked.
`ReferenceRole.CONFIRMS is ReferenceRole.SUPPORTS`.

**`recurrence_count` is supplied and never maintained.** Nothing increments it and nothing
scans the store for repeats. This was the closest call in the whole extension, because
`duplicate_key` already exists and auto-maintaining the count would be genuinely useful —
and it is the counting half of "repeated failures become rules", which rev. §7 forbids
whole.

**`failure_kind` and `stated_severity` are free text.** A closed severity list is ordered, an
ordered severity is sortable, and a sorted list of failures is a ranking. A closed
`failure_kind` list would need an `OTHER` that swallowed the interesting ones.

**`ExperienceRecord` has no `conclusion` key**, and no method that would fill one. That
absence is the class's reason for existing.

**No relevance field was added**, though rev. §12 permits a caller-supplied one.
`relevance` is a forbidden fragment in this package and ADR-0036 withdrew relevance
ranking; the argument there was that an agent acting on a silently-ordered view of memory
produces reasoning that looks sound and rests on a selection nobody recorded. That argument
did not weaken.

**`MEMORY_ENGINE_VERSION` and `MEMORY_SCHEMA_VERSION` were deliberately not bumped.** They
are bumped when a change could alter the identifier an unchanged input derives. Adding enum
members, adding registers and adding defaulted record fields does none of that. Bumping
them would have invalidated every existing snapshot for nothing.

## 5. Verification performed

`ruff format --check .` (720 files), `ruff check .`, `mypy --strict` (574 source files),
`python scripts/check_architecture.py` (574 modules, 3,170 internal imports, 0 violations),
`pytest tests/architecture` (259 passed, unchanged), `pytest --doctest-modules
src/aqrp/memory` (187 passed, up from 174), `pytest tests/unit/test_doctests.py
tests/architecture` (773 passed), and `pytest -m "not performance"` (**4,953 passed**, 5
skipped, 153 deselected).

**No existing test was modified.** The architecture boundary needed no edit either:
`relations.py` imports nothing outside the package, so the fourteenth boundary and its
completed-module prefix assertion both stand as they were.

Behaviour checked by hand: a symmetric role recorded from both directions yielding one
`mn-` identifier while a directional role yields two; a self-relation under an acyclic role
refused and one under `RELATES_TO` allowed; an incompatible pair refused with both edges
named; a three-node derivation cycle refused with a deterministic cycle path and **nothing
dropped or reordered**; `resolved` without a resolution reference refused; a negative
recurrence count refused; a blank rejection reason and a blank experience outcome refused;
`ExperienceRecord.to_content()` carrying no `conclusion` key; the guard passing 1,981 names
against 53 fragments and failing on `best_strategy`, `best_model`, `profitable`,
`optimal_config`, `winner` and `recommended`; and all seventeen rev. §4 contract names plus
all eleven rev. §4 memory types present on `aqrp.memory`.

**Module 026's dedicated tests remain deferred**, as rev. §27 instructs in as many words.
**Build verification is not equivalent to full behavioural proof.**

## 6. Known limitations added by this extension

* **Relationship checking is caller-invoked, not a store invariant.**
  `check_links_acyclic` and `check_no_conflicting_links` are functions a caller runs over a
  set of links. The store does not hold a link register and does not run them on write.
  That is the smaller change and the honest one for a build-only phase; wiring them into
  the write path would change the store's behaviour for every existing caller and belongs
  with the test tier that could prove it safe.
* **`MemoryLink` is not yet a queryable dimension.** `ReferenceCriterion` still matches on
  the reference records a version carries, not on `MemoryLink` values. The two vocabularies
  agree — `MemoryLink.role` *is* a `ReferenceRole` — but a link is not currently something
  `MemoryRetrieval.related_to` can find.
* **`MemoryRecall` is not written to the ledger.** The ledger already records a `RECALLED`
  event per memory returned by `MemoryRetrieval.recall`; `MemoryRecall` is the citable
  value object for the act as a whole, and nothing yet persists one. A caller that wants it
  stored records it as a `MemoryType.CONTEXT` memory.
* **`MemoryIdentity` is not threaded through the existing records.** `MemoryVersion` still
  carries `item_id`, `version_id` and `revision` as separate fields, which is what its
  identity digest covers. `MemoryIdentity` is the value object for boundaries; converting
  the internals to it would change no behaviour and touch every module.
* **Five new memory types have no structured record.** `OBSERVATION`, `HYPOTHESIS` and
  `LIMITATION` are types a caller uses with a plain content mapping. Only `EXPERIENCE` and
  `REJECTION` got records, because only those two have a clause naming the fields they owe.

---

# Module 027 — Autonomous Research Agents

**Closed 2026-08-24.** Owns `aqrp.agents`. Depends on Modules 023, 025 and 026.
Boundary: [ADR-0038](adr/0038-an-agent-proposes-and-cannot-lower-the-bar.md).

## 1. What it is

The loop that makes the platform autonomous: propose a hypothesis from a declared
space, design a study that honours a charter, run it through Module 023, interpret the
result against a criterion fixed before the run, record what happened, and choose what
to ask next.

**Module 027 proposes research; it cannot lower the bar it was given.**

## 2. Why this module is different from the twenty-six before it

Every boundary from ADR-0020 onward says the same thing — *this layer does the thing it
is named for, and does not decide*. Twenty-six modules of not deciding exist because
something eventually has to decide, and the platform's bet is that the deciding happens
in exactly one place where it can be named and audited. **This is that place.**

The danger is not that it imports too much. An autonomous research loop is, by
construction, indistinguishable from a p-hacking machine unless a specific set of
things is made impossible.

## 3. Six doors, and where each is nailed shut

| # | Door | Mechanism | Refuses with |
|---|---|---|---|
| 1 | Lowering the bar | frozen `AgentCharter` with no weakening method; `check_plan_honours_charter` on every design | `BarLoweredError` |
| 2 | Hidden search | append-only `ProposalLedger`; `counts_as_trial` unconditionally true; `check_trial_count_reported` before any write | `HiddenSearchError` |
| 3 | Retrying until significant | charter's `max_attempts_per_hypothesis`, counted at **submission** | recorded as `TerminationReason` |
| 4 | Post-hoc rewriting | `ah-` fingerprint taken before the run, metric inside it | `HypothesisError` |
| 5 | Unattributable conclusions | no path to `OBSERVED`; charter-gated `EvidenceStrength` | `ForbiddenCapabilityError` |
| 6 | Abandoning a study after seeing it | `abandon_cycle` permitted only before submission | `AgentStateError` |

**Every check refuses; none repairs.** An agent that submitted a weak plan and had it
silently strengthened produces a record showing it asked for the strong one. The weak
request is evidence, and repairing it destroys the evidence while leaving an audit trail
that says the opposite of what happened.

### Door 6 was found during the build, not designed in

The five in ADR-0038 were visible from the roadmap. The sixth surfaced while wiring
`run_cycle`: after the charter refuses a design, the cycle has to return to `PROPOSE`,
which needs an escape from mid-cycle — and the first version had no restriction on it.
An unrestricted escape is a wide door: **abandon after seeing the result and the loop
reports only its favourable studies.** Every run honest, every record real, and the
unfavourable ones simply missing.

`abandon_cycle` is now permitted only from `PROPOSE` or `DESIGN`, and refuses from
`RUN`, `INTERPRET` and `RECORD`. It is recorded here because it is the clearest example
in the whole build of why this module needed a boundary rather than a convention: the
bug was a `AgentStateError` in a smoke check, and the fix was a rule.

## 4. The boundary is the design

Three application packages permitted — `research`, `knowledge`, `memory` — and every
other one denied, along with Module 028+.

The agent cannot run a backtest, call the optimiser, fit a model or touch a dataset,
**because everything it does must survive being written down as a `ResearchPlan`
first**. It therefore inherits Module 023's seven-dimension budget, stage DAG, seed
policy, checkpointing, cancellation and lineage for free. The audit trail is not
something this module adds; it is something this module cannot avoid.

`ml` is denied for the same reason Module 023 denies it, and the reason is stronger
here: a hypothesis selected by a model nobody recorded is indistinguishable in every
artefact from one a researcher proposed.

## 5. What shipped

Thirteen modules, 5,227 lines, 68 exported names.

* **`charter.py`** — `AgentCharter`, `ValidationRequirement`, `SuccessCriterion`. One-way
  `strengthened()`; four comparisons, none of which compares two studies.
* **`hypothesis.py`** — `Hypothesis`, `HypothesisSpace`. Sorted-axis enumeration, size
  known up front, no scoring or sampling.
* **`proposal.py`** — `Proposal`, `ProposalLedger`. Append-only; discards counted;
  discards and blocks must record a reason.
* **`session.py`** — `AgentSession`. Two state machines, `abandon_cycle`, and a summary
  reporting the trial count *and* the refusal count.
* **`guard.py`** — six checks plus `verify_no_inference_surface`, 45 fragments.
* **`planner.py`** — `PlanTemplate`, `design_plan`, `requirements_of`. The only seam
  into Module 023.
* **`agent.py`** — `ResearchAgent`, `SpaceStrategy`, and the `PlanRunner`,
  `FindingRecorder`, `ProposalStrategy` protocols.
* **`interpretation.py`**, **`action.py`**, **`identity.py`**, **`enums.py`**,
  **`errors.py`**, **`__init__.py`**.

## 6. Decisions worth recording

**The agent invents no research configuration.** Module 023 supplies no default for any
section; this module supplies none either. A `PlanTemplate` is written by a person and
the agent fills only the conditions the hypothesis names. An agent that could write its
own `validation` section could write a weaker one, and one that could write its own
`strategy` section would be generating strategies.

**A template with no validation requirements is refused.** It would satisfy any charter
vacuously, which is the one way the module's central check passes without meaning
anything.

**An undeclared condition is refused, not dropped.** A study run without a condition
somebody thought they had set is worse than a study that did not run.

**Attempts are counted at submission, not at success.** A study that was submitted and
crashed still consumed an attempt; counting on success would let a loop retry
indefinitely as long as it kept failing.

**`evidence_strength` defaults to `MEMORY_ONLY`.** Writing knowledge is the strongest
thing an agent can do, and it takes a deliberate act by an author to permit it.

**There is no `while True`.** `run(max_cycles=n)` is a `for` over a number the caller
passed. An agent that decided for itself when it had done enough would be deciding a
stopping threshold, and the charter is where a stopping rule belongs.

**The guard caught one of the author's own names.** `Interpretation.means_profitable` —
a property returning `False` as a warning — tripped the `profitab` fragment. It was
replaced with Module 026's precedent: a `MEANS` constant written into every serialised
payload, so the caveat travels with the data instead of living in a docstring. The
fragment list is blunt on purpose and this is what a true positive looks like.

## 7. Verification performed

`ruff format --check .`, `ruff check .`, `mypy --strict src/aqrp/agents` (13 source
files), `python scripts/check_architecture.py` (586 modules, 3,237 internal imports,
**0 violations**), `pytest tests/architecture` (**259 passed**, with the completed-module
prefix assertion extended to `[1..27]` — the only pre-existing test changed),
`pytest --doctest-modules src/aqrp/agents` (**43 passed**), and
`pytest -m "not performance"` across the whole tree.

Behaviour checked by hand across two smoke scripts, **95 assertions**:

*Refusals (53).* A charter refusing to weaken a requirement and to loosen a criterion; a
plan omitting a requirement, weakening a threshold, and dropping a threshold entirely;
an under-reported trial count; a hypothesis whose metric moved after proposal; an agent
claiming `OBSERVED`; an unattributed conclusion; a knowledge write under a memory-only
charter; a claim exceeding the charter's evidence strength; a terminated session asked
for more work; a terminal state re-terminated; an illegal phase jump.

*The loop (42).* A three-hypothesis space run end to end with three cycles, three
trials and three findings; a replay producing the **same session identifier and the same
proposal and action ledger fingerprints**; a weak template producing three refusals,
three blocked proposals, **zero submissions** and a trial count that still reads three;
a tight charter stopping at two proposals and recording `PROPOSALS_EXHAUSTED` as
`EXHAUSTED` rather than `FAILED`; an invalidated study recorded as `INVALIDATED` rather
than `NOT_SUPPORTED`; a plan identity that is deterministic across builds; and door 6 —
`abandon_cycle` accepted from `PROPOSE` and `DESIGN`, refused from `RUN` and
`INTERPRET`, and refused without a reason.

**Module 027 shipped as a build-only phase.** Its test tiers are deferred to the
platform-wide validation pass, as Modules 017–026 were. **Build verification is not
equivalent to full behavioural proof** — and for this module in particular, that
sentence should be read twice.

## 8. Known limitations

Recorded in full in [AGENTS.md](AGENTS.md) §13. The ones worth repeating:

* **The agent is weaker than an agent could be, deliberately.** It cannot pursue a hunch
  that is not expressible as a declared proposal space. An agent that can surprise you
  can surprise you in the direction of a false positive, and no artefact distinguishes
  the two.
* **`SpaceStrategy` is the only strategy shipped**, and it enumerates.
* **There is no persistence.** Sessions live in memory; they are content-addressed and
  replayable, and a caller who wants durability records them through Module 026.
* **There is no `PlanRunner` implementation.** Wiring the orchestrator is the caller's,
  deliberately.
* **The stopping rule is `max_cycles` plus the charter's limits.** Module 023's
  plan-declared stopping conditions pass through the template but are not evaluated
  here.
* **No CLI.**

## 9. What Modules 028+ inherit

* **Module 028 (reporting)** inherits `AgentSession.summary()`, which reports the trial
  count and the refusal count alongside the findings — so a report over an agent's work
  can show what it *tried* and not only what it *found*. A report that showed only the
  findings would make a session that proposed forty look like one that proposed three.
* **Module 028 also inherits the `means` key** on every interpretation payload, so a
  chart of supported hypotheses carries its own caveat into the render.
* **Everything above** inherits the rule this module exists to hold: the layer that
  decides what to investigate cannot decide what counts as passing.

---

# Module 025 — Knowledge Base, ADR-0039 extension

**Closed 2026-08-24.** Extends `aqrp.knowledge` in place. Depends on nothing new.
Recorded in
[ADR-0039](adr/0039-the-knowledge-base-gains-a-claim-model.md).

## 1. What this was

A revised knowledge-engine contract arrived on 2026-08-24, headed **"Module 028 —
Knowledge Engine"**. It is recognisably the contract Module 025 was built against — the
same deterministic identity, the same mandatory provenance, the same immutable
versioning, the same preserved contradictions, the same exact retrieval and the same
long list of refusals — renumbered, with a set of clauses the delivered module did not
fully satisfy.

**It was not built as Module 028.** In this platform Module 028 is *Reporting &
Charting*. Renumbering a completed module was rejected — no completed module here has
ever been renumbered, and Module 026 imports `aqrp.knowledge` by name while Module 027
cites it in three places. Building a second knowledge package was rejected on the
revision's own terms: rev. §4 forbids duplicating Module 026's primitives, rev. §18 says
integrate with existing storage rather than introducing a parallel one, and rev. §26
forbids overengineering. A second package would have produced two version chains, two
immutability rules and two answers to "what do we know?".

So the revision was implemented as an **extension of Module 025**, on the precedent
ADR-0037 set for the memory engine four days earlier. The argument in full is in
ADR-0039.

## 2. The audit that came first

Clause by clause, before a line was written. Nine gaps, all real:

| Revised clause | State before | Gap |
|---|---|---|
| rev. §5 — contract names | 8 of 15 present | seven records absent |
| rev. §6 — claim model | absent | content was a free mapping; no subject/predicate/object |
| rev. §6 — claim states | 0 of 6 | `KnowledgeStatus` is the *version* lifecycle |
| rev. §7 — evidence stance | absent | evidence carried no relation to a claim |
| rev. §13 — temporal validity | absent | only `created_at` |
| rev. §15 — relation kinds | 10 of 13 | `qualifies`, `replicates`, `defines` absent |
| rev. §16 — confidence | absent, and forbidden by name | no caller-supplied backing label |
| rev. §17 — quality validation | partial | the guard raises; nothing reported |
| rev. §14 — named retrieval | 2 of 9 | the queries existed; seven had no name |

Everything else the revision requires was already delivered and was **left alone**:
clock-free identity, immutable versioning, provenance that is never invented,
contradictions preserved rather than resolved, exact retrieval with a total order,
reproducible snapshots, canonical JSON, the backend-independent store, the bounded cache,
opaque cross-module identifiers, and the machine-enforced boundary.

## 3. What was built

Six new modules totalling **3,383 lines**, and additive edits to five existing ones.
**No existing function's behaviour changed for any input it already accepted**: the three
edits to shipped code are new members on `RelationKind` (and their inclusion in
`is_acyclic`, which leaves all ten original members answering exactly as before), four
entries appended to the forbidden-fragment tuple, and two new identity prefixes beside the
nine that were there.

| File | Purpose |
|---|---|
| `claim.py` (new) | `KnowledgeClaim`, `CLAIM_CONTENT_KEY` |
| `attestation.py` (new) | `KnowledgeAttestation`, `KnowledgeCounterEvidence` |
| `validity.py` (new) | `TemporalValidity` |
| `statements.py` (new) | `KnowledgeStatement` and the five shapes |
| `inspection.py` (new) | `InspectionCode`, `InspectionFinding`, `KnowledgeInspection`, `inspect_knowledge` |
| `retrieval.py` (new) | the nine named lookups, `DEFAULT_ORDER` |
| `enums.py` | `ClaimState`, `EvidenceStance`, `KnowledgeAssurance`; three `RelationKind` members |
| `identity.py` | `claim_identity`, `attestation_identity`; the `kq-` and `kx-` prefixes |
| `guard.py` | `check_assurance_is_not_ordered`; four more forbidden fragments |
| `__init__.py` | 114 exports, up from 82 |

## 4. The four decisions that shaped it

**A claim is a content shape.** It renders into a `KnowledgeVersion` rather than being
separately versioned, so the package keeps one version chain. Two identifiers answer two
questions: `kq-` is stable across restatements, `kv-` changes whenever anything moves.

**The stance went in a new register, not the evidence digest.** Putting it in `ke-` would
have changed every evidence identifier the module ever minted. Leaving it outside the
digest would have collapsed the same table cited for and against one claim into one
record. So `kx-`, with the stance inside it, and `KnowledgeEvidence` untouched.

**`REFUTED` is permitted because it is supplied, not computed.** `ConflictState`,
`KnowledgeStatus` and `KnowledgeQuality` are derived, so a verdict member in any of them
would be an opinion nobody could be asked about. A `ClaimState` is only ever an argument
a named caller passed with a reason attached.

**Confidence is categorical, per rev. §16's own fallback.** This architecture forbids the
ordered kind — `confidence` has been a forbidden name fragment since Module 025 shipped —
and an ordered scalar would be ranking by the back door.

## 5. Verification

| Check | Result |
|---|---|
| `ruff format --check .` | 741 files already formatted |
| `ruff check .` | All checks passed |
| `mypy` (strict) | No issues in 592 source files |
| `python scripts/check_architecture.py` | 592 modules, 3,281 internal imports, 0 violations |
| `pytest tests/architecture` | 259 passed, unchanged |
| `verify_no_search_surface()` | 1,565 names against 45 fragments, 0 violations; proven to fail on all four new fragments |
| `check_assurance_is_not_ordered()` | 7 members; no sort field, no numeric value |
| `pytest --doctest-modules src/aqrp/knowledge` | 106 passed, up from 69 |
| Manual smoke check | **110 assertions across 11 groups, 110/110 passed** |
| `pytest -m "not performance"` | 4,971 passed, 5 skipped, 153 deselected; no pre-existing test modified |

The smoke check's eleven groups: claim identity; claim lifecycle; evidence stance;
evidence never promotes; temporal validity; assurance is unordered; the five statement
shapes; relation kinds; storage and retrieval; inspection; and the guard.

Three of those groups exist to prove a *negative*, which is most of what this extension
had to establish:

* **Evidence never promotes.** Three supporting attestations on a `PROPOSED` claim leave
  it `PROPOSED`. One supporting and one opposing leave it `PROPOSED`. There is no code
  path from evidence to state.
* **Assurance cannot be ranked.** No `SortField` names it, no member's value parses as a
  number, and the claim identity is unchanged by it.
* **Inspection repairs nothing.** The versions and relations are byte-identical before
  and after a pass over a deliberately defective archive.

## 6. Defects found during construction

**`mypy --strict` caught a dead guard.** The first `check_assurance_is_not_ordered`
checked whether an assurance member carried a numeric *type*, which `StrEnum` makes
statically impossible — a check that could never fire, which is worse than no check
because it reads like protection. Replaced with one that fires on a number written *into*
a string value: `HIGH = "3"` is an ordering the moment two callers compare it, and it
would read as an ordinary member in review.

**The smoke check caught a dead branch.** `MISSING_SOURCE` was first written as "imported
or derived knowledge naming no source" — which `KnowledgeProvenance` already refuses at
construction *and* on read, making the branch unreachable. It was re-pointed at a defect
that is reachable and that a constructor genuinely cannot detect: a piece of evidence
naming a source identifier the caller does not hold. `BROKEN_CITATION` now covers the
provenance's sources and `MISSING_SOURCE` covers the evidence's, which is the same line
rev. §17 draws by listing them separately.

## 7. Deliberately not built

* **A second knowledge package**, for the reasons in §1.
* **`KnowledgeCitation`** as a new record. It is `KnowledgeReference`, whose principal
  field is already `citation`; rev. §4 and §26 forbid the duplicate.
* **Ordered confidence**, per rev. §16's own fallback clause.
* **Severity on an inspection finding.** Ranking eleven kinds of defect against one
  another is a judgement about a reader this layer does not have.
* **Indexed subject and validity lookups.** Both read structured content, so both are
  linear. Indexing them means changing Module 025's completed query layer, and this
  extension does not need it enough to justify that.
* **Semantic anything.** No embedding, no similarity, no clustering, no extraction, no
  automatic contradiction resolution, no LLM. Rev. §21, unchanged from the original.
* **Dedicated tests.** Rev. §24 instructs a build-only phase. **Build verification is not
  equivalent to full behavioural proof.**

## 8. What Module 028 inherits

**Module 028 was not started.** It remains *Reporting & Charting* and remains `planned`
in `architecture.yaml`. What it will inherit from this extension:

* **A claim it can render structurally** — subject, predicate, object and state, rather
  than a paragraph it would have to parse.
* **Both sides of a disagreement, separately typed**, so a report cannot accidentally
  show supporting evidence as the whole picture.
* **`KnowledgeInspection.describe()`**, so an archive-health page is a render of a report
  rather than a second implementation of the checks.
* **The rule this module exists to hold**: a report that ordered claims by an assurance
  label would be ranking them, and there is deliberately no field for it to sort on.

---

# Module 028 — Reporting & Charting

**Closed 2026-08-25.** Owns `aqrp.reporting` and `aqrp.charting`. Depends on
Modules 019 and 022, conceptually. Recorded in
[ADR-0040](adr/0040-a-report-presents-and-does-not-judge.md).

## 1. What this is

The last layer before a person. Everything the platform has computed since Module
001 arrives here and turns into a document somebody reads, quotes in a meeting,
and acts on.

**Module 028 presents results; it does not judge them.**

## 2. Why the boundary is argued differently from every other one

Every other layer has a backstop. An over-fitted strategy has a suspicious equity
curve. A search that ran undeclared shows up as a trial count that does not match
the ledger. A knowledge base that resolved a contradiction still holds both
claims. There is an artefact, and somebody auditing it can find the problem.

Reporting has none, because **the artefact is the report**. Three one-line changes,
each of which reads as a tidy-up:

```python
rows = sorted(rows, key=lambda r: r.sharpe, reverse=True)  # selecting a winner
value = metric.value or 0.0  # inventing a measurement
summary = f"{name} outperformed on {n} of {m} windows."  # writing a conclusion
```

Not one leaves a trace. The reader gets a page where a row is at the top, a metric
looks measured, and a sentence is available to quote, and cannot distinguish any of
it from work somebody did deliberately. There is no downstream layer to catch it.

So the module is built so all three are hard to write by accident and impossible
to write silently.

## 3. What was built

Twenty-seven files across two packages, **8,581 lines**. Both package `__init__`
files replaced the planned-status stubs that had stood since Module 001.

| File | Purpose |
|---|---|
| `charting/errors.py` | Four typed failures |
| `charting/enums.py` | Seven closed vocabularies |
| `charting/serialization.py` | Canonical-form helpers, schema stamping |
| `charting/identity.py` | Five clock-free registers: `ch- cy- ax- an- ly-` |
| `charting/series.py` | `ChartData`, `ChartSeries` — the gap-preserving data model |
| `charting/frame.py` | `ChartAxis`, `ChartAnnotation`, `ChartLayout` |
| `charting/spec.py` | `ChartSpec` |
| `charting/catalogue.py` | The seven standard charts |
| `charting/render.py` | `ChartRenderer` Protocol, JSON and SVG back ends |
| `reporting/errors.py` | Five typed failures |
| `reporting/enums.py` | Six closed vocabularies |
| `reporting/serialization.py` | Canonical-form helpers |
| `reporting/identity.py` | Six clock-free registers: `rd- sp- sn- bk- sr- at-` |
| `reporting/source.py` | `ReportSource`, `SourceKind` |
| `reporting/notices.py` | `ReportWarning`, `ReportLimitation` |
| `reporting/value.py` | `ReportValue` — the universal cell |
| `reporting/table.py` | `TableColumn`, `TableRow`, `TableSpec` |
| `reporting/panel.py` | `MetricPanel` |
| `reporting/block.py` | `ReportBlock` — the tagged union |
| `reporting/section.py` | `ReportSection` — recursive |
| `reporting/report.py` | `ReportSpec`, `Report`, `ReportIdentity`, `ReportArtifact` |
| `reporting/context.py` | `ReportContext` — the rendering choices |
| `reporting/render.py` | `ReportRenderer` Protocol, JSON and Markdown back ends |
| `reporting/guard.py` | Four checks over both packages |

Public surface: **50 exports** from `reporting`, **41** from `charting`.

## 4. The five decisions that shaped it

**Neither package imports another application package.** `charting` imports
nothing but the kernel and utilities; `reporting` adds `charting` and nothing
else. The declared roadmap dependency on Modules 019 and 022 is conceptual,
realised through opaque identifiers and caller-supplied values, on the precedent
of Modules 022 and 025. The reason is one import away from being real: a layer
that can *read* a `PerformanceReport` can also *call* the statistics engine, and a
metric computed at render time carries no configuration anybody recorded.

**One record for every displayable value.** `ReportValue` is the cell in a table,
the entry in a panel and the fact in a manifest, so the never-invent-a-number rule
holds in one place rather than three. It is `DEFINED` carrying exactly one of a
number or a text, or an absence carrying neither plus a required reason — checked
in the constructor, and therefore on the way back in from a stored document too.

**A gap breaks the line.** The SVG renderer emits one path per unbroken run of
defined points. It is the single most consequential function in the charting
package: a bridged gap is a line the data does not support, and once drawn nobody
can tell it apart from a measurement.

**Order is inside every identity.** Sections, blocks, rows, columns, series and
sources are all hashed as sequences. That is what turns "this layer never
re-orders results" from a promise into a checkable property — if it did, the
identifier would move.

**The rendering context is inside the report identity; the clock is not.** A
report at three decimal places and the same one at one are two documents, because
somebody will quote a number out of one of them. A report regenerated tomorrow
from unchanged inputs is the same document, because that is what reproducibility
means.

## 5. Verification

| Check | Result |
|---|---|
| `ruff format --check .` | 767 files already formatted |
| `ruff check .` | All checks passed |
| `mypy` (strict) | No issues in 616 source files |
| `python scripts/check_architecture.py` | 616 modules, 3,403 internal imports, 0 violations |
| `pytest tests/architecture` | 259 passed |
| `verify_no_judgement_surface()` | 1,158 names across both packages against 36 fragments, 0 violations; proven to fail on ten |
| `check_status_vocabulary_is_complete()` | 6 members; both three-state vocabularies intact |
| `pytest --doctest-modules src/aqrp/reporting src/aqrp/charting` | 71 passed |
| Manual smoke check | **114 assertions across 12 groups, 114/114 passed** |
| `pytest -m "not performance"` | **4,995 passed**, 5 skipped, 153 deselected; one pre-existing test changed — the contract's completed-module range assertion, extended to `[1..28]` |

The smoke check's twelve groups: absences stay absent; formatting; charts;
catalogue; chart rendering; tables; blocks; reports; identity; report rendering;
provenance; and the guard.

Six of those groups exist to prove a **negative**, which is most of what this
module had to establish:

* **An absence cannot become a number.** A number on an absence, text on an
  absence, a defined value carrying nothing, and an absence with no reason are
  each refused — at construction and on read-back.
* **An absence survives to the page.** `undefined (no downside deviations)` and
  `n/a (book is flat)` in Markdown; JSON `null` in the document. Never `0`, never
  blank.
* **A gap breaks a line.** Two SVG paths for a three-point series with one
  undefined point.
* **Nothing re-orders.** A three-row table supplied out of both alphabetical and
  numerical order renders in the supplied order, and swapping two sections changes
  the report identity.
* **The clock reaches nothing.** Two reports differing only in `generated_at` and
  `producer` share an identifier.
* **A caveat cannot be dropped quietly.** Removing one warning changes the `sp-`;
  switching `include_warnings` off changes the `rd-` and leaves the warning in the
  JSON.

## 6. Defects found during construction

**A tagged union that checked the wrong table.** `ReportBlock.__post_init__`
iterated `_PAYLOAD_FIELDS`'s *keys* (block-kind values) while comparing against
its *values* (field names), so the populated-payload set and the expected payload
were drawn from two different vocabularies and could never match correctly. Found
by the first smoke assertion that constructed a block. Fixed by iterating
`.values()`; the refusals for a wrong payload, a missing payload and two payloads
now all fire.

**A classmethod colliding with a field.** `ReportBlock.text` is a field, so the
convenience constructor could not be called `text`. An alias assigned after the
method definition would have shadowed the dataclass field. Removed; the
constructor is `text_block`.

**`ruff` caught a `_block_lines` at complexity 12.** Rewritten as a dispatch
mapping from `BlockKind` to a small function per kind — which is better than the
branch chain it replaced for a reason beyond the metric: "does this renderer
handle every block kind?" is now a question a reader answers by comparing two
lengths, and a kind added without a renderer raises rather than falling through to
a silent skip.

**A smoke assertion was wrong, not the code.** The first version of the
`check_order_is_declared` refusal built a one-column table and handed it two-column
rows, and was correctly refused by `TableSpec` for a different reason than the one
under test. The assertion was fixed; the refusal it was probing works.

## 7. Deliberately not built

* **`TearSheet`.** A tear sheet is a `ReportSpec` a caller composes. A canned one
  would be this layer deciding which eight metrics matter.
* **`ChartTheme`.** Presentation polish, and this was a build-only phase.
  `SERIES_PALETTE` is positional and carries no meaning.
* **HTML and PDF.** Wanted; neither half-built. `ReportFormat` offers the two
  forms a deterministic layer can promise byte-for-byte, and adding one that could
  not be promised would quietly weaken every guarantee above it.
* **Raster chart output.** A rasteriser needs fonts, font rendering differs
  between machines, and a chart whose bytes differ between runs cannot be cited by
  digest.
* **A storage adapter.** Reports and artefacts are values; persisting one is the
  caller's, through `aqrp.ports.storage`. What a report store needs depends on
  Module 029, which does not exist.
* **MT5 and SDK integration.** Modules 032 and 033. Pulling them backward would
  give this module an export surface before the layers that define it exist.
* **Any convenience that infers a status.** A helper taking `dict[str, float]` and
  building a panel would undo the module's central guarantee in one function.
* **Dedicated tests.** The module contract instructs a build-only phase.
  **Build verification is not equivalent to full behavioural proof.**

## 8. What Modules 029+ inherit

**Module 029 (REST API and dashboard backend)** inherits a report that is *data
before it is a document*: `Report.to_dict()` is the whole thing, canonical and
lossless, so an endpoint serving a report is a serialisation rather than a second
rendering path. It also inherits `ReportArtifact.describe()`, which is a manifest
entry — identifiers, format, digest, length, chart identifiers — with the content
excluded, which is exactly the shape a listing endpoint wants.

**Module 030 (monitoring)** inherits `absent_value_count` and
`ChartSpec.defined_count`, so a dashboard can show how much of a report rests on
values that exist rather than presenting a partially-computed page as complete.

**Module 031 (benchmarking)** inherits the chart catalogue and, more usefully, the
rule that comes with it: a benchmark comparison chart draws the lines and computes
no excess return, so the numbers on it are always ones a named layer produced.

**Everything above** inherits the rule this module exists to hold: the layer a
person reads cannot be the layer that decides what they should conclude.

---

# Module 029 — Monitoring & Benchmarking

**Closed 2026-08-25.** Owns `aqrp.monitoring` and `aqrp.benchmarking`. Depends on
Modules 001, 004, 013 and 019. Recorded in
[ADR-0041](adr/0041-measurement-observes-and-does-not-steer.md).

## 1. What this is

Two packages that look like siblings and are not. One records what a running
system said about itself; the other measures workloads a caller declared. They
share a purpose — knowing how the platform behaves — and they share no layer, no
import and no guard.

**Module 029 observes and measures; it does not act, and it does not choose.**

## 2. The numbering, and why it was not optional

The contract arrived headed "Module 029 — Monitoring & Benchmarking". In this
platform 029 was *REST API & Dashboard Backend*, monitoring was 030 and
benchmarking was 031.

The previous two mismatches ([ADR-0037](adr/0037-the-memory-engine-vocabulary-is-extended-not-replaced.md),
[ADR-0039](adr/0039-the-knowledge-base-gains-a-claim-model.md)) described work
already **complete** under another number, and were resolved by extending in
place. This one described work that was **planned**, under two numbers, neither of
them 029.

`tests/architecture/test_contract.py` decides it:

```python
complete = sorted(m.number for m in contract.modules if m.status == "complete")
assert complete == list(range(1, len(complete) + 1))
```

Completed modules must be a contiguous prefix. Shipping monitoring and
benchmarking as 030 and 031 while 029 stayed planned would fail the suite —
correctly, since the rule exists to catch a module declared complete while
something it depends on is not. So the work either **is** Module 029 or it does
not ship.

Renumbering the *planned* tail has precedent: ADR-0026 renumbered 019–035 when
data validation was inserted at 018. No completed module moved. The three planned
modules that shifted have no code and no packages beyond reservations.

**Nothing planned was dropped.** The old Module 030 named four things —
`MetricsExporter`, `HealthEndpoint`, `AlertRule`, `ProgressReporter` — all of
which need an HTTP surface and a deployment to ship to, which is why that entry
depended on the REST API. They survive as **Module 031 · Telemetry Export &
Alerting**, `depends_on: [29, 30]`.

## 3. What was built

Twenty-six files across two packages, **9,354 lines**. Both package `__init__`
files replaced planned-status stubs that had stood since Module 001 — and both
stubs were stale, still describing the pre-ADR-0026 numbering.

| File | Purpose |
|---|---|
| `monitoring/errors.py` | Four typed failures |
| `monitoring/enums.py` | Five closed vocabularies |
| `monitoring/serialization.py` | Canonical-form helpers |
| `monitoring/identity.py` | Six clock-free registers: `qm- qs- qe- qh- qn- qr-` |
| `monitoring/metrics.py` | `MonitorMetric`, `MonitorSeries` |
| `monitoring/events.py` | `MonitorEvent`, `MonitorWarning` |
| `monitoring/health.py` | `MonitorHealth`, `worst_reported` |
| `monitoring/snapshot.py` | `MonitoringSnapshot`, `MonitorIdentity` |
| `monitoring/collector.py` | `MonitorCollector` Protocol, in-memory collector, `MonitorAggregator` |
| `monitoring/report.py` | `MonitorReport` |
| `monitoring/guard.py` | Three checks |
| `benchmarking/errors.py` | Five typed failures |
| `benchmarking/enums.py` | Six closed vocabularies, thirteen metrics |
| `benchmarking/serialization.py` | Canonical-form helpers |
| `benchmarking/identity.py` | Nine clock-free registers: `bs- bw- bg- bm- br- bo- bl- bc- bp-` |
| `benchmarking/workload.py` | `BenchmarkWorkload`, `BenchmarkConfig`, `WorkloadOutcome` |
| `benchmarking/spec.py` | `BenchmarkSpec` |
| `benchmarking/measurement.py` | `BenchmarkMeasurement` — the only file importing `statistics` |
| `benchmarking/run.py` | `BenchmarkRun`, `BenchmarkResult`, `BenchmarkIdentity` |
| `benchmarking/baseline.py` | `BenchmarkBaseline`, `BaselineStore`, in-memory store |
| `benchmarking/comparison.py` | `ToleranceSet`, `BenchmarkRegression`, `BenchmarkComparison`, `BenchmarkComparator` |
| `benchmarking/runner.py` | `BenchmarkRunner`, `BenchmarkContext`, `BenchmarkRegistry`, `BenchmarkCache` |
| `benchmarking/report.py` | `BenchmarkReport` |
| `benchmarking/guard.py` | Four checks |

Public surface: **38 exports** from `monitoring`, **54** from `benchmarking`.

## 4. The six decisions that shaped it

**The two halves are in different layers and cannot see each other.** That was the
platform's existing placement, kept because it turned out to enforce the design.
The consequences — a guard each, parallel absence vocabularies, a hundred lines of
serialisation helpers written twice — are the honest cost of a boundary, not an
oversight.

**Monitoring is forbidden to act, which is narrower than the platform's usual
prohibition.** Every boundary from ADR-0017 says *this layer does not decide*.
This one says it does not **do anything**: no restart, no throttle, no page. An
observer that intervenes has stopped observing, and the intervention is
attributable to nobody.

**The collector cannot poll.** Values are handed in. This is deliberately
inconvenient and it is the twelfth guarantee made structural: a poller runs inside
the process it measures and perturbs exactly the timings somebody is reading.

**Declared identity is separated from measured identity.** `bs-` covers what was
declared and nothing observed, so the same workload and configuration produce the
same identifier on any machine. `br-` adds the measurements and a
**caller-declared** environment label — never a detected hostname. This is what
reconciles the contract's two identity requirements with the fact that timings
differ everywhere.

**There is no single number.** `BenchmarkMeasurement` has samples and a
distribution and no `value` property. The distribution is Module 019's
`summarise`, which already returns `None` for a standard deviation at one sample
rather than zero; reimplementing it would have meant reimplementing the judgement
in it.

**Baselines and tolerances are both declared, and both refusals guard the same
failure mode.** A missing baseline is not filled from the run being checked, and a
tolerance is not derived from observed variance. Either shortcut produces a
regression suite that passes forever and silently.

## 5. Verification

| Check | Result |
|---|---|
| `ruff format --check .` | 792 files already formatted |
| `ruff check .` | All checks passed |
| `mypy` (strict) | No issues in 640 source files |
| `python scripts/check_architecture.py` | 640 modules, 3,515 internal imports, 0 violations |
| `pytest tests/architecture` | 259 passed |
| `verify_no_action_surface()` | 451 names against 32 fragments, 0 violations; proven to fail on six |
| `verify_no_selection_surface()` | 599 names against 25 fragments, 0 violations; proven to fail on seven |
| `check_tolerance_is_declared()` | three "derived" sources each refused |
| `check_health_is_reported_not_computed()` | 4 reportable states |
| `check_metrics_declare_their_environment_sensitivity()` | 13 metrics, all declaring unit, direction and sensitivity |
| `pytest --doctest-modules src/aqrp/monitoring src/aqrp/benchmarking` | 82 passed |
| Manual smoke check | **156 assertions across 14 groups, 156/156 passed** |
| `pytest -m "not performance"` | **5,019 passed**, 5 skipped, 153 deselected; one pre-existing test changed — the contract's completed-module range, extended to `[1..29]` |

The smoke check's fourteen groups: monitoring absences; monitoring identity;
events and health; collection; aggregation; benchmarking identity; uncertainty;
the runner; baselines; comparison; registry and cache; reports; the guards; and
layer separation.

Seven groups exist to prove a **negative**, which is most of what this module had
to establish:

* **An unread counter cannot become a zero.** A reading on an absence, an absence
  with no reason, and an observed metric carrying nothing are each refused — at
  construction and on read-back.
* **The clock reaches nothing.** An observation with a different `observed_at`
  shares its `qm-`; a snapshot with a different `taken_at` shares its `qn-`.
* **The environment is never detected.** An AST walk over both packages finds no
  import of `socket`, `platform` or `os`, and no reference to `gethostname`,
  `getpid`, `environ`, `uname` or `getenv`.
* **The two halves never import each other.** An AST walk confirms it in both
  directions; `benchmarking`'s only application import is `aqrp.statistics`.
* **Uncertainty survives.** No `value` property exists on a measurement, and
  `standard_deviation` is `None` at one sample rather than zero.
* **A baseline is never invented.** `get` returns `None`, `require` raises, no
  `get_or_create` exists, and lookup falls back to nothing.
* **A tolerance is never derived.** Three sources describing themselves as tuned,
  auto-derived or learned are each refused.

## 6. Defects found during construction

**`mypy --strict` caught statically dead code.** `BenchmarkWorkload.__post_init__`
tested `callable(self.run)` on a field annotated `Callable`, which is provably
false for anyone respecting the annotation — a check that can never fire, which is
worse than no check because it reads like protection. Replaced with
`inspect.signature`, which catches both a non-callable **and** the far commoner
mistake of a workload that takes arguments the runner cannot supply. That is a
better check than the one it replaced, not merely a compiling one.

**`mypy` caught an invariance error that was a real API mistake.**
`InMemoryMonitorCollector._check_room` took `list[object]` and was being handed
four differently-typed lists. It reads only the length, so the parameter should
always have been `Sequence[object]`.

**`mypy` caught an untyped helper.** `_median(measurement: Any)` in the comparator
returned `Any`, defeating the checker on the one function every comparison depends
on. Typed properly as `BenchmarkMeasurement | None`.

**A generated module inherited a wrong cross-reference.**
`benchmarking/serialization.py` was produced from `monitoring/serialization.py`
and its docstring cited `aqrp.monitoring.errors.BenchmarkSpecError` — a class that
does not exist in that module. Found by the smoke check's layer-separation grep,
which is also how the grep proved too crude and was rewritten to walk the AST.

**Two doctests asserted the wrong output and the code was right.** A one-character
report title gets a one-character underline, and `cpu_seconds` genuinely is
environment-dependent so the marker belongs beside it. Both expectations
corrected.

## 7. Deliberately not built

* **Exporters, an HTTP health endpoint, alert delivery.** Module 031. Building
  them here would have meant claiming a collector integration that does not exist.
* **Polling of any kind.** No timer, no `psutil`, no `/proc`. The
  no-perturbation guarantee.
* **Any inference of health from a metric.** Needs a threshold; the threshold
  would be this layer's.
* **Averaging, smoothing, resampling, interpolation, forecasting.** Each replaces
  observations with something that looks like observations.
* **Workload generation, discovery or sweeps.** The contract forbids it, and a
  suite that chose what to measure would be searching an undeclared space.
* **Automatic tolerance tuning.** See §4.
* **A significance test on a comparison.** Doing it properly needs assumptions
  about the distribution of timings this layer cannot make; doing it improperly
  produces a p-value that looks authoritative. The median and the dispersion are
  both on the record.
* **Curve fitting or extrapolation.** `scaling_ratio` is two points and a ratio.
* **Any ranking, leaderboard or "fastest" API.**
* **Persistence.** Values are values; `BaselineStore` is a Protocol so a real
  store can be added without a caller changing.
* **Dedicated tests.** The module contract instructs a build-only phase. **Build
  verification is not equivalent to full behavioural proof.**

## 8. What Modules 030+ inherit

**Module 030 (REST API)** inherits `MonitoringSnapshot.to_dict()` and
`MonitorReport.describe()`, which are already the shape a metrics endpoint wants —
and inherits the reason it, rather than Module 029, will own the endpoint.

**Module 031 (Telemetry Export & Alerting)** inherits the whole record model, so
an exporter is a translation of `MonitoringSnapshot` rather than a second
collection path. It also inherits the boundary argument: the layer that pages
somebody must be one that can be asked why it did.

**Module 034 (Deployment)** inherits `MonitorHealth` and `worst_reported` for
readiness and liveness, and inherits the rule that `UNKNOWN` is not `HEALTHY` —
which is the difference between a probe that reports a starting service as
unready and one that reports it as fine.

**Everything above** inherits the rule this module exists to hold: the thing that
measures cannot be the thing that decides what the measurement means.

---

# Module 030 — MT5 Integration & Market Connectivity

**Closed 2026-08-26.** Owns `aqrp.mt5`. Depends on Modules 001, 002 and 003.
Recorded in [ADR-0042](adr/0042-the-connector-transports-and-does-not-decide.md).

## 1. What this is

The seam between AQRP and a MetaTrader 5 terminal. One sentence governs it:

**Module 030 connects and transports; it does not decide what to trade.**

## 2. The numbering, and the package it took

The contract arrived headed "Module 030 — MT5 Integration & Market Connectivity".
In this platform 030 was *REST API & Dashboard Backend*, and the only MetaTrader
entry was Module 032, *Expert Advisor Export* — a different job.

`tests/architecture/test_contract.py` decides the ordinal, as it did for Module
029: completed modules must be a contiguous prefix, so the work either **is** 030
or it does not ship. The planned tail moved by one — REST API to 031, Telemetry
Export to 032, EA export to 033, SDK to 034, Deployment to 035, the time-series
store to 036. Every module moved was `planned`. No completed module moved.

**The harder question was who owns `mt5`**, since the EA-export module had
reserved it. Three options; the chosen one was that **Module 030 owns the package
and Module 033 extends it**, the same shape the REST API module already has
against `interfaces`. Folding the two together was rejected on a specific ground:
a module that both generates a strategy's MQL5 *and* holds the live connection to
trade it is one refactor from generating and then sending. The full argument is in
ADR-0042 §"The harder question".

## 3. What was built

Nineteen files, **10,611 lines**, replacing a planned-status stub that had stood
since Module 001 — and the stub was stale, still describing the module as 031 and
its scope as EA export.

| File | Purpose |
|---|---|
| `errors.py` | Eleven typed failures |
| `enums.py` | Sixteen closed vocabularies |
| `serialization.py` | Field helpers, and `MT5TimeBase` — the one place time is converted |
| `identity.py` | Seven content-digest registers |
| `guard.py` | The boundary, enforced at four moments |
| `capabilities.py` | `MT5Capabilities` |
| `terminal.py` | `MT5ConnectionConfig`, `MT5TerminalIdentity`, `MT5Terminal`, `Secret` |
| `transport.py` | `MT5Request`, `MT5Response`, `MT5ErrorRecord`, the `MT5Transport` protocol |
| `connection.py` | `MT5Connection`, `MT5ConnectionStatus` |
| `symbols.py` | `SymbolInfo`, `SymbolResolver` |
| `market_data.py` | Bars, ticks, batches, requests, responses, the `MT5DataSource` protocol |
| `account.py` | Five reading types, `AccountSnapshot`, the `MT5Account` protocol |
| `positions.py` | `MT5Position`, `MT5Order`, `MT5Deal` and their three snapshots |
| `trading.py` | Requests, broker answers, results, rejections, errors, receipts |
| `adapter.py` | `MT5Adapter`, `classify_outcome`, `detect_bar_defects` |
| `runtime.py` | The optional `MetaTrader5` import, on demand |
| `replay.py` | `RecordedTransport` |
| `terminal_transport.py` | `MetaTrader5Transport` — the only file touching the vendor package |
| `__init__.py` | 102 exports |

## 4. The five decisions worth recording

**Time is a raw integer plus a declared conversion.** Most retail brokers run
their server clock at UTC+2 or UTC+3 and say so nowhere in the feed. Reading those
integers as UTC shifts a whole history by hours and produces **not one malformed
record** — every bar looks fine and every session boundary is wrong. So `time_raw`
survives on every row beside `server_time`, and the `MT5TimeBase` that converted it
is in the batch's provenance *and inside its fingerprint*: two identical batches
read under two declared offsets are different evidence and must not share an
identity. An undeclared offset resolves in UTC but serialises as `"unknown"`,
never `0`, because a zero is a claim and this is the absence of one.

**A broker failure is a value; an exception is for this side failing.** `MT5Error`
is the exception hierarchy; `MT5ErrorRecord` is the record of what the terminal
said. A retcode is information the platform must keep and fingerprint, and a
traceback unwinds past the place that record would be written. Transports return
non-`OK` responses; the exceptions that remain are about the machine
(`MT5PackageUnavailableError`) or about a record contradicting itself
(`MT5TradeError`).

**Three tickets stay three fields.** On a netting account MetaTrader's position
ticket equals the opening order's ticket. Code that merges them works perfectly
until it meets a hedging account, where they are unrelated and every position is
attributed to the wrong order. Nothing in the package derives one from another;
`_position_ticket` in the adapter reads `position` and returns `None` rather than
falling back to `order`.

**Five account types rather than one with a label.** MetaTrader reports
`margin_level` as `0.0` when no margin is in use — which is the *opposite* of a
margin level of zero, that being a margin call in progress. `MarginLevel` carries a
`ValueStatus` with `UNDEFINED` in it. Free margin is read from the terminal and
never derived from equity minus margin, because brokers differ on that arithmetic
and a derived figure would be wrong precisely when an account was near its limit.

**`MT5Bar` and `MT5Tick` carry the prefix.** `aqrp.domain.Bar` and
`aqrp.domain.Tick` already exist. They are not the same thing: a domain bar is a
*validated* OHLC interval in UTC, and an `MT5Bar` is what a terminal delivered,
including the parts that are not valid — a bar whose close sits outside its range
is evidence the platform must be able to store and report. `to_domain_bar()` is the
deliberate step between them. Every other name in the contract is used verbatim.

## 5. How it was verified

Module 030 shipped as a **build-only** phase, as its contract instructs. No
dedicated unit, integration, adversarial, performance or coverage suites were
written. What was run:

| Check | Result |
|---|---|
| `ruff format --check` / `ruff check` | clean |
| `mypy --strict src/aqrp/mt5` | no issues in 19 files |
| `python scripts/check_architecture.py` | 658 modules, 3,609 imports, **0 violations** |
| `pytest tests/architecture` | 259 passed |
| `pytest --doctest-modules src/aqrp/mt5` | 48 passed |
| Manual smoke check | **116 assertions across 10 groups, 116 passed** |
| `pytest -m "not performance and not slow"` | **5,037 passed**, 5 skipped |

The ten smoke groups: import without the terminal; adapter construction;
connection lifecycle; symbol resolution; historical data normalisation; account,
position, order and deal normalisation; rejected-trade normalisation; partial-fill
normalisation; serialisation and fingerprint determinism; architecture boundary
checks. Full results are tabulated under *Module 030 gate results* in
[PROJECT_STATUS.md](PROJECT_STATUS.md).

**The smoke run found a real defect.** `verify_no_decision_surface` was asked to
reject `size_position_from_equity` and did not: the fragment list held
`position_size` but not `size_position`. Three `size_*` fragments were added. This
is recorded because a guard that has never been shown to fail is a guard nobody
has tested — and this one, on its first honest test, failed.

## 6. What was NOT verified

**`MetaTrader5Transport` has never been exercised against a running terminal.**
Its dispatch table, its `None`-versus-empty-array handling and its `initialize`
argument assembly were verified by construction and review only. The vendor field
names it maps are those the package documents; a terminal build naming them
differently will surface as an `MT5ProtocolError` or an absent field at runtime,
not before.

No live broker account was used, and none was required — which was the point.
**Build verification is not equivalent to behavioural proof.**
[MT5.md](MT5.md) §9 lists every known limitation: platform and terminal
availability, the vendor package's process-global `initialize`, symbol-spelling
variance, Market Watch selection, absent real volume and tick history, hedging
versus netting margin arithmetic, retcode variance, the honest limits of
idempotency, connection loss, and server-clock drift across daylight saving.

## 7. What Module 030 did not do

No strategy logic, no signal generation, no optimisation, no parameter search, no
ML, no research orchestration, no autonomous trading decision, no risk model, no
position sizing, no invented stop or target, no martingale, grid or trailing loop,
no retry, no sleep, no thread, no `while True`. No Telegram, WhatsApp, webhook or
TradingView integration. No module numbered 031 or later was built or imported.

Completed Modules 001–029 were not modified. One pre-existing line changed: the
contract test's completed-module range, from `[1..29]` to `[1..30]`, which is the
per-module close marker every module before this one has moved.

---

# Module 031 — SDK & Public Platform Interface

**Closed 2026-08-26.** Owns `aqrp.sdk`. Depends on Modules 001–030. Recorded in
[ADR-0043](adr/0043-the-sdk-exposes-and-does-not-implement.md).

## 1. What this is

The public face of everything built so far. One sentence governs it:

**Module 031 exposes the platform; it does not become one.**

## 2. The numbering, and the module that was split

The contract arrived headed "Module 031 — SDK & Public Platform Interface". In
this platform 031 was *REST API & Dashboard Backend*, and the SDK was half of
Module 034.

The ordinal is settled the same way it was for Modules 029 and 030: completed
modules must form a contiguous prefix, so work delivered now either **is** the
next number or it does not ship. The planned tail moved by one.

**The interesting part is the split.** *Public SDK & Plugin Ecosystem* owned `sdk`
and `extensions`, and its completion criteria named two unrelated things: "the SDK
surface is versioned independently and has a deprecation policy", and "an example
third-party plugin is built and loaded from outside the repository". Those are two
modules wearing one number — the first is a **contract**, the second a
**mechanism**, and delivering one says nothing about the other. So the pair was
separated: the SDK takes 031 with `sdk`, and the ecosystem stays in the tail as
Module 035 with `extensions`, now depending on 031 because an extension consumes
the same public API a third-party plugin does.

## 3. What was built

Nineteen files across the package and its `services` subpackage, replacing a
planned-status stub that had stood since Module 001 — and the stub was stale,
describing the module as 032.

| File | Purpose |
|---|---|
| `version.py` | Three version numbers, compatibility checks, the deprecation mechanism |
| `errors.py` | Eleven stable codes, twelve exception types, one translation table |
| `identity.py` | The `sk-` request register and `Provenance` |
| `results.py` | `Response`, `Pagination`, `Page`; `Result`/`Ok`/`Err` re-exported |
| `context.py` | `RequestContext` |
| `capabilities.py` | `Capability`, `CapabilitySet`, import-based discovery |
| `config.py` | `AQRPConfig`, `ClientConfig`, `SessionConfig`, `ConnectionConfig` |
| `session.py` | `Session` and sixteen typed accessors |
| `client.py` | `AQRPClient`, `HealthStatus` |
| `guard.py` | Four structural checks over this package's own source |
| `services/base.py` | `Service` — the four steps, and the single delegation funnel |
| `services/data.py` | `DatasetService`, `ValidationService` |
| `services/evaluation.py` | `BacktestService`, `ExecutionService`, `PortfolioService`, `StrategyService` |
| `services/analysis.py` | `StatisticsService`, `RobustnessService`, `OptimizationService` |
| `services/research.py` | `ResearchService`, `KnowledgeService`, `MemoryService`, `AgentService` |
| `services/observability.py` | `ReportingService`, `MonitoringService` |
| `services/mt5.py` | `MT5Service` — twelve transport operations |
| `services/__init__.py` | The `SERVICES` registry |
| `__init__.py` | 65 exports |

## 4. The five decisions worth recording

**The boundary is a different shape from every other one in the platform.** Every
prior boundary restricts *reach*: the engine may not import the optimiser. That
instrument does not work here — the SDK is in layer 10 and is *permitted*
everything beneath it, and it should be. So the boundary denies two siblings
(`interfaces`, because the CLI is a consumer of the same services rather than a
dependency; `extensions`, because the dependency runs the other way) and then
checks the prohibition no import checker can express: **do not grow an
implementation**.

**Four checks, because a promise is not a guarantee.** `aqrp.sdk.guard` verifies
that every service declares a real delegation target inside Modules 001–030
(catching a future module's package even when it appears only as a string), that
the package imports no numeric or concurrency library, that it contains no
unbounded loop, wait, retry, cache or `atexit` hook, and that it holds nothing
mutable at module scope. The source scan reads **code lines only** — this
package's docstrings discuss retries and caches at length in order to explain why
it has none, and a checker that matched prose would make the documentation
unwritable. That exemption is itself smoke-tested.

**Exposing Module 021 is delegation; looping over it would not be.** Rule 3
forbids the SDK performing a parameter search. Module 021 is the platform's only
sanctioned search, sanctioned because it records every candidate it evaluated
including the discarded ones. `optimize()` calls it once with the caller's own
specification. A convenience that ran three searches and returned the best would
be a second search, unrecorded, above the layer built to record. There is
deliberately no `best()` accessor either — a selection applied afterwards by a
layer with no trial count is exactly what the trial count exists to prevent.

**The SDK reads identities; it does not mint them.** Modules 001–030 already
derive `ds-`, `bt-`, `mb-`, `mr-`, `qn-` and a dozen more. `Provenance.from_source`
carries the producing module's identity forward verbatim, and an artefact
publishing none gets an **empty** one. The `sk-` digest names the *request*. Two
identity systems would give two answers to "is this the same artefact?", and they
would disagree.

**`Result` is re-exported, not redefined.** The requested API names `Result`, and
`aqrp.core.result` has had `Ok`/`Err` since the first commit with half the platform
returning them. A second type of the same name is how a caller ends up holding two
incompatible `Result`s and finding out at a type check months later. `SDKError` is
genuinely new because no platform-wide stable error contract existed — and it
carries the original on `cause`, chained, so translation loses nothing.

## 5. How it was verified

Module 031 shipped as a **build-only** phase, as its contract instructs. No
dedicated unit, integration, adversarial, performance or coverage suites were
written. What was run:

| Check | Result |
|---|---|
| `ruff format --check` / `ruff check` | clean |
| `mypy --strict src/aqrp/sdk` | no issues in 19 files |
| `python scripts/check_architecture.py` | 676 modules, 3,720 imports, **0 violations** |
| `pytest tests/architecture` | 259 passed |
| `pytest --doctest-modules src/aqrp/sdk` | 39 passed |
| Manual smoke check | **186 assertions across 11 groups, 186 passed** |
| `pytest -m "not performance and not slow"` | **5,054 passed**, 5 skipped |

The eleven smoke groups: import without optional dependencies; client
construction; capability discovery; service discovery; request/response
serialisation; error mapping; deterministic identities; delegation to existing
modules; MT5 service availability handling; documentation and API examples;
architecture boundary verification. Full results are tabulated under *Module 031
gate results* in [PROJECT_STATUS.md](PROJECT_STATUS.md).

**Every guard was shown to fail as well as pass.** A service declaring no
delegation target is refused; one naming `aqrp.extensions` as a bare string is
refused; a file importing `numpy` is refused; one containing `while True` is
refused; and a file whose *docstring* mentions retries and loops is **not**
refused. A guard that has never failed is a guard nobody has tested.

## 6. What was NOT verified

**No service method has been exercised against a live platform run.** Delegation
was verified structurally — every target declared, importable and inside Modules
001–030 — and one real delegated call was made end to end
(`StatisticsService.available_metrics`, which returned Module 019's own specs with
its engine version on the provenance). The heavier paths — building a dataset,
running a backtest, driving an optimisation, connecting to a real terminal — were
verified by signature agreement with the modules they front, not by execution.

**Build verification is not equivalent to behavioural proof.**
[SDK.md](SDK.md) §14 lists every known limitation: the packages with no service in
API 1.0, in-memory pagination, deadlines carried but not enforced, no async
surface, provenance depending on the module publishing an identity, and capability
discovery establishing that a module *imports* rather than that it will work.

## 7. What Module 031 did not do

No AI, no ML, no embeddings, no semantic search, no optimisation algorithm, no
parameter search, no ranking, no strategy generation, no profitability scoring, no
autonomous trading, no autonomous research, no hidden loop, no hidden retry, no
hidden risk management, no future-module import. No new business logic of any
kind: every service method is an envelope around one delegated call.

Completed Modules 001–030 were not modified. One pre-existing line changed: the
contract test's completed-module range, from `[1..30]` to `[1..31]`, which is the
per-module close marker every module before this one has moved.
