# Roadmap

Thirty-seven modules from foundation to autonomous research. The machine-readable
form lives in [`architecture.yaml`](../architecture.yaml) and is checked against
this document by `tests/architecture/`; `aqrp architecture modules` prints the
current state.

## How to read this

**Complexity** is relative delivery size, not difficulty:

| | Meaning |
|---|---|
| **S** | Days. One well-understood component. |
| **M** | 1–2 weeks. Several components, one subsystem. |
| **L** | 3–6 weeks. A subsystem with real design work and a research surface. |
| **XL** | 6+ weeks. A subsystem the platform's value depends on. |

**Completion criteria** are the conditions under which a module may be declared
complete. They are deliberately concrete: "works" is not a criterion.

**Every module inherits these criteria** in addition to its own:

* the architecture contract passes;
* `ruff format --check`, `ruff check` and `mypy --strict` are clean;
* branch coverage of the module's own packages is ≥ 85%;
* every public callable has a Google-style docstring with `Args`/`Returns`/`Raises`;
* no `TODO`, no placeholder, no mock in shipped code (lint-enforced);
* `CHANGELOG.md` and `PROJECT_STATUS.md` are updated;
* previously completed modules still pass, unchanged.

---

## Phase I — Foundation

### Module 001 · Foundation & Architecture — **COMPLETE**

**Purpose.** Establish the structure, contracts and cross-cutting services
every later module builds on, and make the structure enforceable.

**Depends on.** Nothing.
**Owns.** `core`, `utils`, `architecture`, `domain`, `config`, `observability`,
`ports`, `plugins`, `bootstrap`, `interfaces`.
**Complexity.** L.

**Deliverables.**
- Layered architecture with an executable contract and a checker
- Error taxonomy, `Result`, identifiers, deterministic seeding, clocks
- Lifecycle manager, registry, dependency-injection container, event bus
- Layered configuration with typed validation, provenance and fingerprinting
- Logging with five channels, JSON/human formats and ambient context
- Metrics registry and timing instrumentation
- Domain primitives: `Instrument`, `Timeframe`, `Bar`, `BarSeries`
- Storage ports and filesystem adapters
- Plugin contract, discovery, ordering and registry
- Composition root and the `aqrp` CLI
- Four-tier test suite, CI, Docker, documentation set

**Completion criteria.** All met — see
[`PROJECT_STATUS.md`](PROJECT_STATUS.md) for the verified gate results.


### Module 002 · Core Types & Domain Models — **COMPLETE**

**Purpose.** Define the complete vocabulary of the platform: every value a
later module moves, stores, validates or reports, with serialisation and schema
versioning built in from the first record written.

**Depends on.** 001.
**Owns.** *(extends `domain`)*.
**Complexity.** XL.

**Deliverables.**
- `DomainModel`: validation at construction, dict/JSON round-tripping,
  type-directed deserialisation, generated JSON Schema, content fingerprinting,
  versioned envelopes with a migration hook
- 46 models across market structure, market data, execution, research inputs,
  research outputs, measurement, knowledge and artefacts
- 21 closed enumerations with the behaviour that would otherwise be branched on
  at every call site

**Completion criteria.** All met — every model round-trips through a dictionary,
JSON and a versioned envelope; every model is frozen, hashable and publishes a
schema; every documented invariant has a test that violates it and expects the
refusal; a model added by a later module is covered automatically by the sweep.

### Module 003 · Configuration Engine — **COMPLETE**

**Purpose.** Complete the configuration subsystem Module 001 began, so that a
deployment can be managed over time rather than only resolved once.

**Depends on.** 001, 002.
**Owns.** *(extends `config`)*.
**Complexity.** L.

**Deliverables.**
- `ConfigManager`: cache, explicit reload, change subscribers, strict validation
- `ConfigCache` keyed on the state of every consulted file
- `ConfigValidator`: semantic checks as a graded report, with a remedy on every
  finding
- `ConfigSectionRegistry`: typed per-module and per-plugin sections
- Schema versioning with a migration chain
- Environment detection, secret provider interface, encryption seam
- `research` and `benchmark` profiles

**Completion criteria.** All met — all five profiles resolve, validate and
fingerprint distinctly; a reload that fails leaves the running configuration
intact; a subscriber that raises is reported rather than aborting the reload; an
unclaimed module section is refused rather than ignored.

---

### Module 004 · Enterprise Logging Framework — **COMPLETE**

**Purpose.** Make a twelve-hour run observable while it happens and
reconstructable after it ends, without a single component reaching for a global
logger.

**Depends on.** 001, 003.
**Owns.** *(extends `observability`)*.
**Complexity.** L.

**Deliverables.**
- `TRACE` level (numeric 5) for per-bar, per-trial and per-statement detail
- Six channels — application, research, experiment, performance, audit,
  database — each with its own sink
- `LoggerFactory` and `LoggerManager`: injectable creation, per-logger policy,
  and the ability to *undo* it
- `AsyncLogHandler`: a bounded queue and one drain thread, dropping and counting
  rather than blocking a producer
- Size or midnight-UTC rotation, background gzip, age-based retention
- `LoggingMiddleware`: started/completed/failed records with one spelling of
  every field
- `ResourceSampler`: CPU, memory and thread state, omitting what the platform
  cannot measure
- `CrashReporter`: `sys.excepthook` *and* `threading.excepthook`, writing
  context, traceback and resource state as JSON
- Correlation, request, session and experiment identifiers on context variables

**Completion criteria.** All met — every channel routes to its own sink and
none dilutes the application log; a record emitted at `TRACE` in one component
does not raise another component's volume; asynchronous delivery loses nothing
within its queue capacity and reports what it drops beyond it; a worker thread
dying leaves a crash report naming the thread; a per-logger override applied at
start-up is reversed at shutdown; eight concurrent writers produce eight hundred
records each carrying the scope of the thread that produced it.

---

### Module 005 · Database Layer — **COMPLETE**

**Purpose.** Give the platform a store that answers questions *across* runs —
which configurations produced a Sharpe above 1.5 and passed validation — which
is the query an autonomous platform needs most and the one per-run artefact
files cannot serve.

**Depends on.** 001, 002, 003, 004.
**Owns.** `database`.
**Complexity.** XL.

**Deliverables.**
- SQLite and PostgreSQL dialects: the only modules that know SQL differs
- `Database`: connection pool, retry, statistics, health checks
- `UnitOfWork`: the only place a transaction begins or ends, with savepoint
  nesting and whole-transaction retry
- `Repository`: CRUD, bulk write, streaming, filtering, sorting, pagination,
  search, duplicate detection — implemented once
- Seventeen repositories: experiments, strategies, indicators, trades, orders,
  signals, optimisation jobs, validation results, Monte Carlo results,
  walk-forward results, reports, knowledge, memory, failure history, research
  sessions, charts, metrics
- `Query`: an immutable specification; column names validated, values bound
- Checksummed migrations applied in one transaction, with schema versioning
- Backup, restore, vacuum, integrity check, pruning
- `aqrp db` command group and a database probe in `aqrp doctor`

**Completion criteria.** All met — an experiment and its trades commit together
or not at all; 50,000 trades write in one transaction and stream back without
materialising the result; a failed batch leaves nothing behind; a backup taken
while writing restores to a database that passes its own integrity check; a
database newer than the code is refused rather than opened; an edited migration
is reported as drift; twelve concurrent writers on a pool of four all commit;
and no statement in the package interpolates a caller's value into SQL, asserted
by parsing the source.

---

## Phase II — Data and market model

### Module 006 · Enterprise Market Data Loader — **COMPLETE**

**Purpose.** Turn whatever a vendor actually sends into one internal series,
without guessing silently and without abandoning a hundred-million-row file
because forty rows of it are malformed.

**Depends on.** 002, 003, 004, 005. **Owns.** `data`. **Complexity.** XL.

**Deliverables.**
- Ten source formats: CSV, TSV, MetaTrader 5, TradingView, headerless
  positional, gzip, zip, Parquet, Arrow IPC (Feather), SQLite/PostgreSQL
- Sniffing for format, compression, encoding, delimiter, quote, decimal mark,
  thousands mark, header row, column roles, timestamp pattern, epoch unit,
  day/month order, symbol and timeframe — each with evidence and a confidence
- `BarChunk`: a columnar block of bars, ~48 bytes each ([ADR-0011](adr/0011-the-columnar-chunk-is-a-domain-type.md))
- Streaming readers with chunking, cancellation, checkpoints and resume
- A rejection taxonomy: eleven kinds, counted, sampled and rate-thresholded
- Size-bounded chunk cache, invalidated on source mtime and size
- Dataset profiling: cadence, ranges, percentiles, run in one pass
- `aqrp data inspect | load | check | convert`

**Completion criteria.** All met. A file in every supported format yields the
same series; a file carrying one instance of each damage kind loads its good
rows and classifies the rest; streaming a million rows peaks under 32 MiB; a
cancelled load resumes to a byte-identical result.

### Module 007 · Data Cleaning & Data Quality Engine — **COMPLETE**

**Purpose.** Decide whether a series is sound, say precisely what is wrong with
it, and repair only what can be repaired without inventing prices.

**Depends on.** 002, 003, 004. **Owns.** `quality`. **Complexity.** L.

**Deliverables.**
- Eleven rules across four families — structure, OHLC, statistical, calendar —
  each declaring when it does *not* apply and why
- Twenty-four finding kinds in three severities; fatal blocks use outright
- A cleaning pipeline whose every correction is recorded in an audit log, with
  an explicit `invents_data` flag and a ceiling on interpolation
- A 0–100 quality score, deducted in proportion to the share of bars affected,
  scaled by the confidence of the finding, and forced to zero by anything fatal
- Streaming analysis, so a series is judged without being materialised

**Completion criteria.** All met. A clean weekend-observing FX series scores
100 with only informational findings; a series with injected faults is reported
as unusable and names each fault; cleaning makes it usable and says exactly
what it did; nothing is modified silently.

### Module 008 · Market Session Engine — **COMPLETE**

**Purpose.** Encode when markets are open, in whose clock, and what part of the
trading day a bar belongs to — so that no study averages the Tokyo session
together with London and calls the result a market.

**Depends on.** 002, 003, 004, 006. **Owns.** `sessions`. **Complexity.** XL.

**Deliverables.**
- Four reference frames — UTC, local, broker, exchange — and exact conversion
  between them, accepting fixed offsets as well as IANA regions
- Daylight-saving transition discovery, and stated policies for the hour a
  spring-forward skips and the hour an autumn fall-back repeats
- Trading calendars as *rules*: fixed-date, nth-weekday, Easter-relative and
  offset holidays with five weekend observances, plus half days; thirteen
  built-in venues, each documenting what it omits
- Session definitions in seven kinds, with the four macro FX sessions, the
  London–New York overlap, the Tokyo–London transition, four kill zones and the
  Asian range
- Catalogues for all seven supported asset classes, and eleven exchange
  profiles
- `SessionEngine`: current, next, previous, open, close, minutes until either,
  trading week, labels, filtering, day classification
- Vectorised per-candle labelling, masks and features
- Expected and measured session profiles, and the disagreements between them

**Completion criteria.** All met — session boundaries hold their local time
across every 2026 transition in four zones; the NYSE 2026 calendar matches the
published one exactly; the vectorised and scalar labelling paths agree bar for
bar; a million bars label in about a second.

### Module 009 · Resampling Engine — **COMPLETE**

**Purpose.** Convert between timeframes correctly — ticks to any bar and any bar
to any coarser one — with the provenance to prove what each output bar was
built from.

**Depends on.** 002, 003, 004, 006, 008. **Owns.** `resampling`. **Complexity.** L.

**Deliverables.**
- A timeframe legality predicate over three classes (tick, fixed, calendar) that
  names the reason a conversion is refused
- Three bucket planners: fixed (epoch arithmetic), calendar (local date in a
  stated zone), session-anchored (one bar per session occurrence)
- A `reduceat` aggregation kernel, plus auxiliary-column aggregation for spread,
  tick volume and real volume by declared policy
- `ResampleRule`: everything about a conversion in one recorded value
- Four execution modes — vectorised, chunked, streaming, parallel — that agree
- Per-bar metadata: source count, expected count, completeness, gap flags
- Six-invariant output validation against the input that produced it

**Completion criteria.** All met — a New York day is 23 hours on the
spring-forward Sunday and 25 on the fall-back; February has 28 days and 29 in a
leap year; the four modes produce identical bars at a million rows; ten million
bars convert at about 15 million bars/second.

### Module 010 · Contract Roll & Corporate Actions Engine — **COMPLETE**

**Purpose.** Encode an instrument's identity *over time*: which contracts a
continuous series is stitched from, and what a corporate action does to a price
history. Every failure in this subject produces a plausible chart, so the module
exists to make each of them either impossible or loudly visible.

**Depends on.** 002, 003, 004, 006, 008. **Owns.** `instruments`.
**Complexity.** XL.

**Deliverables.**
- Futures contract identity: `ContractMonth`, `FuturesContract`,
  `ContractSeries`, and expirations as **rules** resolved against a trading
  calendar — three rule shapes, six shipped roots across four venues
- `roll_deadline`: first notice for a physically settled contract, last trading
  day for a cash-settled one, so one rule expression serves both
- Seven roll triggers plus a `DEADLINE` outcome, with confirmation windows and a
  delivery-notice buffer no trigger may cross
- One adjustment algebra — `adjusted = raw × ratio + offset` — covering rolls,
  splits, dividends, rights issues and spin-offs alike, composed by suffix
  products in one vectorised pass
- `AdjustedSeries`: carries the fingerprint of everything applied and **refuses**
  a repeat, because a split applied twice has no visible symptom
- Continuous series with a per-bar contract index, segment ranges and the
  printed prices one call away
- Thirteen corporate-action kinds with content-derived identifiers; identity
  timelines through ticker changes, mergers, acquisitions and delistings
- An audit that records what was **not** done as prominently as what was, and a
  reproducible preparation whose spec fingerprints every input

**Completion criteria.** All met — an adjusted series reconstructs the
unadjusted one exactly, proved over random schedules; a rolled continuous series
states which contract each bar came from; the same adjustment cannot be applied
twice; an action the engine cannot correct is recorded with its reason and makes
the result report itself unusable.

---

## Phase III — Computation

### Module 011 · Feature Engineering Engine — **COMPLETE**

**Purpose.** Turn bars into model inputs, and turn the *recipe* into something a
study can record, re-run and be held to. A feature matrix is a wall of floats,
and every way of getting one wrong produces a wall of floats that looks correct.

**Depends on.** 002, 003, 004, 006, 008, 009. **Owns.** `features`.
**Complexity.** XL.

**Deliverables.**
- Twenty-eight vectorised kernels: additive reductions from cumulative sums so a
  500-period mean costs what a 5-period one does, order statistics from
  stride-trick views, variance centred before accumulation, and a blocked closed
  form for the exponential mean
- Fingerprinted `FeatureSpec` with normalised parameters and derived names; a
  read-only `FeatureFrame` carrying metadata on every column
- Eighty-nine features in twelve families, all registered through the same
  decorator a deployment uses for its own
- A dependency graph with levels for parallelism and warm-up composed **along
  the chain**; unsatisfied inputs, duplicate columns and cycles refused before
  any work starts
- Three execution modes — vectorised, level-parallel and streaming — with the
  unbounded-memory features named rather than quietly excepted
- Rolling-by-default scaling, winsorisation, outlier detection and missing-value
  policy; a byte-bounded cache keyed on specification *and* input; model-free
  selection and importance hooks
- Seven validation checks that run by default

**Completion criteria.** All met — a feature set reconstructs bit-identically
from its recorded specification; the vectorised and parallel modes agree
exactly and the streaming mode agrees for every bounded-window feature; label
construction is the only place look-ahead occurs and is proved so by sweeping
the whole catalogue against a truncated series; warm-up is composed along the
chain and trimming removes exactly it.

### Module 012 · Indicator Engine — **COMPLETE**

**Purpose.** Turn Module 011's kernels into the *named conventions* a strategy
asks for, and prove that each one is the convention it claims to be. What this
module owns is **convention**, not computation: that RSI is fourteen periods on a
Wilder average seeded from a simple mean, that MACD is 12/26/9, that a Bollinger
band is two *population* standard deviations of a twenty-period simple mean
([ADR-0014](adr/0014-features-before-indicators.md)).

**Depends on.** 006, 008, 009, 011. **Owns.** `indicators`. **Complexity.** L.

**Deliverables.**
- A strict indicator contract: name, version, category, parameter schema,
  outputs with per-output warm-up and dtype, look-ahead class, streaming
  semantics, declared reuse and a stated formula and reference
- Thirty-eight conventions producing fifty-four columns across six categories,
  every one of them registered as a Module 011 feature under the reserved
  `indicator` family ([ADR-0015](adr/0015-indicators-are-bound-features.md)), so
  the graph, the warm-up composition, the cache, the execution modes and the
  leak check exist once rather than twice
- A registry with lookup, search, categories, metadata, parameter validation and
  versioned replacement; `register_indicator` as the only registration path
- Strongly typed parameters with bounds and cross-parameter constraints, and no
  silent correction of any of them
- Warm-up derived from the parameters by a two-operation algebra — chained
  stages add, parallel branches take the longest — never written as a constant
- A bar-at-a-time incremental path that is a bounded *replay* of the vectorised
  computation rather than a second recurrence
  ([ADR-0016](adr/0016-the-incremental-path-is-a-bounded-replay.md))
- An indicator cache keyed on the convention's version, the symbol and the
  timeframe as well as the specification and the input
- Five new Module 011 kernels the catalogue needed and the feature engine did
  not yet have, added there rather than here

**Completion criteria.** All met — every convention matches two independent
references (explicit loops written from the published formulas, and a forty-bar
analytic fixture whose every value is closed-form) to 1e-9; every indicator is
swept against a truncated series and a deliberately forward-looking control is
asserted to fail that sweep; the vectorised, parallel, chunked and bar-at-a-time
paths agree exactly for every bounded-window indicator and the exceptions are
named and classified; no rolling arithmetic is implemented here that
`aqrp.features` already implements, enforced by an architecture test that reads
the catalogue's source.

### Module 013 · Backtest Engine Core — **complete**
**Depends on.** 006, 008, 009, 011, 012. **Owns.** `engine`. **Complexity.** XL.

The event-driven replay loop driving a `SimulationClock`. Delivered:

- A cursor-bounded market view in which a positive offset raises rather than
  returning a number, so look-ahead through the API is unexpressible
- The strategy and execution-model protocols Modules 014 and 016 will satisfy,
  declared here ([ADR-0018](adr/0018-the-engine-declares-the-protocols-it-consumes.md))
- Order, position and account engines with the accounting identities asserted on
  every bar, and the ledgers reconciled against the account before a result is
  returned
- Four named intrabar policies, the gap rule written once, and a conservative
  default for every decision that can flatter a strategy
- A run manifest built before the first bar, hashing the dataset by its bytes

**Completion criteria.** All met — a strategy cannot access data beyond the
current bar, proved by test at every entry point that returns a price; a run over
a prefix agrees with a run over the whole series at every shared instant, and a
deliberately whole-series-normalising control is asserted to fail that check;
identical inputs produce identical equity curves and identical trade
identifiers, and eight kinds of change each alter the run's fingerprint; the
loop is linear in the series and in the number of orders, measured rather than
assumed. See [BACKTEST.md](BACKTEST.md).

**Boundary.** This module *evaluates*; it does not *search*. It executes exactly
the one strategy and the one configuration it is given, and never generates,
mutates, ranks, selects or optimises a strategy, never explores a parameter
space, and never silently changes a rule, a cost assumption or a trade — all of
which belong to Modules 016 and 019–026, which call into it. N strategies are N
calls made by the caller. Declared in `architecture.yaml` under `boundaries:`,
enforced as a `boundary` violation by the architecture checker, and recorded in
[ADR-0017](adr/0017-the-backtest-engine-evaluates-and-does-not-search.md). The
completion checklist is in [BACKTEST.md](BACKTEST.md#8-completion-checklist).

### Module 014 · Execution & Transaction-Cost Models — **complete**
**Depends on.** 013. **Owns.** `execution`. **Complexity.** L.

Spread, commission, slippage, partial fills, rejections, latency. Delivered:

- A catalogue satisfying Module 013's protocols — three spread models, three
  slippage models, three impact models, three commission shapes, three fee
  shapes, six liquidity constraints and three latency models — each a separate
  composable object with one responsibility
- Four new protocols (`FeeModel`, `MarketImpactModel`, `LiquidityModel`,
  `LatencyModel`) declared by the module that consumes them, extending ADR-0018's
  rule rather than duplicating Module 013's four
- A nine-line cost breakdown per fill in which `gross_price_impact` is computed
  from the prices and `price_cost` from the components, so the two must agree
- The remainder decision Module 013 left open, resolved and enforced twice
  ([ADR-0020](adr/0020-a-partially-filled-remainder-follows-its-time-in-force.md))
- Re-costing: a recorded order stream re-priced under a different model without
  re-running the strategy, with a digest proving the decisions did not move

**Completion criteria.** All met — every cost model is a pure function of order,
bar and instrument, with no cached state, asserted by the re-costing tests
themselves; a recorded order stream is re-costed under a different model without
re-running the engine, and the stream's digest is unchanged while its economics
are not; the reference execution model reproduces `ImmediateExecutionModel`
exactly under its defaults, for every order shape against every bar shape;
89 reference figures are derived by hand from the fixture prices; costs are
directionally symmetric across sides, sizes, prices and win/loss; the engine's
three cost buckets reconcile exactly with the breakdown's five over a whole run;
linearity is measured, not assumed. See [EXECUTION.md](EXECUTION.md).

**Boundary.** This module *models execution*; it does not *decide what to
trade*. No strategy generation, mutation, ranking or selection, no parameter
search, no walk-forward, no Monte Carlo discovery. It holds no portfolio state.
Declared in `architecture.yaml` under `boundaries:`, enforced as a `boundary`
violation, and verified against the source tree from both directions. The two
minimal Module 013 seams it needed are recorded in
[ADR-0019](adr/0019-module-014-extends-two-module-013-seams.md).

### Module 015 · Portfolio Accounting & Risk — **complete**
**Depends on.** 013, 014. **Owns.** `portfolio`. **Complexity.** L.

Positions, cash, margin, P&L, exposure, drawdown, sizing and limits. Delivered:

- Two explicit position models — netting by default, hedging as a separate
  policy with a stated first-in, first-out close rule — never mixed, both
  satisfying one `PositionLedger` protocol
- Module 013's accounting engine *reused*: its three identities are asserted on
  every mark by the same code that asserts them inside a backtest, and the
  integration suite reconciles equity, realised profit and every cost bucket
  against a real run
- Risk evaluated on the **projected** portfolio — current state plus proposed
  order — because a rule reading only the current state permits its own limit to
  be exceeded exactly once
- Thirteen configurable limits as independent objects, each with its own unit,
  built from a table an architecture test walks against the configuration, so a
  limit that nothing enforces fails the build rather than silently passing
  everything
- Four deterministic risk states, in which only the two *loss* limits halt and a
  halt never refuses a protective exit — a reversal counting as risk-increasing,
  because it ends with exposure the other way
- An audit trail in which every decision carries the order, the snapshot, the
  projection, and one result per rule with its current value, projected value and
  limit; there is no path that returns "risk failed"
- Nothing fabricated: no correlation without data, no exchange rate without a
  source, no sector inferred from a ticker, no stop invented for an order that
  declared none, no invalid limit clamped into range
- One narrow, additive Module 013 seam — a `PortfolioObserver` protocol and one
  defaulted request field
  ([ADR-0021](adr/0021-the-engine-notifies-a-portfolio-observer.md))

**Completion criteria.** All met — the accounting identities hold after every
event, asserted at the event that would first break one rather than at the end
of a run; a closed position nets exactly and a reversal produces one completed
trade plus a new position; risk limits cannot be bypassed by a strategy, by
splitting an order, by trading a second instrument, by claiming `reduce_only`,
or by a zero-size order laundering a halt — each tested adversarially. Seventeen
reference fixtures are derived by hand from the arithmetic; future prices, future
fills and future exchange rates are injected deliberately and proved unused; the
same event stream reproduces every position, figure and decision; linearity is
measured, not assumed. See [PORTFOLIO_RISK.md](PORTFOLIO_RISK.md).

**Boundary.** This module *holds state and applies rules*; it does not *decide
what to trade*. No strategy generation, mutation, ranking or selection, no
signals, no forecasts, no parameter search, no ML, no research orchestration.
Declared in `architecture.yaml` under `boundaries:`, enforced as a `boundary`
violation, and verified against the source tree from both directions. The
argument is sharper than Module 014's: a cost model chosen to flatter a result
leaves no trace in an equity curve, and a limit widened to admit the trade it was
about to refuse leaves no trace anywhere at all.

### Module 016 · Strategy Framework — **complete**
**Depends on.** 008, 011, 012, 013, 014, 015. **Owns.** `strategies`. **Complexity.** XL.

The layer where a trading idea is finally written down, and the narrowest one in
the platform: it turns what was knowable at an instant into what an explicitly
declared rule wants to do, and stops there. Delivered:

- A declaration every rule makes before it runs — universe, typed parameters,
  and the Module 012 indicators and Module 011 features it reads — from which
  the warm-up is *composed*, the run's columns are built, the context is
  restricted, and an identity is derived that includes the version of every
  indicator convention the rule reads
- `DecisionContext`: the whole of a rule's world, in which prices arrive through
  Module 013's cursor-bounded views, only the declared universe and the declared
  columns are reachable, the account and positions are frozen records, and the
  engine context is reachable through no public member
- A signal that is not an order: a rule concludes, and a `SignalTranslator`
  expresses the conclusion — so two rules with identical signals are comparable
  and one rule runs at two sizings unedited. A reversal is two intents, and
  `EXIT` is terminal for its bar
- Sizing as a *request*: five bases mapped onto Module 015's four sizers through
  a seam containing no arithmetic, with an unavailable size recorded as a
  decline rather than replaced
- Explicit, serialisable, digest-verified state, and a snapshot from which a
  rule resumes to the decisions a continuous run would have made
- A bounded journal of every conclusion, every submitted request and every
  request declined before submission — the one class of refusal Module 013
  never sees
- Four reference rules that are fixtures rather than advice, at published
  conventional parameters, naming no instrument
- One narrow Module 013 seam: the engine now calls the `on_fill` hook it has
  declared since Module 013 shipped and never invoked
  ([ADR-0022](adr/0022-the-engine-calls-the-fill-hook-it-declares.md))

**Completion criteria.** All met — a rule cannot read an instrument or a column
it did not declare, cannot reach the engine context, and cannot emit an intent
before its composed warm-up bar, each proved by test; a run over a prefix agrees
with a run over the whole series at every shared instant for every reference
rule, and a deliberately whole-series-normalising control is asserted to fail
that check; every one of eighteen malformed order intents is refused with a
typed error rather than repaired; the same specification produces identical
intents, identical identifiers and identical state digests across runs, and a
rule resumed from a digest-checked snapshot produces the decisions the
continuous run did; a hand-derived twelve-bar table fixes every first signal,
entry, reversal and bracket figure, and the catalogue is cross-checked against
explicit loops written from the published formulas; scaling is measured, not
assumed. See [STRATEGIES.md](STRATEGIES.md).

**Boundary.** This module *declares* a strategy; it does not *discover* one. No
strategy generation, mutation, ranking, scoring or selection; no parameter
search of any kind; no walk-forward, Monte Carlo, genetic search, ML or research
orchestration; and `period = 20` means exactly twenty. `run_strategy` takes one
rule and returns one result. Declared in `architecture.yaml` under `boundaries:`,
enforced as a `boundary` violation, and recorded in
[ADR-0023](adr/0023-a-strategy-is-declared-not-discovered.md). The argument is
sharper than Module 013's: the engine could only distort *how a rule was
measured*, whereas a strategy layer that could reach a search module could
distort *what the rule is* — and a rule selected from ten thousand candidates is
indistinguishable in every artefact from a rule somebody wrote down.

---

## Phase IV — Evaluation

### Module 017 · Research Dataset Engine — **complete**
**Depends on.** 006, 008, 009, 010, 011, 012. **Owns.** `datasets`. **Complexity.** L.

The join between "one series" and "a body of evidence": a named, described,
fingerprinted `instrument × timestamp × column` dataset that an experiment is
defined against and re-created from a record. Delivered:

- A `DatasetSpec` that names everything and infers nothing important — universe,
  coverage, timeframe, alignment, missing-data policy, adjustment, features,
  indicators, labels, warm-up policy and split — fingerprinted over all of it,
  *including the version of every Module 012 convention it reads*
- Two identities rather than one: a `dataset_id` derived from configuration
  alone, and a `dataset_version` incorporating the content digest, so a vendor's
  restatement changes the second and not the first — the only place a
  restatement is visible
- Feature/label separation enforced in three places — refused at declaration,
  derived from the column's role rather than a flag, and refused again by
  `Dataset.view` unless a caller types out `allow_labels=True`
- Three alignment policies over instruments that do not share a calendar, each a
  set operation over the instruments' own instants rather than a generated
  calendar, with a per-instrument `present` column so an absent bar and a `nan`
  price stay distinguishable
- Four missing-data policies with no default, of which exactly one can produce a
  value the market did not — permitted only for named, non-price columns, counted
  per column, and reported as `CONTAINS INVENTED DATA`
- A warm-up account recording three starts and two ends whatever the policy does
  to the frame, and naming the column costing the most sample
- Chronological splits with purge and embargo, no shuffle option, and a
  **refusal** to build a labelled dataset whose purge is narrower than its label
  horizon
- A dataset cache keyed on the specification, the *live* source's revision and
  the engine's version, bounded in bytes and entries, and never global
- A research snapshot carrying the manifest plus the resolved definition of every
  computed column, which is what answers "would this rebuild identically?" for
  the one change no data digest can detect

**Completion criteria.** All met — the same source and specification produce
identical schema, ordering, identity, warm-up and split boundaries, proved by
rebuilding; a forward-looking factory cannot be declared as a feature, cannot
appear in a decision-time view, and cannot reach `matrix()`; a split whose purge
is narrower than the label horizon raises rather than building; a forward fill is
refused for a price column and every value it produces is counted; and the
package contains no rolling arithmetic, no calendar and no adjustment factor,
because every computation is Module 010's, 011's or 012's. See
[DATASETS.md](DATASETS.md).

**Boundary.** This module *constructs* a dataset; it does not *search* for one.
No feature selection, no timeframe search, no split search, no ranking of
candidate datasets, no model selection. It is additionally forbidden the four
evaluation layers below it — the engine, the cost models, the portfolio and the
strategy framework — because a dataset that could read a backtest result could be
shaped to fit one. Declared in `architecture.yaml` under `boundaries:`, enforced
as a `boundary` violation, and recorded in
[ADR-0025](adr/0025-a-dataset-is-constructed-not-searched.md). The argument is
the sharpest of the five: the layers below could distort how one rule is
measured, whereas a chosen dataset contaminates every result computed on it —
including the validation that was meant to catch a chosen rule.

### Module 018 · Data Validation & Quality Engine — **complete**
**Depends on.** 007, 008, 010, 011, 012, 017. **Owns.** `validation`. **Complexity.** L.

The quality-control layer between a built dataset and everything that would draw
a conclusion from it. It answers one question — *can this dataset be trusted for
the intended research purpose?* — and refuses the rest. Delivered:

- 77 composable rules across fourteen families, each a class with a stable
  identifier, a category, a scope and its own version — no giant validator
  function, and a rule added to a family becomes active in every profile covering
  that family the moment it is registered
- A typed finding rather than a string: rule identifier, severity, category,
  dataset identity, instrument, column, rows, instants, the condition required
  and the value that failed it, plus machine-readable metadata and a confidence
  below 1.0 on everything a threshold produced
- Severity and category as **separate axes**, with `DATA_LEAKAGE` and `ANOMALY`
  broken out on the report itself — for opposite reasons: a leakage finding
  buried among four thousand weekend gaps has not been reported, and an anomaly
  counted among the errors has been over-reported
- Five profiles — `MINIMAL`, `STANDARD`, `RESEARCH`, `BACKTEST`, `STRICT` —
  selecting rules by category rather than by name, promoting severities upward
  only, and each deciding at which severity the gate blocks
- Missing data **classified before it is counted**, into expected, suspicious and
  invalid, against the calendar the dataset declared through Module 008 — and
  with no declared market nothing is expected, because inventing a calendar to
  make the report quieter would invent the fact the report exists to state
- Leakage checked structurally in five places: a label reachable at decision
  time, a feature depending on a label, a label holding a value its horizon
  cannot reach, a purge narrower than the label horizon, an embargo narrower
  than it
- A deterministic `validation_config_id` and `validation_report_id` derived from
  the dataset's identity *and version*, the profile, the whole configuration and
  a digest over every rule's version — and from nothing else, so a report is
  identical whoever ran it and whenever
- A report cache keyed on all four, and an explicit fail-closed gate:
  `report.require_valid()` raises with the blocking findings attached
- `aqrp validate dataset | schema | report | rules | profiles`, human and JSON,
  exiting non-zero when the gate refuses

**Completion criteria.** All met — the same dataset build and configuration
produce identical findings, ordering, identity and fingerprint, proved by
re-running; a creation timestamp exists as metadata and reaches neither; a fatal
finding blocks consumption under every profile; a rule that raises becomes a
finding rather than suppressing the other seventy-six; a rule that cannot judge a
dataset is recorded as *skipped* rather than *passed*; and the package holds no
calendar, no adjustment factor, no feature recurrence and no dataset
construction, because every one of those is Module 008's, 010's, 011's or 017's.
See [VALIDATION.md](VALIDATION.md).

**Boundary.** This module judges **data**, never profitability. It does not
search for a strategy or a dataset, does not rank anything, does not optimise
anything, and no threshold in it was chosen by measuring anything. It is
forbidden the four evaluation layers below it — the engine, the cost models, the
portfolio and the strategy framework — and the performance statistics beside
them, for the same reason Module 017 is: a validator that could read a backtest
result could be tuned until it certified whatever made money. Declared in
`architecture.yaml` under `boundaries:`, enforced as a `boundary` violation, and
recorded in [ADR-0026](adr/0026-data-validation-is-module-018.md).

### Module 019 · Performance Statistics — **complete**
**Depends on.** 013, 014, 015. **Owns.** `statistics`. **Complexity.** L.

The measurement layer. It turns a completed result into numbers, and it refuses
everything else. Delivered:

- **137 metrics across eight namespaces** — `return` (15), `risk` (19, of which
  seven are risk-adjusted), `drawdown` (15), `trade` (25), `distribution` (26),
  `exposure` (13), `cost` (11), `benchmark` (13) — each a value carrying a stable
  identifier, a definition written in full, a unit, its declared inputs, its
  annualisation and benchmark and trade dependencies, and its own version
- **Annualisation begins undeclared.** There is no 252, 365 or 8 760 in the
  package that is not attached to a constructor a caller invoked by name, and
  every annualised metric reports `UNDEFINED` until one is. The risk-free rate
  begins at zero and *records* that it did
- **Three statuses, and none of them is a zero.** `UNDEFINED` (every input was
  there and the mathematics has no answer) and `NOT_APPLICABLE` (an input the
  metric declares was never in the source) are separate, each carrying the reason;
  a zero denominator produces a status rather than an infinity unless a caller
  sets `UndefinedPolicy.INFINITE` by name
- **The whole drawdown path**, reconstructed peak-to-peak with troughs, recoveries
  and open episodes, and every aggregate reading that reconstruction rather than
  re-scanning the curve
- **Trade statistics from trade records only**, net of costs, with break-even as
  its own count and streaks in closing order
- **Recorded economics analysed, never re-modelled** — a component the source did
  not record is absent rather than `0.00`, and market impact and venue fees become
  measurable only when Module 014's `CostBreakdown` records are supplied
- **Caller-supplied breakdowns**: long/short (skipping a side never traded),
  groupings over a closed set of recorded trade attributes, and calendar grains
  down to the hour — with sessions taken from caller-supplied labels because a
  session boundary is Module 008's
- **An explicitly supplied benchmark or none.** No automatic selection, and a
  misaligned benchmark is reported rather than resampled
- A deterministic `config_id`, `metric_set_id` and `result_id` derived from the
  source's identity, version and column digest, the configuration, every selected
  metric's full specification, the benchmark and the engine version — and from
  nothing else; a bounded LRU cache keyed on all six
- `aqrp statistics list | show | compute | conventions`, human and JSON

**Completion criteria.** Conventions live in the metric's own metadata rather than
in prose; the same source, configuration and metric definitions produce the same
identifier, the same values in the same order and the same fingerprint, with the
creation time reaching none of them; and the seventh research boundary is declared
and machine-checked. **Not yet met:** "every metric matches a hand-computed
example" — Module 019 shipped as a build-only phase and its four test tiers are
deferred to the platform-wide validation pass. See [STATISTICS.md](STATISTICS.md).

**Boundary.** This module **measures**; it does not judge and it does not choose.
It never generates, mutates, ranks, scores, selects or optimises a strategy, never
searches a parameter space, never compares two results and never returns a best of
anything — and it chooses no benchmark, period, subset or grouping. It is the only
one of the seven boundaries that runs solely *upward*: the evaluation layers below
it are permitted, because a completed result is precisely what it reads. Declared
in `architecture.yaml` under `boundaries:` and recorded in
[ADR-0027](adr/0027-performance-statistics-measure-and-do-not-rank.md).

### Module 020 · Strategy Validation & Robustness — **complete**
**Depends on.** 013, 014, 016, 017, 018, 019. **Owns.** `robustness`.
**Complexity.** XL.

The validation layer above the measurement layer: does a completed result stay
credible under perturbations *the caller specified*? Delivered:

- **21 checks across all 15 robustness dimensions** — sample stability (date,
  index, rolling and session windows), temporal stability, execution-cost,
  slippage, spread and commission sensitivity, trade-order sensitivity, trade
  influence, regime stability, parameter sensitivity, data-quality and
  missing-data sensitivity, start/end-date sensitivity, instrument attribution
  and long/short stability — each carrying its definition, its declared inputs,
  its **limitations** and its own version
- **Every perturbation is a value the caller wrote down.** No `sweep`, no `grid`,
  no `range`, no `product`, no `split` — nine multipliers means nine
  `PerturbationSpec` values, and all nine appear individually in the result. *A
  scenario the caller did not write down cannot exist*
- **No perturbation can reach a measurement.** An applier is handed a
  specification and a context and has no path to a number, so the anti-search rule
  is enforced by the call graph rather than only asserted
- **One immutable baseline**, identified by source, version, column digest,
  strategy fingerprint, dataset build and validation report; every scenario points
  at it, and nothing in the package writes to a result, a dataset or a strategy
- **Three derivation primitives** — a masked view, a trade-reconstructed path and
  a cost-adjusted curve — with the mask policy (`DROP_SPANNING` / `HOLD_FLAT`)
  named, recorded and in the identity, and **no forward fill or interpolation
  anywhere**
- **Trade scenarios compare against the baseline reconstructed the same way**, so
  a report measures the perturbation rather than the reconstruction
- **Costs through Module 014 or not at all** — the re-costing path holds decisions
  fixed and re-prices them; the multiplier path scales only components the source
  actually *recorded*, and one it did not record is **skipped** rather than scaled
  from zero
- **Provenance on every scenario** — `PREDEFINED` / `USER_SPECIFIED` /
  `DATA_DEPENDENT` / `UNDECLARED`, in the fingerprint, counted in the summary, and
  never upgraded to innocent
- **Four statuses and none of them is a pass** — evaluated, skipped, undefined,
  failed, each with its reason, none hidden; a threshold on a metric a scenario
  could not measure is `UNDEFINED`, never satisfied
- **No robustness score and no default threshold.** Deterministic counts and order
  statistics only; a caller supplying no rule gets numbers and no verdict
- Deterministic `rc-`, `sc-`, `rx-` and `rr-` identifiers derived from inputs
  alone — the baseline is *inside* the scenario identity — a bounded LRU cache
  keyed on all six components, and one measurement per distinct view
- `aqrp robustness list | show | analyze | policy`, human and JSON

**Completion criteria.** Scenarios are specified rather than generated, and the
package offers no API by which one could be; the same baseline, configuration and
experiments produce the same identifier, the same scenarios in the same order and
the same fingerprint, with the creation time reaching none of them; the trial
count is recorded per question; and the eighth research boundary is declared and
machine-checked. **Not yet met:** "a known overfit strategy is rejected; a
known-good strategy is not" — that is a *verdict* criterion, and this module
deliberately publishes no pass mark by which to reach one; it belongs with the
inferential layer below. Module 020 also shipped as a build-only phase and its
four test tiers are deferred to the platform-wide validation pass. See
[ROBUSTNESS.md](ROBUSTNESS.md).

**Scope changed by [ADR-0028](adr/0028-robustness-validates-and-does-not-search.md).**
This entry previously named walk-forward, combinatorial purged cross-validation
with embargo, Monte Carlo permutation, the deflated Sharpe ratio and the
probability of backtest overfitting. Four of those are **significance claims**,
and each rests on a distributional model quoted downstream as though it were a
fact. They also share a precondition — an honest trial count, aggregated per
question — which is exactly what this module now produces and nothing before it
did. So 020 delivers the deterministic layer with **no correction and no
significance claim of any kind**, both limitations written into every result
document, and the inferential layer is deferred to a module built on top of it.
Walk-forward's *mechanism* is here (chronological segments, rolling windows,
out-of-sample measurement); what is absent is the part that re-fits a parameter on
each fold, which is a search and belongs to Module 021.

**Boundary.** This module **validates**; it does not search and it does not
choose. It never generates, mutates, ranks, scores, selects or optimises a
strategy; never searches a parameter space, a window, a start date, a multiplier
or a threshold; never runs a strategy at all; and never chooses which perturbation
to apply. Like Module 019 it *is* permitted the evaluation layers below it,
because completed evidence is precisely what it reads. Declared in
`architecture.yaml` under `boundaries:` and recorded in
[ADR-0028](adr/0028-robustness-validates-and-does-not-search.md).

**Why the package is `robustness` and not `validation`.** Module 018 validates a
*dataset*; this validates a *result*. Both were called "validation" and only one
could own the name — see [ADR-0026](adr/0026-data-validation-is-module-018.md).

### Module 021 · Optimisation Engine — **complete**
**Depends on.** 013, 014, 015, 016, 017, 018, 019, 020. **Owns.** `optimization`.
**Complexity.** XL.

The first layer permitted to search, built so that a search leaves a record.
Delivered:

- **Explicit search spaces** over five parameter kinds — integer, real,
  categorical, discrete, boolean — each with a stable identifier, an explicit
  domain, an optional published default, its activation conditions, its declared
  provenance and its own fingerprint; **conditional parameters** with four
  operators, cycle-checked and enumerated in topological order
- **Grid search that visits exactly the declared domain** — no refinement pass,
  no zoom into a promising region, and a real interval with no step refused rather
  than silently discretised
- **Random search with an explicit seed and an explicit budget**, one generator
  per draw derived from the seed by keyed digest, the RNG named on the result and
  the derivation expression recorded; the same seed reproduces the same candidates
  whatever order or width they were drawn at
- **An ask/tell searcher protocol**, so Bayesian, evolutionary and multi-fidelity
  methods can be added without the engine changing — and Bayesian optimisation is
  deliberately *not* here, because a surrogate is a fitted model and models belong
  to Module 024
- **Objectives whose direction is declared, never inferred** from a metric's name,
  over all 137 Module 019 metrics; **constraints judged apart from objectives**, so
  no penalty coefficient exists anywhere and a metric the run could not measure
  never satisfies one
- **Weighted, lexicographic and Pareto multi-objective selection** under weights
  and priorities the caller supplied, with the scalarised expression recorded term
  by term; **no default policy picks a winner**
- **Anti-overfitting controls that are structural** — segment roles from Module
  017, three held-out access policies, and an objective naming a `TEST` segment
  refused when the specification is built rather than when the run ends; purge,
  embargo and walk-forward folds declared and recorded
- **Every candidate recorded** — success, infeasible with its reason, invalid,
  error with its stage and classification, timeout, duplicate — because the trial
  count is the input to every correction above it
- **Explicit budgets and explicit early stopping**; a run never stops because a
  candidate was unprofitable unless a threshold on a *named objective* says so
- Deterministic `ss-`, `oc-`, `cd-`, `ev-` and `or-` identifiers derived from
  inputs alone, a bounded cache keyed on all eight components including the
  **dataset version**, and a parallel boundary at which width changes when work
  happens and nothing else
- `aqrp optimize list-searchers | show | describe | run`, human and JSON

**Completion criteria.** Every evaluation is recorded rather than merely the best;
searches are reproducible from their recorded seed; the trial count, the distinct
configuration count and the objective and constraint evaluation counts reach the
result automatically, ready for the correction layer above; and the ninth research
boundary is declared and machine-checked. **Not yet met:** "the trial count reaches
the multiple-testing correction *automatically*" — the count is produced and
published here, and no correction consumes it because no correction exists yet;
that layer is deferred with the rest of the inferential work
([ADR-0028](adr/0028-robustness-validates-and-does-not-search.md) §5). Module 021
also shipped as a build-only phase and its four test tiers are deferred to the
platform-wide validation pass. See [OPTIMIZATION.md](OPTIMIZATION.md).

**Scope changed by [ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md).**
This entry previously named Bayesian, evolutionary and population-based search.
The first is a fitted surrogate model and belongs to Module 024 (Module 022 until
[ADR-0030](adr/0030-experiment-tracking-is-module-022.md) renumbered it to 023, and
[ADR-0032](adr/0032-research-orchestration-is-module-023.md) to 024); the other two
change how budget is *allocated between* candidates, and the budget model here
spends equally. The ask/tell protocol is the seam all three arrive through.

**Boundary.** This module **searches**, and what it forbids is searching without a
record or with anything it did not declare. Like Modules 019 and 020 it *is*
permitted the evaluation layers below it, because orchestrating them is its job;
its prohibition runs upward and includes `ml`. Declared in `architecture.yaml`
under `boundaries:` and recorded in
[ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md).

### Module 022 · Experiment Tracking & Research Records — **complete**
**Depends on.** 001, 002, 003, 004. **Owns.** `experiments`.
**Complexity.** XL.

The recording layer above everything that computes. **Module 022 records
research; it does not perform research.** Delivered:

- **Six content-derived identity registers** — `xp-` question, `xv-`
  specification, `rn-` run, `af-` artefact, `rc-` ledger entry, `nt-` note — each
  a digest of the thing it names, with **no clock, no random token, no process
  identifier and no machine address** anywhere in any of them; identical inputs
  produce identical identifiers on any machine in any year
- **Two grains for an experiment**: the *question* (objective and hypothesis) is
  coarse so every run exploring it shares one identifier, and the *version* is
  exact so any configuration change yields a new version and never an edited one
- **A declared attempt ordinal**, which is the only thing distinguishing two
  executions of one specification — a re-run of the same script returns the same
  run identifier rather than silently becoming a second trial
- **A seven-state lifecycle with a total transition table** — `CREATED`,
  `RUNNING`, `COMPLETED`, `FAILED`, `INVALID`, `CANCELLED`, `PARTIAL` — where
  `COMPLETED` is reachable only from `RUNNING`, all five endings are terminal,
  `PARTIAL` is an ending in its own right, and every ending but `COMPLETED`
  requires a recorded reason
- **An append-only, then frozen, research record**: a correction is a new version
  naming the one it supersedes, and the original stays exactly as it was
- **Ten artefact categories** with content digests, producer provenance, parent
  artefacts and schema versions; identical content recorded twice is one artefact
- **Explicit, acyclic, deterministic lineage** over nine derivation reasons, with
  ancestor and descendant traversal, orphan detection and refusal of any edge
  that would close a cycle
- **A reproducibility envelope with eleven required components** and a three-level
  assessment; `EXACT` requires a pinned revision from a clean tree and is refused
  when anything required is absent, with the missing components always named
- **Structured comparison that describes and never ranks** — no score, no winner,
  no `best`, no `argmax`, and a standing note on every comparison saying so
- **Seven note types** including `REJECTION_REASON`, versioned and never
  generated from a metric; **reserved tags** (`best`, `profitable`, `promising`)
  refused at the point of tagging
- **A `RecordStore` protocol** with in-memory and canonical-JSON filesystem
  implementations and no external database dependency; **no `update`, no
  `delete`**
- **Verification over eleven kinds of corruption** that reports everything and
  **repairs nothing**
- `aqrp experiment create | show | list | compare`, `aqrp run show | list`,
  `aqrp artifact show | verify`, `aqrp lineage show`, `aqrp record show | verify`,
  human and JSON

**Completion criteria.** Identifiers are derived from content alone and are stable
across processes and machines; a failed or invalid run can never become completed;
a finalised record cannot be mutated; lineage is acyclic and traversal is
deterministic; reproducibility is assessed rather than assumed; comparison returns
differences and no verdict; and the tenth research boundary is declared and
machine-checked. **Changed from the planned entry:** "a recorded run re-executes
and produces identical results" is *not* met and is no longer a criterion of this
module — re-execution means invoking the engine, the cost models, the portfolio and
possibly a search, which is orchestration and belongs to Module 023
([ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md) §4).
"A run whose envelope is incomplete is refused rather than recorded" was
**deliberately inverted**: an incomplete envelope is *recorded* with a `PARTIAL` or
`UNKNOWN` reproducibility level naming what is missing, because refusing to record
an incomplete run is how an archive loses exactly the runs that went wrong. Module
022 also shipped as a build-only phase and its four test tiers are deferred to the
platform-wide validation pass; the 21-step manual smoke check that stands in for
them is recorded in [BUILD_LEDGER.md](BUILD_LEDGER.md). See
[EXPERIMENTS.md](EXPERIMENTS.md).

**Ordinal changed by [ADR-0030](adr/0030-experiment-tracking-is-module-022.md).**
This module was Module 023 and the machine-learning layer was 022; the two were
swapped. Both were `planned`, so no completed module was renumbered.

**Boundary.** This module **records**, and what it forbids is doing any of the
work it records. Its prohibition is the widest in the platform and the only one
that points *downward* as well as upward: unlike Modules 019, 020 and 021 it is
denied the evaluation layers beneath it, because it never reads evidence at all —
every result reaches it as a canonical payload the caller produced. Declared in
`architecture.yaml` under `boundaries:` and recorded in
[ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md).

---

## Phase V — Research automation

### Module 023 · Research Orchestration — **complete**
**Depends on.** 020, 021, 022. **Owns.** `research`. **Complexity.** XL.

The layer that turns "run this study" into one auditable operation. **Module 023
orchestrates research; it does not discover research.** Delivered:

- **An immutable `ResearchPlan` document** carrying the objective, dataset and
  version, validation requirements, strategy source, parameter source, execution,
  portfolio, statistics, robustness and optimisation configuration, stages,
  dependencies, budget, seeds, stopping conditions and artefact requirements —
  written by hand or in Python, serialised to canonical JSON, read back in another
  process and compared by identifier
- **No implicit research configuration**: `REQUIRED_SECTIONS` maps every stage kind
  to the sections it needs, and a plan missing one is refused before anything runs.
  The orchestrator supplies **no default for any section**
- **Five content-derived identity registers** — `rp-` question, `pv-`
  specification, `rs-` step, `rr-` run, `sg-` stage — with **no clock and no
  parallelism in any digest**, so an identifier is computable before the work exists
  and a four-wide run and a sequential run are the same study
- **A deterministic DAG** refusing duplicate names, unknown dependencies, cycles
  (with the path in the error), two producers for one output key, and an input read
  from a step the reader does not depend on — the last being how a hidden result
  would otherwise reach a later stage without appearing in lineage
- **One canonical order**, Kahn's algorithm with an ascending step-name tie-break;
  the author's declaration order is deliberately *not* the tie-break
- **Two total state machines** — eight run states, seven stage states — where
  `COMPLETED` is reachable only from `RUNNING`, no terminal state is ever left, a
  retry is a new attempt rather than a transition, and every ending but `COMPLETED`
  carries a recorded reason
- **Seven-dimension orchestration budgets** counting stages, backtests, candidates,
  wall clock, artefacts, retries and compute units; exhaustion is **recorded, not
  raised**, new work stops, running work drains or is abandoned per policy, and
  every partial result is preserved. **No profitability budget exists**
- **Three failure policies** — `FAIL_FAST`, `CONTINUE_INDEPENDENT`,
  `CONTINUE_OPTIONAL` — under all of which no failure is ever converted into a
  success and a completed stage is never invalidated by a later one
- **Sequential and bounded-parallel execution** with identical identities, ordering,
  artefacts and results, reusing Module 021's in-order executor rather than
  reimplementing it; the width is finite, declared and capped
- **Self-verifying checkpoints** carrying the plan fingerprint, run fingerprint,
  stage outputs, artefact identities, dependency state, budget consumed, seeds,
  policy and module versions. Resume reuses a completed stage **only when its stage
  identity matches**, and refuses a changed plan, a moved build, an edited document
  or an unknown schema
- **Cancellation that preserves every completed artefact**, records the reason and
  returns a valid partial result; a budget-driven abandon is recorded as budget
  exhaustion and never as a cancellation
- **Plan-declared stopping conditions** where the stage, the metric key, the
  comparison and the threshold all come from the caller; the six comparison
  operators include none that compares one stage with another
- **Caller-supplied branches**: three declared alternatives run three ways, and
  nothing generates a fourth
- **Complete lineage** — parent artefact to stage to child artefact — assembled from
  the stages' own declarations, with orphan and undeclared-influence checks run at
  the end of every run
- **Seeded determinism** delegating to Module 001's `derive_seed`, per step rather
  than per draw, so ordering and parallelism reach no seed and a retry repeats
  rather than re-samples; unseeded randomness is refused unless the plan permits it,
  and then the run is marked non-deterministic
- **Reproducibility assessed rather than assumed**, at `EXACT`, `PARTIAL` or
  `UNKNOWN`, with the missing components always named
- **Ten adapters** onto Modules 013-022 and a name-to-handler registry; a live object
  travels between stages only through an artefact identity that is recorded and in
  the lineage
- **A machine-enforced boundary**: thirteen forbidden capabilities checked at plan
  time, at every Module 021 dispatch, and against this package's own public surface
- `aqrp research create | validate | run | status | pause | resume | cancel | show |
  lineage | verify | operations`, human and JSON

**Completion criteria.** A plan executes end to end against the real modules;
execution order is a function of the graph alone; re-running produces identical
identities and fingerprints; parallel and sequential runs agree exactly; a failed
optional stage yields a correct partial result and a failed required stage blocks its
dependents; budget exhaustion stops new work and preserves what completed;
checkpoint-then-resume does not rerun completed stages and refuses an incompatible
plan; cancellation preserves completed artefacts; lineage is complete; Module 021 is
reachable only when explicitly declared; and no strategy or parameter generation is
possible. **Changed from the planned entry:** "produces a report with a verdict" is
**deliberately not met and is no longer a criterion**. A verdict is a judgement about
a result, formed by the layer that also chose what to run — which is the one thing
[ADR-0033](adr/0033-orchestration-executes-a-plan-and-does-not-discover-one.md)
forbids. This module produces a complete, ordered, unranked account; the reporting
layer (Module 028) renders it, and a person reads it against the success criteria the
plan recorded before the work. Module 023 also shipped as a build-only phase and its
four test tiers are deferred to the platform-wide validation pass; the manual smoke
check that stands in for them is recorded in [BUILD_LEDGER.md](BUILD_LEDGER.md). See
[RESEARCH.md](RESEARCH.md).

**Ordinal changed by [ADR-0032](adr/0032-research-orchestration-is-module-023.md).**
This module was Module 024 and the machine-learning layer was 023; the two were
swapped, and this module's declared dependency on `ml` was dropped as an artefact of
the ordinal rather than a real edge. Both were `planned`, so no completed module was
renumbered.

**Boundary.** This module **executes a plan**, and what it forbids is originating the
research. Like Module 021 it *is* permitted the evaluation and research layers below
it — orchestrating them is its job — and its prohibition runs upward and includes
`ml`, because a fitted model is the obvious way to make an orchestrator choose what to
run next. Declared in `architecture.yaml` under `boundaries:` and recorded in
[ADR-0033](adr/0033-orchestration-executes-a-plan-and-does-not-discover-one.md).

### Module 024 · Machine-Learning Layer — **complete**
**Depends on.** 017, 018. **Owns.** `ml`. **Complexity.** XL.

Deterministic, leakage-safe ML infrastructure over caller-supplied datasets and
caller-supplied specifications. **Module 024 provides ML infrastructure; it does
not do research.** Delivered:

- **Six content-derived identity registers** — `md-` specification, `tx-` transform
  pipeline, `fx-` ordered feature schema, `ft-` fit, `ma-` artefact, `ev-`
  evaluation — with **no clock in any of them**, so a fit identity is computable
  before the solver runs and a caller can ask whether the work is already done. The
  artefact identity is deliberately distinct from the fit identity: two artefacts
  sharing a fit and differing here prove the solver is not deterministic
- **A data contract that never acts silently**: rows are never shuffled, classes
  never resampled, values never imputed and rows never dropped without a declared
  policy and a recorded count, by cause
- **Seven structural leakage refusals**, all run before the solver and none of them
  downgradeable to a warning — the target among the features (by name **and** by
  Module 017 fingerprint, so a renamed copy is caught), a forward-looking feature,
  overlapping partitions, non-monotonic or straddling time, a purge narrower than
  the target's horizon, a transform fitted on held-out rows, held-out labels in
  scope during the fit. **Module 017's vocabulary is reused, not restated**:
  `ColumnRole.LABEL`, `ColumnSpec.horizon` and `DatasetSplit`'s purge and embargo
  counts are what every check reads
- **Seven separated stages** — dataset, validation, transform, fit, predict,
  evaluate, artefact — where the fit stage is handed the training matrix and target
  and nothing else, and the training partition is measured alongside the held-out
  ones because that comparison is how overfitting becomes visible
- **Transform pipelines fitted on the training partition alone**, recording which
  partition they learned from so the claim is checkable rather than asserted
- **Six model configurations across four families** — baseline, ordinary least
  squares, ridge, lasso, binary logistic and a CART decision tree — every one
  implemented in numpy, every one closed-form or bounded-iteration, every one
  reporting `DETERMINISTIC` because it has earned it. **Every tie-break is written
  down**, including the tree's: features in schema order, thresholds ascending,
  ties to the lower feature index then the lower threshold
- **Four refusals most libraries return instead**: a rank-deficient design matrix, a
  perfectly separable unpenalised logistic fit, a missing value at fit time under a
  policy that did not permit one, and a prediction matrix whose *columns* differ
  from the fitted schema at matching width
- **Fifteen metrics that report a status rather than a misleading number** —
  `DEFINED`, `UNDEFINED` (with the reason) and `NOT_APPLICABLE`, kept apart because
  a data problem and a category error have different remedies. Macro averaging and
  average-rank tie handling are stated on every value rather than assumed
- **Three chronological fold schemes and no random K-fold**, not even behind a flag;
  a caller who needs arbitrary folds builds the index arrays in their own code
- **Immutable artefacts that restore without deserialising code**, self-verifying on
  load, refusing a document edited after it was written
- **Six resource ceilings**, all counting work, refusing before the allocation
  wherever the size is knowable
- **Model-native explanations only**, each carrying its own caveat; no permutation
  importance, no SHAP, no partial dependence, and nothing that acts on an importance
- **A machine-enforced boundary**: twelve forbidden capabilities checked at
  specification time, on every collection, and against the package's own public
  surface — 1,148 names walked, and the guard is proven to fail

**Completion criteria.** `aqrp.ml` is implemented; model contracts are explicit;
the baseline models fit and restore; preprocessing is leakage-safe; temporal
validation primitives exist; artefacts are reproducible and deterministic to
serialise; dataset identity **and version** bound every cache key and fit identity;
the eleventh research boundary is declared and machine-checked; and no
optimisation, search, ranking, selection or strategy generation exists anywhere in
the package. **Changed from the planned entry:** "a stored model reproduces its
recorded predictions exactly" holds for the six built-in models and is reported
honestly as `UNKNOWN` for an adapter, because nothing here can vouch for another
library. "Splits are purged and embargoed by construction" is met by *reusing*
Module 017's purge and embargo rather than by a second mechanism
([ADR-0034](adr/0034-modelling-computes-and-does-not-search.md) §6). The surrogate-
model search deferred to this module by
[ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md) §6 is
**not** delivered here and is **not** a criterion of this module: a surrogate
proposes the next configuration from what the last one scored, which is searching,
and ADR-0034 forbids this layer to do it. It belongs in Module 021 as a searcher
that happens to fit a model, using this module's contracts. Module 024 also shipped
as a build-only phase and its four test tiers are deferred to the platform-wide
validation pass; the manual smoke check that stands in for them is recorded in
[BUILD_LEDGER.md](BUILD_LEDGER.md). See [ML.md](ML.md).

**Dependencies changed by [ADR-0034](adr/0034-modelling-computes-and-does-not-search.md).**
The entry declared `[11, 20]`, which predated Module 017. A supervised frame is
assembled from a Module 017 `Dataset` whose columns already carry the Module 011
recipes, so that edge runs through 017; and Module 020 perturbs completed trading
results, which this module is now forbidden to read at all.

**Boundary.** This module **computes**, and what it forbids is originating the
research. Its prohibition points *downward* as well as upward — like Modules 017 and
018 and unlike Modules 019 to 021 — because a modelling layer that could read a
backtest result could be fitted against a P&L, and a model selected because it made
money on the sample it was selected on is indistinguishable in every artefact from
one whose features were chosen in advance. Declared in `architecture.yaml` under
`boundaries:` and recorded in
[ADR-0034](adr/0034-modelling-computes-and-does-not-search.md).

### Module 025 · Knowledge Base — **complete**
**Depends on.** 022, 023. **Owns.** `knowledge`. **Complexity.** L.

Deterministic, provenance-first storage and retrieval for what a research programme has
learned. **Module 025 stores knowledge; it does not conclude anything.** Delivered:

- **Ten knowledge types kept apart rather than flattened** — fact, observation,
  hypothesis, assumption, decision, result, limitation, reference, definition,
  methodology — with no `OTHER` and no `GENERIC`, and with **negative results
  first-class**: the majority of what a research programme learns is which things did
  not work, and an archive that keeps only the successes charges the firm repeatedly
  for the same lesson
- **Nine content-derived identity registers** — `ki-` item, `kv-` version, `ks-` source,
  `kf-` reference, `ke-` evidence, `kp-` provenance, `kr-` relation, `kc-` collection,
  `kn-` snapshot — with **no clock in any of them**, so two researchers recording the
  same finding from the same run on two continents in two years derive the same
  identifier and storing it twice is a no-op
- **Immutable versioning with six successor methods** — revise, relabel, activate,
  supersede, retract, archive — each producing revision *n+1* naming its parent and
  editing nothing. The five status transitions carry the **same content fingerprint** as
  the version they follow, which is the honest encoding of what happened: retracting a
  claim does not change what the claim said, it changes whether anybody stands behind it
- **Provenance that answers eight questions or says `UNKNOWN`**, with three refusals at
  construction: derived knowledge naming nothing it was derived from, imported knowledge
  naming no source, and a half-populated `UNKNOWN` — which is a guess wearing the label
  for absence and reads as though somebody checked. Plus the ordered
  source → artefact → observation → finding → item chain, checked to be non-descending
- **Ten relation kinds with five refusals, none of them repaired** — dangling endpoints,
  self-references, cycles in the four acyclic kinds, self-contradicting edge pairs, and a
  repeat that is a no-op. The three symmetric kinds hash their endpoints sorted, so one
  disagreement recorded from both sides is one edge rather than two
- **Contradictions stored as contradictions.** `KnowledgeConflict` carries both claims,
  both provenances and both bodies of evidence, symmetrically. `ConflictState` has
  `OPEN` and `DORMANT` and **no `RESOLVED`**: a conflict stops standing only because
  somebody withdrew a claim, never because this module concluded anything. Nothing
  counts evidence on either side
- **Evidence with a fingerprint over the payload that was read**, so a reader three
  years later can ask whether the artefact still says what it said when it was cited —
  and no strength, weight, confidence or threshold anywhere
- **Exact, structural, deterministically ordered retrieval.** Twenty-two filter fields,
  four literal text comparisons, a total ordering with a version-identifier tie-break on
  every sort, and an index that returns a *superset* and never an answer
- **Snapshots with two digests**: a clock-free logical fingerprint over identifiers, so
  the same state fingerprints identically after a restore, and a byte-level document
  digest that catches a document edited after it was written
- **JSON round-trip that is the snapshot format**, not a second one written alongside it,
  refusing a document carrying a key this build does not know
- **A machine-enforced boundary**: fifteen forbidden capabilities, four guard checks
  wired into the write, content, query and import paths, and 1,146 public names walked
  against 41 forbidden fragments — with the guard proven to fail on ten of them

**Extended on 2026-08-24 against a revised knowledge-engine contract**, recorded in
[ADR-0039](adr/0039-the-knowledge-base-gains-a-claim-model.md). The revision arrived
headed "Module 028", which in this platform is *Reporting & Charting* — the second time a
revised contract has landed on an ordinal already spent, after the memory-engine revision
headed "Module 027". It was implemented as an **extension of Module 025** rather than a
renumbering or a second package: no completed module has ever been renumbered, Module 026
imports `aqrp.knowledge` by name and Module 027 cites it in three places, and the
revision's own §4, §18 and §26 forbid duplicating the primitives a second knowledge
package would duplicate. Added:

- **A structured claim.** `KnowledgeClaim` with subject, predicate, object, statement,
  kind, scope, state, assurance, validity, provenance, evidence, counter-evidence and
  limitations — on the ``kq-`` register, **stable across every restatement**. It is a
  *content shape*, not a second versioned entity: it renders into a `KnowledgeVersion`,
  so there remains exactly one version chain, one immutability rule and one answer to
  "what did we believe in March?"
- **A six-state claim lifecycle nothing in the package can drive.** `ClaimState` with
  `PROPOSED`, `SUPPORTED`, `CONTESTED`, `REFUTED`, `SUPERSEDED`, `RETRACTED`, moved only
  by `transition_to`, which **requires a reason and an author** and is called by nothing
  here. Attaching nine supporting attestations to a `PROPOSED` claim leaves it
  `PROPOSED`. Two moves refused: leaving `RETRACTED`, and re-entering `PROPOSED`
- **`REFUTED` where `RESOLVED` is still forbidden**, and the line is *computed versus
  supplied*: `ConflictState`, `KnowledgeStatus` and `KnowledgeQuality` are derived, so a
  verdict member in any of them would be an opinion nobody could be asked about, whereas
  a `ClaimState` is only ever an argument a named caller passed
- **Evidence stance on its own `kx-` register.** `KnowledgeAttestation` binds one evidence
  to one claim with one of six stances, plus the source version, methodology and
  observation range §7 asks for. `KnowledgeEvidence` is **untouched** — putting the stance
  in its digest would have changed every evidence identifier the module ever minted, and
  putting it outside would have collapsed the same table cited for and against one claim
  into one record
- **`KnowledgeCounterEvidence` as a type rather than a flag**, refusing a non-opposing
  stance, so "do not silently merge contradictory evidence" is enforced by the type system
  rather than by everyone remembering to check a field. **Nothing counts or weighs either
  tuple**
- **Four kinds of time kept apart.** `TemporalValidity` holds validity, observation and
  source-publication windows; creation time stays on the version, because copying it would
  give the archive two answers to one question. Half-open intervals, a backwards interval
  **refused rather than swapped**, and an unstated bound left unbounded rather than filled
  from the clock
- **Five statement shapes** — `KnowledgeObservation`, `KnowledgeDefinition`,
  `KnowledgeFinding`, `KnowledgeMethod`, `KnowledgeLimitation` — each fixing a content
  shape the kind alone did not check, and `KnowledgeFinding` carrying an explicit
  `negative` flag rather than one inferred from the prose
- **Three relation kinds**, taking `RelationKind` from ten to thirteen: `QUALIFIES`,
  `REPLICATES`, `DEFINES`, the last two acyclic. `QUALIFIES` is **not a weaker
  `CONTRADICTS`** — it says *where* a claim applies, and collapsing the two would lose the
  distinction between "this is wrong" and "this is right on daily bars and untested
  intraday"
- **A categorical assurance label**, which is §16's own fallback for an architecture that
  forbids the ordered kind — and this one does: `confidence` has been a forbidden name
  fragment since the module shipped. `KnowledgeAssurance` names *where* the backing comes
  from, not *how much* there is, with **no numeric value, no ordering method, no
  `SortField` member** and no code path that sets it. `check_assurance_is_not_ordered()`
  enforces two of those mechanically
- **An eleven-defect quality report that repairs nothing.** `inspect_knowledge` returns
  findings for missing provenance, invalid identity, a broken version chain, a missing
  source, a broken citation, a backwards interval, an impossible relation, a duplicate
  relation, a forbidden self-relation, a contradictory state transition and orphaned
  evidence. **No severity and no score**: ranking eleven kinds of defect is a judgement
  about a reader this layer does not have
- **Nine named lookups** — `get`, `get_version`, `find_by_kind`, `find_by_source`,
  `find_by_status`, `find_by_state`, `find_by_subject`, `find_by_relation`,
  `find_by_validity`, `retrieve_snapshot` — as **free functions**, because adding methods
  to the `KnowledgeStore` protocol would break both shipped implementations. All share one
  `DEFAULT_ORDER`, so no function carries an ordering its call site cannot see
- **Four more forbidden name fragments** — `auto_promote`, `count_evidence`,
  `infer_state`, `verdict` — now 45, checked against 1,565 public names

No existing identifier changed, no name was removed and no refusal was relaxed;
`KNOWLEDGE_ENGINE_VERSION` and `KNOWLEDGE_SCHEMA_VERSION` are deliberately unbumped, and
this was verified rather than assumed — `_digest` and every existing identity function are
untouched, so an unchanged input derives an unchanged identifier.

**Two clauses were answered other than as written, both recorded in ADR-0039.** *Ordered
confidence is withdrawn* in favour of the categorical label §16 itself offers, for the
reason above. *`KnowledgeCitation` is not added*: it is `KnowledgeReference`, whose
principal field is already `citation`, and §4 and §26 forbid the duplicate.

The extension also shipped as a build-only phase; its dedicated tests are deferred to the
platform-wide validation pass, and **build verification is not equivalent to behavioural
proof**.

**Completion criteria.** `aqrp.knowledge` exists; the contracts are explicit; identities
are deterministic and clock-free; versioning is immutable; provenance is preserved and
never invented; relationships are explicit and validated; conflicts can be represented;
evidence references exist; query and retrieval are deterministic; snapshot and restore
work without changing an identity; JSON round-trips; storage is backend-independent; the
twelfth research boundary is declared and machine-checked; and no semantic search, no
ranking, no strategy generation, no optimisation, no ML training and no autonomous
research exists anywhere in the package.

**Changed from the planned entry.** All three original criteria are met — negative
results are stored and retrievable, a contradiction is detected rather than accumulated,
and every claim links to what supports it. The delivered *names* differ from the planned
sketch and the mapping is recorded in
[ADR-0035](adr/0035-knowledge-is-stored-and-not-concluded.md): the planned `KnowledgeBase`
is `KnowledgeStore`, a Protocol with an in-memory and a filesystem implementation;
`Finding` is `KnowledgeItem` **plus** `KnowledgeVersion`, which separate the claim from
each statement of it — a distinction a single `Finding` cannot make and the one this
module's immutability rests on; `Provenance` is `KnowledgeProvenance`; and
`Contradiction` is `KnowledgeConflict`. "A contradiction is *detected*" is met by
enumeration of recorded `contradicts` edges rather than by inference from content:
deciding that two sentences disagree means deciding what they mean, which §21 forbids.
Module 025 also shipped as a build-only phase and its four test tiers are deferred to the
platform-wide validation pass; what was run instead is recorded in
[BUILD_LEDGER.md](BUILD_LEDGER.md). See [KNOWLEDGE.md](KNOWLEDGE.md).

**Dependencies unchanged, and realised through identifiers.** The declared edge to
Modules 022 and 023 stands and is *conceptual*: the boundary forbids this package the
entire application layer, including the two modules it depends on, and every reference to
their work is an opaque string. Module 022 is the precedent — it depends on 001–004 and
is likewise forbidden the layers whose work it records
([ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md)). The cost
is stated plainly in [KNOWLEDGE.md](KNOWLEDGE.md) §15: nothing here can validate that a
referenced dataset, experiment, run or model exists.

**Boundary.** This module **stores**, and what it forbids is *concluding*. It is the
widest boundary in the platform — the whole application layer, downward and upward alike
— and the argument that makes it necessary is not the usual upward one. The dangerous
thing a knowledge base does is not call something; it is conclude something from the
records it already holds, through relevance, through conflict resolution, or through an
automatically computed label. All three leave no trace: an over-fitted strategy at least
has a suspicious equity curve, whereas a base that quietly ranked, quietly resolved and
quietly promoted produces records that look exactly like records a careful person wrote.
Declared in `architecture.yaml` under `boundaries:` and recorded in
[ADR-0035](adr/0035-knowledge-is-stored-and-not-concluded.md).

### Module 026 · Memory Engine — **complete**
**Depends on.** 025. **Owns.** `memory`. **Complexity.** M.

A persistent, provenance-aware layer for what a research programme has *been through*, as
distinct from what it knows. **Module 026 remembers and recalls; it does not decide
anything.** Delivered:

- **Eleven memory types and five groundings kept as two questions, not one** — working,
  episodic, semantic, procedural, lesson, decision, question, failure, success, context,
  state; observed, inferred, reported, user-supplied, system state. The contract's §2
  lists eleven names that must stay apart and they are not eleven values of one thing: six
  say what the memory *is* and five say how it came to be believed. **Grounding is in the
  version identity**, so turning an inference into an observation cannot be an edit — it is
  a new version produced by a named method that requires a reason, and `check_grounding`
  refuses `OBSERVED` unless the record names an author *and* a source
- **Thirteen content-derived identity registers** — `mi-` memory, `mv-` version, `me-`
  episode, `mo-` episode event, `ms-` source, `mf-` reference, `mp-` provenance, `mt-`
  retention, `mg-` policy, `mx-` context, `ml-` ledger event, `mk-` snapshot, `mc-`
  conflict — with **no clock, no random token, no process id and no hostname** in any of
  them, and the schema version folded into every one
- **Scope as an ordered path, checked broad-to-narrow**, with global as the *empty path*
  rather than a keyword, containment by prefix, and **widening only when the query asks for
  it** — which is where §5's "a memory belonging to one experiment must not silently become
  global memory" would otherwise be violated by accident on every lookup
- **Immutable versioning with eleven successor methods** — revise, reground, relabel,
  activate, promote, demote, supersede, retract, expire, consolidate, archive — each
  producing revision *n+1* naming its parent and editing nothing. Seven statuses, none of
  which erases, including `EXPIRED`: §14 requires an expired memory to become expired
  rather than to disappear
- **Deterministic retention with six kinds and no clock anywhere.** `RetentionState`
  carries the moment, the ended sessions, the ended runs and the bounded plan, all supplied
  by the caller, so a sweep replayed against the same state expires exactly the same
  memories on any machine in any year
- **Bounded working memory that drops nothing silently.** Eviction is
  `(priority.rank, sequence, version_id)` — declared priority, declared recency, identity
  tie-break — the same rule the bounded retention kinds use, and every operation that
  removes a memory *returns it* as an expired version carrying the reason
- **Episodes whose identity survives an append.** An episode accumulates events while a run
  is in progress and memories recorded at the start carry the `episode_id`, so membership
  is fingerprinted separately by `event_digest` rather than folded into `me-`.
  **Conclusions are supplied, never generated**: there is no code path that reads events
  and writes a lesson
- **Consolidation as five explicit operations that invent nothing** — merge (refused unless
  the members share a duplicate key), promote, derive, supersede, archive — with every
  derived record carrying a provenance that refuses to be built without naming its sources
- **An append-only ledger of ten event kinds, recalls included**, with the event's position
  in its identity so recalling the same memory twice records two events. No `remove`, no
  `update`, no `compact`
- **Contexts that record what they left out and why.** Seven structural exclusion reasons
  and **none of them is "not relevant enough"**; the limit exclusion is recorded as a
  count, because a context of ten drawn from forty is a different object from one drawn
  from ten
- **Conflicts stored as conflicts.** Both sides in full, symmetrically, with the pair
  sorted into the identity so one disagreement recorded twice is one conflict.
  `ConflictState` has `OPEN`, `DORMANT` and `RESOLVED_ELSEWHERE` — the third refused unless
  it names who resolved it and against what
- **Exact, structural, deterministically ordered retrieval.** Thirteen sort fields, every
  one a field the record carries, four literal text comparisons, a total ordering with a
  version-identifier tie-break, and an index that returns a *superset* and never an answer
- **Snapshots with two digests and a ledger position**, round-tripping through canonical
  JSON that *is* the snapshot format, refusing a document carrying a key this build does
  not know
- **A machine-enforced boundary**: nineteen forbidden capabilities, five guard checks wired
  into the write, classification, content, query and import paths, and 1,833 public names
  walked against 49 forbidden fragments — with the guard proven to fail on ten of them

**Completion criteria.** `aqrp.memory` exists; the contracts are explicit; identities are
deterministic and clock-free; episodic, working and persistent memory exist; retention
policies exist and are deterministic; the consolidation protocol exists; lessons, failures,
successes, decisions and questions exist; the ledger exists; correction and retraction
exist; retrieval is deterministic; context assembly records inclusions *and* exclusions;
snapshots and JSON round-trip; Module 025 integration exists through one seam; the
fourteenth research boundary is declared and machine-checked; and no AI, no embeddings, no
semantic search, no ranking, no optimisation, no strategy generation and no autonomous
research exists anywhere in the package.

**Extended on 2026-08-24 against a revised memory-engine contract**, recorded in
[ADR-0037](adr/0037-the-memory-engine-vocabulary-is-extended-not-replaced.md). The revision
arrived headed "Module 027", which in this platform is *Autonomous Research Agents* — a
module whose defining capability the revision itself forbids the memory engine. It was
implemented as an **extension of Module 026** rather than a renumbering or a second
package: no completed module has ever been renumbered, and the revision's own §1 forbids
duplicating identity, provenance and serialisation primitives, which a second memory
package would do three times over. Added:

- **Five memory types**, taking `MemoryType` from eleven to sixteen — `EXPERIENCE`,
  `OBSERVATION`, `HYPOTHESIS`, `REJECTION`, `LIMITATION` — with the enum now stating openly
  that four of its members name a *layer* and twelve name what the memory *is*
- **Relationships as first-class records.** `aqrp.memory.relations` with `MemoryLink`, an
  `mn-` identity that **sorts endpoints for symmetric roles**, five new roles
  (`CAUSED_BY`, `REPRODUCES`, `RESOLVED_BY`, `REFERENCES`, `RECURS_WITH`) and `CONFIRMS` as
  an **alias of `SUPPORTS`** rather than a second name for one relation. Four refusals —
  blank endpoints, forbidden self-relations, incompatible duplicate edges, cycles under the
  six roles declared acyclic — and **none of them repairs anything**
- **Failure memory with the eight fields the revision requires**, including a
  `recurrence_count` **the caller supplies and nothing maintains**: an engine that counted
  repeats for itself would be performing the counting half of "repeated failures become
  rules". `resolved` without a `resolution_reference` is refused
- **`RejectionRecord` and a closed five-member `RejectionKind`**, with a required reason —
  and **no method that reads the rejections and returns the survivors**, because
  elimination is selection performed backwards
- **`ExperienceRecord`, whose defining feature is a missing field.** No `conclusion` key
  and no code path that would fill one: the conclusion is a `LessonRecord` an author writes
- **`MemoryIdentity`, `MemoryAnnotation`, `MemoryRecall`** — the revision's remaining
  contract names — plus the `mr-` recall register, whose identity carries the **order** the
  recall answered in and **no clock**
- **Four more forbidden name fragments** — `optimal`, `profitab`, `recommend`, `winner` —
  now 53, checked against 1,981 public names

No existing identifier changed, no name was removed and no refusal was relaxed;
`MEMORY_ENGINE_VERSION` and `MEMORY_SCHEMA_VERSION` are deliberately unbumped, because
adding enum members, registers and defaulted fields cannot alter the identifier an
unchanged input derives.

**Changed from the planned entry.** Two of the three planned criteria stand and two do not,
and the mapping is recorded in
[ADR-0036](adr/0036-memory-remembers-and-does-not-decide.md).

*"Retrieval is relevance-ranked" is withdrawn.* §15 of the module contract forbids semantic
ranking, embeddings, vector databases, LLM retrieval, learned relevance and automatic "most
useful memory" scoring, by name. It was already flagged as a gap in Module 025's build
ledger before this module started, and the reason is stronger here than there: the consumer
is Module 027, an autonomous agent, and an agent acting on a silently-ordered view of memory
produces reasoning that looks sound and rests on a selection nobody recorded. What replaces
it is exact, structural, explicitly ordered retrieval plus a context that records what it
excluded. A relevance function belongs in the layer that can name it, version it and record
which version was used.

*"Summarised" is withdrawn as an automatic capability.* §26 forbids automatic
summarisation; `summary` is a field an author writes. Memory is *bounded* — that half stands
and `WorkingMemory` enforces it — but by declared capacity and deterministic eviction rather
than by the engine condensing what it holds.

*"Durable memories are consolidated into knowledge" stands*, and `promote_to_knowledge` is
it. The module is renamed from "Long-Term Memory" to **Memory Engine**, which is what it is:
long-term memory is one of the four layers it carries.

Module 026 also shipped as a build-only phase and its test tiers are deferred to the
platform-wide validation pass; what was run instead is recorded in
[BUILD_LEDGER.md](BUILD_LEDGER.md). See [MEMORY.md](MEMORY.md).

**The dependency on Module 025 is a real import edge — the first between two application
packages.** It is deliberate: §20 of the contract says to use the knowledge base for durable
references and §9 says not to build a second knowledge store, and both are satisfied by
calling Module 025 rather than reproducing it. The edge is confined to
`aqrp.memory.knowledge_link`, the only module in the package that names `aqrp.knowledge`, so
the whole dependency is auditable by reading one file. It runs one way and is checked from
both ends: Module 025's boundary forbids it `memory`, and Module 026's permits `knowledge`
and forbids every other application package.

**Boundary.** This module **remembers**, and what it forbids is *deciding*. It is Module
025's boundary with exactly one package removed, and the argument for the downward half is
the same one ADR-0035 makes — with the addition that a memory engine is the natural home for
exactly the machinery the platform must not have. Five doors open by themselves if nobody
nails them shut: relevance, deciding what to remember, inference laundering, automatic
conclusions, and reading a success record as a result. Declared in `architecture.yaml` under
`boundaries:` and recorded in
[ADR-0036](adr/0036-memory-remembers-and-does-not-decide.md).

### Module 027 · Autonomous Research Agents — **complete**
**Depends on.** 023, 025, 026. **Owns.** `agents`. **Complexity.** XL.

The loop that makes the platform autonomous, and the module the previous twenty-six were
shaped to make safe. **Module 027 proposes research; it cannot lower the bar it was
given.** Delivered:

- **Six doors nailed shut, each refusing and none repairing.** *Lowering the bar* —
  `AgentCharter` is frozen with no weakening method and `check_plan_honours_charter` runs
  on every design. *Hidden search* — `ProposalLedger` is append-only and
  `counts_as_trial` is unconditionally true, discards included. *Retrying until
  significant* — bounded by the charter and counted at **submission, not success**.
  *Post-hoc rewriting* — the `ah-` fingerprint is taken before any result exists, with
  the metric inside it. *Unattributable conclusions* — no path to `OBSERVED`, ever.
  *Abandoning a study after seeing it* — a sixth door that surfaced during the build:
  `abandon_cycle` is permitted only **before** a plan has been submitted
- **A boundary that is the design, not a wrapper round it.** Three application packages
  permitted — `research`, `knowledge`, `memory` — and every other one denied. The agent
  cannot run a backtest, call the optimiser, fit a model or touch a dataset, because
  everything it does must survive being written down as a `ResearchPlan` first. It
  therefore inherits Module 023's budget, DAG, seeds, checkpoints, cancellation and
  lineage **for free**: the audit trail is not something this module adds, it is
  something this module cannot avoid
- **Seven content-derived identity registers** — `ag-` agent, `ac-` charter, `ah-`
  hypothesis, `ap-` proposal, `aa-` action, `as-` session, `ai-` interpretation — with
  **no clock, no random token, no process id and no hostname** in any of them. The
  charter is inside the agent identity and the agent inside the session identity, so
  **no session identifier can span two different bars**
- **A charter a person writes and the agent cannot edit.** Validation requirements are
  required and non-empty — a charter with none is the configuration somebody reaches for
  when the gates are inconvenient. The only mutator is `strengthened()`, which raises
  `BarLoweredError` when asked to weaken. `evidence_strength` defaults to `MEMORY_ONLY`:
  writing knowledge takes a deliberate act by an author
- **Hypotheses enumerated, never invented.** `HypothesisSpace` walks a declared finite
  cross product in sorted-axis order with no scoring, ranking, pruning or sampling, and
  its size is known before enumeration. `HypothesisKind` has no `EXPLORATORY`: an
  unfalsifiable proposal that still consumes a trial is the cleanest way to under-report
  a search
- **A stepped loop with no `while True`.** `run_cycle()` performs one cycle;
  `run(max_cycles=n)` is a `for` over a number the caller passed. Exhaustion is
  **recorded, not raised** — `EXHAUSTED` is not a failure — and `TerminationReason` has
  seven members, none of which is "found what it was looking for"
- **A planner that invents no research configuration.** `PlanTemplate` is written by a
  person and carries the steps, dataset, budget, seeds and every configuration section;
  the agent fills only the conditions the hypothesis names, into slots the template
  declared. A template with no validation requirements is refused, and an undeclared
  condition is refused rather than dropped
- **Four interpretation outcomes and no judgement beyond the comparison**, with
  `INVALIDATED` kept apart from `NOT_SUPPORTED` because "we tested it and it failed" and
  "the test was broken" lead to opposite next steps. `SUPPORTED` does not mean profitable,
  and the warning travels **inside the record** under a `means` key
- **An append-only action ledger carrying the charter fingerprint per action**, with a
  `REFUSED` kind so an agent that tried to lower the bar and was stopped is visible; and
  a session summary reporting the trial count **and the refusal count**

**Completion criteria.** All three stand. An agent runs a full propose → design → run →
interpret → record cycle within a declared budget — the budget being Module 023's, which
it cannot bypass; it **cannot** lower its own validation bar, which is machine-checked on
every design rather than asserted; and every action is auditable, because every action is
an append-only ledger entry carrying the bar it was taken under.

Module 027 also shipped as a build-only phase and its test tiers are deferred to the
platform-wide validation pass; what was run instead is recorded in
[BUILD_LEDGER.md](BUILD_LEDGER.md). See [AGENTS.md](AGENTS.md).

**Boundary.** This module **proposes**, and what it forbids is *lowering the bar*.
Declared in `architecture.yaml` under `boundaries:` as the platform's fifteenth and
recorded in
[ADR-0038](adr/0038-an-agent-proposes-and-cannot-lower-the-bar.md).

---

## Phase VI — Delivery and operations

### Module 028 · Reporting & Charting — **complete**
**Depends on.** 019, 022. **Owns.** `reporting`, `charting`. **Complexity.** L.

Deterministic, provenance-preserving presentation of work that has already happened, and
the last layer before a person. **Module 028 presents results; it does not judge them.**
Delivered:

- **An absence that cannot become a number.** `ReportValue` is the universal cell — a
  metric in a panel, a cell in a table, a fact in a manifest — and it is `DEFINED`
  carrying exactly one of a number or a text, or it is `UNDEFINED` or `NOT_APPLICABLE`
  carrying **neither, plus a required reason**. One record for every cell means the rule
  holds in one place; there is no default, no `or 0.0`, no fallback, and `from_dict` runs
  the same constructor so a hand-edited document is refused too. The two absences stay
  apart, because "we could not work it out" and "the question does not arise" are
  different answers, and Module 019 went to trouble to distinguish them
- **Absences render as words, never as blanks.** `undefined (return variance was zero)`
  and `n/a (book is flat)`. A blank cell in a column of numbers reads as an oversight;
  the word reads as a statement. This is the last place the distinction could be lost
- **Eleven content-derived identity registers with no clock in any of them** — `rd-`
  report, `sp-` specification, `sn-` section, `bk-` block, `sr-` source, `at-` artefact,
  `ch-` chart, `cy-` series, `ax-` axis, `an-` annotation, `ly-` layout. `generated_at`
  and `producer` are recorded and reach no digest, so a report regenerated tomorrow from
  yesterday's inputs keeps yesterday's identifier
- **Every sequence is inside its identity** — sections, blocks, rows, columns, series and
  sources all hashed in order. That is what makes "this layer never re-orders results" a
  checkable claim rather than a promise: a re-ordered report has a different `rd-`
- **Nothing sorts by outcome, and a results table says why it is in the order it is in.**
  `TableSpec.row_order` is a sentence stating the basis of the ordering, and
  `check_order_is_declared` lets a caller require one before publishing. Opt-in
  deliberately: a two-row configuration table needs no statement, and demanding one
  everywhere would be answered with `row_order="whatever"` by the second week
- **Warnings and limitations kept apart and both inside the identity.** A warning is
  about the production of the report and is usually fixable; a limitation is about what
  the report can support and usually is not. A caveat that could be dropped without the
  identifier moving could be dropped by anyone
- **Charts as specifications, not images.** `ChartSpec` fingerprints to a `ch-` derived
  from itself, so a report cites a chart by identity and a renderer improvement that
  moves a gridline by a pixel invalidates no citation. **A joined series breaks at a
  gap** rather than bridging it — one SVG path per unbroken run — because a bridged gap
  is a line the data does not support and nobody can tell afterwards
- **Seven standard charts that compute nothing** — equity curve, drawdown, trade,
  distribution, exposure, cost, benchmark. `drawdown_chart` is handed a drawdown;
  `distribution_chart` is handed buckets; `benchmark_chart` computes no excess return and
  marks no winner. What they add is naming and shape, so two curves from two studies can
  be compared by eye
- **Four renderers behind two Protocols**, all byte-identical for the same input: JSON
  and Markdown for reports, JSON and SVG for charts. The JSON renderers are lossless —
  their output rebuilds to the same identifier. **No locale anywhere**, because
  locale-dependent formatting is the classic way a deterministic pipeline stops being
  deterministic
- **A machine-enforced boundary**: two boundaries in `architecture.yaml` — the sixteenth
  and seventeenth — twelve forbidden capabilities, four guard checks, and **1,158 public
  names across both packages** walked against 36 forbidden fragments, with the guard
  proven to fail on ten of them

**Completion criteria.** `aqrp.reporting` and `aqrp.charting` exist; report and chart
generation is deterministic; source attribution is complete; undefined, unavailable and
not-applicable states are explicit and survive to the rendered page; source results are
never mutated; serialisation and fingerprints are stable; rendering specifications are
reproducible; there are no hidden analytical transformations; no winner is selected and
no profitability verdict is issued; no later module is imported; and no strategy
generation, optimisation, search, ML or research orchestration exists anywhere in either
package.

**Changed from the planned entry.** Both original criteria are met — charts are
byte-identical across runs of the same specification, and a report carries its sources,
its context and its caveats inside its own identity. The delivered *names* differ from
the planned sketch and the mapping is recorded in
[ADR-0040](adr/0040-a-report-presents-and-does-not-judge.md): the planned `Report` is
`Report` **plus** `ReportSpec`, which separate the declaration from a rendering of it — a
distinction a single record cannot make, and the one the context-in-identity rule rests
on; `Renderer` is the `ReportRenderer` Protocol with two implementations; `Chart` is
`ChartSpec`, named for what it is.

*Two planned names were withdrawn.* `TearSheet` is not built: a tear sheet is a
`ReportSpec` a caller composes, and a canned one would be this layer deciding which eight
metrics matter. `ChartTheme` is deferred as presentation polish; `SERIES_PALETTE` is
positional and carries no meaning, because colouring gains green would be the renderer
asserting which outcomes are good.

Module 028 also shipped as a **build-only** phase and its test tiers are deferred to the
platform-wide validation pass; what was run instead is recorded in
[BUILD_LEDGER.md](BUILD_LEDGER.md). **Build verification is not equivalent to behavioural
proof.** See [REPORTING.md](REPORTING.md).

**Dependencies unchanged, and realised through identifiers.** The declared edge to
Modules 019 and 022 stands and is *conceptual*: both boundaries forbid the entire
application layer, and every number arrives as a value the caller passed in. Module 022
is the precedent ([ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md)),
as is Module 025 ([ADR-0035](adr/0035-knowledge-is-stored-and-not-concluded.md)). The cost
is stated plainly in [REPORTING.md](REPORTING.md) §11: nothing here can validate that a
cited run, dataset or experiment exists.

**Boundary.** This module **presents**, and what it forbids is *judging*. The argument is
not the usual upward one. Every other layer has a backstop — an over-fitted strategy has
a suspicious equity curve, an undeclared search shows up as a trial count that does not
match the ledger. Reporting has none, because the artefact *is* the report: a table
sorted by Sharpe ratio, an undefined metric printed as `0.00`, or a one-line summary of
what a study "showed" each produces a page indistinguishable from one a careful analyst
wrote, and the reader who acts on it has nothing left to check it against. Two boundaries
are declared in `architecture.yaml` — one per package, so the one-way edge between them
is readable off the contract — and recorded in
[ADR-0040](adr/0040-a-report-presents-and-does-not-judge.md).

### Module 029 · Monitoring & Benchmarking — **complete**
**Depends on.** 001, 004, 013, 019. **Owns.** `monitoring`, `benchmarking`.
**Complexity.** L.

Deterministic records for what a running system reported about itself, and for what
declared workloads measured. **Module 029 observes and measures; it does not act, and
it does not choose.** Delivered:

- **Two packages in two layers that cannot see each other.** `monitoring` is
  infrastructure, `benchmarking` is application, so the layer rules already deny each
  the other — in both directions. That is why each carries **its own guard**: a shared
  one would have to reach across the boundary at runtime through `importlib`, invisible
  to the static checker, which is exactly the quiet edge the contract exists to prevent
- **An unread counter that stays unread.** Three observation states — `OBSERVED`,
  `UNAVAILABLE`, `SKIPPED` — with the two absences kept apart, both requiring a reason
  and neither able to carry a number. On a dashboard read at speed by somebody already
  worried, a failed memory probe rendered as `0 bytes` does not merely lose information,
  it **reassures**
- **A collector that cannot poll.** Values are handed in; nothing reads a clock, walks
  `/proc`, samples the GC or inspects the process table. Deliberately less convenient
  than a profiler, because a poller runs inside the process it measures and perturbs
  exactly the timings somebody is trying to read — the twelfth guarantee made structural
- **Health reported, never computed.** Four states, every one something a component can
  say about itself, and `check_health_is_reported_not_computed` fails if a member is
  added that only a threshold could produce. `UNKNOWN` ranks **above** `HEALTHY`,
  because silence is the shape most outages take in their first minute
- **One declared ordering, and it is narrow.** `worst_reported` uses
  `HealthState.attention_rank` to say which component to look at first. Published on the
  enumeration, used by one function, no query sorts by it, and it returns **one of the
  reports it was handed, unchanged** — there is no computed "overall health" that could
  say `DEGRADED` when every component said `HEALTHY`
- **Fifteen content-derived identity registers with no clock in any of them** — `qm-`
  `qs-` `qe-` `qh-` `qn-` `qr-` for monitoring, `bs-` `bw-` `bg-` `bm-` `br-` `bo-`
  `bl-` `bc-` `bp-` for benchmarking. Two snapshots of identical observed state share a
  `qn-`, so a quiet night collapses to one identifier repeated
- **Declared identity separated from measured identity**, which is how the contract's
  two identity requirements are reconciled. `bs-` covers the workload, configuration,
  metrics and declared size and **nothing measured**, so the same declaration gives the
  same identifier anywhere; `br-` adds the measurements and a **caller-declared**
  environment label. Nothing calls `socket.gethostname`, reads `platform.machine()` or
  touches an environment variable
- **Uncertainty that cannot be presented as certainty.** `BenchmarkMeasurement` has
  samples and a distribution and **no `value` property** — a caller wanting one number
  takes `summary.median` and has written down which one. The distribution is Module
  019's `summarise`, the package's only application import, confined to one file
- **A runner that executes exactly what was declared.** No adjusting the repeat count
  because the numbers looked noisy, no adding a warm-up because the first repetition was
  slow. The warm-up count is **inside the configuration identity**, because a benchmark
  run cold and one run warm are different benchmarks
- **A failed workload that still produces a run**, every requested metric marked
  `FAILED` with the exception on the record. A suite that discarded its failures would
  show a green board for a broken system
- **Baselines recorded deliberately and never invented.** No `get_or_create`, no
  `ensure`, no flag: `get` returns `None` and `require` raises, because a regression
  check against a baseline taken from the run being checked passes forever and silently.
  Keyed on `(spec, environment, revision)` with **no fallback**, and `from_run` requires
  a stated reason
- **Comparison under declared tolerances only.** `check_tolerance_is_declared` refuses a
  source describing itself as tuned, learned, adaptive or derived — the seventh
  guarantee with teeth, guarding the thirty-second "fix" that makes a suite unable ever
  to fail again. Four obstacles are **reported rather than resolved**: a missing
  measurement is `INDETERMINATE` and never `WITHIN_TOLERANCE`, a differing environment
  on an environment-dependent metric is `INCOMPARABLE`, and `inconclusive_count` sits
  beside `regression_count` so a suite of mostly-indeterminate comparisons does not read
  as clean
- **Thirteen metrics, each declaring its unit, its regression direction and whether it
  moves with the machine**, checked by
  `check_metrics_declare_their_environment_sensitivity`
- **Buffers that refuse rather than evict.** Both the collector and the benchmark cache
  raise at capacity, because an eviction policy is a decision about which measurements
  matter least and the readings from the start of an incident are the ones somebody will
  want
- **Two machine-enforced boundaries** — the eighteenth and nineteenth — twenty
  forbidden capabilities, seven guard checks, and **1,050 public names** walked against
  57 forbidden fragments across the two packages, with both guards proven to fail

**Completion criteria.** `aqrp.monitoring` and `aqrp.benchmarking` exist; benchmark
identities are content-derived and the same workload and configuration produce the same
identity; measurement uncertainty is never presented as exact certainty; machine-
dependent measurements are explicitly marked; baselines are caller-supplied or
explicitly recorded and never invented; regression detection compares declared
measurements only; there is no automatic threshold tuning and no automatic workload
generation; there is no ranking or winner-selection API; no parameter changes during
benchmarking; the runner does not mutate the system under measurement and monitoring
cannot influence what it observes; results are serialisable and reproducible as far as
the underlying measurement permits; and no ML, embeddings, semantic search,
optimisation, autonomous agents, strategy generation or research orchestration exists
anywhere in either package.

**Changed from the planned entries, and the renumbering that required.** This module
replaces what were planned as **Module 030 · Monitoring & Telemetry** and **Module 031 ·
Benchmarking Suite**, and the reason is mechanical rather than stylistic:
`tests/architecture/test_contract.py` requires completed modules to form a contiguous
prefix from 1, so work delivered while 029 was planned would have left a gap and failed
the suite. The contract arrived asking for this as Module 029, so Module 029 is what it
is. REST API & Dashboard Backend moves to **030**; MT5, SDK and Deployment keep their
numbers with one dependency correction. **No completed module moved**, and the precedent
for renumbering the planned tail is
[ADR-0026](adr/0026-data-validation-is-module-018.md), which did the same when data
validation was inserted at 018. Recorded in
[ADR-0041](adr/0041-measurement-observes-and-does-not-steer.md).

*The export half of the old Module 030 is deferred, not dropped.* Its planned surface
named `MetricsExporter`, `HealthEndpoint`, `AlertRule` and `ProgressReporter` — all of
which need an HTTP surface and a deployment to ship to, which is why that entry declared
a dependency on the REST API. Folding them in here would have meant claiming exporters
that do not exist. They survive as **Module 031 · Telemetry Export & Alerting**,
`depends_on: [29, 30]`, which is where they always belonged.

*The planned criteria are met with one honest amendment.* "Metrics export to a standard
collector" moves to Module 031 with the exporters. "Health reflects the real lifecycle
state" stands, in the sense the module can support: health is what components report,
and this layer refuses to infer it. "A stalled study raises an alert" is **withdrawn as
something this layer does** — a `FAILURE` event is recorded and nothing acts on it,
because an observer that pages somebody has stopped observing and the page is
attributable to nobody. "A regression is detected statistically rather than by eye"
stands as a median comparison against a **declared** tolerance, with the dispersion on
the record; no significance test is run, because doing it properly needs assumptions
about the distribution of timings this layer cannot make and doing it improperly
produces a p-value that looks authoritative.

Module 029 also shipped as a **build-only** phase and its test tiers are deferred to the
platform-wide validation pass; what was run instead is recorded in
[BUILD_LEDGER.md](BUILD_LEDGER.md). **Build verification is not equivalent to
behavioural proof.** See [MONITORING.md](MONITORING.md), whose §9 lists honestly every
reason a benchmark number moves.

**Boundary.** Two, one per package. `monitoring` is forbidden to **act at all** — not
merely to decide, which is what every boundary from ADR-0020 onward forbids. It never
restarts, throttles, scales, drains, kills, alerts or pages, because an observer that
intervenes has stopped observing and the intervention is attributed to nobody.
`benchmarking` is forbidden to **choose**: it never generates a workload, tunes a
tolerance, ranks a run or picks a fastest. Both declared in `architecture.yaml` and
recorded in [ADR-0041](adr/0041-measurement-observes-and-does-not-steer.md).

### Module 030 · MT5 Integration & Market Connectivity — **complete**
**Depends on.** 001, 002, 003. **Owns.** `mt5`. **Complexity.** L.

The seam between AQRP and a MetaTrader 5 terminal: connection lifecycle, terminal
identity, symbol resolution, historical bars and ticks, account state, positions,
orders, deals, and the normalisation of a broker's trade answer into an AQRP
execution receipt. **Module 030 connects and transports; it does not decide what to
trade.** Delivered:

- **A connection that is an object, not a process.** `MetaTrader5.initialize()` mutates
  process-global state, and there is one of it per process however many connectors
  exist. This module cannot change that and refuses to hide it: no module-level handle,
  no `get_connection`, no lazy singleton, no `atexit` hook. Every request carries its
  connection's `mc-` identity and every response is checked against it, so a response
  that came back through the wrong connector raises rather than quietly attributing one
  account's state to another
- **A broker timestamp that survives.** Every bar and tick keeps the broker's raw
  integer beside the instant it resolved to, and the `MT5TimeBase` that converted it
  sits in the batch's provenance **and inside its fingerprint**. Most retail brokers run
  at UTC+2 or UTC+3 and say so nowhere in the feed; reading those integers as UTC shifts
  a whole history by hours and produces not one malformed record. An undeclared offset
  resolves in UTC but serialises as `"unknown"`, never `0` — a zero is a claim
- **Requested and executed, kept apart.** Price from price, volume from volume, so
  slippage and shortfalls are readable rather than lost. MetaTrader returns retcode
  `10009` — "done" — for an order that dealt less than was asked for; `classify_outcome`
  compares the volumes and says `PARTIALLY_FILLED`, with the broker's number still on
  the receipt
- **A timeout that means unknown.** Not filled, not failed. `MT5TradeOutcome.UNKNOWN`
  carries no execution figures at all, because the request may have reached the broker
  and may have executed after this side stopped waiting
- **Three tickets that stay three.** On a netting account the position ticket equals the
  opening order's; code that merges them works until it meets a hedging account. Nothing
  here derives one from another
- **Capabilities declared, not assumed.** A feed with no tick history *refuses* instead
  of returning an empty array a caller would read as a quiet market. No `discover()`:
  probing trading capabilities means sending real orders
- **Defects reported, never repaired.** Duplicates, out-of-order rows, gaps and unaligned
  timestamps are detected and named; nothing is sorted, filled, de-duplicated or
  resampled. Requested range and returned range are separate fields, and a failed call
  declares `NOT_RETURNED` rather than the `EMPTY` a holiday produces
- **Optional by construction.** `aqrp.mt5` imports and every record type in it works on a
  machine with no terminal and no wheel; the vendor package is resolved in one function,
  at send time. A clean subprocess importing `aqrp.mt5` leaves `MetaTrader5` out of
  `sys.modules`
- **A replay transport that refuses what it has not got.** `RecordedTransport` answers
  from a recording keyed by request identity, and returns `UNAVAILABLE` for an uncovered
  window rather than an empty success

Module 030 shipped as a **build-only** phase, as its contract instructs, and its test
tiers are deferred to the platform-wide validation pass; what was run instead is
recorded in [BUILD_LEDGER.md](BUILD_LEDGER.md). **Build verification is not equivalent
to behavioural proof** — in particular `MetaTrader5Transport` has not been exercised
against a running terminal. See [MT5.md](MT5.md), whose §9 lists honestly every broker
behaviour, availability limit and unverified path.

**Boundary.** `mt5` is forbidden every decision layer — and, unusually, its three
infrastructure siblings too: `monitoring`, because an adapter reporting on itself is
marking its own homework, and `data`/`database`, because a connector that could persist
what it fetched would bypass the ingestion gates every other input passes through. The
prohibitions the checker cannot express — no signal, no sizing, no invented stop, no
martingale/grid/trailing loop, no retry, no fabrication — are guarded at runtime by
`aqrp.mt5.guard` and recorded in
[ADR-0042](adr/0042-the-connector-transports-and-does-not-decide.md).

### Module 031 · SDK & Public Platform Interface — **complete**
**Depends on.** 001-030. **Owns.** `sdk`. **Complexity.** L.

The curated, typed, documented surface an external application programs against:
one client, sessions, sixteen services fronting Modules 001-030, one error
hierarchy, deterministic serialisation, capability discovery and an API version to
pin. **Module 031 exposes the platform; it does not become one.** Delivered:

- **Sixteen services that delegate and nothing else.** Each does four things -
  check a capability, derive an `sk-` request identity, call into **one** module
  from 001-030, wrap the answer with provenance. The third step is the product.
  There is one funnel, `Service._delegate`, and a method that did arithmetic would
  not fit through it
- **A delegation map that is data, not a claim.** Every service declares
  `DELEGATES_TO`; it is checked at construction, published through
  `describe_services()` and verified by the guard - so an integrator reads at
  runtime which module actually does the work
- **Provenance read, never invented.** The SDK's `sk-` digest names the *request*.
  Artefact identities are read from the producing module - `ds-`, `bt-`, `mb-`,
  `mr-`, `qn-` - and carried forward verbatim; an artefact publishing none gets an
  empty one rather than a freshly minted digest, because a second identity system
  would create two answers to "is this the same artefact?"
- **Eleven stable error codes over forty platform exception types.** Every
  `SDKError` carries the original on `cause`, chained, with its type, module,
  message and platform context - so a caller who wants stability catches
  `SDKError` and one who wants detail reads `origin`. **A failure never becomes a
  successful response**: a `Response` can only be constructed from work that
  completed
- **Three version numbers, one to pin.** The platform version, the adapter's
  version, and the **API** version - which moves only when the contract changes.
  `@deprecated` annotates and removes nothing; removal is permitted only in a later
  major version, and there is no mechanism here that removes a public name at all
- **Capability discovery by import, not by probing.** Establishing whether work is
  possible by doing some of it would be slow at best and, for the trading services,
  unsafe. `MT5` and `MT5_TERMINAL` are separate, because Module 030's records work
  without the vendor wheel and conflating the two would report a working
  integration to somebody who cannot connect
- **No global anything.** No module-level client, no default session, no cache, no
  retry, no background worker, no hidden connection. `client.session()` returns a
  new unopened session every time, because a platform instance owns a seed scope
  and a run identity that must not be silently shared

Module 031 shipped as a **build-only** phase, as its contract instructs, and its
test tiers are deferred to the platform-wide validation pass; what was run instead
is recorded in [BUILD_LEDGER.md](BUILD_LEDGER.md). **Build verification is not
equivalent to behavioural proof** - no service method has been exercised against a
live platform run. See [SDK.md](SDK.md), whose §14 lists honestly every gap,
including the packages with no service in API 1.0.

**Boundary.** The only boundary in the platform that cannot work by restricting
reach: the SDK is in layer 10 and is *permitted* everything beneath it, which is
correct. It restricts `interfaces` (the CLI is a consumer of the same services, not
a dependency) and `extensions`, and then checks the prohibition no import checker
can express - **do not grow an implementation**. `aqrp.sdk.guard` refuses a service
that fronts nothing or fronts a package outside Modules 001-030, an import of any
numeric or concurrency library, an unbounded loop, a wait, a retry, a cache, and
anything mutable at module scope. Recorded in
[ADR-0043](adr/0043-the-sdk-exposes-and-does-not-implement.md).

### Module 032 · REST API & Dashboard Backend
**Depends on.** 023, 028. **Owns.** *(extends `interfaces`)*. **Complexity.** L.

**Criteria.** Every endpoint calls the same application service the CLI calls;
authentication is required by default; no business rule lives in a handler.

### Module 033 · Telemetry Export & Alerting
**Depends on.** 029, 032. **Owns.** *(no package yet)*. **Complexity.** M.

The export half of what was planned as Module 030. Module 029 built the
record-and-aggregate side; shipping metrics to a collector and serving health over HTTP
both need the API module above.

**Criteria.** Metrics export to a standard collector; health is served from the real
lifecycle state; a stalled study raises an alert — **and the layer that raises it is one
that can be asked why it did**, which is precisely why this is not Module 029's job.

### Module 034 · MetaTrader 5 Expert Advisor Export
**Depends on.** 016, 020, 030. **Owns.** *(extends `mt5`)*. **Complexity.** L.

Emits MQL5 from a validated strategy specification and proves the translation. It
extends the package Module 030 owns rather than owning one: the connector already
holds the terminal, the symbol specifications and the execution receipts a parity
report is stated in terms of, and a module that both generated a strategy's code and
held the connection to trade it would be one refactor from doing them together — see
[ADR-0042](adr/0042-the-connector-transports-and-does-not-decide.md).

**Criteria.** A generated EA reproduces the platform's backtest within a stated
tolerance, demonstrated by a parity report — the translation is not trusted
until it is measured.

### Module 035 · Plugin & Extension Ecosystem
**Depends on.** 031. **Owns.** `extensions`. **Complexity.** M.

The other half of what was planned as Module 034. The SDK half moved forward to
031, which delivered the versioned surface and the deprecation policy; what stays
here is the sanctioned namespace for optional subsystems. It depends on 031
because an extension consumes the same public API a third-party plugin does and
must have no privileged access - see
[ADR-0043](adr/0043-the-sdk-exposes-and-does-not-implement.md).

**Criteria.** An example third-party plugin is built and loaded from outside the
repository, using only the public SDK surface.

### Module 036 · Deployment & Operational Hardening
**Depends on.** 032, 033. **Owns.** `infrastructure`. **Complexity.** L.

**Criteria.** A container image builds reproducibly and runs as a non-root user;
a documented restore procedure is exercised; secrets are supplied only by
reference.

---

## Phase VII — Deferred infrastructure

### Module 037 · Columnar Time-Series Store
**Depends on.** 002, 005, 006. **Owns.** `timeseries`. **Complexity.** M.

An indexed, retention-managed home for bars: range queries answered without
materialising a whole series, partitioning by instrument and period, compaction,
and a manifest recording what each partition holds.

**Why the number is high.** The ordinals are a topological order of the
dependency graph, and nothing depends on this: every module through 036 is
specified against `BarChunk`, and a converted Parquet or Arrow file is the
platform's storage format until the store exists. Appending is the placement
that adds no backward edge and moves no other number — see
[ADR-0013](adr/0013-split-the-instrument-lifecycle-module.md), which also
records that this is the platform's oldest outstanding deferral, having been
Module 006's, then the former Module 008's, then the former Module 010's.

**Criteria.** The store round-trips a hundred million bars and answers a range
query without materialising the whole series; a retention policy is applied
without a read being able to observe a partial compaction.

---

## Sequencing notes

**Why domain models and configuration first.** Every later module moves domain values and reads configuration. Placing them at 002 and 003 - rather than after the data layer, as the Module 001 roadmap had it - is a dependency-ordering correction, recorded in ADR-0006.

**Why data before engine.** An engine tested against synthetic bars passes and
then meets a real series with gaps, duplicates and stale quotes. Loading and
quality come first so the engine is built against the data it will actually
see.

**Why loading and quality are two modules.** They answer different questions.
The loader asks whether a *row* can become a bar, and knows only that row; the
quality engine asks whether a *series* is sound, and can only answer given the
distribution. A bar eight standard deviations from its neighbours is a valid
row and a suspicious series. Merging them would produce one component judging
rows against a distribution it has not finished computing - see
[ADR-0010](adr/0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md).

**Why sessions before everything computational.** Module 008 comes before the
feature engine, the indicator engine and the backtest engine because all three
ask the same question first: what part of the trading day is this bar in?
A session-conditional indicator built on a session engine that did not exist
would encode one study's convention in its own code, and every later study would
inherit it without knowing.

**Why features before indicators.** An indicator is a named feature with a
published convention: every noun in "a fourteen-period Wilder average of
positive and negative price changes" is a feature-engineering primitive. Building
the indicator engine first would grow a second rolling-mean, a second true range
and a second warm-up accounting, and the feature engine — arriving a module later
and needing all of them for things that are not indicators — would either import
another package's internals or write them again. The dependency runs from
convention to computation, which is 012 to 011. Recorded in
[ADR-0014](adr/0014-features-before-indicators.md).

**Why the instrument lifecycle and the store are two modules.** Roll policy and
adjustment policy are judgements about markets and belong in the application
layer, usable against a series an application assembled itself; a store is an
I/O concern and belongs in infrastructure. One module cannot span both, because
layer 6 may not import layer 7 and roll detection reading a stored series is
exactly that import. Recorded in
[ADR-0013](adr/0013-split-the-instrument-lifecycle-module.md).

**Why resampling is its own module.** A daily bar reckoned in UTC and one
reckoned in New York disagree about which day a 22:00 print belongs to, every
day of the year. The module that decides has to be named in the record, which
means it has to be a module — see
[ADR-0012](adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md).

**Why the dataset engine sits between the strategy framework and validation.**
Everything below Module 017 answers a question about *one series*; everything
above it asks a question about *a body of evidence*. Validation, the ML layer,
experiment tracking and research orchestration all need the same dataset —
aligned the same way, with the same missing-data policy, the same warm-up
accounting and the same feature/label separation. Without a module owning it,
four modules define it four times, all plausibly, none comparably, and the
disagreements are invisible in every artefact. Its ordinal is 017 because the
edges have to point at earlier modules in both directions: it depends on 006,
008, 009, 010, 011 and 012, and 018, 020, 022, 023 and 024 depend on it. Recorded in
[ADR-0024](adr/0024-the-research-dataset-engine-is-module-017.md).

**Why validation before optimisation.** An optimiser without a validation gate
is a machine for producing overfit strategies quickly. Module 020 precedes 021
so the gate exists before the search that needs it. The same argument places
Module 018 before everything that draws a conclusion: a robustness gate over an
unsound dataset measures the dataset's defects rather than the strategy's.

There is a second, sharper reason the order matters, which only became visible
while 020 was built. Every correction an optimiser will eventually need - a
deflated statistic, a multiple-testing adjustment - takes a *trial count* as its
input, and a trial count is trustworthy only if the trials were not themselves
selected. Module 020 records that count per question and applies no correction to
it ([ADR-0028](adr/0028-robustness-validates-and-does-not-search.md)); Module 021
is where the searching happens and is therefore the wrong place to compute a
correction for it. A correction whose trial count comes from the same code that
chose the trials is not a correction.

**Why experiment tracking early.** Module 022 depends only on 001, 002, 003 and
004 and is deliberately placed before the machine-learning layer and before
research orchestration: results produced before tracking exists cannot be trusted
later, so nothing large is run before it. It was moved ahead of the
machine-learning layer for a second reason — that layer's own completion criteria
("every fit records seed, feature fingerprint and data window") are *recording*
requirements, and building the module that must satisfy them before the module
that defines them means shipping a private second archive and reconciling it
afterwards. Recorded in
[ADR-0030](adr/0030-experiment-tracking-is-module-022.md).

**Why agents last.** Autonomy multiplies whatever it is given. An agent
operating on an unvalidated pipeline produces wrong answers faster than a human
can, so every gate is in place before anything is automated.
