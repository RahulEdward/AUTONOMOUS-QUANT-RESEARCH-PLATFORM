# AQRP — Autonomous Quantitative Research Platform

A layered research platform whose long-term purpose is the autonomous
discovery, validation and productionisation of quantitative trading strategies.

**Modules 001–031 are complete.** What exists today is the kernel the rest of
the platform is built on, a backtest engine that runs on it, the dataset layer a
research experiment is defined against, the quality-control layer that decides
whether that dataset can be trusted, the measurement layer that says what a
completed result actually did, the search layer that records every candidate it
tried, the archive that keeps the record, and the orchestration layer that runs a
declared study end to end, and the modelling layer that fits a model without being
allowed to choose which model to fit:

* **001 — Foundation & Architecture.** The layered architecture and its
  executable contract, the error taxonomy, deterministic seeding, injected
  clocks, the DI container, logging and metrics, the plugin system, the
  composition root and the CLI.
* **002 — Core Types & Domain Models.** 46 immutable, validated, serialisable
  domain models and 21 closed enumerations, with generated JSON Schema, content
  fingerprinting and versioned storage envelopes.
* **003 — Configuration Engine.** Five profiles, a manager with caching and
  explicit reload, semantic validation, typed per-module sections, schema
  versioning, environment detection, secret providers and an encryption seam.
* **004 — Enterprise Logging Framework.** Six channels, a `TRACE` level,
  asynchronous delivery behind a bounded queue, daily or size rotation with
  compression and retention, per-logger policy that can be undone, operation
  middleware, resource sampling and automatic crash reports.
* **005 — Database Layer.** SQLite and PostgreSQL dialects, a connection pool,
  a Unit of Work owning every transaction boundary, one generic repository
  inherited by seventeen concrete ones, a checksummed migration system, and
  backup, restore, vacuum and integrity tooling.
* **006 — Enterprise Market Data Loader.** Ten source formats, dialect and
  column sniffing that records its evidence, streaming readers with chunking,
  cancellation, checkpoints and resume, a size-bounded cache, one-pass
  profiling, and an eleven-kind rejection taxonomy thresholded on rate.
* **007 — Data Cleaning & Data Quality Engine.** Eleven rules in four families,
  twenty-six finding kinds in three severities, a cleaning pipeline that audits
  every correction and flags any that invents data, and a 0-100 quality score
  that anything fatal forces to zero.
* **008 — Market Session Engine.** Four reference frames and exact conversion
  between them, daylight-saving transition discovery, trading calendars as rules
  across thirteen venues, seven kinds of session definition covering all seven
  asset classes, and a vectorised labelling path that handles a million bars a
  second.
* **009 — Resampling Engine.** Eighteen timeframes from tick to monthly, fixed,
  calendar and session-anchored boundaries, four execution modes that produce
  identical bars, per-bar provenance and six-invariant output validation.
* **010 — Contract Roll & Corporate Actions Engine.** Futures expirations as
  rules across six roots, seven roll triggers with confirmation and a delivery
  buffer, one invertible adjustment algebra covering rolls and all thirteen
  corporate-action kinds, per-bar contract provenance on every continuous
  series, identity timelines through ticker changes and delistings, and a
  reproducible preparation whose every correction — and every refusal — is
  recorded.
* **011 — Feature Engineering Engine.** Eighty-nine features in twelve families
  over one vectorised kernel set, a dependency graph with composed warm-up
  accounting, three execution modes that agree, a fingerprinted specification
  and a byte-bounded cache, rolling-by-default scaling, model-free selection
  hooks, a custom-feature SDK with no second path, and look-ahead isolated to a
  label family that is proved to be the only one.
* **012 — Indicator Engine.** Thirty-eight published conventions producing
  fifty-four columns — RSI(14) on a Wilder average, MACD(12, 26, 9), Bollinger
  bands at two population standard deviations — every one of them a *binding* to
  Module 011's kernels rather than a second implementation, with typed and
  bounded parameters, warm-up derived from them rather than written down, a
  declared look-ahead class proved by sweep, three named streaming guarantees
  rather than one misleading boolean, a versioned registry, a bar-at-a-time path
  that replays the vectorised computation, and two independent references —
  explicit loops from the published formulas, and a series whose every value is
  closed-form.
* **013 — Backtest Engine Core.** An event-driven replay loop in which a
  strategy sees a market view it cannot read past — asking for the next bar
  raises rather than returning a number — its orders become live on the next
  bar, ambiguous bars are resolved by one of four named policies with the
  conservative one as the default, gaps fill where the market was rather than
  where the order wished it were, the accounting identities are asserted on
  every bar, and the result carries a manifest that hashes the dataset by its
  bytes. It evaluates and does not search, and that is machine-checked in both
  directions. See [docs/BACKTEST.md](docs/BACKTEST.md).
* **014 — Execution & Transaction Cost Models.** The distance between deciding
  to trade and having traded: spread, slippage, market impact, commission, fees,
  liquidity constraints, latency in whole bars, and the fate of a partially
  filled order's remainder — each a separate composable object with its own
  fingerprint, and every one a pure function of order, bar and instrument. Every
  fill decomposes into nine separate cost lines, no cost model can ever improve
  a fill, and a recorded order stream can be re-priced under a different broker
  without re-running the strategy. See [docs/EXECUTION.md](docs/EXECUTION.md).
* **015 — Portfolio Accounting & Risk.** The book of record for a simulation and
  the gate in front of it: positions under two explicit models, capital,
  exposure at every level of aggregation, leverage, margin, drawdown, daily
  loss, thirteen configurable limits and four risk states. Risk is evaluated on
  the *projected* portfolio — current state plus proposed order — because a rule
  reading only the current state permits its own limit to be exceeded exactly
  once. State moves from fills, never from orders; a halt stops new risk and
  never a protective exit; and every refusal carries the rule, the current
  value, the projected value and the limit rather than the word "rejected".
  Nothing is fabricated — no correlation without data, no exchange rate without
  a source, no stop invented for an order that declared none.
  See [docs/PORTFOLIO_RISK.md](docs/PORTFOLIO_RISK.md).
* **016 — Strategy Engine.** The layer where a trading idea is finally written
  down, and the narrowest one in the platform. A rule declares its universe,
  its typed parameters and the indicators and features it reads; from that
  declaration the warm-up is *composed*, the run's columns are built, the
  context is restricted to what was declared, and an identity is derived that
  includes the version of every indicator convention the rule reads. A signal
  is not an order: a rule concludes, and a translator expresses the conclusion
  as an intent with a stated sizing basis and bracket, so two rules with
  identical signals are comparable and one rule runs at two sizings unedited.
  Nothing here executes, prices or moves a position; nothing is repaired; and
  the module cannot search a parameter space at all — `period = 20` means
  exactly twenty. See [docs/STRATEGIES.md](docs/STRATEGIES.md).
* **017 — Research Dataset Engine.** The join between "one series" and "a body
  of evidence": a named, described, fingerprinted `instrument × timestamp ×
  column` dataset an experiment is defined against and re-created from a record.
  It aligns instruments that do not share a calendar, applies an explicitly
  declared missing-data policy — of which exactly one can manufacture a value,
  never for a price, and every value it produces is counted — resolves the
  declared features, indicators and labels through one Module 011 graph,
  accounts for warm-up at both ends, and splits time chronologically with a
  purge and an embargo. Features and labels are separated structurally in three
  places, and a labelled dataset whose purge is narrower than its label horizon
  is refused rather than built. Its identity separates *which dataset* from
  *which build of it*, so a vendor's silent restatement of history is visible.
  See [docs/DATASETS.md](docs/DATASETS.md).
* **018 — Data Validation & Quality Engine.** 77 composable rules across
  fourteen families, answering one question — can this dataset be trusted for
  the intended research purpose? Typed findings rather than strings, severity
  and category as separate axes, leakage and anomalies in their own buckets,
  five named profiles deciding what is checked and how hard, missing data
  classified before it is counted, a deterministic report identity that does not
  read a clock, and an explicit fail-closed gate. It judges data, never
  profitability.
* **019 — Performance Statistics.** 137 metrics across eight namespaces, each
  carrying its own definition, unit, declared inputs and version. Annualisation
  begins *undeclared* — there is no silent 252 — and every annualised metric is
  undefined until a caller names a convention. A zero denominator produces a
  status, not an infinity; "the mathematics has no answer" and "the input was
  never there" are separate statuses and neither is a zero; recorded costs are
  summed, never re-modelled, so a component the source did not record is absent
  rather than `0.00`. It measures; it never ranks, selects or searches.
  See [docs/STATISTICS.md](docs/STATISTICS.md).
* **020 — Strategy Validation & Robustness.** Does that measurement survive being
  perturbed? Twenty-one checks across fifteen dimensions — sample and temporal
  stability, execution-cost, slippage, spread and commission sensitivity, trade
  influence, long/short and instrument attribution, regime stability,
  data-quality and missing-data sensitivity, start and end dates, parameter
  sensitivity — every one applied to scenarios the **caller** wrote down. There
  is no `sweep`, no `grid` and no generator API of any kind; no perturbation can
  reach a measurement before deciding what to do; there is no robustness score
  and no default pass mark. Every scenario records its provenance, and one chosen
  after the performance was seen is never counted as independent evidence. No
  multiple-testing correction and no significance claim are made, and both
  limitations are written into every result. It validates; it never searches,
  ranks, optimises or selects.
  See [docs/ROBUSTNESS.md](docs/ROBUSTNESS.md).
* **021 — Optimisation Engine.** The first layer permitted to search, built so
  that a search leaves a record. Explicit search spaces over five parameter kinds
  with conditional activation; grid search that visits exactly the declared
  domain and never widens it; random search that requires an explicit seed and an
  explicit budget and records the generator that consumed them; objectives whose
  direction is **declared**, never inferred from a metric's name; constraints
  judged apart from objectives, so no penalty coefficient exists anywhere;
  weighted, lexicographic and Pareto multi-objective selection under weights and
  priorities the caller supplied; and a held-out segment that is refused at
  specification time rather than at run time. Every candidate is recorded — the
  duplicates, the invalid configurations, the failures, the infeasible ones —
  because the trial count is the input to every correction above it. No
  correction and no significance claim are made here, and both limitations are
  written into every result. It searches, and it records what it searched.
  See [docs/OPTIMIZATION.md](docs/OPTIMIZATION.md).
* **022 — Experiment Tracking & Research Records.** The layer that keeps the
  record, and takes no part in the research. Six identity registers, every one a
  digest of content with no clock, no random token and no machine address in it,
  so identical inputs produce identical identifiers on any machine in any year. A
  seven-state run lifecycle whose transition table makes `COMPLETED` reachable
  only from `RUNNING` — a failed or refused run can never be re-recorded as a
  successful one. Append-only records that freeze on finalisation, where a
  correction is a new version standing beside the original rather than in place of
  it. Ten artefact categories with content digests and producer provenance;
  explicit, acyclic, deterministic lineage over nine derivation reasons;
  reproducibility **assessed** rather than assumed, with `EXACT` refused whenever
  anything required is missing and the missing components always named. Comparison
  returns differences and never a ranking, a score or a winner, and no tag is ever
  derived from a P&L. It imports none of the modules whose work it records: every
  result arrives as a canonical payload, so there is nothing in the package to
  call. **It records research; it does not perform research.**
  See [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md).
* **023 — Research Orchestration.** The layer that turns "run this study" into one
  auditable operation. A `ResearchPlan` is a document with an identity derived from
  its content: it names the objective, the dataset and version, the validation
  requirements, the strategy and parameter sources, the execution, portfolio,
  statistics, robustness and optimisation configuration, the stages, their
  dependencies, the budget, the seeds, the stopping conditions and the artefacts it
  requires — and a stage whose configuration section the plan never declared is
  refused before anything runs. Execution order is a function of the graph alone, so
  a run at width four and a run at width one produce identical identities, artefacts
  and ordering. Budgets count work — stages, backtests, candidates, wall clock,
  artefacts, retries, compute — never profitability, and exhaustion stops new work
  while preserving everything already done. Failures are isolated under a declared
  policy and never converted into successes. Checkpoints are self-verifying and a
  resume refuses a changed plan, a moved build or an edited document. Cancellation
  preserves every completed artefact. Lineage runs parent artefact → stage → child
  artefact and is checked for orphans at the end of every run. Module 021 is reachable
  only when a plan declares both an optimisation section and an optimisation stage,
  and any selection it returns is preserved exactly and attributed. **It orchestrates
  research; it does not discover research** — and that is enforced by a guard that
  checks the plan, checks every optimiser call, and walks the package's own public
  surface for a callable claiming a capability it must not have.
  See [docs/RESEARCH.md](docs/RESEARCH.md).
* **024 — Machine-Learning Layer.** Deterministic, leakage-safe supervised learning
  over caller-supplied datasets and caller-supplied specifications. Seven structural
  leakage refusals run before any solver — the target among the features by name *and*
  by fingerprint, a forward-looking feature, overlapping partitions, disordered or
  straddling time, a purge narrower than the target's horizon, a transform fitted on
  held-out rows, held-out labels in scope — none of them downgradeable to a warning,
  because a model fitted on its own target scores beautifully and nothing in the
  numbers says so. Six model configurations across four families, every one
  implemented in numpy, every one closed-form or bounded-iteration, every one with its
  tie-breaks written down — including the decision tree's, which most implementations
  leave to whichever split the loop reached first. Preprocessing that learns from the
  training partition alone and records which partition it learned from. Fifteen metrics
  that return `UNDEFINED` or `NOT_APPLICABLE` rather than a misleading zero, with the
  reason attached. Chronological folds only — expanding, rolling, single-split — and
  **no random K-fold, not even behind a flag**. Immutable artefacts that restore without
  deserialising code and refuse a document edited after it was written. **It provides ML
  infrastructure; it does not do research** — no hyperparameter search, no tuning, no
  model selection, no ranking, no feature selection, no threshold fitting, and it cannot
  import the layers that would let it read a P&L.
  See [docs/ML.md](docs/ML.md).
* **025 — Knowledge Base.** Deterministic, provenance-first storage and retrieval for
  what the research programme has learned. Ten kinds of knowledge kept apart rather than
  flattened into text — fact, observation, hypothesis, assumption, decision, result,
  limitation, reference, definition, methodology — with **negative results
  first-class**, because the majority of what a research programme learns is which
  things did not work. Nine content-derived identity registers with **no clock in any of
  them**. A version is immutable: an update, a retraction, a supersession and a
  re-filing each produce a new revision naming its parent, and the status transitions
  carry the *same* content fingerprint, because retracting a claim does not change what
  the claim said. Provenance answers eight questions or says `UNKNOWN` explicitly —
  derived knowledge detached from its source is refused, and a half-populated `UNKNOWN`
  is refused as a guess wearing the label for absence. Thirteen relation kinds with
  dangling edges, self-references, cycles in the acyclic kinds and self-contradicting
  edge pairs all refused and never silently repaired. A contradiction between two findings is
  **stored as a contradiction**, with both claims, both provenances and both bodies of
  evidence, and no `RESOLVED` state anywhere. Snapshots whose logical fingerprint is
  clock-free, so the same knowledge state fingerprints identically a year later.
  **It stores knowledge; it does not conclude anything** — no ranking, no relevance, no
  embeddings, no semantic search, no truth score, no evidence weighing, no automatic
  tagging or summarising, no promotion from unverified to verified, and it imports no
  application package at all.
  **Extended in 2026** with a structured claim — subject, predicate, object — and a
  six-state lifecycle in which every move requires a named author and a reason, and
  **attaching evidence never moves a state**; an evidence *stance* on its own register,
  so the same result cited for and against one claim stays two records; three kinds of
  time kept apart from the record's creation time; a **categorical** backing label rather
  than an ordered confidence, so no query can rank on it; and an eleven-defect quality
  report that repairs none of them
  ([ADR-0039](docs/adr/0039-the-knowledge-base-gains-a-claim-model.md)).
  See [docs/KNOWLEDGE.md](docs/KNOWLEDGE.md).
* **026 — Memory Engine.** A persistent, provenance-aware layer for what the
  programme has *been through*, as distinct from what it knows: what is being worked
  on now, what happened during a run, what was learned, decided, failed, worked, or
  left open. Sixteen memory types and five **groundings** kept as two separate
  questions — the content of an observed failure and an inferred failure can be word
  for word identical, so the grounding is in the version identity and an inference
  cannot become an observation by being restated. Scope is an ordered path with
  global as the *empty path*, and a lookup **never widens it unless asked**. Thirteen
  content-derived identity registers with no clock, no random token, no process id and
  no hostname in any of them. Retention is deterministic from a state the caller
  supplies — nothing here reads a clock — and an expired memory becomes `EXPIRED`
  rather than disappearing. Working memory is bounded and **returns everything it
  evicts**. Episodes preserve the caller's own ordering and their conclusions are
  supplied, never generated. An append-only ledger records ten lifecycle events
  including every recall, and an assembled context records what it **excluded and
  why**. **It remembers and recalls; it does not decide anything** — no relevance, no
  ranking, no embeddings, no semantic search, no automatic classification or
  summarising, no conflict resolution, and no deciding what to remember.
  See [docs/MEMORY.md](docs/MEMORY.md).
* **028 — Reporting & Charting.** The last layer before a person: deterministic,
  provenance-preserving presentation of work that has already happened. Its
  prohibition is argued differently from every other one in the platform, because
  elsewhere a judgement made in the wrong layer still leaves an artefact somebody can
  audit — and here **the artefact is the report**. So nothing sorts by outcome and
  nothing selects a winner; an undefined metric renders as the word "undefined" and its
  reason rather than as `0.00`, because a reader cannot tell an invented number from a
  measured one; a chart with a gap in it **draws a gap**, one path per unbroken run,
  rather than bridging it. Eleven content-derived identity registers with no clock in
  any of them, and every sequence — sections, blocks, rows, columns, series, sources —
  hashed **in the order the caller supplied**, which turns "this layer never re-orders
  results" into a property that can be checked rather than promised. Warnings and
  limitations live inside the report identity, so a document with a caveat removed is a
  different document. Four renderers behind two Protocols, all byte-identical for the
  same input, the two JSON ones lossless; no locale anywhere. **It presents results; it
  does not judge them** — no ranking, no winner, no profitability verdict, no metric
  computed at render time, no interpolation, no summary written on an author's behalf.
  See [docs/REPORTING.md](docs/REPORTING.md).
* **029 — Monitoring & Benchmarking.** Two packages that share a purpose and no layer:
  one records what a running system reported about itself, the other measures workloads
  a caller declared. `monitoring` is infrastructure and `benchmarking` is application,
  so the two halves of the module **cannot import each other in either direction** —
  which is why each carries its own guard. An unread counter stays unread: three
  observation states with the two absences kept apart, both needing a reason and
  neither able to carry a number, because on a dashboard read at speed a failed memory
  probe rendered as `0 bytes` does not merely lose information, it reassures. The
  collector **cannot poll** — values are handed in, since a poller runs inside the
  process it measures and perturbs exactly the timings somebody is reading. Health is
  what a component says about itself, never inferred from a metric, and `UNKNOWN` ranks
  *above* `HEALTHY` because silence is the shape most outages take in their first
  minute. Fifteen content-derived identity registers with **no clock and no hostname**
  in any of them: what a benchmark *declared* and what it *measured* have separate
  identities, so the same workload and configuration give the same identifier on any
  machine while two runs stay distinguishable by their content. A measurement has
  samples and a distribution and **no single value**, because no timer supports one.
  Baselines are recorded deliberately and never invented; tolerances are declared and
  never derived — both shortcuts produce a regression suite that passes forever and
  silently. **It observes and measures; it does not act, and it does not choose** — no
  restart, no page, no ranking, no fastest, no workload generation, no threshold
  tuning. See [docs/MONITORING.md](docs/MONITORING.md), whose §9 lists honestly every
  reason a benchmark number moves.
* **030 — MT5 Integration & Market Connectivity.** The platform's only live connection
  to a broker: connection lifecycle, terminal identity, symbol resolution, historical
  bars and ticks, account state, positions, orders, deals, and the normalisation of a
  MetaTrader trade answer into an AQRP execution receipt. Every broker timestamp keeps
  its **raw integer** beside the instant it resolved to, with the declared conversion in
  the batch's provenance *and inside its fingerprint* — most retail brokers run at UTC+2
  or UTC+3 and say so nowhere in the feed, and reading those integers as UTC shifts a
  whole history by hours while producing not one malformed record. Requested and executed
  price and volume live on separate fields, so slippage and shortfalls are readable;
  MetaTrader calls a 0.4-of-1.0 fill "done" and this layer calls it `PARTIALLY_FILLED`,
  with the broker's retcode still on the receipt. A timeout is **`UNKNOWN`** — not filled
  and not failed — and carries no execution figures at all, because the order may exist.
  A failed call carries no rows, because a dropped connection and a quiet market must not
  look alike. Order, deal and position tickets stay three separate fields, since on a
  netting account two of them coincide and code that merges them works until it meets a
  hedging account. Capabilities are **declared, not assumed**: a feed with no tick history
  refuses rather than returning an empty array. Defects — duplicates, gaps, out-of-order
  rows — are reported and never repaired. Optional by construction: the core installs and
  runs with no terminal, and the vendor package is resolved in one function at send time.
  **It connects and transports; it does not decide what to trade** — no signal, no sizing,
  no invented stop, no martingale or grid or trailing loop, no retry. See
  [docs/MT5.md](docs/MT5.md), whose §9 lists honestly every broker behaviour and every
  path this build did not verify.
* **031 — SDK & Public Platform Interface.** The platform's public face: one client,
  sessions, and sixteen services fronting Modules 001–030 — datasets, validation,
  backtesting, costs, portfolio, strategies, statistics, robustness, optimisation,
  research, knowledge, memory, agents, reporting, monitoring and MetaTrader. Every
  service does exactly four things — check a capability, derive an `sk-` request
  identity, call into **one** completed module, wrap the answer with provenance — and
  the third is the product. Delegation is **declared data**: each service names the
  modules it fronts, and `describe_services()` publishes the map at runtime. Artefact
  identities are read from the producing module and carried forward verbatim, never
  minted a second time; forty platform exception types map onto eleven stable codes
  while every error keeps the original on `cause`; and a failure never becomes a
  successful response. Three version numbers, of which only the **API** version is one
  to pin, and a deprecation mechanism that annotates and removes nothing. Capability
  discovery is by import rather than by probing, with `MT5` and `MT5_TERMINAL` kept
  apart so nobody is told their integration works when it cannot connect. No global
  client, no default session, no cache, no retry, no background worker, no hidden
  connection. **It exposes the platform; it does not become one** — its own guard
  refuses a service that fronts nothing, an import of any numeric or concurrency
  library, an unbounded loop, a wait, a retry, or anything mutable at module scope. See
  [docs/SDK.md](docs/SDK.md), whose §14 lists honestly every gap and every path this
  build did not verify.

See [docs/ROADMAP.md](docs/ROADMAP.md) for the remaining 6 modules and the order
they arrive in.

---

## Quick start

```bash
python -m venv .venv && . .venv/Scripts/activate    # Windows
python -m pip install -e ".[dev]"
```

Verify the installation:

```bash
aqrp doctor
```

That single command resolves configuration, creates and probes the runtime
directories, configures logging, reports the plugin set and checks the worker
configuration. If it passes, this deployment can run work.

Other things worth trying immediately:

```bash
aqrp config show
```

```bash
aqrp architecture layers
```

```bash
aqrp architecture modules
```

Every command accepts `--json`, so schedulers and scripts never have to parse a
table.

---

## What the platform is

The platform exists to answer research questions about markets, and to answer
them in a way that can be trusted six months later. Three commitments shape
every design decision in this repository:

**Reproducibility is structural, not aspirational.** Configuration is
fingerprinted, every stochastic component derives its generator from a recorded
root seed, and a run manifest captures version, seed, configuration digest and
plugin set before any work begins. A result that cannot be reproduced is not a
result.

**Look-ahead bias is made impossible rather than discouraged.** Time is an
injected dependency. During a simulation, "now" is the timestamp of the bar
being processed, not the machine's clock, so a component cannot read a price
the engine has not yet reached.

**The architecture is executable.** `architecture.yaml` declares the layers,
what each may import, and which roadmap module owns each package. A checker
enforces it in pre-commit, in CI and in the test suite. An architecture that
lives only in a document is wrong within a quarter.

---

## Layout

```
├── architecture.yaml       Executable architecture contract (layers, modules)
├── config/                 Committed configuration: base + one file per profile
├── datasets/               Market data root (mounted, not committed — not to be
│                           confused with src/aqrp/datasets, the Module 017 code)
├── deploy/                 Docker and deployment assets
├── docs/                   Architecture, roadmap, standards, decision records
├── examples/               Runnable examples of the foundation APIs
├── requirements/           Layered dependency declarations and lock files
├── scripts/                Operator and CI entry points
├── src/aqrp/               The platform (see the layer table below)
├── tests/                  unit · integration · architecture · performance
└── var/                    All runtime output; never committed, safe to delete
```

The package is organised into eleven layers. Dependencies point strictly
downward; nothing ever points back up.

| # | Layer | Packages | Purpose |
|---|-------|----------|---------|
| 10 | interfaces | `interfaces`, `sdk` | CLI, API, public SDK |
| 9 | composition | `bootstrap` | The one place that wires everything |
| 8 | extensibility | `plugins`, `extensions` | Extension points |
| 7 | infrastructure | `infrastructure`, `data`, `database`, `monitoring`, `mt5` | Adapters: filesystem, the relational store, vendors |
| 6 | application | `quality`, `sessions`, `resampling`, `instruments`, `features`, `indicators`, `engine`, `execution`, `portfolio`, `strategies`, `datasets`, … | Use cases; all quantitative capability |
| 5 | ports | `ports` | Protocols — the inversion boundary |
| 4 | observability | `observability` | Six log channels, metrics, timing, crash reports |
| 3 | configuration | `config` | Settings resolution and validation |
| 2 | domain | `domain` | 46 immutable, validated, serialisable models |
| 1 | utility | `utils`, `architecture` | Pure helpers; the self-verifier |
| 0 | kernel | `core` | Dependency-free primitives |

Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for why each layer exists and
what would break without it.

---

## Everyday commands

| Command | What it does |
|---------|--------------|
| `make check` | Format, lint, type-check, architecture, tests — the full gate |
| `make test` | Unit + integration + architecture tiers |
| `make lint` | `ruff format --check` and `ruff check` |
| `make types` | `mypy` in strict mode |
| `make arch` | The architecture contract, standalone |
| `make bench` | The performance tier |
| `make validate` | Every module acceptance gate |
| `aqrp db migrate` | Bring the database schema up to date |
| `aqrp db status` | Health, schema version and row counts |
| `aqrp db check` | Integrity: driver-level, tables present, invariants |
| `aqrp data inspect <file>` | What the platform thinks a file is, and why |
| `aqrp sessions at <instant>` | Which sessions contain an instant |
| `aqrp sessions calendars` | The trading calendars and exchange hours shipped |
| `aqrp sessions resample <file> <tf>` | Convert a file's bars to a coarser timeframe |
| `aqrp instruments expirations <root>` | A futures root's expiration calendar |
| `aqrp instruments adjust <file>` | Adjust an equity series for its corporate actions |
| `aqrp features list` | Every registered feature, as this deployment has them |
| `aqrp features build <file>` | Build a feature set and report its warm-up |
| `aqrp indicators list` | Every registered indicator, with its version and outputs |
| `aqrp indicators inspect <name>` | One indicator's whole contract: parameters, outputs, warm-up, formula, reference |
| `aqrp indicators run <file>` | Compute an indicator set and report the frame |
| `aqrp dataset build <file>` | Build a research dataset and report its identity, warm-up and alignment |
| `aqrp dataset describe <file>` | Every column, its role, its warm-up and whether it reads the future |
| `aqrp dataset manifest <file>` | The research snapshot: exactly what data and transformations produced it |
| `aqrp dataset split <file>` | Resolve a chronological split and report its boundaries and removals |
| `aqrp doctor` | Whether this deployment can run work at all |

Without `make`, each target is a one-line Python invocation; see the
[Makefile](Makefile).

---

## Configuration in one minute

Settings are resolved once at start-up from a fixed precedence chain, validated
against a typed model, then frozen:

```
model defaults → config/base.yaml → config/<profile>.yaml → config/local.yaml
              → .env → environment variables → --set overrides
```

Later layers win. Five profiles exist and the set is closed: `development`,
`testing`, `research`, `benchmark`, `production`. Select one with `--profile` or
`AQRP_PROFILE`. Two of them carry guarantees the platform enforces in code
rather than by convention: `benchmark` refuses caching and parallelism, and
`research` fixes the seed and keeps its output.

An unknown key is a hard error, not a warning — a misspelled `max_workres`
would otherwise run a whole study single-threaded and never tell anyone.

Secrets are never written into configuration; configuration holds a reference
(`env:NAME`, `file:/run/secrets/name`) that is resolved at load time. See
[docs/CONFIGURATION.md](docs/CONFIGURATION.md).

---

## Documentation

| Document | What it answers |
|----------|-----------------|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Why the layers exist; what each forbids |
| [DOMAIN_MODEL.md](docs/DOMAIN_MODEL.md) | Every domain model, and the contract they all satisfy |
| [ROADMAP.md](docs/ROADMAP.md) | All 34 modules with dependencies and completion criteria |
| [CODING_STANDARDS.md](docs/CODING_STANDARDS.md) | Style, typing, errors, naming, versioning, commits |
| [TESTING_STANDARDS.md](docs/TESTING_STANDARDS.md) | The four tiers and what belongs in each |
| [DEVELOPMENT_WORKFLOW.md](docs/DEVELOPMENT_WORKFLOW.md) | Branching, review, release, dependency updates |
| [CONFIGURATION.md](docs/CONFIGURATION.md) | Precedence, profiles, secrets, adding a setting |
| [LOGGING.md](docs/LOGGING.md) | Channels, formats, context, rotation, crash reports |
| [DATABASE.md](docs/DATABASE.md) | Schema, repositories, transactions, migrations, maintenance |
| [DATA.md](docs/DATA.md) | Source formats, sniffing, readers, the load pipeline |
| [QUALITY.md](docs/QUALITY.md) | The rules, the severities, cleaning and scoring |
| [SESSIONS.md](docs/SESSIONS.md) | Zones, calendars, sessions, labelling, profiles |
| [RESAMPLING.md](docs/RESAMPLING.md) | Timeframes, boundaries, execution modes, validation |
| [BACKTEST.md](docs/BACKTEST.md) | The replay loop, its policies, and what makes it honest |
| [EXECUTION.md](docs/EXECUTION.md) | Spread, slippage, impact, commission, fees, liquidity, re-costing |
| [PORTFOLIO_RISK.md](docs/PORTFOLIO_RISK.md) | Positions, capital, exposure, margin, the limits and the risk states |
| [STRATEGIES.md](docs/STRATEGIES.md) | How a rule is declared, what it may read, and what it may ask for |
| [DATASETS.md](docs/DATASETS.md) | Specification, alignment, missing data, warm-up, labels, splits, identity |
| [BUILD_LEDGER.md](docs/BUILD_LEDGER.md) | What each completed module delivered, and why |
| [PROJECT_STATUS.md](docs/PROJECT_STATUS.md) | Current state and verified gate results |
| [CONTRIBUTING.md](CONTRIBUTING.md) | How to make a change that will be accepted |
| [docs/adr/](docs/adr/) | Decision records, with the alternatives rejected |

---

## Requirements

* Python 3.12 (the version is pinned; 3.13 is not yet supported by the pinned
  numeric stack)
* No services are required to run the platform — the filesystem adapters and
  SQLite are the zero-dependency baseline
* PostgreSQL is optional and needs `psycopg`; its dialect is complete and
  tested, but no live connection has been exercised (see
  [docs/DATABASE.md](docs/DATABASE.md))

## Licence

Proprietary. See [LICENSE](LICENSE).
