# Changelog

All notable changes to this project are recorded here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
the project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
with the platform-specific reading described in
[`docs/CODING_STANDARDS.md §11`](docs/CODING_STANDARDS.md).

Two guarantees hold across every release, because research results outlive code:

* **Stored experiment records stay forward-readable.** A record written by an
  older version remains readable; a format change requires a migration.
* **Completed modules stay compatible.** A later module never requires changes
  to an earlier one. Where an earlier module must genuinely change, the reason
  is recorded here and in `docs/ARCHITECTURE.md`.

---

## [Unreleased]

**Module 031 — SDK & Public Platform Interface.** The curated, typed, documented
surface an external application programs against. **Module 031 exposes the platform;
it does not become one.**

### Added

* **`aqrp.sdk`** — nineteen modules, 65 exported names, **interfaces** layer. It
  replaced a planned-status stub that had stood since Module 001, and the stub was
  stale: it described the module as 032.
* **`AQRPClient`, `Session`, sixteen services.** A client is a factory that opens
  nothing; a session is a wired platform instance a caller opens, uses and closes;
  a service is a stateless facade. `client.session()` returns a **new, unopened**
  session every time — there is no default one and no global client, because a
  platform instance owns a seed scope and a run identity that must not be silently
  shared.
* **Delegation as declared data.** Every service names `DELEGATES_TO` — the
  `aqrp.*` modules it fronts. Checked at construction, published through
  `describe_services()`, verified by the guard. An integrator reads at runtime
  which module actually does the work.
* **Sixteen services**: `DatasetService`, `ValidationService`, `BacktestService`,
  `ExecutionService`, `PortfolioService`, `StrategyService`, `StatisticsService`,
  `RobustnessService`, `OptimizationService`, `ResearchService`,
  `KnowledgeService`, `MemoryService`, `AgentService`, `ReportingService`,
  `MonitoringService`, `MT5Service`.
* **Provenance read, never invented.** The SDK's `sk-` digest names the *request*.
  Artefact identities come from the producing module — `ds-`, `bt-`, `mb-`, `mr-`,
  `qn-` — and are carried forward verbatim; an artefact publishing none gets an
  **empty** identity, never a minted one. No digest reads a clock, a pid or a
  hostname.
* **Eleven stable error codes over forty platform exception types.** Every
  `SDKError` carries the original on `cause`, chained, with its type, module,
  message and platform context. Branch on `code`, never on the message. **A
  failure never becomes a successful response**: a `Response` is constructible only
  from work that completed.
* **Three version numbers, one to pin.** `API_VERSION` moves only when the
  contract changes; `SDK_VERSION` when this adapter's code does; `PLATFORM_VERSION`
  when Modules 001–030 do. `check_compatibility()` refuses an unserved API version
  at client construction. `@deprecated` annotates and removes nothing — removal is
  permitted only in a later **major** version, and no mechanism here removes a
  public name at all.
* **Capability discovery by import, not by probing.** `MT5` and `MT5_TERMINAL` are
  separate capabilities: Module 030's record types work without the vendor wheel,
  and conflating the two would report a working integration to somebody who cannot
  connect. Every absence states a reason.
* **`ConnectionConfig` holds no credential.** A `Secret` is supplied at connect
  time and never stored on an object a caller might log, pickle or serialise.
* **The twenty-first boundary**, `the-sdk-exposes-and-does-not-implement` — the
  only one that cannot work by restricting reach. It denies `interfaces` (the CLI
  is a consumer of the same services, not a dependency) and `extensions`, and
  `aqrp.sdk.guard` checks the rest: every service fronts a real module inside
  Modules 001–030 (**including one named only as a string**), the package imports
  no numeric or concurrency library, it contains no unbounded loop, wait, retry,
  cache or `atexit` hook, and it holds nothing mutable at module scope.

### Changed

* **The planned roadmap tail moved by one**, for the seventh time and the fifth by
  ADR. REST API 031→032, Telemetry Export 032→033, MetaTrader 5 Expert Advisor
  Export 033→034, Deployment 035→036, Columnar Time-Series Store 036→037. The old
  Module 034, *Public SDK & Plugin Ecosystem*, is **split**: the SDK half becomes
  Module 031 with `sdk`, the plugin half stays as Module 035 with `extensions` and
  now depends on 031. Every module moved was `planned`; **no completed module was
  renumbered, merged or removed.** Recorded in
  [ADR-0043](docs/adr/0043-the-sdk-exposes-and-does-not-implement.md).
* `tests/architecture/test_contract.py` — the completed-module range moved from
  `[1..30]` to `[1..31]`. The only pre-existing test changed.

### Notes

* Module 031 shipped as a **build-only** phase, as its contract instructs: no
  dedicated unit, integration, adversarial, performance or coverage suites. What
  was run — 186 smoke assertions across eleven groups, 39 doctests, `ruff`,
  `mypy --strict`, the architecture contract and the full 5,054-test regression —
  is recorded in [`docs/BUILD_LEDGER.md`](docs/BUILD_LEDGER.md). **Build
  verification is not equivalent to behavioural proof.**
* **No service method has been exercised against a live platform run.** Delegation
  was verified structurally and one real delegated call was made end to end. The
  heavier paths were verified by signature agreement, not execution.
  [`docs/SDK.md`](docs/SDK.md) §14 lists every gap honestly — including the
  packages with no service in API 1.0, in-memory pagination, deadlines carried but
  not enforced, and no async surface.
* **Every guard was shown to fail as well as pass**, including the check that a
  docstring *discussing* retries and loops does not itself trip the scan.

---

## [Unreleased — Module 030]

**Module 030 — MT5 Integration & Market Connectivity.** The seam between AQRP and a
MetaTrader 5 terminal. **Module 030 connects and transports; it does not decide what to
trade.**

### Added

* **`aqrp.mt5`** — nineteen modules, 102 exported names, **infrastructure** layer. It
  replaced a planned-status stub that had stood since Module 001, and the stub was stale:
  it described the module as 031 and its scope as Expert Advisor export.
* **A connection that is an object, not a process.** Six lifecycle states, explicit
  `open()` and `close()`, context-manager support. No module-level handle, no
  `get_connection`, no lazy singleton, no `atexit` hook. `MetaTrader5.initialize()` is a
  process global and this module cannot change that — what it does is refuse to hide it:
  every request carries its connection's `mc-` identity, every response is checked against
  it, and a response that came back through the wrong connector raises
  `MT5IdentityMismatchError` rather than quietly attributing one account's state to another.
* **A broker timestamp that survives.** `MT5TimeBase` declares what a raw integer is and
  what offset the server clock carries; `time_raw` stays on every bar and tick beside the
  resolved instant, and the declaration sits in the batch's provenance **and inside its
  fingerprint**. Most retail brokers run at UTC+2 or UTC+3 and say so nowhere in the feed;
  reading those integers as UTC shifts a whole history by hours and produces not one
  malformed record. An undeclared offset resolves in UTC but serialises as `"unknown"`,
  never `0`.
* **Requested and executed, on separate fields.** Price from price, volume from volume, so
  slippage and shortfalls are readable. MetaTrader returns retcode `10009` — "done" — for
  an order that dealt less than was asked for; `classify_outcome` compares the volumes and
  says `PARTIALLY_FILLED`, with the broker's number still on the receipt.
* **A timeout that means unknown.** `MT5TradeOutcome.UNKNOWN` carries no execution figures
  at all, and attaching any is refused at construction — the request may have reached the
  broker and may have executed after this side stopped waiting.
* **Three tickets that stay three.** `MT5Position`, `MT5Order` and `MT5Deal` each carry
  their own, cross-referencing by separately named fields. On a netting account the
  position ticket equals the opening order's, and code that merges them works until it
  meets a hedging account.
* **Five account reading types.** `Balance`, `Equity`, `Margin`, `FreeMargin` and
  `MarginLevel`, each carrying a `ValueStatus`. MetaTrader reports `margin_level` as `0.0`
  when no margin is in use — the opposite of a margin level of zero — so `UNDEFINED` is a
  member and a flat account gets it. Free margin is read, never derived.
* **Capabilities declared, not assumed.** Eighteen of them. A feed with no tick history
  *refuses* rather than returning an empty array a caller would read as a quiet market.
  There is no `discover()`: probing trading capabilities means sending real orders.
* **Defects reported, never repaired.** Duplicates, out-of-order rows, missing periods,
  unaligned timestamps and rows outside the requested range are detected and named.
  Nothing is sorted, filled, de-duplicated or resampled. Requested range and returned
  range are separate fields, and a failed call declares `NOT_RETURNED` rather than the
  `EMPTY` a holiday produces.
* **Duplicate submissions detectable.** `MT5Request.request_id` is a content digest of the
  operation, parameters, connection and caller-supplied `idempotency_key`, with no clock
  in it — so two identical submissions derive the same string.
* **Optional by construction.** `aqrp.mt5` imports and every record type works with no
  terminal and no wheel; the vendor package is resolved in one function at send time. A
  clean subprocess importing `aqrp.mt5` leaves `MetaTrader5` out of `sys.modules`. New
  `aqrp[mt5]` extra, Windows-only.
* **`RecordedTransport`** — a replay transport keyed by request identity that returns
  `UNAVAILABLE` for an uncovered window rather than an empty success.
* **The twentieth boundary**, `mt5-connects-and-does-not-decide`. The only one guarding a
  live broker connection, and the only one that forbids its own layer's siblings.
  `aqrp.mt5.guard` enforces at runtime what the import checker cannot see: no signal, no
  sizing, no invented stop or target, no martingale/grid/trailing loop, no retry, no
  fabrication.

### Changed

* **The planned roadmap tail moved by one**, for the sixth time and the fourth by ADR.
  REST API 030→031, Telemetry Export 031→032, MetaTrader 5 Expert Advisor Export 032→033,
  Public SDK 033→034, Deployment 034→035, Columnar Time-Series Store 035→036. The `mt5`
  package moved from the EA-export module onto this one, and EA export now *extends* it
  rather than owning it. Every module moved was `planned`; **no completed module was
  renumbered, merged or removed.** Recorded in
  [ADR-0042](docs/adr/0042-the-connector-transports-and-does-not-decide.md).
* `tests/architecture/test_contract.py` — the completed-module range moved from `[1..29]`
  to `[1..30]`. The only pre-existing test changed, and the per-module close marker every
  module before this one has moved.
* `docs/PROJECT_STATUS.md` — the module table was stale at "21 of 35 complete" and now
  reads 30 of 36, with Modules 027, 028 and 029 marked complete as they already were.

### Notes

* Module 030 shipped as a **build-only** phase, as its contract instructs: no dedicated
  unit, integration, adversarial, performance or coverage suites. What was run — 116 smoke
  assertions across ten groups, 48 doctests, `ruff`, `mypy --strict`, the architecture
  contract and the full 5,037-test regression — is recorded in
  [`docs/BUILD_LEDGER.md`](docs/BUILD_LEDGER.md). **Build verification is not equivalent
  to behavioural proof.**
* **`MetaTrader5Transport` has not been exercised against a running terminal.** No live
  broker account was used and none was required. [`docs/MT5.md`](docs/MT5.md) §9 lists
  every known limitation honestly.
* The smoke run **found a real defect**: `verify_no_decision_surface` failed to reject
  `size_position_from_equity`, because the fragment list held `position_size` and not
  `size_position`. Three `size_*` fragments were added.

---

## [Unreleased — Module 029]

**Module 029 — Monitoring & Benchmarking.** Two packages that share a purpose and no
layer: one records what a running system reported about itself, the other measures
workloads a caller declared. **Module 029 observes and measures; it does not act, and
it does not choose.**

### Added

* **`aqrp.monitoring`** — eleven modules, 38 exported names, **infrastructure** layer.
* **`aqrp.benchmarking`** — thirteen modules, 54 exported names, **application** layer.
  Both replaced planned-status stubs that had stood since Module 001.
* **An unread counter that stays unread.** Three observation states — `OBSERVED`,
  `UNAVAILABLE`, `SKIPPED` — the two absences kept apart, both requiring a reason and
  neither able to carry a number. On a dashboard read at speed, a failed memory probe
  rendered as `0 bytes` does not merely lose information, it reassures.
* **A collector that cannot poll.** Values are handed in; nothing reads a clock, walks
  `/proc`, samples the GC or inspects the process table — the twelfth guarantee made
  structural rather than promised.
* **Health reported, never computed.** Four states, each one something a component can
  say about itself. `UNKNOWN` ranks **above** `HEALTHY`, because silence is the shape
  most outages take in their first minute.
* **Fifteen clock-free identity registers** — `qm- qs- qe- qh- qn- qr-` for monitoring,
  `bs- bw- bg- bm- br- bo- bl- bc- bp-` for benchmarking. Two snapshots of identical
  observed state share an identifier, so a quiet night collapses to one repeated.
* **Declared identity separated from measured identity.** `bs-` covers the workload,
  configuration, metrics and declared size and **nothing measured**, so the same
  declaration gives the same identifier anywhere; `br-` adds the measurements and a
  **caller-declared** environment label. Nothing detects a hostname.
* **`BenchmarkMeasurement` with samples, a distribution, and no `value` property.** A
  benchmark reporting one number asserts something no timer supports. The distribution
  is Module 019's `summarise`, this package's only application import.
* **A runner that executes exactly what was declared** — no adjusting repeats, no
  adding warm-ups, no dropping metrics. The warm-up count is inside the configuration
  identity.
* **A failed workload that still produces a run**, every requested metric `FAILED` with
  the exception on the record.
* **Baselines recorded deliberately and never invented.** No `get_or_create`; `get`
  returns `None` and `require` raises; keyed on `(spec, environment, revision)` with no
  fallback; `from_run` requires a stated reason.
* **Comparison under declared tolerances only**, with four obstacles reported rather
  than resolved — a missing measurement is `INDETERMINATE` and **never**
  `WITHIN_TOLERANCE`, and `inconclusive_count` sits beside `regression_count`.
* **Two architecture boundaries** — the eighteenth and nineteenth —
  `monitoring-observes-and-does-not-act` and `benchmarking-measures-and-does-not-choose`.
* **Seven guard checks and 1,050 public names** walked against 57 forbidden fragments
  across the two packages, plus `check_tolerance_is_declared`, which refuses a threshold
  describing itself as tuned, learned, adaptive or derived.

### Changed

* **The planned tail was renumbered**
  ([ADR-0041](docs/adr/0041-measurement-observes-and-does-not-steer.md)). What were
  planned as Modules 030 (Monitoring & Telemetry) and 031 (Benchmarking Suite) ship
  together as Module 029, because the contract asked for them under that ordinal and
  `test_contract.py` requires completed modules to form a contiguous prefix. REST API &
  Dashboard Backend moves to **030**; the export half of the old Monitoring & Telemetry
  survives as a new **031, Telemetry Export & Alerting**; Modules 032–034 keep their
  numbers with one dependency correction. **No completed module moved and nothing
  planned was dropped.** The precedent is
  [ADR-0026](docs/adr/0026-data-validation-is-module-018.md).
* `architecture.yaml` — Module 029 is `complete`; two boundaries added.
* `tests/architecture/test_contract.py` — the completed-module prefix assertion now
  covers `[1..29]`. **The only pre-existing test changed.**

### Deferred

* **Metric exporters, an HTTP health endpoint and alert delivery.** Module 031: all
  three need an API surface and a deployment to ship to, and building them here would
  have meant claiming exporters that do not exist.
* **Persistence.** `BaselineStore` is a Protocol so a real store can be added without a
  caller changing.
* **Dedicated tests.** The module contract instructs a build-only phase. What was run
  instead — format, lint, `mypy --strict`, the architecture gate, all seven guards, 82
  doctests, a 156-assertion smoke check and the full 5,019-test suite — is recorded in
  [`docs/BUILD_LEDGER.md`](docs/BUILD_LEDGER.md) and
  [`docs/PROJECT_STATUS.md`](docs/PROJECT_STATUS.md). **Build verification is not
  equivalent to full behavioural proof.**

### Not built, deliberately

* Polling of any kind; inference of a health state from a metric; averaging, smoothing,
  resampling, interpolation or forecasting; workload generation, discovery or sweeps;
  automatic tolerance tuning; significance testing; curve fitting or extrapolation; any
  ranking, leaderboard or "fastest" API. Each is argued in
  [`docs/MONITORING.md`](docs/MONITORING.md).
* **`docs/MONITORING.md` §9 lists honestly every reason a benchmark number moves** —
  timer resolution, OS scheduling, frequency scaling, cache warmth, GC, `tracemalloc`
  overhead, ASLR and other load. The module reports distributions precisely because of
  it, and never claims a timing is reproducible.

### Unchanged, deliberately

* No completed module's behaviour changed. **Modules 030+ remain untouched.**

---

**Module 028 — Reporting & Charting.** The last layer before a person: deterministic,
provenance-preserving presentation of work that has already happened. It composes
documents out of values a caller already holds, fingerprints them to identifiers derived
from nothing but themselves, and renders them to canonical JSON, Markdown and SVG.
**Module 028 presents results; it does not judge them.**

### Added

* **`aqrp.reporting`** — fifteen modules, 50 exported names.
* **`aqrp.charting`** — nine modules, 41 exported names. Both packages replaced the
  planned-status stubs that had stood since Module 001.
* **An absence that cannot become a number.** `ReportValue` is the universal cell — a
  metric in a panel, a cell in a table, a fact in a manifest. It is `DEFINED` carrying
  exactly one of a number or a text, or it is `UNDEFINED` or `NOT_APPLICABLE` carrying
  **neither, plus a required reason**. Checked in the constructor, so a hand-edited
  document is refused on read-back too. The two absences stay apart, because "we could
  not work it out" and "the question does not arise" are different answers.
* **Absences render as words.** `undefined (return variance was zero)`, `n/a (book is
  flat)`, JSON `null` — never `0`, never a blank cell.
* **Eleven clock-free identity registers** — `rd-` report, `sp-` specification, `sn-`
  section, `bk-` block, `sr-` source, `at-` artefact, `ch-` chart, `cy-` series, `ax-`
  axis, `an-` annotation, `ly-` layout. `generated_at` and `producer` are recorded and
  reach no digest, so a report regenerated from unchanged inputs keeps its identifier.
* **Order inside every identity.** Sections, blocks, rows, columns, series and sources
  are hashed as sequences, which turns "this layer never re-orders results" into a
  checkable property rather than a promise.
* **`TableSpec.row_order`** — a stated reason for a results table's ordering — and
  `check_order_is_declared`, an opt-in refusal for a multi-row table that states none.
* **Warnings and limitations as separate records, both inside the report identity.** A
  caveat that could be dropped without the identifier moving could be dropped by anyone.
* **`ChartSpec`** and seven standard charts — equity curve, drawdown, trade,
  distribution, exposure, cost, benchmark — **none of which compute anything**. No
  cumulative sum, no running maximum, no binning, no totalling, no excess return.
* **A gap breaks a line.** The SVG renderer emits one path per unbroken run of defined
  points, because a bridged gap is a line the data does not support.
* **Four renderers behind two Protocols**, all byte-identical for the same input; the
  two JSON renderers are lossless and rebuild to the same identifier. **No locale
  anywhere.**
* **Two architecture boundaries** — the sixteenth and seventeenth —
  `a-report-presents-and-does-not-judge` and `charting-draws-and-does-not-decide`, so
  the one-way edge between Module 028's two packages is readable off the contract.
* **`aqrp.reporting.guard`** — four checks, twelve forbidden capabilities, and 1,158
  public names across **both** packages walked against 36 forbidden fragments.

### Changed

* `architecture.yaml` — Module 028 is `complete`; two boundaries added.
* `tests/architecture/test_contract.py` — the completed-module prefix assertion now
  covers `[1..28]`. **The only pre-existing test changed.**

### Deferred

* **HTML and PDF output, raster charts, `TearSheet`, `ChartTheme`, and a storage
  adapter.** Each is recorded in [`docs/REPORTING.md`](docs/REPORTING.md) §11 with the
  reason; none is half-built. Raster output in particular cannot be promised
  byte-identical, and a chart whose bytes differ between runs cannot be cited by digest.
* **Dedicated tests.** The module contract instructs a build-only phase. What was run
  instead — format, lint, `mypy --strict`, the architecture gate, all four guards, 71
  doctests, a 114-assertion smoke check and the full 4,995-test suite — is recorded in
  [`docs/BUILD_LEDGER.md`](docs/BUILD_LEDGER.md) and
  [`docs/PROJECT_STATUS.md`](docs/PROJECT_STATUS.md). **Build verification is not
  equivalent to full behavioural proof.**

### Unchanged, deliberately

* No completed module's behaviour changed. **Modules 029+ remain untouched.**

---

**Module 025 extension — a claim model for the knowledge base.** A revised
knowledge-engine contract arrived numbered "Module 028", which in this platform is
*Reporting & Charting*. It was implemented as an **extension of Module 025**, not a
renumbering and not a second package
([ADR-0039](docs/adr/0039-the-knowledge-base-gains-a-claim-model.md)), on the precedent
ADR-0037 set for the memory engine. **Module 028 was not started.**

### Added

* **`KnowledgeClaim`** on a new `kq-` register — subject, predicate, object, statement,
  kind, scope, state, assurance, validity, provenance, evidence, counter-evidence,
  limitations. A **content shape**, not a second versioned entity: it renders into a
  `KnowledgeVersion`, so there remains one version chain and one immutability rule.
* **`ClaimState`** — `PROPOSED`, `SUPPORTED`, `CONTESTED`, `REFUTED`, `SUPERSEDED`,
  `RETRACTED` — moved only by `transition_to`, which requires a **reason and an author**
  and is **called by nothing in the package**. Attaching evidence never moves a state.
  Leaving `RETRACTED` and re-entering `PROPOSED` are refused.
* **`KnowledgeAttestation`** on a new `kx-` register, binding one evidence to one claim
  with one of six `EvidenceStance` members, plus source version, methodology and
  observation range. `KnowledgeEvidence` is **untouched**, so every `ke-` identifier ever
  minted is unchanged.
* **`KnowledgeCounterEvidence`**, a type rather than a flag, refusing a non-opposing
  stance so contradictory evidence cannot be merged by accident.
* **`TemporalValidity`** — validity, observation and source-publication windows, kept
  apart from the version's creation time. Half-open intervals; a backwards interval is
  refused rather than swapped; an unstated bound stays unbounded rather than being filled
  from the clock.
* **Five statement shapes** — `KnowledgeObservation`, `KnowledgeDefinition`,
  `KnowledgeFinding`, `KnowledgeMethod`, `KnowledgeLimitation` — each fixing a content
  shape the knowledge *kind* alone did not check.
* **`KnowledgeAssurance`**, the categorical stand-in the revised §16 itself prescribes
  where an architecture forbids ordered confidence — and this one does, `confidence`
  having been a forbidden name fragment since Module 025 shipped. No numeric value, no
  ordering, **no `SortField` member**, and no code path that sets it.
* **`inspect_knowledge`** and `KnowledgeInspection` — an eleven-defect report with **no
  repair, no severity and no score**, de-duplicated and deterministically sorted.
* **Nine named lookups** — `get`, `get_version`, `find_by_kind`, `find_by_source`,
  `find_by_status`, `find_by_state`, `find_by_subject`, `find_by_relation`,
  `find_by_validity`, `retrieve_snapshot` — as **free functions**, so neither shipped
  `KnowledgeStore` implementation had to change. All share one `DEFAULT_ORDER`.
* **Three relation kinds** — `QUALIFIES`, `REPLICATES`, `DEFINES`, taking `RelationKind`
  to thirteen; the last two acyclic.
* **`check_assurance_is_not_ordered()`**, and four more forbidden name fragments —
  `auto_promote`, `count_evidence`, `infer_state`, `verdict` — now 45, checked against
  1,565 public names.

### Changed

* `aqrp.knowledge` exports 114 names, up from 82. `RelationKind` gained three members and
  `RelationKind.is_acyclic` covers two of them; **no existing member changed meaning.**
* The `enums`, `identity` and `guard` module docstrings, and the
  `knowledge-stores-and-does-not-conclude` boundary reason, now state why a
  caller-supplied `REFUTED` is permitted where a computed `RESOLVED` is not.

### Unchanged, deliberately

* `KNOWLEDGE_ENGINE_VERSION` and `KNOWLEDGE_SCHEMA_VERSION` stay at `1.0.0`. Adding enum
  members, registers and records cannot alter the identifier an unchanged input derives,
  and `_digest` and all nine original registers are untouched.
* No existing identifier, name or refusal was removed or relaxed; no completed module's
  behaviour changed; **Module 028 and beyond remain untouched.**

### Deferred

* **Dedicated tests.** The revised §24 instructs a build-only phase. What was run instead
  — format, lint, `mypy --strict`, the architecture gate, both guards, 106 doctests, a
  110-assertion smoke check and the full 4,971-test suite — is recorded in
  [`docs/BUILD_LEDGER.md`](docs/BUILD_LEDGER.md) and
  [`docs/PROJECT_STATUS.md`](docs/PROJECT_STATUS.md). **Build verification is not
  equivalent to full behavioural proof.**

---

**Module 027 — Autonomous Research Agents.** The loop that makes the platform
autonomous, and the module the previous twenty-six were shaped to make safe. It proposes
a hypothesis from a declared space, designs a study that honours a charter, runs it
through Module 023, interprets the result against a criterion fixed before the run, and
records what happened — under an immutable charter, stepped by the caller, with every
step written down. **Module 027 proposes research; it cannot lower the bar it was
given.**

### Added

* **`aqrp.agents`** — thirteen modules, 5,227 lines, 68 exported names.
* **Six refusals, each raising and none repairing.** `BarLoweredError` on a plan asking
  for less validation than its charter declares — including one that merely *omits* a
  requirement, which is the most natural way to lower a bar and the one that looks least
  like a change. `HiddenSearchError` on a conclusion reporting fewer trials than the
  proposal ledger holds. `HypothesisError` on an interpretation recorded against a
  hypothesis whose fingerprint moved. `ForbiddenCapabilityError` on an agent claiming
  `OBSERVED`, writing knowledge a charter did not permit, or claiming more evidential
  weight than it was given. `AgentStateError` on abandoning a study that was already
  submitted. Charter limits are **recorded as a `TerminationReason`**, not raised.
* **A boundary that is the design.** Three application packages permitted — `research`,
  `knowledge`, `memory` — and every other one denied. The agent cannot run a backtest,
  call the optimiser, fit a model or touch a dataset, because everything it does must
  survive being written down as a `ResearchPlan` first, and therefore inherits Module
  023's budget, DAG, seeds, checkpoints, cancellation and lineage for free.
* **Seven identity registers** — `ag-` `ac-` `ah-` `ap-` `aa-` `as-` `ai-` — with **no
  clock, no random token, no process id and no hostname** in any. The charter is inside
  the agent identity and the agent inside the session identity, so **no session
  identifier can span two different bars**. The metric is inside the hypothesis identity
  and the criterion inside the interpretation identity, so neither can be changed after
  the fact without producing a different record.
* **`AgentCharter`**, frozen, with `strengthened()` as its only mutator and one that runs
  one way. Validation requirements are required and non-empty; `evidence_strength`
  defaults to `MEMORY_ONLY`.
* **`HypothesisSpace`**, a declared finite cross product enumerated in sorted-axis order
  with no scoring, ranking, pruning or sampling, whose size is known before enumeration.
* **`ProposalLedger`**, append-only, where `counts_as_trial` is unconditionally `True` —
  discards included, because the discarded proposals are the ones that would otherwise
  vanish from the denominator.
* **`AgentSession`**, two state machines, no terminal state ever left, and a summary
  reporting the **trial count and the refusal count** next to the findings.
* **`PlanTemplate` / `design_plan`**, the only seam into Module 023, which invents no
  research configuration: a template is written by a person and the agent fills only the
  conditions the hypothesis names. A template with no validation requirements is refused;
  an undeclared condition is refused rather than dropped.
* **`ResearchAgent`** with `run_cycle()` and `run(max_cycles=n)` — a `for` over a number
  the caller passed. **There is no `while True` in the package.**
* **`docs/AGENTS.md`** and
  **`docs/adr/0038-an-agent-proposes-and-cannot-lower-the-bar.md`** — new.

### Changed

* **`architecture.yaml`** — Module 027 marked complete and the platform's **fifteenth
  boundary** declared, `an-agent-proposes-and-cannot-lower-the-bar`.
* **`tests/architecture/test_contract.py`** — the completed-module prefix assertion
  extended to `[1..27]`. The only pre-existing test changed.
* **`src/aqrp/agents/__init__.py`** — the placeholder docstring replaced. It described a
  planned module and was still headed "Module 026", predating the 025/026 renumbering.

### Notes

* **A sixth door was found during the build, not designed in.** After the charter refuses
  a design the cycle must return to `PROPOSE`, and the first version placed no
  restriction on that escape — which would have let a loop abandon a study *after seeing
  the result* and report only its favourable ones. `abandon_cycle` is now permitted only
  before a plan has been submitted. The bug surfaced as a failing smoke check; the fix
  was a rule.
* **The guard caught one of the author's own names.** `Interpretation.means_profitable`
  tripped the `profitab` fragment. It was replaced with Module 026's precedent — a
  `MEANS` constant written into every serialised payload — so the caveat travels with the
  data rather than living in a docstring.
* **Module 027 shipped as a build-only phase.** Its test tiers are deferred to the
  platform-wide validation pass, as Modules 017–026 were. Verified instead:
  `ruff format --check .`, `ruff check .`, `mypy --strict` (13 agent files),
  `check_architecture.py` (**586 modules, 3,237 imports, 0 violations**),
  `pytest tests/architecture` (**259 passed**), `pytest --doctest-modules
  src/aqrp/agents` (**43 passed**), and **95 hand-written smoke assertions** across the
  six refusals and the loop — including a replay producing the same session identifier
  and the same ledger fingerprints. **Build verification is not equivalent to full
  behavioural proof**, and for this module that sentence should be read twice.

---

**Module 026 — Memory Engine, extended against a revised contract (ADR-0037).** A revised
memory-engine contract arrived on 2026-08-24 headed *"Module 027 — Memory Engine"*. In this
platform Module 027 is **Autonomous Research Agents**, and the revision itself forbids the
memory engine an agent loop, so it was implemented as an **extension of Module 026** rather
than a renumbering (no completed module has ever been renumbered) or a second package (the
revision's own §1 forbids duplicating identity, provenance and serialisation primitives).
Eight real gaps were closed. **No existing identifier changed, no name was removed and no
refusal was relaxed.**

### Added

* **`src/aqrp/memory/relations.py`** — relationships as first-class records. `MemoryLink`
  carries a source, target, `ReferenceRole`, target kind and an `mn-` identity that **sorts
  endpoints for symmetric roles**, so one disagreement recorded by both parties is one edge,
  and leaves directional roles in order, because reversing one reverses the claim. Four
  refusals and **none of them repairs anything**: blank endpoints and forbidden
  self-relations at construction, incompatible duplicate edges via
  `check_no_conflicting_links`, and cycles via `check_links_acyclic` over the six roles
  `ReferenceRole.is_acyclic` names. `collect_link_conflicts` enumerates conflicts among
  links somebody recorded; nothing reads two memories and decides they disagree.
* **Five memory types**, taking `MemoryType` from eleven to sixteen — `EXPERIENCE`,
  `OBSERVATION`, `HYPOTHESIS`, `REJECTION`, `LIMITATION`. The enum now states openly that
  four members name a *layer* and twelve name what the memory *is*. Still no `OTHER`, still
  no `GENERIC`, still nothing that assigns a type by reading content.
* **Five `ReferenceRole` members** — `CAUSED_BY`, `REPRODUCES`, `RESOLVED_BY`, `REFERENCES`,
  `RECURS_WITH` — plus **`CONFIRMS` as an alias of `SUPPORTS`**, not a sixteenth role:
  `ReferenceRole.CONFIRMS is ReferenceRole.SUPPORTS`. Two names for one relation would make
  a store answer "what confirms this?" differently depending on which name the author
  picked.
* **`RejectionRecord` and `RejectionKind`** — the closed five-member list §9 names, with a
  **required reason**. **There is no method that reads the rejections and returns the
  survivors**: elimination is selection performed backwards.
* **`ExperienceRecord`** — what happened, a required outcome, the conditions, and opaque
  identifiers for experiment, run, dataset, dataset version, model configuration, strategy
  and artifacts. **It has no `conclusion` key and no method that would fill one.** The
  conclusion is a `LessonRecord` an author writes, and the two are separate classes so the
  step between them is taken deliberately.
* **Eight fields on `FailureRecord`**, all defaulted so every existing construction still
  builds: `failure_kind`, `triggering_conditions`, `affected_component`,
  `source_artifact_id`, `stated_severity`, `resolved`, `resolution_reference`,
  `recurrence_count`. `resolved` without a `resolution_reference` is **refused**.
  `recurrence_count` is a number **the caller supplies and nothing maintains** — an engine
  that counted repeats for itself would be performing the counting half of "repeated
  failures become rules".
* **`MemoryIdentity`** (item/version/revision, validating **shape, not existence**),
  **`MemoryAnnotation`** (the three authored fields, owning the digest already folded into
  every version identity), and **`MemoryRecall`** (the citable record of a recall, with the
  returned **order** inside its identity and **no clock** in it).
* **Two identity registers** — `mn-` for links, `mr-` for recalls. Thirteen becomes fifteen.
* **`MemoryRelationError`**, and four more forbidden name fragments — `optimal`,
  `profitab`, `recommend`, `winner` — now 53, checked against **1,981** public names.
* **`docs/adr/0037-the-memory-engine-vocabulary-is-extended-not-replaced.md`** — new.

### Changed

* **`docs/MEMORY.md`** — a new §17 on relationships, a rewritten §10 covering seven
  structured records, the sixteen memory types with a table of the distinctions easiest to
  lose, and the new registers, annotation and recall material. It now cites **two contract
  revisions and says which**: a bare `§n` is the original Module 026 contract, a **`rev.
  §n`** is the 2026-08-24 revision. The two number their clauses differently — the
  original's §15 is retrieval, the revision's §15 is retention — so an unmarked reference
  would be actively misleading. The same convention is used in the package's docstrings.
* **`MemoryVersion.annotation_fingerprint`** now delegates to `MemoryAnnotation.fingerprint`
  so the digest has one definition. The digest itself is unchanged.

### Not changed, deliberately

* **`MEMORY_ENGINE_VERSION` and `MEMORY_SCHEMA_VERSION` were not bumped.** They are bumped
  when a change could alter the identifier an unchanged input derives; adding enum members,
  registers and defaulted fields does none of that, and the full suite passing unmodified is
  the evidence. Bumping them would have invalidated every existing snapshot for nothing.
* **No relevance field was added**, though §12 of the revision permits a caller-supplied
  one. `relevance` is a forbidden fragment in this package, and ADR-0036 withdrew relevance
  ranking on the argument that an agent acting on a silently-ordered view of memory produces
  reasoning that looks sound and rests on a selection nobody recorded.
* **The architecture boundary needed no edit.** `relations.py` imports nothing outside the
  package, so `memory-remembers-and-does-not-decide` and the completed-module prefix
  assertion both stand as they were.
* **Dedicated tests remain deferred**, as §27 of the revision instructs in as many words.
  **Build verification is not equivalent to full behavioural proof.** Verified instead:
  `ruff format --check .` (720 files), `ruff check .`, `mypy --strict` (574 files),
  `check_architecture.py` (574 modules, 3,170 imports, 0 violations), `pytest
  tests/architecture` (259 passed), `pytest --doctest-modules src/aqrp/memory` (187 passed,
  up from 174), and `pytest -m "not performance"` (**4,953 passed**, 5 skipped) with **no
  existing test modified**.

---

**Module 026 — Memory Engine.** A persistent, provenance-aware layer for what a research
programme has *been through*, as distinct from what it knows. It keeps eleven memory types
apart from five groundings — because an observed failure and an inferred failure can read
identically and only the grounding separates them — derives every identity from content
with no clock, no random token, no process id and no hostname in any of them, holds scope
as an ordered path that a lookup never widens unless asked, bounds working memory with a
deterministic eviction rule, expires from a state the caller supplies, records ten
lifecycle events on an append-only ledger including every recall, and assembles contexts
that record what they left out and why. **Module 026 remembers and recalls; it does not
decide anything.** It performs no ranking, computes no relevance, holds no embeddings, runs
no semantic or vector search, classifies nothing by reading it, summarises nothing, draws
no lesson, closes no question, resolves no conflict, computes no confidence, decides
neither what to remember nor what to forget, never turns an inference into an observation,
never infers profitability from a success memory, generates no hypothesis, plan, strategy
or parameter set, fits no model and runs no autonomous loop.

### Added

* **`aqrp.memory`** — twenty-seven modules:
  * **enums** — sixteen closed vocabularies. `MemoryType` (working, episodic, semantic,
    procedural, lesson, decision, question, failure, success, context, state — with **no
    `OTHER` and no `GENERIC`**), `MemoryGrounding` (observed, inferred, reported,
    user-supplied, system state), `MemoryStatus` (seven, **none of which erases**, expired
    included), `MemoryPriority` (a declared handling instruction, never a computed
    importance), `MemoryScopeKind` (nine, each carrying a containment rung), `SourceKind`,
    `ReferenceKind`, `ReferenceRole` (ten, carrying `is_symmetric` and
    `implies_derivation`), `ProvenanceOrigin`, `RetentionKind` (six), `QuestionStatus`
    (five, **none entered automatically**), `MemoryEventKind` (ten), `EpisodeEventKind`
    (eleven), `ConsolidationKind` (five), `ConflictState` (open, dormant and
    resolved-elsewhere — the third refused unless it names who resolved it),
    `ExclusionReason` (seven, **none of them "not relevant enough"**), `ActorKind`,
    `MemorySortField` (thirteen, and **no `RELEVANCE`**), `SortDirection`, `TextMatch`
  * **errors** — fifteen typed failures, with the base class named `MemoryEngineError`
    rather than `MemoryError` because the latter is a builtin the interpreter raises when
    it runs out of RAM
  * **identity** — thirteen registers, each a digest of what it names, **with no clock in
    any of them** and the schema version folded into every one: `mi-` memory, `mv-`
    version, `me-` episode, `mo-` episode event, `ms-` source, `mf-` reference, `mp-`
    provenance, `mt-` retention, `mg-` policy, `mx-` context, `ml-` ledger event, `mk-`
    snapshot, `mc-` conflict. Plus `duplicate_key`, which is content **plus** provenance
  * **serialization** — the canonical-form helpers, including the unknown-key refusal
  * **scope** — `MemoryScope` and `ScopeSegment`: an ordered path checked broad-to-narrow,
    global as the empty path, containment by prefix, and inheritance the caller asks for
    by name
  * **source** — `MemorySource` (where a memory came from) and `MemoryReference` (what it
    points at, and what it says about it, across ten roles)
  * **provenance** — `MemoryProvenance` with four refusals at construction, including a
    half-populated `UNKNOWN`
  * **retention** — six kinds, `RetentionState`, `RetentionDecision`, `eviction_key` and
    `plan_bounded_expiry`. **Nothing reads a clock**: the moment, the ended sessions and
    the ended runs are all supplied
  * **records** — `LessonRecord` (limitations required), `FailureRecord` (an observed
    reason only where somebody established one), `SuccessRecord` (conditions and
    limitations required, carrying the contract's own "not a profitable strategy" warning
    in its stored content), `DecisionRecord`, `QuestionRecord`
  * **item** — `MemoryItem` and `MemoryVersion`, with eleven successor methods that each
    produce revision *n+1* and edit nothing, and `stated_confidence` stored as **text**
  * **episode** — `MemoryEpisode` and `EpisodeEvent`, with an identity that survives an
    append and a membership fingerprinted separately
  * **ledger** — `MemoryLedger` and `MemoryEvent`, append-only, with the event's position
    in its identity and no removal, edit or compaction
  * **query** — `MemoryFilter` (twenty-five fields), `MemoryQuery`, `MemoryResult`,
    `TextCriterion`, `ReferenceCriterion`, `apply_order`, `latest_by_item`
  * **index** — `MemoryIndex`, thirteen inverted maps, returning a **superset** and never
    an answer
  * **cache** — `MemoryQueryCache`, bounded, store-owned, keyed on query fingerprint plus
    content stamp plus ledger fingerprint plus policy identifier plus schema and engine
    versions
  * **policy** — `MemoryPolicy`, the configuration a store runs under, fingerprinted into
    both the cache key and the snapshot
  * **working** — `WorkingMemory`, bounded, deterministic, and **returning everything it
    evicts** as an expired version carrying the reason
  * **consolidation** — `MemoryConsolidator` and `ConsolidationOutcome`: merge, promote,
    derive, supersede, archive, and nothing else
  * **conflicts** — `MemoryConflict` and `collect_conflicts`, symmetric throughout
  * **retrieval** — `MemoryRetrieval`, one named method per dimension §15 lists, every one
    taking the ordering as an argument
  * **context** — `MemoryContext`, `ExcludedMemory` and `assemble_context`, recording
    inclusions, exclusions with reasons, the selection policy and the snapshot fingerprint
  * **snapshot** — `MemorySnapshot` with two digests, one logical and clock-free, one
    byte-level, plus the ledger position and the policy identifier
  * **document** — the file-level import/export surface over the snapshot format
  * **store** — the `MemoryStore` Protocol plus `InProcessMemoryStore` and
    `FilesystemMemoryStore`, the latter delegating every rule to the former
  * **knowledge_link** — `KnowledgeRef`, `knowledge_source` and `promote_to_knowledge`.
    **The only module in the package that imports `aqrp.knowledge`**
  * **guard** — nineteen forbidden capabilities, forty-nine forbidden name fragments, one
    explicitly permitted name, and five checks wired into the write, classification,
    content, query and import paths
  * **`__init__`** — 123 exported names
* **`architecture.yaml`** — the fourteenth boundary,
  `memory-remembers-and-does-not-decide`, forbidding every application package except
  `knowledge`, with `forbid_later_modules: true`.
* **`docs/MEMORY.md`** and
  **`docs/adr/0036-memory-remembers-and-does-not-decide.md`** — new.

### Changed

* **Module 026 is renamed** from "Long-Term Memory" to **Memory Engine**, and two of its
  three planned roadmap criteria are withdrawn as capabilities the module contract
  forbids: *retrieval is relevance-ranked* (§15 forbids semantic ranking, embeddings,
  vector databases, LLM retrieval, learned relevance and automatic "most useful memory"
  scoring, by name) and *memory is summarised* (§26 forbids automatic summarisation).
  Memory remains **bounded**, and *durable memories are consolidated into knowledge*
  stands. Recorded in [ADR-0036](docs/adr/0036-memory-remembers-and-does-not-decide.md).
* **`tests/architecture/test_contract.py`** — the completed-module prefix assertion
  extended from `[1..25]` to `[1..26]`. **The only pre-existing test changed.**
* **`src/aqrp/memory/__init__.py`** — the placeholder docstring replaced. It described a
  package with relevance ranking and consolidation-by-summary, which the module contract
  forbids.
* Documentation: `ROADMAP.md`, `PROJECT_STATUS.md`, `ARCHITECTURE.md`, `BUILD_LEDGER.md`,
  `README.md`, `docs/index.md`, `mkdocs.yml`.

No source file of Modules 001–025 was modified.

### Notes

* **The dependency on Module 025 is a real import edge** — the first between two
  application packages. It is confined to `aqrp.memory.knowledge_link`, runs one way, and
  is checked from both ends: Module 025's boundary forbids it `memory`.
* **Module 026 shipped as a build-only phase.** Its test tiers are deferred to the
  platform-wide validation pass. What was run instead — the doctest suite, a 169-assertion
  manual smoke check across 21 groups, the architecture gate, `ruff`, `mypy --strict` and
  the full existing suite — is recorded in `docs/BUILD_LEDGER.md`. **Build verification is
  not equivalent to full behavioural proof.**

---

**Module 025 — Knowledge Base.** Deterministic, provenance-first storage and retrieval
for what a research programme has learned. It keeps ten kinds of knowledge apart rather
than collapsing them into text, derives every identity from content with no clock in any
of them, makes every version immutable, records where each claim came from or says
`UNKNOWN` explicitly, holds contradictions as contradictions, and answers exact,
structural, deterministically ordered queries. **Module 025 stores knowledge; it does not
conclude anything.** It performs no ranking, computes no relevance, holds no embeddings,
runs no semantic or vector search, decides no contradiction, computes no truth or
confidence score, weighs no evidence, tags and summarises nothing on an author's behalf,
never promotes a claim from unverified to verified, generates no hypothesis, plan,
strategy or parameter set, fits no model, runs no autonomous loop — and it imports no
application package at all.

### Added

* **`aqrp.knowledge`** — nineteen modules:
  * **enums** — thirteen closed vocabularies. `KnowledgeType` (fact, observation,
    hypothesis, assumption, decision, result, limitation, reference, definition,
    methodology — with **no `OTHER` and no `GENERIC`**), `KnowledgeStatus` (draft, active,
    superseded, retracted, archived — **none of which erases**), `KnowledgeQuality` (six
    labels, none of them computed anywhere), `ProvenanceOrigin`, `ProvenanceStage`,
    `SourceKind`, `EvidenceKind`, `RelationKind` (ten, carrying `is_acyclic`,
    `is_symmetric` and `incompatible_with`), `ConflictState` (**two members, and no
    `RESOLVED`**), `ActorKind`, `SortField` (nine, and **no `RELEVANCE` and no `SCORE`**),
    `SortDirection`, `TextMatch` (four literal comparisons and nothing else);
  * **identity** — nine registers, each a digest of the thing it names: `ki-` item, `kv-`
    version, `ks-` source, `kf-` reference, `ke-` evidence, `kp-` provenance, `kr-`
    relation, `kc-` collection, `kn-` snapshot. **No clock reaches any of them**, so two
    researchers recording the same finding from the same run on two continents in two
    years derive the same identifier — which is what makes storing it twice a no-op
    rather than a duplicate. Plus `duplicate_key`, which is content **and** provenance
    because either alone gets it wrong;
  * **item** — `KnowledgeItem` (the logical claim) and `KnowledgeVersion` (one immutable
    statement of it). Six successor methods — `revise`, `relabel`, `activate`,
    `supersede`, `retract`, `archive` — each producing revision *n+1* naming its parent
    and editing nothing. **The five status transitions carry the same content
    fingerprint** as the version they follow, which is the honest encoding: retracting a
    claim does not change what the claim said, it changes whether anybody stands behind
    it;
  * **provenance** — `KnowledgeProvenance` answering eight questions (source, artefact,
    dataset and version, experiment and run, model and version, citation,
    transformations, origin), with the ordered source → artefact → observation → finding
    → item chain checked to be non-descending. **Four refusals at construction**: derived
    knowledge naming nothing it was derived from, imported knowledge naming no source,
    manual knowledge naming no author, and a half-populated `UNKNOWN` — which is a guess
    wearing the label for absence and reads as though somebody checked;
  * **evidence** — `KnowledgeEvidence` across ten kinds, with a fingerprint over the
    payload that was actually read, so a reader three years later can ask whether the
    artefact still says what it said when it was cited. **No strength, weight,
    confidence, p-value or threshold anywhere**, and nothing counts supporting evidence
    against contradicting evidence;
  * **relations** — `KnowledgeRelation` and `KnowledgeRelationGraph` over ten kinds, with
    five refusals and none of them repaired: dangling endpoints, self-references, cycles
    in the four acyclic kinds, self-contradicting edge pairs, and a repeat that is a
    no-op. **The three symmetric kinds hash their endpoints sorted**, so one disagreement
    recorded from both sides is one edge — without which the base would report twice as
    many contradictions as it holds;
  * **conflicts** — `KnowledgeConflict` and `detect_conflicts`, carrying both claims,
    both provenances and both bodies of evidence symmetrically. There is no "primary"
    side and no field a renderer could use to put one above the other. `OPEN` while both
    sides are active, `DORMANT` once somebody withdrew one — **and never `RESOLVED`**;
  * **query** — `KnowledgeFilter` (twenty-two fields), `KnowledgeQuery`,
    `KnowledgeResult`, `TextCriterion`, `RelationCriterion`. An empty field is not a
    constraint; fields combine with AND and values within a field with OR; `tags_any` and
    `tags_all` are separate because they are different questions. **Every ordering is
    total**, ending with a tie-break on the version identifier, so two processes return
    the same list and not merely the same set;
  * **index** — `KnowledgeIndex`, thirteen inverted maps. `candidates()` returns a
    **superset of the answer, or `None`**, and the filter is then evaluated in full — so
    a query answered with the index and one answered by scanning return identical results
    in identical order;
  * **cache** — `KnowledgeQueryCache`, bounded, owned by one store, keyed on the query
    fingerprint **plus the store's content stamp plus the schema and engine versions**.
    Writing anything changes the stamp, which makes every cached answer unreachable. No
    module-level cache and no singleton;
  * **store** — the `KnowledgeStore` Protocol plus `InMemoryKnowledgeStore` and
    `FilesystemKnowledgeStore` (a directory of canonical JSON, standard library only, no
    external database). No `update` and no `upsert`; **the only removal is
    `remove_draft`**, which accepts a `DRAFT` and refuses one anything references;
  * **snapshot** — `KnowledgeSnapshot` with **two digests**: a clock-free logical
    fingerprint over identifiers, so the same state fingerprints identically after a
    restore, and a byte-level document digest that catches a document edited after it was
    written. `verify()` checks both and every restore calls it;
  * **document** — `export_knowledge`, `import_knowledge`, `dumps_knowledge`,
    `loads_knowledge`, `write_knowledge`, `read_knowledge`. The export format **is** the
    snapshot format rather than a second one written alongside it. A document carrying a
    key this build does not know is refused, not partially read. Nothing is deserialised
    into a class the document names: no `__class__` key, no dotted path, no `eval`, no
    pickle;
  * **guard** — fifteen forbidden capabilities and forty-one forbidden name fragments,
    with four checks wired into the paths that matter: `check_quality_label` on every
    write, `check_content_is_data` on every version, `check_ordering_is_declared` on
    every query, and `verify_no_search_surface` walking **1,146 public names** on demand.
    The guard is proven to fail on `rank_by_relevance`, `embed_content`,
    `semantic_search`, `resolve_conflict`, `auto_tag_item`, `select_best_claim`,
    `truth_score`, `train_classifier`, `similarity_of` and `confidence_for`;
  * **errors**, **serialization**, **source**, **collection** — eleven typed failures,
    the canonical-form helpers, `KnowledgeSource` and `KnowledgeReference`, and
    `KnowledgeCollection` whose membership is in its identity so a citation of one keeps
    meaning what it meant.
* **The thirteenth research boundary** — `knowledge-stores-and-does-not-conclude` in
  `architecture.yaml`, recorded in
  [ADR-0035](docs/adr/0035-knowledge-is-stored-and-not-concluded.md). It is the widest in
  the platform: `aqrp.knowledge` imports `aqrp.core` and `aqrp.utils` and **nothing else
  from the platform**. Every reference to another module's work is an opaque identifier.
* **[`docs/KNOWLEDGE.md`](docs/KNOWLEDGE.md)** — the data model, provenance, versioning,
  relations, conflicts, evidence, retrieval, storage, snapshots, serialisation, content
  safety, the boundary, and a limitations section that says plainly what this module
  cannot do.
* **[ADR-0035](docs/adr/0035-knowledge-is-stored-and-not-concluded.md)** — why a storage
  layer's dangerous capability needs no import at all, and what was done about it.

### Changed

* `architecture.yaml` — Module 025 marked `complete`; the thirteenth boundary declared.
  Its ordinals and declared dependencies are **unchanged**; a comment records that the
  edge to Modules 022 and 023 is realised through identifiers rather than imports, the
  same shape Module 022's own boundary already has.
* `tests/architecture/test_contract.py` — the completed-module prefix assertion extended
  from `[1..24]` to `[1..25]`. **The only pre-existing test changed.**
* `src/aqrp/knowledge/__init__.py` — the reserved-package docstring replaced with the
  real one. It said "Module 024", which predated the ADR-0032 renumbering.
* `docs/ROADMAP.md`, `docs/PROJECT_STATUS.md`, `docs/ARCHITECTURE.md`, `docs/index.md`,
  `README.md`, `mkdocs.yml` — Module 025 recorded as complete, with the delivered surface
  reconciled against the planned one.

### Notes

* **Module 025 shipped as a build-only phase**, as Modules 017–024 did. Its unit,
  integration, adversarial and performance tiers are **deferred** to the platform-wide
  validation pass. What was actually run — the doctest suite (69), a 106-assertion manual
  smoke check, the architecture gate (259 tests, 0 violations), `mypy --strict` over 547
  files and the full existing suite (4,926 passed) — is recorded in
  [`docs/BUILD_LEDGER.md`](docs/BUILD_LEDGER.md). **Build verification is not equivalent
  to full behavioural proof.**
* **No source file of Modules 001–024 was modified.**
* The delivered surface reconciles with the roadmap's planned names as follows:
  `KnowledgeBase` → `KnowledgeStore`; `Finding` → `KnowledgeItem` **plus**
  `KnowledgeVersion`, which separate the claim from each statement of it — a distinction
  a single record cannot make and the one this module's immutability rests on;
  `Provenance` → `KnowledgeProvenance`; `Contradiction` → `KnowledgeConflict`.
* **Known limitation:** nothing in `aqrp.knowledge` can validate that a referenced
  dataset, experiment, run, model or artefact identifier names something that exists —
  the boundary forbids the imports it would take. A source naming a nonexistent dataset
  is stored. This is deliberate and is stated in `docs/KNOWLEDGE.md` §15.

---

**Module 024 — ML Engine.** Deterministic, leakage-safe supervised learning over
caller-supplied datasets and caller-supplied specifications. It assembles a design
matrix, refuses seven structural forms of leakage before any solver runs, fits one fully
specified model, measures it on every partition separately, and produces an immutable
artefact that restores without deserialising code. **Module 024 provides ML
infrastructure; it does not do research.** It performs no hyperparameter search of any
kind, tunes nothing, selects no best model, ranks nothing, selects no features, fits no
decision threshold to a metric, generates no strategy or trading parameter, runs no
autonomous loop — and it cannot import the layers that would let it read a P&L.

### Added

* **`aqrp.ml`** — twenty modules:
  * **enums** — ten closed vocabularies. `TaskKind`, `ModelFamily`, `FitState`,
    `MetricStatus` (three members, with `UNDEFINED` and `NOT_APPLICABLE` deliberately
    distinct), `TransformKind`, `MissingValuePolicy`, `SplitScheme`, `DeterminismLevel`,
    `LeakageKind` (seven), `ResourceDimension`. There is no `BEST`, no `SELECTED`, no
    `RECOMMENDED`, no `AUTO` and no `PROFITABLE` anywhere in any of them;
  * **identity** — six registers, each a digest of the thing it names: `md-` for a
    specification, `tx-` for a transform pipeline, `fx-` for an ordered feature schema,
    `ft-` for a fit, `ma-` for a stored artefact, `ev-` for an evaluation. **No clock
    reaches any of them**, so a fit identity is computable before the solver runs — which
    is exactly when a caller wants to ask whether the work is already done. The artefact
    identity is deliberately distinct from the fit identity: two artefacts sharing a fit
    and differing here prove the solver is not deterministic;
  * **schema** — `FeatureSchema` (ordered, carrying Module 017's per-column fingerprints,
    roles and horizons) and `TargetSchema` (name, task, horizon, classes). **Column order
    is in the identity**, and a prediction whose schema does not match the fitted one is
    refused rather than reordered;
  * **data** — `SupervisedFrame`, `FramePreparation` and `build_frame`. Rows are never
    shuffled, classes never resampled, values never imputed and rows never dropped
    without a declared policy and a count recorded **by cause**;
  * **leakage** — seven structural refusals, all run before the solver and none of them
    downgradeable to a warning: the target among the features (by name **and by Module
    017 fingerprint**, so a renamed copy is caught), a forward-looking feature,
    overlapping partitions, non-monotonic or straddling time, a purge narrower than the
    target's horizon, a transform fitted on held-out rows, held-out labels in scope.
    **Module 017's vocabulary is reused rather than restated**;
  * **transforms** — `Standardizer`, `MinMaxScaler`, `Imputer`, `Clipper`, `Selector` and
    an ordered pipeline that fits on the training partition alone and **records which
    partition it learned from**, so the claim is checkable rather than asserted;
  * **folds** — chronological, expanding-window and rolling-window schemes, each with
    purge and embargo. **There is no random K-fold, not even behind a flag**; a caller who
    needs arbitrary folds uses `explicit_folds` and builds the arrays in their own code;
  * **models** — six configurations across four families: `baseline`,
    `linear_regression`, `ridge_regression`, `lasso_regression`, `logistic_regression`
    and `decision_tree`. Every one implemented in numpy with no new dependency, every one
    closed-form or bounded-iteration, every one reporting `DETERMINISTIC` because it has
    earned it. **Every tie-break is written down**, including the tree's: features in
    schema order, thresholds ascending, ties to the lower feature index then the lower
    threshold;
  * **pipeline** — seven separated stages, `DATASET → VALIDATION → TRANSFORM → FIT →
    PREDICT → EVALUATE → ARTIFACT`, where the fit stage receives the training matrix and
    target and nothing else, and the training partition is measured alongside the
    held-out ones because that comparison is how overfitting becomes visible;
  * **evaluation** — fifteen metrics that return a **status** rather than a misleading
    number, with the reason attached. Macro averaging and average-rank tie handling are
    stated on every value rather than assumed. **No composite score, no ranking, no
    `best`, and nothing that knows what a trade is**;
  * **artifact** — immutable, self-verifying, restoring by construction from recorded
    values and **never by deserialising code**; a document edited after it was written is
    refused;
  * **budget** — six ceilings, all counting work, refusing before the allocation wherever
    the size is knowable;
  * **explain** — model-native explanations only, each carrying its own caveat. **No
    permutation importance, no SHAP, no partial dependence**, and nothing that acts on an
    importance;
  * **cache** — bounded and LRU, keyed on the fit identity, which already covers the
    dataset identity **and version** — so a hit cannot cross a restatement;
  * **guard** — twelve forbidden capabilities enforced at three moments: at specification
    time, on any collection, and against the package's own public surface (1,148 names
    walked). Proven to fail.
* **`docs/ML.md`** — the full account.
* **[ADR-0034](docs/adr/0034-modelling-computes-and-does-not-search.md)** — the twelfth
  research boundary: why a fitting layer's boundary points downward as well as upward,
  the three doors quantitative machine learning usually goes wrong through, and what
  refusing them costs.

### Changed

* **`architecture.yaml`** — Module 024 marked `complete`; its declared dependencies
  corrected from `[11, 20]` to `[17, 18]` (Module 011 reaches it through Module 017's
  dataset; Module 020 reads completed trading results, which this module is now forbidden
  entirely); the boundary `modelling-computes-and-does-not-search` declared over `ml`,
  forbidding the six evaluation layers beneath it as well as `optimization`,
  `experiments`, `research` and every later module.
* **`tests/architecture/test_contract.py`** — the completed-module prefix assertion
  extended from `[1..23]` to `[1..24]`. **The only pre-existing test changed.**
* **`docs/ROADMAP.md`** — Module 024's entry rewritten. The surrogate-model search that
  [ADR-0029](docs/adr/0029-optimisation-searches-and-records-every-candidate.md) §6
  deferred to "the machine-learning layer" is **not** delivered here and is no longer a
  criterion of this module: a surrogate proposes the next configuration from what the
  last one scored, which is searching. It belongs in Module 021 as a searcher that
  happens to fit a model, using this module's contracts.

### Not changed

No completed module's behaviour changed. No CLI group was added: Module 024 is
infrastructure consumed by Modules 021 and 023, and an `aqrp ml fit` command would invite
running models by hand outside a recorded study.

### Not built

Module 024 shipped as a **build-only** phase: its four test tiers are deferred to the
platform-wide validation pass. What stands in for them is 71 doctested examples and a
51-assertion manual smoke check across thirteen groups, run against real fits. It found
three genuine defects, all fixed: resolved hyperparameters did not round-trip through the
model factory (a classification baseline would have been rebuilt as a regression one);
perfect class separation was not always detected, so a non-converged logistic fit could be
returned as though finished; and a budget breach was recorded as `FAILED` where the
enum's own contract says `REFUSED`.

---

**Module 023 — Research Orchestration.** The layer that turns "run this study" into one
auditable operation. It takes a formally declared `ResearchPlan` and executes it by
calling the modules beneath it — the dataset engine, the data validator, the strategy
framework, the backtest engine, the cost models, the portfolio, the statistics engine,
the robustness engine, the optimiser and the recording layer — in one deterministic
order, under a declared budget, with a complete record of what happened. **Module 023
orchestrates research; it does not discover research.** It generates no strategy,
generates no parameters, mutates nothing, ranks nothing, selects nothing, fits no model,
decides no profitability threshold, alters no plan to improve a result, and runs no loop
beyond the graph the plan declared.

### Added

* **`aqrp.research`** — twenty-four modules:
  * **enums** — ten closed vocabularies. `ResearchRunState` (eight members, four
    terminal), `StageState` (seven), `StageKind` (eleven), `DependencyKind`,
    `FailurePolicy`, `ExecutionMode`, `BudgetExhaustionPolicy`, `BudgetDimension`,
    `StopCondition`, `TerminationReason` and `CancellationScope`. There is no `BEST`,
    no `WINNER`, no `PROMISING`, no `AUTO` and no `RECOVERED` anywhere in any of them;
  * **identity** — five registers, each a digest of the thing it names: `rp-` for a
    research question (objective and hypothesis alone), `pv-` for a specification of it,
    `rs-` for a step, `rr-` for an execution, `sg-` for one piece of work. **No clock and
    no parallelism reaches any of them**, so an identifier can be computed before the
    work exists and a four-wide run and a sequential run are the same study. The failure
    policy *is* in the plan version, because it changes which stages run;
  * **objective, plan, step, stage, stopping, budget, policy, seeds** — the declaration.
    `ResearchPlan` carries the objective, dataset and version, ten configuration
    sections, steps, dependencies, branches, budget, seeds, stopping conditions,
    artefact requirements, a revision ordinal and the version it supersedes.
    **`REQUIRED_SECTIONS` maps every stage kind to the sections it needs**, and a plan
    missing one is refused before anything runs — the orchestrator supplies no default
    for any of them;
  * **graph** — `StageGraph`, refusing duplicate step names, unknown dependencies,
    cycles (with the offending path in the error), two producers for one output key, and
    an input read from a step the reader does not depend on. Ordering is Kahn's algorithm
    with an **ascending step-name tie-break**; the author's declaration order is
    deliberately not the tie-break. `waves()` groups the same order into concurrently
    runnable sets, and flattening them reproduces the order exactly;
  * **state, run** — two total transition tables and `ResearchRun`, a frozen record whose
    history only grows. **`COMPLETED` is reachable only from `RUNNING`** in both tables,
    no terminal state is ever left, a retry is a new attempt rather than a transition, and
    every ending but `COMPLETED` requires a recorded reason, enforced at the transition;
  * **budget** — seven declared ceilings (stages, backtests, candidates, wall clock,
    artefacts, retries, compute units) and a ledger consulted before every launch.
    Exhaustion is **recorded, not raised**: new work stops, running work drains or is
    abandoned per policy, the dimension is named, and every partial result is preserved.
    **There is no profitability budget**, and a child module's own budget stays
    authoritative;
  * **orchestrator** — the scheduler. Wave by wave in canonical order, with three failure
    policies (`FAIL_FAST`, `CONTINUE_INDEPENDENT`, `CONTINUE_OPTIONAL`) that decide reach
    and never outcome. A required dependency that did not complete makes its dependent
    `SKIPPED` rather than failed; an optional one that is unavailable is handed to the
    dependent as an explicit absence;
  * **executor** — sequential and bounded-parallel execution reusing Module 021's in-order
    `EvaluationExecutor` rather than reimplementing it. Width is finite, declared and
    capped at 64; there is no unbounded mode;
  * **handlers, context, adapters** — a name-to-callable registry where a name is claimed
    once, `StageContext`/`StageOutcome`, and ten adapters onto Modules 013-022. A live
    object travels between stages only through `ResearchObjectStore`, **keyed by the
    identity of the artefact that records it**, so nothing can cross a stage boundary
    without appearing in the lineage;
  * **artifacts, lineage** — `StageArtifact` and the parent artefact → stage → child
    artefact graph, assembled from the stages' own declarations rather than inferred from
    the plan. A stage may return only the outputs its step declared and read only the
    outputs of steps it depends on; `orphans()` and `undeclared_influences()` are checked
    at the end of every run;
  * **checkpoint** — self-verifying snapshots carrying the plan fingerprint, run
    fingerprint, stage outputs, artefact identities, dependency state, budget consumed,
    seeds, policy and module versions. **Resume reuses a completed stage only when its
    stage identity matches** — and a stage identity covers the upstream outputs it
    consumed, so reuse is a consequence of identity rather than a policy on top of it. A
    resume refuses a changed plan, a moved build, an edited document or an unknown schema,
    and a refused resume changes nothing;
  * **reproducibility** — `EXACT`, `PARTIAL` or `UNKNOWN`, reusing Module 022's
    vocabulary. `EXACT` requires every component present and is refused when anything is
    missing, with the missing components always named; an unfingerprinted live resource
    degrades the assessment rather than being hashed by `repr`;
  * **result** — `ResearchResult`, `ResearchSummary` and `ResearchManifest`. Stages appear
    in the graph's canonical order and metrics exactly as reported. **There is no `best`,
    no `top_stage`, no `sort_by_metric` and no `winner`**, and two stages' numbers are
    never compared with each other;
  * **tracking** — the projection into Module 022. Every research run produces a complete
    experiment record: the specification with all ten sections, the run with its lifecycle
    history, every stage and artefact, the lineage, the module versions, the seeds, the
    policy and the termination state, plus the stated hypothesis and success criteria as
    notes recorded verbatim and evaluated by nothing;
  * **guard** — thirteen forbidden capabilities, machine-enforced at three moments: a plan
    is checked before it runs, every Module 021 dispatch is checked at the moment it is
    made, and the package's own public surface is walked for a callable claiming a
    capability it must not have. Exposed as `aqrp research verify` and **proven to fail**;
  * **seeds** — per-step derivation delegating to Module 001's `derive_seed`, so ordering
    and parallelism reach no seed and a retry repeats rather than re-samples. Unseeded
    randomness is refused unless the plan explicitly permits it, and then the run is marked
    non-deterministic and can never be assessed `EXACT`;
  * **versions** — the resolved version of every module a run can call, read from the
    module that owns it and folded into every run identity.
* **`aqrp research`** — `create`, `validate`, `run`, `status`, `pause`, `resume`,
  `cancel`, `show`, `lineage`, `verify` and `operations`, human-readable and `--json`.
  There is no `--rank`, no `--best` and no `--sort-by-metric`.
* **`docs/RESEARCH.md`** — the full account.
* **[ADR-0032](docs/adr/0032-research-orchestration-is-module-023.md)** — why research
  orchestration is Module 023, ahead of the machine-learning layer, and why its declared
  dependency on `ml` was an artefact of the ordinal rather than a real edge.
* **[ADR-0033](docs/adr/0033-orchestration-executes-a-plan-and-does-not-discover-one.md)**
  — the eleventh research boundary: why orchestration is separate from optimisation, the
  six-step path by which an autonomous research loop grows unintentionally, and what
  refusing it costs.

### Changed

* **`architecture.yaml`** — Modules 023 and 024 swapped (both `planned`); orchestration's
  dependency on `ml` dropped; the dependent ordinals of Modules 025, 027, 029 and 033
  corrected; the eleventh boundary `orchestration-executes-a-plan-and-does-not-discover-one`
  declared over `research`, forbidding `ml`, `knowledge`, `memory`, `agents` and every
  later module.
* **`tests/architecture/test_contract.py`** — the completed-module prefix assertion
  extended from `[1..22]` to `[1..23]`. **The only pre-existing test changed.**
* **`src/aqrp/ml/__init__.py`** — its docstring said "Module 021", predating two
  renumberings; now 024.
* **`src/aqrp/optimization/`** and the optimisation CLI — four passages deferring
  surrogate-model search to "Module 022" now say 024, discharging a commitment ADR-0030
  made and did not complete.
* **`docs/ROADMAP.md`** — Phase V rewritten; the "produces a report with a verdict"
  criterion **deliberately removed**, because a verdict is a judgement formed by the layer
  that also chose what to run.

### Not changed

No completed module's behaviour changed. No completed module was renumbered, merged or
removed — both modules moved by ADR-0032 were `planned`, as in all six previous
renumberings.

### Not built

Module 023 shipped as a **build-only** phase: its four test tiers are deferred to the
platform-wide validation pass. What stands in for them is 58 doctested examples and a
51-assertion manual smoke check run against the real modules — a real Module 013 backtest
and a real Module 019 measurement — covering all thirteen steps of the module brief. It
found three genuine defects, all fixed: artefacts were stamped with their producing step
after the handler saw them, the seed range exceeded what the platform's RNGs accept, and a
clock reading nested in a backtest summary reached an artefact digest.

---

**Module 022 — Experiment Tracking & Research Records.** The recording layer above
everything that computes, and the platform's witness. It holds the research record
— the specification, the run and its lifecycle, every artefact, the lineage between
them, the reproducibility envelope and the notes people wrote — under identifiers
that are digests of content. **Module 022 records research; it does not perform
research.** It runs no backtest, measures no metric, perturbs no result, proposes
no candidate, searches no space, fits no model, ranks nothing and re-executes
nothing, and it imports none of the modules whose work it records: every result
arrives as a canonical payload, so there is nothing in the package to call.

### Added

* **`aqrp.experiments`** — twenty modules:
  * **enums** — nine closed vocabularies. `RunState` (seven members, five
    terminal), `ArtifactType` (ten categories), `NoteType` (seven kinds including
    `REJECTION_REASON`), `ReproducibilityLevel` (`EXACT` / `PARTIAL` / `UNKNOWN`),
    `DerivationReason` (nine), `RecordKind`, `DifferenceKind`,
    `IntegrityIssueKind` (eleven) and `ActorKind`. There is no `BEST`, no
    `PROMISING`, no `PROFITABLE` and no `AUTO` anywhere;
  * **identity** — six registers, each a digest of the thing it names: `xp-` for a
    research question (objective and hypothesis alone), `xv-` for a specification
    of it, `rn-` for an execution, `af-` for an artefact, `rc-` for a ledger entry,
    `nt-` for a note. **No clock, no random token, no process identifier and no
    machine address reaches any of them.** Timestamps are recorded on nearly every
    record and fingerprinted on none, so an identifier can be computed before the
    thing it names exists. `canonical_payload` refuses a value JSON cannot
    represent rather than letting a `repr` — and the memory address inside it —
    reach a fingerprint;
  * **spec** — `ExperimentSpec`, carrying the objective, the hypothesis, nine
    configuration sections (dataset, validation, strategy, parameters, execution,
    portfolio, statistics, robustness, optimisation), the seed, the code version,
    the environment, the input artefacts, tags, metadata, a revision ordinal and
    the version it supersedes. `revise()` is the only way to change one; `tagged()`
    demonstrates that labelling changes no identifier;
  * **lifecycle** — `RunLifecycle`, `LifecycleTransition` and the total
    `TRANSITIONS` table. `COMPLETED` is reachable **only** from `RUNNING`; the five
    endings name no destination at all; every ending but `COMPLETED` requires a
    recorded reason, enforced at the transition. `INVALID` (unusable inputs) and
    `PARTIAL` (some declared outputs, not all) are terminal states in their own
    right;
  * **run** — `RunRecord`, immutable, created and stored in `CREATED` *before* any
    work happens so a run that crashes still leaves evidence it was attempted. The
    declared attempt ordinal is the only thing separating two executions of one
    specification. A terminal run refuses a new output, metric or warning;
  * **artifacts** — `ArtifactRecord` and the append-only `ArtifactRegistry`.
    Identical content under the same type, schema, producer and parents is one
    artefact stored once; content *alone* is not the identity, because the same
    numbers from a backtest and from a robustness pass mean two different things.
    Large payloads are recorded as references and never opened;
  * **record** — `ResearchRecord`, the self-contained ledger entry, append-only
    then frozen by `finalize()`. `revise()` returns version *n+1* naming the record
    it supersedes; the original is untouched. Seven named result roles;
  * **lineage** — `LineageGraph` and `LineageEdge`. Every edge is stated by a
    caller and carries one of nine reasons; an edge that would close a cycle is
    refused with the offending path; traversal is by identifier order in every
    direction. Ancestors, descendants, paths, roots, leaves, orphans, cycle
    detection;
  * **reproducibility** — `RunManifest` with eleven required and four recorded
    components, and `ReproducibilityAssessment`. `EXACT` requires a **pinned**
    revision from a **clean** tree; `PARTIAL` always names what is missing; seed
    `0` is a seed and `None` is not. `REPRODUCIBILITY_NOTE` states on every
    assessment that the level describes the record and not the world;
  * **comparison** — `compare_experiments`, `compare_runs`, `compare_records` and
    typed `FieldDifference` values with a section, a dotted path, a kind and both
    sides, in a fixed total order. **No score, no ranking, no winner, no `best`,
    no `argmax`**, and `COMPARISON_NOTE` on every result saying so;
  * **notes** — `ResearchNote`, always attached to a subject, versioned by
    `revise()` and never generated from a metric;
  * **tags** — `check_tags` and `RESERVED_TAGS`, refusing `best`, `worst`,
    `winner`, `loser`, `profitable`, `unprofitable`, `promising`, `top`,
    `champion` and `successful-strategy` at the point of tagging;
  * **storage** — the `RecordStore` protocol over five registers plus lineage,
    with `InMemoryRecordStore` and `FilesystemRecordStore` (one canonical JSON file
    per record). **No `update`, no `delete`, and no external database
    dependency**;
  * **integrity** — `verify_artifact`, `verify_run`, `verify_lineage`,
    `verify_record` and `verify_archive`, returning an `IntegrityReport` over
    eleven kinds of corruption. **Nothing is ever repaired**; `strict=True` raises
    only after the whole pass has run;
  * **cache** — `LookupCache`, bounded, non-global, keyed by content identity and
    incapable of altering a record;
  * **provenance** — `CodeVersion`, `EnvironmentFingerprint`, `Actor`,
    `Provenance`. `capture()` reads the interpreter version, implementation and
    platform tag and **no hostname, username, process, working directory or
    environment variable**;
  * **tracker** — `ExperimentTracker`, the recording facade and the deterministic
    query API: `get_*`, `list_*`, `find_by_id`, `find_by_fingerprint`,
    `find_by_tag`, `lineage`, `ancestors`, `descendants`, `orphans`, `compare_*`,
    `verify`. Everything is ordered by identifier, never by recency; there is no
    semantic search, no similarity ranking and no recommendation, and
    `latest_version` must be asked for by name;
  * **bridge** — a one-way projection onto `aqrp.ports.experiments`, whose
    `STATUS_MAP` has `COMPLETED` on exactly one row.
* **CLI** — `aqrp experiment create | show | list | compare`,
  `aqrp run show | list`, `aqrp artifact show | verify`, `aqrp lineage show` and
  `aqrp record show | verify`, human and JSON, each over a `--archive` directory.
  There is no command that runs, tunes, ranks or picks a winner.
* **The tenth research boundary** — `recording-does-not-perform-research`,
  forbidding `experiments` from every application package that computes anything
  (`quality`, `sessions`, `resampling`, `instruments`, `features`, `indicators`,
  `engine`, `execution`, `portfolio`, `strategies`, `datasets`, `validation`,
  `statistics`, `robustness`, `optimization`, `ml`) and from every later package.
  Twenty-nine in total, leaving `core`, `utils`, `architecture`, `domain`,
  `config`, `observability` and `ports` as the whole of what the module may
  import. It is the only boundary in the platform that points *downward* as well
  as upward.
* **[ADR-0030](docs/adr/0030-experiment-tracking-is-module-022.md)** — experiment
  tracking is Module 022, ahead of the machine-learning layer.
* **[ADR-0031](docs/adr/0031-module-022-records-research-and-does-not-perform-it.md)**
  — Module 022 records research and does not perform it.
* **[docs/EXPERIMENTS.md](docs/EXPERIMENTS.md)**.

### Changed

* **Roadmap ordinals 022 and 023 are swapped.** Experiment tracking is now 022 and
  the machine-learning layer is 023. Both were `planned`; no completed module was
  renumbered, merged or removed. Modules 025 and 028 had their declared dependency
  on the old ordinal corrected. Recorded in
  [ADR-0030](docs/adr/0030-experiment-tracking-is-module-022.md).
* **Three live references to "Module 022" meaning the machine-learning layer** —
  in `architecture.yaml`'s Module 021 boundary reason, in `docs/ARCHITECTURE.md`
  and in the `aqrp optimize list-searchers` footer — now say Module 023.
  References inside accepted ADRs and earlier changelog entries are left as
  written: they record what was decided at the time.
* **`tests/architecture/test_contract.py`** — the completed-module prefix
  assertion extended from `[1..21]` to `[1..22]`. The only pre-existing test
  changed.

### Not included, deliberately

* **Re-execution of a recorded run.** The planned surface named a `Reproducer`;
  re-running a study means invoking the engine, the cost models, the portfolio and
  possibly a search, which is orchestration and belongs to Module 024.
  [ADR-0031](docs/adr/0031-module-022-records-research-and-does-not-perform-it.md)
  §4.
* **Refusing to record an incomplete envelope.** The planned criterion said a run
  whose envelope is incomplete should be refused. That was inverted on purpose: an
  incomplete run is *recorded*, with a `PARTIAL` or `UNKNOWN` level naming every
  missing component, because refusing to record incomplete runs is how an archive
  loses exactly the runs that went wrong.
* **Any ranking, scoring or selection surface**, in the library or the CLI.
* **An implementation of `aqrp.ports.experiments.ExperimentStore`.** Its
  caller-assigned identifiers would break content-derived identity and its status
  vocabulary cannot express `INVALID` or `PARTIAL`. Neither the protocol nor
  `aqrp.domain.enums.ExperimentStatus` was widened — both belong to completed
  modules.
* **The module's own test suite.** Module 022 shipped as a build-only phase, the
  sixth in a row; its four tiers are deferred to the platform-wide validation
  pass. What exists is 37 doctested docstrings holding 116 examples, a passing
  architecture contract and a 21-step manual smoke check recorded in
  [docs/BUILD_LEDGER.md](docs/BUILD_LEDGER.md).

---

**Module 021 — Optimisation Engine.** The first layer permitted to *search*, built
so that a search leaves a record. It evaluates an explicitly declared space under
explicitly declared objectives, constraints, evaluation protocol, budget, stopping
rules and selection policy — and it never widens a domain, never infers an
objective's direction, never turns a constraint into a penalty, never invents a
weight, never picks a winner nobody asked for, never selects against a held-out
segment and never discards a candidate.

### Added

* **`aqrp.optimization`** — nineteen modules and a `searchers` sub-package of three:
  * **enums** — fourteen closed vocabularies on separate axes. `ParameterKind`,
    `ConditionOperator`, `ObjectiveDirection` (`MAXIMIZE` / `MINIMIZE`, and no
    `AUTO`), `ObjectiveStatus` separating `UNDEFINED` from `NOT_MEASURED` from
    `NOT_EVALUATED`, `ConstraintOperator`, `CandidateStatus`, `FailureStage`,
    `ErrorClass`, `GatePolicy`, `HeldOutAccess`, `SelectionKind`, `SearchFamily`,
    `EvaluationSource` and `TerminationReason`. There is no `BETTER`, no `WORSE`,
    no `SCORE` and no `PASSED` anywhere;
  * **space** — `SearchSpace`, `ParameterSpec`, `Condition` and `Configuration`.
    Five parameter kinds, each with a stable identifier, an explicit domain, an
    optional published default, activation conditions, a declared `Provenance`
    (Module 020's vocabulary, reused rather than re-invented) and a fingerprint.
    Conditional parameters are cycle-checked, ordered topologically and enumerated
    only in the branches where they are active; a resolved configuration lists its
    inactive parameters and its defaulted ones rather than hiding either; and a
    real interval with no step is **refused** for enumeration rather than silently
    discretised;
  * **objectives** — `ObjectiveSpec` with a direction the caller declared. Module
    019's own `direction` field is renderer metadata and is never read here.
    `scalarise` is the only composite in the package: a weighted sum of
    direction-signed values under weights the caller supplied, with the expression
    recorded term by term and a `None` — never a partial sum — when any weighted
    objective is undefined;
  * **constraints** — `ConstraintSpec` evaluated independently of every objective,
    six operators through one comparator table, every violation carrying its
    reason in words, and a metric the run could not measure recorded as **not
    satisfied** rather than quietly satisfied;
  * **evaluation** — `EvaluationSegment` and `EvaluationSpec`: the anti-overfitting
    controls as structure. A segment carries Module 017's `SplitRole`, its dataset
    identity and **version**, its fold index and its purge and embargo widths;
    `HeldOutAccess` is `FORBIDDEN` (not even measured), `REPORT_ONLY` (measured and
    marked, never selectable) or `ALLOWED` (and every result then warns that the
    figure is in-sample). Walk-forward is a list of declared folds, not a mode;
  * **budget** — `BudgetSpec` (candidates, evaluations, failures, wall clock,
    parallel width), `StoppingSpec` (objective thresholds, consecutive-infeasible
    and consecutive-failure runs, first-feasible, fail-fast) and `BudgetLedger`,
    the only object in the package that reads a clock. No rule stops a run because
    a candidate was unprofitable unless a threshold on a *named objective* says so;
  * **searchers** — an **ask/tell** protocol, a non-global registry, and two
    methods. `grid` visits exactly the declared domain, lazily, in an order fixed
    by the specification rather than by the machine. `random` requires an explicit
    seed *and* an explicit candidate budget, derives one generator per draw from
    the seed by keyed digest — so candidate *n* is the same whether drawn first or
    four-hundredth — consumes exactly one uniform variate per active parameter, and
    records the RNG by name, the derivation expression, the draw count and the
    distinct count;
  * **candidate** — `Candidate`, `SegmentMeasurement`, `FailureRecord` and
    `CandidateResult`. A measurement keeps the metric values and the identifiers of
    the artefacts that produced them — the backtest manifest, the `ps-` performance
    record, the `vr-` validation report, the `rr-` robustness analysis — plus the
    strategy fingerprint the caller's factory actually produced;
  * **pipeline** — `BacktestEvaluator`: configuration → Module 016 strategy →
    Module 013/014/015 backtest → Module 019 statistics → Module 020 robustness →
    measurement. Every step delegated; no metric, no cost model, no perturbation
    and no threshold is defined here. The evaluator is handed **metric identifiers
    only** and never an objective, a direction, a threshold or a weight;
  * **selection** — six policies, each refusing to run without the inputs it needs,
    and `RETURN_ALL_FEASIBLE` as the default that picks **no winner**. Pareto
    frontier, lexicographic under declared priorities, weighted under declared
    weights, best and top-K with an explicit K. Ties break on the candidate
    identifier, which is derived from the configuration, and every ranking key is
    recorded;
  * **engine** — the loop: ask, deduplicate, evaluate, read objectives, check
    constraints, record, tell, check the budget. Duplicates become `SKIPPED`
    candidates saying so; a configuration a strategy refuses becomes `INVALID` with
    the rule's own refusal as its reason; an evaluation that raises becomes `ERROR`
    with its stage and classification; nothing is dropped;
  * **result** — `OptimizationResult` with every candidate, the selection and its
    ranking keys, `SearchStatistics` (generated, evaluated, distinct, successes,
    infeasible, failed, skipped, duplicates, objective and constraint evaluation
    counts, cache hits, segments measured, held-out measured, cardinality,
    coverage, seed, searcher, all three gate policies), the termination reason, the
    warnings, and `MULTIPLE_TESTING_NOTE`, `DATA_SNOOPING_NOTE` and `HELD_OUT_NOTE`
    embedded in every document;
  * **identity** — `ss-`, `oc-`, `cd-`, `ev-` and `or-`, every one derived from
    inputs alone with no clock and no measured value, so a run's identifier is
    known before its first candidate. `candidate_id` deliberately excludes the
    searcher and the run, so one configuration is one candidate however it was
    reached;
  * **cache** — a bounded LRU store keyed on the evaluation identity, which covers
    the candidate, the segment (and therefore the **dataset version**), the
    strategy, the statistics conventions, the execution configuration, both gate
    policies and the engine version. Not global, and a hit is recorded on the
    measurement rather than hidden;
  * **parallel** — `SequentialExecutor` and `ThreadedExecutor` behind one protocol
    that returns results **in submission order** and carries exceptions rather than
    raising them, so a run at width eight produces a byte-identical record to the
    same run at width one;
  * **context / request / protocols / errors** — the live objects kept apart from
    the values that identify a run; the gates checked before the first candidate;
    the evaluator seam; and eight typed failures, including `HeldOutAccessError`
    as its own type because it is a research error rather than a programming one.
* **`aqrp optimize`** — `list-searchers`, `show`, `describe` and `run`, human and
  JSON. `describe` resolves a specification and runs nothing; `run` searches over a
  registered Module 016 strategy and a CSV series. An objective written without a
  direction is refused rather than assumed.
* **[ADR-0029](docs/adr/0029-optimisation-searches-and-records-every-candidate.md)**
  — the ninth research boundary, and why a module that is *allowed* to search needs
  a boundary shaped differently from the eight below it.
* **[docs/OPTIMIZATION.md](docs/OPTIMIZATION.md)** — the search-space model, the
  objective and constraint models, the budget model, the anti-overfitting controls,
  nested validation, the multiple-testing metadata, selection, reproducibility,
  caching, parallelism, the CLI and the limitations.

### Changed

* `architecture.yaml` marks Module 021 complete, widens its declared dependencies
  from `[16, 19, 20]` to `[13, 14, 15, 16, 17, 18, 19, 20]` — it orchestrates all
  eight — and adds the ninth boundary.
* `docs/ROADMAP.md` Module 021's scope. The entry previously named Bayesian,
  evolutionary and population-based search. A surrogate model is a fitted model and
  belongs to Module 022; the other two change how budget is *allocated between*
  candidates, and the budget model here spends equally. The ask/tell protocol is
  the seam all three arrive through. Recorded in
  [ADR-0029 §6](docs/adr/0029-optimisation-searches-and-records-every-candidate.md).
* `docs/ARCHITECTURE.md` gains the Module 021 section and the ninth boundary, and
  its module dependency graph is regenerated from `architecture.yaml` — it had
  been stale since the ADR-0026 renumbering and would otherwise have contradicted
  the new text on the same page.
* `docs/PROJECT_STATUS.md` module table is regenerated from the contract for the
  same reason.
* `src/aqrp/interfaces/cli/main.py` mounts the new command group — the same
  one-line registration every module before it made.
* `tests/architecture/test_contract.py` extends the completed-module prefix
  assertion from `[1..20]` to `[1..21]`.

### Not added, deliberately

* **No multiple-testing correction and no significance claim of any kind.** No
  deflated Sharpe ratio, no probability of backtest overfitting, no family-wise
  adjustment, no p-value. This module produces the honest trial count every one of
  those needs and leaves the inference to the layer that will own it;
  `MULTIPLE_TESTING_NOTE` states the limitation in every result document.
* **No machine learning.** No surrogate model, no Bayesian optimisation, no
  reinforcement learning, no learned acquisition function, no embedding, no feature
  learning. The boundary forbids importing `ml`, and the ask/tell protocol is what
  lets Module 022 add them without this engine changing.
* **No proprietary score.** No `profit × Sharpe ÷ drawdown`, and no place to put
  one. The only composite is a weighted sum under weights that appear in the record.
* **No default objective, no default direction, no default selection policy.** A
  run with no objective measures everything and selects nothing; a run with no
  policy returns every feasible candidate and no winner.
* **No penalty coefficient.** A penalty is a second objective whose weight nobody
  wrote down.
* **No domain widening.** No refinement pass, no zoom into a promising region, no
  bisection between the two best points, and no method anywhere that returns a
  different domain from the one it was given.
* **No per-candidate timeout enforcement.** Nothing here can interrupt a running
  backtest, so the wall-clock budget is checked between candidates and the
  limitation is stated rather than implied.
* **No persistence.** A result is returned in memory; storing one is Module 023's.
* **No second implementation of anything.** Every backtest comes from Module 013
  through Module 016, every cost from Module 014, every number from Module 019 and
  every perturbation from Module 020.
* **No tests.** Module 021 shipped as a build-only phase, the fifth in a row; its
  four tiers are deferred to the platform-wide validation pass. See the build
  ledger's Module 021 entry, §8.

---

**Module 020 — Strategy Validation & Robustness Engine.** The validation layer
above the measurement layer. It asks whether a completed result stays credible
under perturbations **the caller specified** — and it validates only: it never
generates, mutates, ranks, scores, selects or optimises a strategy, never searches
a parameter space, a window, a start date, a multiplier or a threshold, never runs
a strategy at all, and never chooses which perturbation to apply.

### Added

* **`aqrp.robustness`** — eighteen modules and a `perturbations` sub-package of
  seven:
  * **enums** — nine closed vocabularies kept on separate axes. `CheckFamily`
    (fifteen robustness dimensions), `PerturbationKind` (eleven mechanical
    operations), `ExecutionPath` (how much of a number was measured and how much
    rebuilt), `Provenance` (`PREDEFINED` / `USER_SPECIFIED` / `DATA_DEPENDENT` /
    `UNDECLARED`), `ScenarioStatus` (evaluated / skipped / undefined / failed),
    `DegradationForm`, `ThresholdOperator`, `MaskPolicy`, `TradeSelection` and
    `TradeReconstruction`. There is no `BETTER`, no `WORSE` and no `BEST`
    anywhere: a type that supported sorting would be a type the boundary forbids;
  * **spec** — `PerturbationSpec`, a frozen value carrying a kind, a JSON-ready
    parameter mapping, a provenance and a name. No callable, no closure, no live
    object, so it fingerprints, serialises and re-runs. `RobustnessSpec` declares
    what a *check* is: identifier, family, declared inputs, definition,
    **limitations** and version;
  * **views** — the three derivation primitives, none of which touches its input:
    `mask_view` (windows, segments, regimes, sessions, exclusions), `trade_view`
    (a curve rebuilt from trade records, with a warning naming what that leaves
    out) and `cost_adjusted_view` (recorded costs scaled, the increment charged
    where it was incurred);
  * **baseline** — `Baseline`, the one immutable fixed point: source identity and
    version, a digest over the measured columns, the strategy fingerprint, the
    dataset build, the Module 018 report that certified it. It identifies rather
    than contains, and it is never silently replaced;
  * **context** — `RobustnessContext`, the working object holding the columns, the
    caller's label arrays, the recorded order stream, the cost models and the
    supplied results, all registered **by name**; with one measurement per
    distinct view, memoised on the view's content digest;
  * **perturbations** — `windows` (sample stability, temporal segments, rolling
    windows, start/end dates), `trades` (influence, sides, instruments,
    reordering), `costs` (Module 014 re-costing and recorded-cost multipliers),
    `regimes` (caller-supplied labels), `quality` (Module 018 findings and
    missing-data treatment) and `supplied` (parameter sensitivity and the identity
    scenario) — **21 checks spanning all fifteen families**;
  * **degradation** — three forms (absolute, percentage, ratio), each undefined
    with its reason rather than zero or infinite, and none of them a verdict;
  * **thresholds** — `ThresholdRule` judging a level or a movement,
    `ThresholdEvaluation` recording rule, scenario, observed value and outcome.
    A rule that cannot be evaluated is `UNDEFINED`, **never a pass**;
  * **fragility** — deterministic counts and order statistics, per family, per
    provenance, per execution path and per metric. **No score**;
  * **scenario / experiment / request / result** — `ScenarioResult` (every row
    independently inspectable), `RobustnessExperiment` (a named group with a
    per-question trial count), `RobustnessRequest` and `RobustnessResult` with the
    two standing limitations embedded in the document itself;
  * **identity** — `rc-`, `sc-`, `rx-` and `rr-` identifiers derived from inputs
    alone, with the baseline *inside* the scenario identity and no clock reaching
    any of them;
  * **cache** — a bounded LRU `RobustnessCache`, never global, keyed on the
    baseline fingerprint, both configurations, the experiments, the check
    registry's fingerprint and the engine version;
  * **analyzer** — `RobustnessAnalyzer.analyze` / `.evaluate` /
    `.available_checks` / `.available_perturbations`.
* **`aqrp robustness list | show | analyze | policy`**, human and JSON. `show`
  prints each check's limitations beside its definition, at equal weight;
  `analyze` supplies no scenarios of its own and says so; `policy` states
  explicitly when no threshold was supplied and the analysis therefore carries no
  verdict. There is no search, optimise, rank or select command.
* **The eighth research boundary.** `robustness` may not import `optimization`,
  `ml`, `experiments`, `research`, `knowledge`, `memory` or `agents`, nor any
  package owned by a module numbered after 020. Declared in `architecture.yaml`
  and machine-checked as a `boundary` violation. Backed by a structural property
  rather than a rule alone: a perturbation is handed a specification and a context
  and has **no path to a measurement**, so it cannot be chosen to produce a good
  one.
* **`docs/ROBUSTNESS.md`** and
  **[ADR-0028](docs/adr/0028-robustness-validates-and-does-not-search.md)**.

### Changed

* `architecture.yaml` marks Module 020 complete and widens its declared
  dependencies from `[16, 19]` to `[13, 14, 16, 17, 18, 19]` — it reads the source
  result, the cost models, the strategy identity, the dataset identity, the
  validation findings and every metric.
* `docs/ROADMAP.md` Module 020's scope. The entry previously named walk-forward,
  combinatorial purged cross-validation with embargo, Monte Carlo permutation, the
  deflated Sharpe ratio and the probability of backtest overfitting. Four of those
  are **significance claims** resting on distributional models quoted downstream as
  facts, and all four need an honest trial count — which is exactly what this
  module now produces and nothing before it did. Module 020 therefore delivers the
  deterministic layer, and the inferential layer is deferred to a module built on
  top of it. Recorded in
  [ADR-0028 §5](docs/adr/0028-robustness-validates-and-does-not-search.md).
* `src/aqrp/interfaces/cli/main.py` mounts the new command group — the same
  one-line registration every module before it made.
* `tests/architecture/test_contract.py` extends the completed-module prefix
  assertion from `[1..19]` to `[1..20]`.

### Not added, deliberately

* **No multiple-testing correction and no significance claim of any kind.** No
  deflated Sharpe ratio, no probability of backtest overfitting, no permutation
  test, no p-value, no adjusted threshold. The trial count is recorded per
  question so that a layer which corrects for it can; `MULTIPLE_TESTING_NOTE`
  states the limitation in every result document rather than only in the
  documentation.
* **No scenario generator.** No `sweep`, `grid`, `range`, `product`, `expanding`
  or `split`. Nine multipliers means nine specifications the caller wrote. *A
  scenario the caller did not write down cannot exist.*
* **No robustness score and no default threshold.** A single summary number can be
  sorted, and a layer that sorts strategies is a selection mechanism; and there is
  no Sharpe ratio that is good for every strategy at every horizon.
* **No strategy execution.** Parameter sensitivity takes completed results the
  caller ran and registered, labelled with the values that produced them.
* **No forward fill and no interpolation.** Both invent the observations whose
  absence a missing-data test is asking about.
* **No second implementation of anything.** Every number comes from Module 019;
  every cost from Module 014 or from what the source recorded.
* **No tests.** Module 020 shipped as a build-only phase, the fourth in a row; its
  four tiers are deferred to the platform-wide validation pass. See the build
  ledger's Module 020 entry, §8.

---

**Module 019 — Performance Statistics Engine.** The measurement layer. It turns a
completed result into 137 typed, deterministic statistics — and it measures only:
it never generates, mutates, ranks, scores, selects or optimises a strategy, never
searches a parameter space, never compares two results, and never returns a best
of anything.

### Added

* **`aqrp.statistics`** — twenty-two modules and a `catalogue` sub-package of ten:
  * **enums** — fourteen closed vocabularies. `MetricStatus` separating
    `UNDEFINED` (every input was there and the mathematics has no answer) from
    `NOT_APPLICABLE` (an input the metric declares was never in the source);
    `MetricCategory`, `MetricUnit`, `MetricInput`, `CostComponent`,
    `AnnualisationBasis` starting at `UNDECLARED`, `RiskFreeBasis`, `RateQuote`,
    `Compounding`, `UndefinedPolicy`, `NonFinitePolicy`, `EquityPolicy`,
    `PeriodGrain` and `TradeGroupBy`;
  * **numerics** — the stable primitives every family is built from: pairwise and
    compensated sums, a two-pass centred variance, bias-corrected higher moments
    from already-centred deviations, linear-interpolation quantiles, a one-pass
    running maximum, and a `safe_ratio` that returns `None` rather than an
    infinity;
  * **policies** — `AnnualisationPolicy` and `RiskFreePolicy`. Annualisation
    begins **undeclared**: there is no 252, 365 or 8 760 anywhere that is not
    attached to a constructor a caller invoked by name, and every annualised
    metric reports `UNDEFINED` until one is. The risk-free rate begins at zero
    and *records* that it did; an annual quote is de-annualised geometrically;
  * **config** — `StatisticsConfig`: every convention that moves a number — the
    variance divisor, the downside and Omega thresholds, the tail confidence, the
    quantile levels, the kurtosis form, the zero-denominator, non-finite and
    equity policies — as one value with a deterministic `config_id`;
  * **observations** — `Observations`, `SourceRef` and `CostLedger`: the
    normalised view of a completed result, with adapters from a `BacktestResult`
    and from Module 014's `CostBreakdown` records. Chronological order is
    preserved and never restored; a component the source did not record is absent
    from `CostLedger.recorded` rather than reported as `0.00`;
  * **series** — the return derivation, where the non-finite and non-positive-equity
    policies are actually applied, with a warning naming what was truncated;
  * **values / spec** — `MetricValue` with its status, reason, sample size and
    optional `ConfidenceInterval`; `MetricSpec` with a stable namespaced
    identifier, a definition written in full, a unit, declared inputs, its
    annualisation/benchmark/trade dependencies, a renderer-only `direction` and
    its own version;
  * **registry** — `Metric` and a non-global `MetricRegistry`. A metric reads a
    context and nothing else, cannot reach the result it measures, and cannot see
    another metric's value. Registration refuses a blank identifier, a namespace
    outside the eight declared ones, and a duplicate;
  * **context** — `MetricContext`, where every derived series — returns, log
    returns, the drawdown path, the trade partition per side, exposure, costs, the
    distribution, the effective periods per year, the risk-free vector, the
    benchmark comparison — is computed once and cached;
  * **drawdown** — the whole path reconstructed peak-to-peak with troughs,
    recoveries and open episodes, not the deepest point on it;
  * **trades / distribution / exposure / costs / benchmark / periods** — the
    family computations, each documented with its divisor, its threshold and its
    provenance;
  * **catalogue** — 137 metrics declared as data across `return` (15), `risk` (19,
    of which seven are risk-adjusted), `drawdown` (15), `trade` (25),
    `distribution` (26), `exposure` (13), `cost` (11) and `benchmark` (13);
  * **identity** — `PerformanceIdentity` with `result_id`, `config_id` and
    `metric_set_id`, derived from the source's identity, version and column
    digest, the configuration, every selected metric's full specification, the
    benchmark and the engine version. Not from the values, and not from a clock;
  * **cache** — a bounded LRU `PerformanceCache` keyed on all six, so one result's
    numbers can never be served for another;
  * **request / result / analyzer** — `PerformanceRequest`, `PerformanceResult`
    and `PerformanceAnalyzer` with `analyze`, `compute`, `compute_many` and
    `available_metrics`.
* **`aqrp statistics`** — `list`, `show`, `compute` and `conventions`, human and
  JSON. `--annualise` takes a *name*, so choosing 252 is visible in the command
  line, and an unknown name is refused rather than defaulted.
* **`docs/STATISTICS.md`** — the metric definitions, the conventions, the
  edge-case policy, the aggregation rules, the identity model and the limitations.
* **ADR-0027** — the seventh research boundary, and the three conventions the
  module could not be built without.

### Changed

* **`architecture.yaml`** — Module 019 marked complete, its dependencies recorded
  as 013, 014 and 015 (it reads a result, its costs and its portfolio state), and
  a seventh boundary declared around `statistics`. It is the only boundary that
  runs solely *upward*: the evaluation layers below are permitted, because a
  completed result is precisely what this module reads.
* **`docs/ARCHITECTURE.md`, `docs/ROADMAP.md`, `docs/index.md`, `README.md`,
  `mkdocs.yml`** — Module 019 recorded as complete and the seventh boundary
  described.
* **`tests/architecture/test_contract.py`** — the completed-module prefix
  assertion extended to include 019. No behaviour changed; the assertion is the
  contract's own record of how far the platform has been delivered.

### Notes

* **No test suite ships with this module.** A stated build-only phase, the third
  in a row. What was run: the architecture contract, `ruff format`, `ruff check`,
  `mypy --strict`, the 34 docstring examples, and a manual end-to-end exercise
  against a real 4,000-bar backtest with 84 trades. Recorded in the build ledger's
  Module 019 entry, §8. **That is not the same as proved.**
* **No completed module changed.** Modules 001–018 are untouched apart from the
  contract assertion above and the additive CLI registration.

---

**Module 018 — Data Validation & Quality Engine.** The quality-control layer
between a built dataset and everything that would draw a conclusion from it. It
answers one question — *can this dataset be trusted for the intended research
purpose?* — and refuses the rest.

### Added

* **`aqrp.validation`** — twelve modules and a `checks` sub-package of fourteen:
  * **enums** — six closed vocabularies. `Severity` (`PASS` < `WARNING` <
    `ERROR` < `FATAL`) with `is_failure` and `blocks_consumption` carrying the
    behaviour, `FindingCategory` with eighteen kinds, `MissingKind` separating a
    hole the market produced from one the pipeline produced, `RuleScope`,
    `ValidationStatus` and `ProfileName`;
  * **findings** — `ValidationFinding`: rule identifier, severity, category,
    dataset identity, instrument, column, the condition required, the value that
    failed it, an occurrence count capped separately from the first twenty rows,
    the instants, a missing-data kind, a confidence below 1.0 on everything a
    threshold produced, and machine-readable metadata. A typed record, never a
    formatted string;
  * **settings** — `Thresholds` and `MissingDataExpectation`: every number the
    package judges against, in two values that fingerprint and reach the report.
    None was chosen by measuring anything;
  * **profiles** — `MINIMAL`, `STANDARD`, `RESEARCH`, `BACKTEST`, `STRICT`.
    Rules selected **by category** rather than by name, so a rule added to a
    family is active in every profile covering it; severities promoted upward
    only; the blocking severity declared per profile;
  * **config** — `ValidationConfig`: a profile plus *explicit* deviations, with a
    deterministic `config_id`. There is no "relaxed" flag: disabling a check
    means naming it, and the report records that it was not run;
  * **rules** — `ValidationRule`, `RuleSpec`, `RuleContext` and a non-global
    `RuleRegistry`. A rule is a small class with a stable identifier and its own
    version; the registry's digest over all of them is what "rule versions" means
    in an identity and in a cache key;
  * **checks** — 77 rules in fourteen families: schema, timestamps, prices,
    volume, missing data, anomalies, sessions, instruments, adjustment,
    features and indicators, warm-up, labels, splits, provenance;
  * **identity** — `ValidationIdentity` and a `report_id` derived from the
    dataset's identity *and version*, the profile, the whole configuration and
    the rule-set digest. Not from the findings, and not from a clock;
  * **report** — `ValidationReport`: the verdict, the counts, the leakage and
    anomaly buckets, the rules that ran and the rules that stood down, and
    `require_valid()` — the explicit fail-closed gate, raising
    `DatasetRejectedError` with the blocking findings attached;
  * **cache** — a bounded LRU store keyed on the dataset's identity and version,
    the configuration, the rule-set digest and the engine version;
  * **engine** — `DatasetValidator`, `validate_dataset`, `validate_schema` and
    `validate_range`. A rule that raises becomes a finding rather than
    suppressing the other seventy-six;
  * **errors** — `DataValidationError`, `ValidationConfigError`,
    `RuleRegistrationError`, `RuleExecutionError`, `DatasetRejectedError`.
* **`aqrp validate`** — `dataset`, `schema`, `report`, `rules` and `profiles`,
  human-readable and `--json`, exiting non-zero when a dataset does not pass the
  profile's gate.
* **`aqrp.robustness`** — a reserved stub for the planned Module 020, carrying
  the scope and boundary the `validation` package held before this module.
* **[`docs/VALIDATION.md`](docs/VALIDATION.md)** and
  **[ADR-0026](docs/adr/0026-data-validation-is-module-018.md)**.

### Changed

* **The roadmap's planned tail 018–034 is renumbered 019–035**, inserting data
  validation at the ordinal the dependency graph puts it. Every module that moved
  was `planned`; no completed module was renumbered, merged or removed.
* **The planned Module 019 becomes Module 020, *Strategy Validation &
  Robustness*, and owns `robustness` rather than `validation`.** It validates a
  *result*; Module 018 validates a *dataset*. Both were called "validation" and
  only one could own the name.
* **`architecture.yaml`** gains a sixth research boundary,
  `validation-judges-data-not-profitability`, forbidding `validation` from
  importing the four evaluation layers below it, the performance statistics
  beside them, and every research module above it — because a validator that
  could read a backtest result could have its thresholds moved until it certified
  whatever made money.

### Notes

* **No test suite ships with this module.** This was a stated build-only phase;
  the four tiers are deferred to the platform-wide validation pass. See the build
  ledger's Module 018 entry, §8.
* **Nothing in this package corrects anything.** Not sorted, not de-duplicated,
  not repaired, not cast, not filled. Correction is Module 007's, with an audit
  trail.

---

**Module 017 — Research Dataset Engine.** The join between "one series" and
"a body of evidence": a named, described, fingerprinted
`instrument × timestamp × column` dataset that a research experiment is defined
against and re-created from a record.

### Added

* **`aqrp.datasets`** — fourteen modules:
  * **spec** — `DatasetSpec`, the value a study records. Universe, coverage,
    timeframe, alignment, missing data, adjustment, features, indicators,
    labels, warm-up policy and split, fingerprinted over all of it *including
    the version of every Module 012 convention it reads*. Validated at
    construction against Module 011's registry, so an unbuildable dataset fails
    in the first millisecond;
  * **identity** — two questions answered separately. `dataset_id` is derived
    from the configuration alone; `dataset_version` incorporates the content
    digest and the engine's version. A vendor's restatement of history leaves
    the first unchanged and the second not, which is the only place it is
    visible. Neither reads a clock;
  * **columns** — `DatasetSchema` and `ColumnSpec`. Every column carries its
    role, its recipe, its warm-up and its forward horizon, and
    `is_forward_looking` is derived from the role rather than from a flag;
  * **source** — `DatasetSource`, four members and no vendor named anywhere:
    what it is, which symbols, what range, and a read of a half-open window.
    `AuxiliarySource` is a separate optional protocol; `InMemorySource` is the
    in-memory double and derives a content revision from the bars themselves;
  * **alignment** — three policies over instruments that do not share a
    calendar, each a set operation over the instruments' own instants rather
    than a generated calendar, with a per-instrument `present` provenance
    column;
  * **enums** — four missing-data policies with no default, of which exactly one
    can manufacture a value; three alignment policies; three warm-up policies;
    six column roles; three split roles;
  * **warmup** — `WarmupAccount`: three starts, two ends, per column and in
    aggregate, recorded whatever the policy does to the frame;
  * **splits** — `SplitSpec` and `SplitPlan`, fractional or dated, contiguous,
    ordered, non-overlapping, with a purge at the end of each segment and an
    embargo at the start of each later one — both measured in bars, because a
    label horizon is;
  * **builder** — `DatasetBuilder`: read, adjust, align, apply the missing-data
    policy, restrict to open instants, compute, account, identify, split. It
    composes and does not compute;
  * **dataset** — the immutable result, its read-only views, and the
    feature/label separation enforced on the way out as well as in;
  * **manifest** — `DatasetManifest` records the build; `ResearchSnapshot`
    records what every computed column *meant*, including each indicator
    convention's version;
  * **cache** — `DatasetCache`, keyed on the specification, the *live* source's
    revision and the engine's version; bounded in bytes and entries; never
    global;
  * **access** — full frame, bounded range, chunk and cursor, of which only the
    first copies;
  * **errors** — five typed failures, so a mistyped column name is
    distinguishable from a leak.
* **`aqrp dataset describe | build | manifest | split`** — the operator's window
  onto a real dataset built from a real file. Deliberately no command that
  searches for a feature set, a timeframe or a split.
* **[`docs/DATASETS.md`](docs/DATASETS.md)** — the module's document, with the
  pipeline, the identity model, the two-sided warm-up account, the purge and
  embargo semantics, the boundary and the named limitations.

### Changed

* **The roadmap gained a module and seventeen planned ones were renumbered.**
  The research dataset engine is Module 017; performance statistics is now 018,
  validation 019, optimisation 020, ML 021, experiment tracking 022, research
  orchestration 023, knowledge 024, memory 025, agents 026, reporting 027, the
  API 028, monitoring 029, benchmarking 030, MT5 export 031, the SDK 032,
  deployment 033 and the columnar time-series store 034. It could not be
  appended: Modules 019, 021, 022 and 023 depend on it and the roadmap's edges
  must point at earlier modules. **No completed module was renumbered, renamed,
  merged or removed** — Modules 001–016 keep their ordinals, names, packages and
  dependencies exactly as delivered. Recorded in
  [ADR-0024](docs/adr/0024-the-research-dataset-engine-is-module-017.md).
* **Forward references to renumbered modules were corrected** in the planned
  packages' docstrings, in `ARCHITECTURE.md`, `ROADMAP.md`, `PROJECT_STATUS.md`,
  the module diagram and the boundary reasons. The build ledger's historical
  entries were **not** revised: the ledger records what was true when each
  module closed.
* **Nothing in Modules 001–016 changed behaviourally.** No seam opened, no
  protocol widened, no default altered. The 4,710-test suite that existed before
  Module 017 passes unchanged.

### Boundary

* **A fifth boundary, and the first that also forbids layers *below* the module
  it protects.** `datasets` may not import `engine`, `execution`, `portfolio`,
  `strategies`, `statistics`, `optimization`, `validation`, `ml`, `experiments`,
  `research`, `knowledge`, `memory` or `agents`, nor any package owned by a
  module numbered above 017. Forbidding the four evaluation layers is what stops
  a convenience — "keep the features whose warm-up costs least sample" — from
  becoming an objective function. Recorded in
  [ADR-0025](docs/adr/0025-a-dataset-is-constructed-not-searched.md); a breach is
  a `boundary` violation on every commit.

### Decided

* **A labelled dataset whose purge is narrower than its label horizon is
  refused, not warned about.** Those training rows carry labels computed from
  bars inside the following segment, and nothing in any resulting equity curve,
  metric or report shows it.
* **There is no default missing-data policy and no default multi-instrument
  alignment.** A study that has not decided has not decided what its dataset is,
  and guessing produces a number describing a dataset nobody chose.
* **A forward fill must name its columns and may never name a price.** Every
  value it produces is counted per column, and every rendering says
  `CONTAINS INVENTED DATA` — the same words Module 007's cleaning audit uses,
  because it is the same claim.
* **Split fractions are of rows, not of elapsed time.** A calendar year of a
  thinly traded instrument holds a fraction of a liquid one's observations.
* **Purge and embargo are measured in bars.** A label's horizon is, and a purge
  that did not cover it would leave exactly the leakage it exists to remove.

### Known limitations

* **A build is not streaming.** Peak memory is the size of the dataset; every
  *read* of a built one is bounded. `DatasetSpec.narrowed` produces a
  specification over a shorter coverage, which is correctly a different dataset.
* **Continuous futures are prepared outside the builder.** A source read returns
  one series and `prepare_continuous` needs one per contract; the equity path
  runs inside the builder from a supplied schedule.
* **Corporate actions are supplied, never fetched.** Inherited from Module 010,
  which ships no vendor feed.
* **A higher timeframe's bar duration is nominal**, so a session-anchored daily
  bar that was nine hours is treated as twenty-four. Conservative rather than
  leaky: the alignment stays right-open.
* **A forward fill cannot tell a closure from an outage.** Only the `present`
  column distinguishes them.
* **Module 017 ships without its own test suite.** A deliberate build-only
  phase: sixteen doctested examples execute and match and the four CLI commands
  were exercised end to end against a real file, but the unit, integration,
  adversarial, look-ahead and performance suites are deferred to the
  platform-wide validation pass. Its absence is a scheduling decision, not a
  claim that the code is proved.

### Documentation

* `docs/DATASETS.md` added; `ARCHITECTURE.md`, `ROADMAP.md`, `PROJECT_STATUS.md`,
  `README.md`, `docs/index.md`, `docs/diagrams/module-roadmap.md` and
  `mkdocs.yml` updated; ADR-0024 and ADR-0025 recorded.

---

**Module 016 — Strategy Engine.** The layer where a trading idea is finally
written down, and the narrowest one in the platform: it turns what was knowable
at an instant into what an explicitly declared rule wants to do, and stops there.

### Added

* **`aqrp.strategies`** — nineteen modules and a four-rule reference catalogue:
  * **spec** — a declaration every rule makes before it runs: universe, typed
    parameters, and the Module 012 indicators and Module 011 features it reads.
    The warm-up is *composed* from it — the longest of every declared
    dependency's and the rule's own history requirement — never written down by
    an author;
  * **identity** — five things make two strategies different: the rule, its code
    version, its parameterisation, its universe, and the *version of every
    indicator convention it reads*. The last is why a change to what "RSI(14)"
    means changes the strategy rather than silently changing its results;
  * **context** — `DecisionContext`, the whole of a rule's world. Prices arrive
    through Module 013's cursor-bounded views; only the declared universe and
    the declared columns are reachable; the account and positions are frozen
    records; and the engine context is reachable through no public member, so a
    rule cannot submit, fill, price or move anything;
  * **signals and intents** — a signal is a statement about the market and
    carries no size; an intent is a request of a venue and carries everything
    one would need. Both are frozen, timestamped and **content-identified**, so
    a replay produces the same identifiers on another machine and in a run
    resumed from a snapshot;
  * **translation** — the target-position policy, stated as an exhaustive
    eleven-row table. A reversal is two intents rather than one, so the new
    position's size is not a function of the old one; `EXIT` is terminal for its
    bar, so a rule cannot open and close inside one;
  * **sizing** — five bases mapped onto Module 015's four sizers through a seam
    containing no arithmetic at all, asserted by parsing its syntax tree. A size
    Module 015 declines to compute is recorded as a decline with its reason, not
    replaced;
  * **state** — five typed stores and a regime label, serialising to canonical
    JSON with a digest over the payload, the identity and the index. A snapshot
    that was edited, relabelled, or taken from a different configuration is
    refused;
  * **journal** — the strategy's own audit trail, holding the one class of
    refusal Module 013 never sees: an intent declined *before* submission.
    Bounded, so a five-million-bar run cannot be surprised by the memory, and
    exact in its counts even when storage truncates;
  * **runner** — satisfies Module 013's strategy protocol, drives the lifecycle
    in a fixed order, and is the single place in the platform where a strategy's
    request becomes a submission;
  * **session** — Module 008's engine asked for the state at each bar and the
    difference reported. No calendar, no holiday rule and no timezone arithmetic
    live here;
  * **catalogue** — buy-and-hold, a moving-average crossover, a rate-of-change
    momentum rule and an RSI mean-reversion rule with a cooldown. **Fixtures,
    not advice**: published conventional parameters, no instrument named
    anywhere, and no claim of profitability.
* **`docs/STRATEGIES.md`** — the module's charter, its context and intent APIs,
  the translation table, the four look-ahead defences, the lifecycle ordering,
  and its known limitations.
* **Two decision records** —
  [ADR-0022](docs/adr/0022-the-engine-calls-the-fill-hook-it-declares.md) and
  [ADR-0023](docs/adr/0023-a-strategy-is-declared-not-discovered.md).
* **A fourth boundary** in `architecture.yaml`, around `strategies`, with
  `forbid_later_modules` — so a research module invented next year is forbidden
  before anyone remembers to add it to a list.

### Changed

* **`aqrp.engine`** — one narrow, additive seam, recorded in
  [ADR-0022](docs/adr/0022-the-engine-calls-the-fill-hook-it-declares.md). The
  engine has declared a `StrategyLifecycle.on_fill` hook since Module 013
  shipped, recorded it in every run manifest, and **never called it**. It now
  does, after the book and the account have moved and after the portfolio
  observers have been told, refreshing the strategy context's position snapshots
  first through a new `StrategyContext.refresh_positions`. A strategy without
  the hook pays one set-membership test per leg and no existing result moves —
  the 4,375-test suite passes unchanged.
* **`aqrp.engine`** — `_discard_pending` reports anything a strategy left queued
  once a run has been closed out, completing a promise the engine's own
  documentation already made. Previously such a request vanished without trace.

### Boundary

Module 016 *declares* a strategy; it does not *discover* one. No strategy
generation, mutation, ranking, scoring or selection; no parameter search of any
kind; no walk-forward, Monte Carlo, genetic search, ML or research
orchestration. `period = 20` means exactly twenty, and nothing here will ever
evaluate nineteen. `run_strategy` takes one rule and returns one result.

---

**Module 015 — Portfolio Accounting & Risk.** The book of record for a
simulation, and the gate in front of it. What is held, what it is worth, and
whether the next order may proceed — answered before execution, and updated from
fills rather than from orders.

### Added

* **`aqrp.portfolio`** — twenty modules, each with one responsibility:
  * **positions** — `NettingBook` and `HedgingBook` behind one `PositionLedger`
    protocol. Netting is the default and matches Module 013 and the domain
    snapshot; hedging holds independent legs, charges margin on both, nets
    exposure across them, and closes first-in, first-out. A hedging fill must
    declare `is_exit`, because a buy against a short is otherwise two different
    instructions;
  * **accounting** — Module 013's `Account` *reused*, not reimplemented. Its
    three identities are asserted on every mark by the same code that asserts
    them inside a backtest, plus one term a backtest does not need:
    `external_cash`, kept out of realised profit so a deposit is never a
    winning trade;
  * **exposure** — gross, net, long, short, per instrument, per asset class, per
    declared group, with `largest_instrument_fraction` and a Herfindahl index
    whose formula is stated. An unclassified instrument aggregates under
    `unknown`, visibly;
  * **margin** — `SpecLeverageMargin` (Module 013's arithmetic, the default) and
    `NotionalMargin`, behind a `MarginModel` protocol. Two ratios are reported
    because two questions get asked: utilisation and margin level. A deficit is
    *reported*; nothing is liquidated;
  * **drawdown** — current, maximum, the peak and trough that produced it,
    peak-to-trough duration, and recovery duration only when it has actually
    been observed;
  * **daily risk** — the UTC calendar day, matching the day-order convention
    `BACKTEST.md` already states, with a fixed-offset alternative rather than a
    named timezone. The day opens at the first equity observed *inside* it;
  * **limits** — thirteen configurable rules plus two that are not policies,
    each an independent object carrying its unit, current value, projected value
    and limit. Built from a table an architecture test walks against the
    configuration, so a limit nothing enforces fails the build;
  * **states** — `NORMAL`, `WARNING`, `RESTRICTED`, `HALTED`, a deterministic
    function of the snapshot and the limits with no hysteresis. Only the two
    *loss* limits halt, and a halt never refuses a protective exit;
  * **sizing** — `FixedQuantitySizing`, `FixedNotionalSizing`,
    `PercentEquitySizing`, `RiskPerTradeSizing`. The last requires a stop and
    returns an unavailable result with a reason when it has none, rather than
    falling back to a rule that risks an unknown amount;
  * **correlation** — `ReturnWindow` (observed) and `StaticCorrelation`
    (configured), never mixed, both stamping their provenance. Portfolio
    variance, volatility, and marginal and component contributions that sum to
    the volatility exactly;
  * **valuation** — `StaticRates`, `HistoricalRates` (as-of lookup, never
    interpolated), and three explicit `MissingRatePolicy` members, none of which
    invents a rate;
  * **events** — `FillEvent`, `MarkEvent`, `CashEvent` and an `EventStream` that
    refuses a stale event and a duplicated identifier;
  * **records** — `PortfolioSnapshot` and `RiskDecision`, both immutable, both
    fully serialisable, and a `RiskAuditTrail` whose counts stay exact under a
    retention limit;
  * **integration** — `PortfolioRiskControl`, one object filling both the risk
    gate and the observer roles so they cannot read different books, and
    `portfolio_from_result` for auditing a run produced before the portfolio
    existed.
* **Protocols declared here** — `PositionLedger`, `MarginModel`, `RateSource`,
  `CorrelationSource`, `PortfolioSizer`, `RiskRule`. Declared by the module that
  consumes them, following ADR-0018.
* **Risk evaluated on the projected portfolio** — current state plus proposed
  order. A rule reading only the current state permits its own limit to be
  exceeded exactly once, per limit, per run.
* **`Commitments`** — what working orders have already committed, folded into
  the projection. Only a fill moves the portfolio, so without this five orders
  submitted on one bar each pass a cap alone and breach it together once they
  all fill. Found by the self-review rather than by a test, and now covered by
  four.
* **Seventeen reference fixtures** whose every expected value was derived by
  hand from the arithmetic, with the calculation stated in the comment above the
  assertion.

### Changed

* **`aqrp.engine.protocols`** — one new protocol, `PortfolioObserver`, with
  exactly two hooks (`on_fill`, `on_mark`), plus `describe_observer` for the run
  manifest. An observer is *told*, never asked: the engine ignores every return
  value, and a test reads the engine's own source to prove it.
* **`aqrp.engine.request`** — one new field, `observers: tuple[Any, ...] = ()`,
  recorded in the manifest. Every existing run behaves identically; the manifest
  key it adds is an empty list for any run that does not use it.
* **`aqrp.engine.engine`** — two call sites, at the end of `_settle_fill` and
  the end of `_mark`, both after the state they report has been settled and
  checked. Recorded in
  [ADR-0021](docs/adr/0021-the-engine-notifies-a-portfolio-observer.md), which
  also records the three alternatives that were rejected and why.

### Decided

* **[ADR-0021](docs/adr/0021-the-engine-notifies-a-portfolio-observer.md)** —
  the engine notifies a portfolio observer. `RiskContext` carries account
  aggregates only: no per-instrument breakdown, no clock, and no notification
  that a fill happened, so four of the thirteen limits could not be enforced
  inside a run. Widening the context would have fixed three of the four and left
  `max_daily_loss` silently measuring something else, which is worse than not
  fixing it at all.
* **A third architecture boundary**, around `portfolio`. The argument is sharper
  than Module 014's: a cost model chosen to flatter a result at least changes the
  equity curve, and a limit widened to admit the trade it was about to refuse
  changes nothing visible — the run becomes indistinguishable from one that was
  never near its limits.

### Known limitations

Named rather than worked around, and each has a test:

* **Stop-based limits are refused inside a run, not silently disabled.**
  `RiskContext` carries no stop loss, so `PortfolioRiskControl` **refuses to be
  constructed** with `max_order_risk` or `max_portfolio_risk` configured. Both
  are fully enforceable on the standalone path.
* **A projection assumes the fill and nothing else.** `estimated_cost` defaults
  to `0.0`, so a caller that ignores it may approve an order that lands
  fractionally past a limit — and the fraction is the commission.
* **Marking is expensive with very many open positions** — about 0.21 s at
  10,000, because a snapshot builds an immutable record per position. It is
  linear, it is measured, and `PortfolioEngine.equity` is the cheap path.
* **A rebuilt portfolio marks open positions at their last fill**, because a
  result carries fills rather than bars. Every realised figure is exact.
* **No broker-specific margin, no financing or carry**, and correlation is
  per-period rather than annualised. `MarginModel`, `CashEvent` and the caller's
  own convention are the extension points.

### Performance

Measured, not asserted tightly: 97,700 fills/s over 100,000 fills across 50
instruments; 43,500 fills/s over a million; 10,300 risk checks/s with seven
limits configured; 6,300 marks/s. Applying a fill is linear in their number and
**flat in the book size**; marking is linear in the open positions; a risk check
does not slow as the audit trail grows.

* **Fixed by measurement, not by reading** — the snapshot was rebuilt eagerly on
  every fill, which made the per-fill path O(open positions) for a figure nobody
  read. It is now built on demand and cached, and
  `test_applying_fills_is_flat_in_the_book_size` is the regression benchmark.

### Documentation

* **[`docs/PORTFOLIO_RISK.md`](docs/PORTFOLIO_RISK.md)** — the module's charter,
  every formula stated once, the netting/hedging semantics, the limits with
  their units, the risk-state table, the reduce-only behaviour, the audit trail,
  reproducibility, measured performance and a full known-limitations section.

---

**Module 014 — Execution & Transaction Cost Models.** The distance between
deciding to trade and having traded. A catalogue of execution and cost models
satisfying the protocols Module 013 declared, and the machinery to re-price a
recorded run under a different one.

### Added

* **`aqrp.execution`** — seventeen modules, each with one responsibility:
  * **spread** — `SymbolSpread`, `SessionSpread` (time-of-day bands, UTC),
    `QuotedSpread` (recorded bid/ask, with a required fallback);
  * **slippage** — `VolatilitySlippage`, `ParticipationSlippage`,
    `StochasticSlippage` (seed **required**, no default), `CompositeSlippage`;
  * **market impact** — `NoImpact`, `LinearImpact`, `SquareRootImpact`. Neither
    size-driven model ships a `coefficient` default: the functional forms are
    published, the constants are venue-specific and must be estimated;
  * **commission** — `SymbolCommission`, `TieredCommission`,
    `MinimumCommission` (a floor over any model);
  * **fees** — `FixedFee`, `PerUnitFee`, `NotionalFee` and `FeeSchedule`, each
    charge named and categorised by `FeeKind` so a breakdown reconciles line by
    line against a venue's own document. No populated schedule for any venue
    ships;
  * **liquidity** — `ParticipationLimit`, `MaxQuantityPerBar`, `MinimumVolume`,
    `MaxOrderSize`, `CompositeLiquidity`, and `LiquidityFallback` for the case
    a feed publishes no volume at all;
  * **latency** — `ZeroLatency`, `FixedBarLatency`, `DurationLatency`, all in
    whole bars because a bar series contains no path inside its interval;
  * **execution** — `ReferenceExecutionModel`, composing all of the above plus
    a `GapPolicy` and `TimeInForceRules`. It reproduces
    `ImmediateExecutionModel` exactly under its defaults, asserted for every
    order shape against every bar shape;
  * **costing** — `CostBreakdown` (nine lines per fill, none netted),
    `TransactionCostModel`, `ChargeSchedule`, `ExecutionProfile`;
  * **re-costing** — `OrderStream`, `recost`, `RecostReport`. A recorded stream
    re-priced under a different cost model without re-running the strategy; the
    stream's digest proves the decisions did not move.
* **Four protocols** — `FeeModel`, `MarketImpactModel`, `LiquidityModel`,
  `LatencyModel`, declared by the module that consumes them, extending
  ADR-0018's rule. Module 013's four are re-exported, not redeclared.
* **`RejectionReason.INSUFFICIENT_LIQUIDITY`** — an additive member for an order
  the bar could not absorb, distinct from `UNTRADEABLE_BAR` (the bar is unusable
  at any size) and `CANCELLED` (the strategy asked).
* **408 tests** and 12 benchmarks: 89 reference figures derived by hand from the
  fixture prices, 109 adversarial, 47 integration, 39 architecture.

### Changed

* **`CommissionModel.commission` gained two optional arguments**, `symbol` and
  `side`. `CostModel.charge` forwards them **only** to a model whose signature
  declares them, resolved once at construction by the new public
  `optional_commission_arguments`. A symbol-specific schedule and a regulatory
  fee levied on sales alone are not expressible without them, and the spread and
  slippage protocols already received both. Every existing commission model —
  including third-party ones written before this release — is called exactly as
  before, asserted by test. See
  [ADR-0019](docs/adr/0019-module-014-extends-two-module-013-seams.md).

  This is the first time a later module has required a change to an earlier one.
  It is additive, it breaks nothing, and it is recorded here and in
  `docs/ARCHITECTURE.md` as the compatibility guarantee above requires.

### Decided

* **[ADR-0019](docs/adr/0019-module-014-extends-two-module-013-seams.md)** —
  Module 014 extends two Module 013 seams rather than duplicating them. Fees ride
  the commission channel and market impact rides the slippage channel, so the
  engine keeps its three cost buckets and its asserted accounting identities
  untouched; the five-way split is recovered exactly by re-costing, and an
  integration test asserts the two reconcile over a whole run.
* **[ADR-0020](docs/adr/0020-a-partially-filled-remainder-follows-its-time-in-force.md)** —
  the open decision Module 013 left. An unfilled remainder follows the order's
  time in force, keeps its original terms and its place in the book, and is
  never re-priced. A cancelled remainder can never fill, enforced twice: Module
  013's expiry sweep cannot reach the second matching pass that same-bar fill
  timing performs at one index.

### Fixed

* **The composition wrappers were calling `inspect.signature` per fill** rather
  than per run, quietly undoing the decision ADR-0019 had just made. Found by
  writing the benchmarks, not by a correctness test — every number was right
  throughout. `ChargeSchedule`, `SymbolCommission`, `MinimumCommission` and
  `TransactionCostModel` now resolve once at construction: the full breakdown
  went from 26,000 to 125,000 fills/s, the forwarding path from 31,000 to
  639,000 calls/s, and a million-fill re-costing from 69 s to 18 s. A benchmark
  now guards it.

### Documentation

* **[`docs/EXECUTION.md`](docs/EXECUTION.md)** — the module's charter,
  semantics, measured performance, and a section answering the question it was
  reviewed against: *could this execution model make an otherwise losing
  strategy appear profitable?* Every mechanism that could, and what stops it.

---

## [0.8.0] — 2026-08-12

**Module 013 — Backtest Engine Core.** Trading logic executes. A strategy is
called once per bar with a view of the market bounded by a replay cursor, its
orders become live on the next bar, they are matched against that bar by an
execution model, costed by a cost model, and settled into an account whose
identities are checked at every instant. The result carries the equity curve,
four ledgers, the metrics, and the manifest that identifies the run.

Three things shaped every decision in it.

**It evaluates; it does not search.** The boundary declared at 0.7.0 was
enforced throughout and is still enforced now that the package is not empty:
`engine` imports nothing from `strategies`, `optimization`, `validation`, `ml`,
`experiments`, `research`, `knowledge`, `memory` or `agents`, nor from any
package owned by a module numbered after 013. New tests check the other
direction too - that no public name in the package promises a search, that the
entry point takes one request and returns one result, and that the request
carries one strategy and no parameter space.

**Look-ahead is structural.** A strategy reads through `SeriesView`, whose
offsets are relative and non-positive; there is no spelling for the next bar.
What that cannot catch - a rule normalising against a statistic of the whole
file - is caught by the truncation invariant, and the control that must fail
that invariant is asserted to fail it.

**The conservative reading is the default, everywhere.** An ambiguous bar
resolves against the position; a gapped stop fills at the open and not at the
level; a signal from a bar's close cannot execute at that close; the trailing
stop does not read the bar it is being tested against; a position closed because
the file ended is marked forced. Each of those is a place a backtester can
quietly flatter a strategy, and each has a test asserting it does not.

### Added

**Module 013 — `aqrp.engine` (layer 6, application)**

- `view` — `ReplayCursor`, `SeriesView`, `MarketView`, `ColumnViews`. The
  look-ahead defence: one mutable integer per run, and views that refuse an
  offset past it. Windows are NumPy views over read-only columns, so the safe
  path costs an integer comparison and no study has a reason to reach around it.
- `protocols` — `Strategy`, `StrategyLifecycle`, `ExecutionModel`,
  `SpreadModel`, `SlippageModel`, `CommissionModel`, `PositionSizer`,
  `RiskControl`, declared *here* rather than in `ports`
  ([ADR-0018](docs/adr/0018-the-engine-declares-the-protocols-it-consumes.md)).
  `validate_strategy` checks an object once, before the run, and names every
  missing member.
- `request` — `BacktestRequest`: one strategy, one configuration, everything
  that can change a number. `align_dataset` projects several instruments onto
  one replay timeline and records which of them actually printed a bar at each
  instant.
- `engine` — the loop, in a fixed order: advance, expire, match, protect,
  observe, mark, decide, queue.
- `execution` — `ImmediateExecutionModel`, `touch_price` (the gap rule, written
  once) and `resolve_intrabar` (the four intrabar policies).
- `costs` — `FixedSpread`, `RelativeSpread`, five slippage models including a
  seeded `RandomSlippage`, and four commission shapes, bundled as `CostModel`.
  Reference implementations; Module 014 owns the catalogue.
- `positions`, `accounting` — one net position per instrument, two average entry
  prices so the engine's cash and the domain model's arithmetic agree exactly,
  proportional cost attribution on partial exits, and a margin-model account
  whose identities are asserted on every mark.
- `sizing`, `risk` — four sizers and five risk controls, applied after the
  strategy and before the book, so nothing a rule can do routes around them.
- `ledger`, `metrics`, `result` — the order, fill and trade ledgers, a
  preallocated columnar equity curve, the core performance figures as Module
  002's own models, and `BacktestResult` with the warnings that say what the
  engine had to assume.
- `reproducibility` — `RunManifest`, built *before* the first bar, hashing the
  dataset by its bytes rather than by its filename.
- `columns` — the two indicator modes, `PRECOMPUTED` and `STREAMED`, both safe
  and safe for different reasons, with the run recording which it used.
- **[`docs/BACKTEST.md`](docs/BACKTEST.md)** rewritten from a charter into the
  module's documentation.
- **358 new tests** across the unit, integration, architecture and performance
  tiers, including a reference module in which every expected figure is derived
  by hand from the fixture's prices, and a leakage module whose detector is
  asserted to be capable of failing.

### Fixed

Five defects found by the suite that wrote them, all of which produced
plausible numbers:

- Orders submitted in the same bar bypassed the position and margin limits,
  because each was risk-checked against a book in which none of the others
  existed yet. Working orders now reserve margin and count toward the position
  limit, as they do at a broker.
- A constant return series reported a Sharpe ratio of 8.7e16, because a
  standard deviation of 1e-18 is not zero. Every ratio now compares its
  denominator against the scale of its numerator before dividing.
- An order refused for being below the venue's minimum was recorded as
  "zero quantity", because the size grid rounded it to nothing before the
  minimum was checked.
- A resting exit order whose position had already been closed by a stop filled
  into an empty book and *opened* a position in the exit's direction — a short
  where the strategy had asked to flatten a long. Reduce-only is now re-checked
  at fill time and capped at what is actually held.
- `TimeInForce.DAY` silently behaved as `GTC`, because nothing ever set an
  expiry index. A day order now expires at the end of its UTC calendar day, and
  the choice of UTC is stated rather than implied.

And two quadratic paths, both of which produced correct results:

- The order book re-sorted every order the run had ever produced on every bar;
  it now keeps the working set separately.
- Settling an order scanned every fill in the run to find its own legs; the fill
  ledger now indexes them.

Together these took a hundred-thousand-bar trading replay from 10.4 seconds to
5.6, and the scaling tests that found them now assert linearity directly.

### Changed

- `architecture.yaml` records Module 013 as complete, and its dependencies as
  006, 008, 009, 011 and 012 - the feature and indicator engines were added
  because the engine computes a strategy's columns through them.
- The platform version is 0.8.0.

---

## [0.7.1] — 2026-08-12

Module 013's **research boundary**, enforced before the module started because
that is the cheapest moment it will ever be enforced at.

The backtest engine is the layer every future research module will take its
numbers from. It executes exactly the one strategy and the one configuration it
is handed and returns a deterministic, auditable result: it does not generate,
mutate, rank, select or optimise a strategy, does not search a parameter space,
and never silently changes a rule, a cost assumption or a trade. N strategies are
N calls made by the caller. Searching belongs to Modules 016 and 018–025, which
sit above the engine and call into it — an engine that could choose what it
evaluated would produce results whose selection bias nobody could reconstruct.

### Added

- **`boundaries:` in `architecture.yaml`** — a *prohibitive* architectural rule,
  alongside the permissive layer table. A layer states what a package may
  import; a boundary states what it must never import, and is checked even where
  layering permits it. Needed because layer 6 declares `allow_intra_layer`, so
  `engine` importing `optimization` is a permitted import as far as the layer
  table is concerned — and is the one import that must not exist.
- **The first boundary.** `engine` may not import `strategies`, `optimization`,
  `validation`, `ml`, `experiments`, `research`, `knowledge`, `memory` or
  `agents`, nor any package owned by a roadmap module numbered after 013. The
  second half is what keeps the rule true: module ordinals are a topological
  order of the dependency graph, so a research module invented next year is
  numbered above the engine and is forbidden before anyone remembers to add it
  to a list.
- **`aqrp.architecture.contract.Boundary`**, `ArchitectureContract.boundaries_for`
  and `ArchitectureContract.forbidden_packages` — the complement of
  `permitted_packages`.
- **A fifth violation kind, `boundary`**, reported with the boundary's stated
  reason and its decision record. It fails
  `python scripts/check_architecture.py`, `aqrp architecture check`, pre-commit
  and CI. A `TYPE_CHECKING`-guarded import breaches a boundary too: annotating a
  parameter as an `Optimizer` means the engine's surface mentions the optimiser.
- **`tests/architecture/test_research_boundary.py`** — 33 tests. It asserts the
  boundary holds, that the layer table alone *would* permit the imports it
  forbids (so the day the mechanism becomes redundant, it says so), and that the
  guard can be observed failing: a synthetic tree whose engine imports an
  optimiser produces exactly one `boundary` violation, and the same tree without
  the boundary produces none.
- **[`docs/BACKTEST.md`](docs/BACKTEST.md)** — what Module 013 is, what it is
  not, the no-optimisation and determinism guarantees, the one-backtest-per-call
  API shape, how the boundary is enforced, and the completion checklist that
  must be verified before the module may be declared complete.
- **[ADR-0017](docs/adr/0017-the-backtest-engine-evaluates-and-does-not-search.md)**,
  with the two rejected alternatives: a documented convention, and an in-engine
  sweep that records what it tried.

### Changed

- A boundary declaration is validated when the contract loads: it must name real
  packages, must state a reason, and must cite a decision record that exists on
  disk. A prohibition whose reason has been deleted is a prohibition somebody
  deletes next.
- `docs/ARCHITECTURE.md` gains dependency rule 7 and a section on boundaries;
  `docs/ROADMAP.md`, `docs/PROJECT_STATUS.md`, `docs/BUILD_LEDGER.md` and the
  `aqrp.engine` package docstring record the constraint.

No behavioural change to any completed module.

---

## [0.7.0] — 2026-08-11

**Module 012 — Indicator Engine.** The platform gains the published technical
conventions: RSI(14) on a Wilder average, MACD(12, 26, 9), Bollinger bands at
two population standard deviations of a twenty-period simple mean — thirty-eight
of them, producing fifty-four columns, each matched against two independent
references.

Still no trading logic. What this adds is the *vocabulary* a strategy will
speak, and it exists as its own module for one reason: a rolling standard
deviation has no canonical window and is a feature, while a Bollinger band has
one and being wrong about it makes the output not a Bollinger band. Module 011
owns every computation; this module owns every convention.

Three rules shape all of it. **Nothing computes what Module 011 already
computes** — every mean, every exponential average, every extreme and every
division is a kernel call, and an architecture test reads the catalogue's source
to keep it that way. **A convention is only a convention if it can be checked** —
each one states its formula and its source, and is proved against explicit loops
written from the published definitions *and* against a forty-bar series whose
every value is closed-form. **What is not exact says which kind of not-exact it
is** — a bounded window replays exactly, an exponential recursion converges
geometrically, and a running total is anchored to wherever it began; one word
covering all three would be a guarantee holding for one.

### Added

**Module 012 — `aqrp.indicators` (layer 6, application)**

- `contract` — `IndicatorDefinition`, `BoundIndicator` and the `Indicator`
  protocol. A definition declares a name, a version, a category, a parameter
  schema, its outputs with per-output warm-up and dtype, a look-ahead class,
  streaming semantics, what it reuses, and a stated formula and reference. A
  binding is one validated parameterisation, and is what a study records, what a
  cache keys on and what a pipeline computes.
- `parameters` — typed, bounded parameters with cross-parameter constraints.
  Nothing is silently corrected: an undeclared name, a period of zero, a
  negative multiplier, an infinity, a boolean where an integer is wanted and a
  fast-above-slow combination are each refused with the reason. An integral
  `float` is accepted where an integer is wanted, because JSON has no integer
  type and a stored record round-trips `14` as `14.0`.
- `warmup` — the two-operation algebra every warm-up in the catalogue is derived
  from: chained stages add, parallel branches take the longest. No warm-up in
  the package is written as a constant, and the suite asserts each declared
  value is *exactly* the position of the first finite result.
- `smoothing` — the one thing Module 011 leaves open: where a recursion starts.
  `sma_seed` prepares a series so that Module 011's own recursion, unchanged, is
  the published simple-mean-seeded average. The alternative — seeding from the
  first observation — is a legitimate feature and is not the EMA a chart draws;
  the two disagree by a quarter of the answer after fifty bars.
- `components` — the intermediate series more than one convention is defined on:
  a true range with its first bar undefined, Wilder's directional movement with
  an equal move resolving to neither direction, and a position within a range.
- `registry` — `IndicatorRegistry` with `register`, `unregister`, `get`,
  `exists`, `list`, `search`, `categories`, `metadata`, `validate` and `bind`.
  It *wraps* Module 011's feature registry rather than paralleling it, so an
  indicator is ordered, warmed up, cached, validated and composed by machinery
  that exists once. A duplicate name is refused unless the replacement carries a
  strictly greater version.
- `catalogue` — thirty-eight conventions in six categories. Trend: SMA, EMA,
  WMA, HMA, DEMA, TEMA, MACD, ADX, Aroon, linear regression and its slope.
  Momentum: RSI, stochastic, stochastic RSI, ROC, momentum, Williams %R, CCI,
  ultimate oscillator. Volatility: true range, ATR, standard deviation,
  historical volatility. Channel: Bollinger, Keltner, Donchian. Volume: OBV,
  accumulation/distribution, VWAP, volume SMA, volume ratio, money flow index.
  Price: typical, median, weighted close, high-low range, close-to-close return,
  log return.
- `pipeline` — `IndicatorPipeline` and `IndicatorResult`: binding by indicator
  name, reading values back by output name, and `features()` for the underlying
  Module 011 pipeline, so anything that package does is one call away rather
  than reimplemented.
- `streaming` — `IndicatorStream`, the bar-at-a-time path. It replays the
  vectorised computation over a buffer of `warmup + 1` bars rather than carrying
  a per-indicator recurrence, so there is one implementation and nothing to
  drift from, and a bounded-window indicator's streamed value *equals* its
  whole-series value.
- `cache` — `IndicatorCache` and `IndicatorCacheKey`. Storage, eviction and
  accounting are Module 011's `FeatureCache`; what is added is the key, which
  covers the convention's version, the symbol and the timeframe as well as the
  specification and the input. A partial hit is treated as a miss.
- `sources` — the seven price series an indicator may be computed on, and the
  resolution that prefers a named input column when a binding has one.
- `aqrp indicators list|search|inspect|validate|run|benchmark`, each with
  `--json`.
- `docs/INDICATORS.md`, and `tests/fixtures/indicator_reference.json` — a
  forty-bar series whose every indicator value is closed-form, with the
  derivation of each stated in one sentence.

**Module 011 — `aqrp.features` (additive)**

Five kernels the indicator catalogue needed and the feature engine did not yet
have, added where the kernels live rather than where the callers do:

- `rolling_weighted_mean` — a weighted mean over a trailing window. The linearly
  weighted and Hull averages are special cases; it is here so that the third
  caller to write `view @ w / w.sum()` inline is not the one that forgets to
  normalise.
- `rolling_argmax` and `rolling_argmin` — *where* a window's extreme sits within
  it, which is a different measurement from what the extreme was. Ties resolve
  to the most recent occurrence, so a fresh high reads as a fresh high. Aroon
  needs them.
- `rolling_mean_deviation` — the mean absolute deviation about a window's own
  mean. Distinct from `rolling_mad`, which centres on the median; both are
  called a mean deviation somewhere, and a commodity channel index divides by
  this one.
- `cumulative_sum` — the running total the `cumulative_max`/`cumulative_min`
  family lacked, with a non-finite entry contributing nothing rather than
  poisoning the remainder. On-balance volume and the accumulation/distribution
  line need it, and `volume.on_balance` now routes through it instead of calling
  `np.cumsum` inline.

`FeatureRegistry.unregister` — the symmetric half of `register`. A registry that
can only grow makes a test that registers one definition leak it into every test
that follows, and makes an extension impossible to withdraw. Additive; nothing
that already worked changed.

### Changed

- `architecture.yaml` marks Module 012 complete. `indicators` moves from
  declared to implemented.
- `docs/ARCHITECTURE.md` records the mechanism of the `features` → `indicators`
  edge, and corrects two module labels in the roadmap diagram that had been left
  swapped when ADR-0014 transposed the two modules.
- `tests/architecture/test_contract.py` asserts the completed prefix is 1–12.

### Decisions

- [ADR-0015](docs/adr/0015-indicators-are-bound-features.md) — an indicator is a
  feature with a bound parameterisation, registered in Module 011's registry
  under a reserved family, so the graph, the warm-up composition, the cache, the
  execution modes and the leak check exist once rather than twice.
- [ADR-0016](docs/adr/0016-the-incremental-path-is-a-bounded-replay.md) — the
  incremental path is a bounded replay rather than thirty-eight per-indicator
  recurrences, and the three kinds of streaming guarantee are named separately.

---

## [0.6.0] — 2026-08-08

**Module 010 — Contract Roll & Corporate Actions Engine** and **Module 011 —
Feature Engineering Engine**. The platform gains the ability to say what an
instrument's price history *means* over twenty years, and to turn that history
into model inputs whose recipe is recorded.

Still no trading logic. These are the *inputs* the engine will run on, and both
exist because of the same property: every way of getting them wrong produces a
plausible chart or a plausible matrix. An uncorrected split puts a 50% loss in a
series that looks entirely ordinary; a feature that reads one bar ahead produces
a model that scores extraordinarily well and predicts nothing. Neither raises.

Three rules shape all of it. **A correction is a record, not a computation
performed on the way past** — the roll calendar, the adjustment factors and the
feature specification all travel with the data, because a result must state what
produced it. **What was refused is as visible as what was done** — an action the
engine cannot correct is recorded with its reason and the result reports itself
unusable. **Look-ahead is structural, not procedural** — the only forward-looking
family is flagged by its kind rather than by an author's memory, excluded from
the model matrix by default, and the whole catalogue is swept against a truncated
series to prove nothing else reads the future.

### Added

**Module 010 — `aqrp.instruments` (layer 6, application)**

- `contracts` — `ContractMonth`, `FuturesContract`, `ContractSeries` and
  `ContractSpecification`; three expiration-rule shapes resolved against a
  trading calendar; six shipped roots across four venues; `roll_deadline`,
  which is first notice for a physically settled contract and the last trading
  day for a cash-settled one.
- `adjustment` — one algebra, `adjusted = raw × ratio + offset`, covering rolls,
  splits, dividends and rights issues alike; suffix-product composition in one
  vectorised pass; `AdjustedSeries`, which carries the fingerprint of everything
  applied and **raises rather than applying it twice**; exact inversion, proved
  over random schedules.
- `rolls` — seven triggers plus a `DEADLINE` outcome; confirmation windows that
  fire on the last bar of a run rather than the first; a delivery-notice buffer
  no trigger may cross; `RollCalendar` with statistics that say whether the rule
  is doing anything.
- `continuous` — stitching with a per-bar `int32` contract index, segment
  ranges, and the unadjusted prices one call away.
- `actions` — thirteen corporate-action kinds; content-derived `action_id`, so
  one split from two vendors is one action and two records that disagree both
  survive; `ActionSchedule` with narrowing and a fingerprint.
- `equities` — actions into factors, measured against the last close *strictly
  before* the ex-date; `AdjustmentPolicy` with total-return, price-return and
  none presets.
- `identity` — `IdentityTimeline` resolving a name chain from any of its names,
  refusing cycles, and recording a delisting as a fact rather than an absence.
- `audit`, `validation`, `pipeline` — an append-only correction log with an
  explicit skip list, nine checks including the round trip and roll continuity,
  and `PreparationSpec`/`PreparationResult` carrying the fingerprints that make
  a dataset reproducible.
- `aqrp instruments roots | contract | expirations | adjust`.
- `instruments` configuration section.

**Module 011 — `aqrp.features` (layer 6, application)**

- `kernels` — twenty-eight vectorised primitives. Additive reductions from
  cumulative sums, so a 500-period mean costs what a 5-period one does; order
  statistics from stride-trick views; variance centred before accumulation; a
  blocked closed form for the exponential mean that is exact and two orders of
  magnitude faster than a loop; non-finite values counted separately so one
  `nan` does not poison a column.
- `spec`, `frame`, `registry` — fingerprinted specifications with normalised
  parameters and derived names; read-only columns carrying metadata; a registry
  whose `register_feature` decorator is the *only* path, used by the shipped
  catalogue and by a deployment's own features alike.
- `catalogue` — eighty-nine features in twelve families: price, returns, six
  volatility estimators, momentum, trend, structure, volume and liquidity,
  temporal and regime, statistical, correlation and multi-timeframe, transforms,
  and labels.
- `graph` — dependency resolution with levels for parallelism and warm-up
  composed *along the chain*; unsatisfied inputs, duplicate columns and cycles
  refused before any work starts.
- `pipeline` — vectorised, level-parallel and streaming execution; the first two
  identical and the third identical for every bounded-window feature, with the
  unbounded ones named by `unbounded_features` rather than quietly excepted.
- `transforms`, `cache`, `selection`, `validation` — rolling-by-default scaling
  and winsorisation, a byte-bounded LRU cache keyed on specification *and*
  input, model-free selectors fitted and applied in two steps, and seven checks
  that run by default.
- `aqrp features list | describe | build`.
- `features` configuration section.

**Module 033 — `aqrp.timeseries` (layer 7, infrastructure)**

- Declared, documented and reserved. The columnar bar store, split out of the
  former Module 010 by ADR-0013.

### Changed

- `architecture.yaml` declares **33 modules**. Module 010 is the Contract Roll &
  Corporate Actions Engine; Module 011 is the Feature Engineering Engine and
  Module 012 the Indicator Engine, which now depends on it
  ([ADR-0014](docs/adr/0014-features-before-indicators.md)); Module 020's
  dependency on the feature engine follows the module rather than the number.
- `aqrp.indicators`' scope statement now records the convention/computation
  boundary and its dependency direction.
- `tests/architecture/test_contract.py` asserts the completed prefix is 1–11 and
  that the feature engine precedes the indicator engine.

Modules 001–009 are unchanged. No source file outside the two new packages, the
reserved `timeseries` package, the configuration models, the CLI and the
documentation set was touched.

### Decisions recorded

- [ADR-0013](docs/adr/0013-split-the-instrument-lifecycle-module.md) — the
  instrument-lifecycle module split from the time-series store, and why the
  store is numbered 033.
- [ADR-0014](docs/adr/0014-features-before-indicators.md) — feature engineering
  precedes the indicator engine, and the boundary between them is convention
  rather than computation.

---

## [0.5.0] — 2026-08-07

**Module 008 — Market Session Engine** and **Module 009 — Resampling Engine**.
The platform gains the ability to say what part of the trading day a bar belongs
to, and to convert between timeframes without getting the day wrong.

Still no trading logic. These are the *time* the engine will run on: a price
series is not a uniform sequence of observations, and a rule validated on one
that averages Tokyo together with London has been validated on a market that
does not exist.

Two rules shape all of it. **A session is a rule, not an instant** — "08:00
Europe/London" is stable and the UTC instant it maps to is not, so every
conversion happens in one place and the two ill-defined local times are resolved
by stated policy rather than by whatever the standard library does. **A day is
not 86,400 seconds** — calendar boundaries come from a local date in a named
zone, because dividing the epoch puts an hour of one day into the next for six
months at a time.

### Added

**Timezones and daylight saving (`aqrp.sessions.zones`)**
- `TimeReference` (UTC, local, broker, exchange), `TimeZoneContext`,
  `resolve_zone`, `utc_offset`, `is_dst`, `combine`.
- `dst_transitions`, `next_dst_transition`, `DstTransition`, `TransitionKind`:
  the IANA database does not expose its transition table through the standard
  library, so a year is scanned by day and then bisected — about four hundred
  lookups per year against the half million an exhaustive scan needs.
- `localise`, `AmbiguityPolicy`, `NonexistentPolicy`: the hour a spring-forward
  skips and the hour a fall-back repeats, resolved explicitly. Both shifting
  policies move by the *width of the gap*, so a session's length is unchanged on
  the day the clock moves.
- Fixed offsets (`UTC+2`, `GMT-05:30`, `+03:00`) are accepted alongside IANA
  region names, because most MetaTrader server clocks are not any region.

**Trading calendars (`aqrp.sessions.calendars`)**
- `FixedHoliday`, `WeekdayHoliday`, `EasterHoliday`, `OffsetHoliday`,
  `ExplicitHoliday`, `HalfDay`, `Observance` (five weekend conventions),
  `easter_sunday`.
- `TradingCalendar`, `CalendarRegistry`, `builtin_calendars`, `get_calendar`.
- Thirteen venues: `XNYS`, `XNAS`, `XLON`, `XETR`, `XPAR`, `XTKS`, `XHKG`,
  `XSES`, `XASX`, `CMES`, `IFUS`, `FOREX`, `CRYPTO`.
- Holidays are **rules, not tables**, so a question about 2031 is answerable.
  What no rule generates — a day of mourning, a storm, an outage — is the
  operator's to supply through `with_extra_holidays`, and every calendar's
  `notes` says what it leaves out.

**Session definitions (`aqrp.sessions.definitions`)**
- `SessionDefinition`, `SessionWindow`, `SessionKind` (macro, exchange, overlap,
  transition, kill zone, range, custom), `LiquidityTier`, `VolatilityTier`.
- `forex_definitions`, `overlap_definitions`, `kill_zone_definitions`,
  `asian_range_definition`, `crypto_definitions`, `equity_definitions`,
  `futures_definitions`, `utc_window`.
- The macro session times are the platform's **stated convention** and say so;
  the kill zones are **labels, not claims**.

**Catalogues (`aqrp.sessions.catalogue`)**
- `SessionCatalogue`, `ExchangeProfile`, `EXCHANGE_PROFILES`,
  `forex_catalogue`, `crypto_catalogue`, `catalogue_for_exchange`,
  `catalogue_for_asset_class`, `supported_exchanges`.
- All seven asset classes; eleven venues with published hours.

**The engine (`aqrp.sessions.engine`)**
- `SessionEngine`, `SessionState`, `TradingWeek`.
- Current, next, previous, open, close, minutes until either, trading week,
  labels, filtering, day classification, frame conversion.
- Nothing consults the wall clock; every method takes the instant it is asked
  about.

**Vectorised labelling (`aqrp.sessions.metadata`)**
- `session_masks`, `session_labels`, `session_features`, `SessionLabels`,
  `local_dates`, `CLOSED_LABEL`.
- Seven million bars against eleven sessions is a handful of binary searches
  rather than seventy-seven million interval comparisons. Measured at ~830,000
  bars/second for eleven sessions on an idle workstation.

**Session profiles (`aqrp.sessions.profiles`)**
- `SessionProfile`, `SessionStatistics`, `SessionStatisticsTable`,
  `expected_profiles`, `measure_sessions`.
- The shipped convention and the measured behaviour are separate statements, and
  `disagreements` compares them — a non-empty result is a finding about the
  instrument, not a fault.

**Timeframe legality (`aqrp.resampling.timeframes`)**
- `TICK`, `SUPPORTED_TIMEFRAMES` (tick, 1s, 5s, 15s, 30s, M1, M2, M3, M5, M10,
  M15, M30, H1, H2, H4, daily, weekly, monthly), `TimeframeClass`, `classify`,
  `can_resample`, `require_resample`, `coarser_than`, `parse_timeframe`.
- A refused conversion names which of the three reasons applies.

**Bucket boundaries (`aqrp.resampling.boundaries`)**
- `BoundaryPlan`, `fixed_plan`, `calendar_plan`, `session_plan`.
- Fixed boundaries are epoch arithmetic; calendar boundaries are a local date in
  a stated zone; session boundaries are a session's occurrences.

**Aggregation (`aqrp.resampling.aggregation`)**
- `aggregate`, `aggregate_columns`, `Aggregation`, `STANDARD_AGGREGATIONS`,
  `aggregation_for`, `AggregatedBars`.
- Spread, tick volume and real volume travel alongside the OHLCV columns with a
  declared policy each. A column with no policy is refused rather than guessed.

**The resampler (`aqrp.resampling.engine`, `.rules`, `.ticks`)**
- `ResampleRule`, `BarLabel`, `PartialPolicy`, `Resampler`,
  `StreamingResampler`, `resample`.
- `TickPrice`, `resample_ticks`, `ticks_to_chunk`.
- Four execution modes — vectorised, chunked, streaming, parallel — that produce
  identical bars.

**Per-bar provenance and validation (`aqrp.resampling.metadata`, `.validation`)**
- `BarMetadata`, `ResampleReport`, `ResampleResult`, `build_metadata`.
- `ResampleValidation`, `validate_resample`: six invariants checked against the
  input that produced the output.
- Completeness is measured against the **bucket's own duration**, so a London
  session bar expects 540 one-minute bars and a spring-forward New York day
  expects 23 hours.

**Configuration**
- `SessionsConfig` and `ResamplingConfig` sections, wired into `PlatformConfig`.

**Command line**
- `aqrp sessions at|day|calendars|holidays|profile|resample`, each with `--json`.

### Changed

- **The roadmap is renumbered to thirty-two modules.** Module 008 was scoped as
  *Market Model & Trading Calendars* at complexity M; the session engine alone is
  an XL, resampling needed a home, and contract rolls and corporate actions are a
  different subject. Modules 009–030 shift up by two, and a new Module 010
  carries what the old 008 was also holding. Recorded in
  [ADR-0012](docs/adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md).
- `tests/architecture/test_contract.py` asserts the completed prefix is 1–9.
- `pyproject.toml` exempts CLI command functions from the argument-count rules,
  for the same reason it already exempts them from the boolean-trap rule: a
  command's parameter list *is* its option list.
- **Roadmap change control is now asymmetric, and binding.** Creating a module or
  splitting one needs only the ordinary record; merging, removing or renumbering
  a module that is already *complete* requires an ADR stating the reason, the
  impact, the migration plan and what stays backward compatible. A module count
  is explicitly not an architectural reason. Written into
  [`docs/ARCHITECTURE.md` §6](docs/ARCHITECTURE.md),
  [`docs/DEVELOPMENT_WORKFLOW.md` §7](docs/DEVELOPMENT_WORKFLOW.md),
  [`CONTRIBUTING.md`](CONTRIBUTING.md) as rule 6, and
  [ADR-0012](docs/adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md).

### Fixed

- **Every declared-but-unimplemented package's docstring named the wrong
  module.** They still carried the Module 001 numbering, three renumberings out
  of date: `portfolio` claimed to be Module 008, `strategies` Module 009.
  `aqrp architecture modules` reads the contract and was always right; the
  docstrings were not, and a contributor reads those first. Documentation only —
  no behaviour changed.
- **Modules 006 and 007 said calendars did not exist yet.** Four docstrings and
  two messages pointed forward to "Module 008" for named-region timezones and
  exchange calendars. Both now exist, so the sentences point at
  `aqrp.sessions` instead. A limitation that has been lifted but still reads as
  current is worse than one that was never documented.

### Backward compatibility

Modules 001–007 are unchanged. No public API was removed, renamed or
restricted; no completed module required a change. `BarChunk` was not extended —
auxiliary columns travel alongside it rather than in it, precisely so that the
domain type stayed fixed.

---

## [0.4.0] — 2026-08-05

**Module 006 — Enterprise Market Data Loader** and **Module 007 — Data Cleaning
& Data Quality Engine.** The platform gains the ability to read what a vendor
actually sends, and to say whether what came out is sound.

Still no trading logic: these are the data the engine will run on, and the gate
that decides whether it should.

Two rules shape all of it. **Guess, but never guess silently** — every sniffed
decision carries its evidence and a confidence, and an unconfident source is
refused rather than read on an assumption nobody sees. **Reject rows, do not
raise** — one malformed line in a hundred million must not abort a load, so bad
rows are counted, classified and sampled, and the threshold is on the rate.

### Added

**Columnar chunks (`aqrp.domain.chunks`)**
- `BarChunk`: a block of bars as six NumPy arrays, ~48 bytes each against ~250
  for a `Bar` object. Read-only, so a chunk handed to two consumers cannot be
  mutated by one of them; explicit `__eq__`/`__hash__`, because a generated
  tuple comparison over arrays raises.
- `ChunkBuilder`, `concatenate`, `empty_chunk`, `iter_slices`.
- Placed in the domain layer, not in `data` — see
  [ADR-0011](docs/adr/0011-the-columnar-chunk-is-a-domain-type.md).

**Source detection (`aqrp.data.detection`)**
- `detect_format`, `detect_encoding`, `detect_dialect`, `open_text`,
  `iter_zip_members`.
- Magic bytes before extensions: a vendor who compresses in place and forgets to
  rename must not produce a confident misread.
- Delimiter, quote, decimal mark, thousands mark, header row and skip rows, each
  with the evidence that settled it and a confidence.

**Column roles (`aqrp.data.columns`)**
- `ColumnRole`, `ColumnMapping`, `infer_mapping`, `normalise_header`.
- Fourteen roles matched by alias, prefix, then position. A mapping missing a
  required role is refused at construction, so a misread file fails at the
  boundary rather than producing a million bars with a zero close.

**Timestamps (`aqrp.data.timestamps`)**
- `TimestampFormat`, `EpochUnit`, `infer_timestamp_format`, `parse_timestamp`,
  `resolve_timezone`.
- Thirty patterns plus epoch seconds, milliseconds, microseconds and
  nanoseconds. `dd/mm` versus `mm/dd` is settled from the sample where a day
  above twelve appears and **reported as ambiguous** where nothing settles it.

**Readers (`aqrp.data.readers`)**
- `BarReader` protocol, `RejectionKind` (eleven kinds), `RejectionLog`,
  `SourceInfo`, `chunk_capacity`.
- `DelimitedReader`, `ColumnarReader` (Parquet and Arrow IPC, streaming both
  ways), `RelationalReader` (SQLite read-only, PostgreSQL by DSN).
- `write_chunks`, `read_schema`, `list_tables`, `table_columns`.

**Load pipeline (`aqrp.data`)**
- `LoadSpec` and `resolve_spec`: everything inferred about a source, with
  `assumptions` (the full audit) kept separate from `concerns` (the actionable
  subset) — a signal that always fires is not a signal.
- `DataLoader`, `LoadOptions`, `LoadReport`: `stream`, `load`, `load_many`,
  `load_directory`.
- `CancellationToken`, `ProgressReporter`, `RecordingProgress`,
  `ThrottledProgress`.
- `Checkpoint`, `CheckpointStore`: atomic writes bound to the spec fingerprint
  and the source's size and modification time.
- `ChunkCache`: sized in bytes, LRU, invalidated exactly on source mtime *and*
  size.
- `DatasetProfiler`: one pass, bounded memory, and identical across runs and
  chunk sizes.

**Quality findings (`aqrp.quality.findings`)**
- `Severity`, `FindingKind` (26), `Finding`, `Occurrence`, `QualityReport`.
- Occurrences are bounded but counts are not, so a corrupt file cannot produce a
  report larger than the data.

**Quality rules (`aqrp.quality.rules`)**
- Eleven rules in four families: `ordering`, `continuity`, `cadence`,
  `ohlc_integrity`, `flatness`, `spread`, `price_anomaly`, `volume_anomaly`,
  `session`, `daylight_saving`, `timeframe`.
- `RuleSettings`, `RuleContext`, `SeriesStatistics`, `MINIMUM_MEANINGFUL_RETURN_STD`.
- Every rule declares when it does *not* apply, and the reason appears in the
  report — "no spread problems" and "spread was never checked" are different
  statements.

**Quality analysis, cleaning and scoring (`aqrp.quality`)**
- `QualityAnalyzer`, `analyse`, `analyse_stream`, `measure_series`.
- `CleaningPipeline`, `CleaningOptions`, `CleaningReport`, `AuditLog`,
  `Correction`, `CorrectionKind`, `clean`.
- `QualityScore`, `ScoreWeights`, `score_report`.
- Interpolation is off by default, capped at 1% of bars, and flagged
  `invents_data` for as long as the report exists.

**Configuration**
- `DataConfig` and `QualityConfig` sections, wired into `PlatformConfig` and
  resolved into `LoadOptions` and `RuleSettings` by the composition root.

**Command line**
- `aqrp data inspect | load | check | convert`. `check` exits non-zero below the
  quality threshold; `convert` streams, so a forty-gigabyte CSV converts in
  bounded memory, and `--clean` reports every repair it applied.

**Tests**
- `tests/unit/test_data_loading.py` (167), `tests/unit/test_data_readers.py`
  (44), `tests/unit/test_quality.py` (104),
  `tests/integration/test_data_pipeline.py` (78),
  `tests/performance/test_data_benchmarks.py` (30), plus 17 CLI tests.

### Changed

- **Roadmap renumbered to 30 modules.** The single "Data Layer" module became
  the loader (006) and the quality engine (007); everything from the former 007
  shifted up by one. Reasoning, and the answer to ADR-0009's suggestion that a
  third renumbering should end the ordinals, in
  [ADR-0010](docs/adr/0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md).
- **`normalise_header` now folds accents**, so `Eröffnung`, `Eroeffnung` and
  `Eroffnung` reach the same alias. `ß` is spelled out before folding, because
  NFKD leaves it alone and the regex would otherwise delete it.
- **Version bumped to 0.4.0.**

No previously completed module required a change.

### Fixed

Found by the tests written for these modules, in code these modules introduced:

- **`intervals_seconds` truncated sub-second gaps to zero**, and `OrderingRule`
  reads a zero gap as "the same instant". A perfectly ordered tick file reported
  every bar after the first as a fatal duplicate and scored zero.
  `intervals_nanoseconds` is now the primitive.
- **`max_rows` was only honoured at chunk boundaries.** Sampling 500 rows out of
  a hundred million read the whole first chunk — at the default size, 131 times
  more work than was asked for — and returned 65,536 rows.
- **The chunk cache tolerated a one-second mtime difference**, so a file
  rewritten within a second of being cached was served from the stale entry for
  the life of the process. Now compared exactly, and against the size too,
  because a whole-second mtime hides a same-second rewrite.
- **A truncated ZIP raised `zipfile.BadZipFile`** out of the loader instead of a
  `ValidationError` naming the file.
- **A missing OHLC column produced an error naming no file.** An operator
  loading two hundred sources needs to know which one.
- **`PriceAnomalyRule` fired on a near-constant series**, where an eight-sigma
  test finds only floating-point noise. `has_distribution` now has an absolute
  floor, not merely a non-zero one.

### Performance

The delimited read is row-wise by design — `pandas.read_csv` and `pyarrow.csv`
are faster and cannot say *which* row was wrong — so the cost was paid down
without giving up the diagnosis:

- column indices resolved once at construction rather than per row;
- a dot-decimal source goes straight to `float`, normalising only cells that
  `float` rejects;
- fixed-width timestamps parsed by slicing rather than by `datetime.strptime`,
  which re-derives the format on every call.

Together: **~36,000 → ~85,000 bars/s**, a 2.4× improvement. Parquet reads at
~3.2M bars/s, quality analysis at ~3.0M bars/s. Streaming a million rows peaks
at 24.3 MiB.

### Known limitations

- **Only fixed timezone offsets.** `UTC+2` works, `Europe/London` does not; a
  named region implies DST transitions that need the exchange calendar module
  008 owns. The quality engine *detects* a DST discontinuity and deliberately
  does not repair it.
- **No exchange calendars**, so holiday and session findings are inferred from
  the data's own shape.
- **No time-series store.** A converted Parquet or Feather file is the storage
  format until module 008.
- **PostgreSQL needs a named table**; there is no cross-schema discovery, and
  the connection path is untested without a server.
- **Bid/ask-only tick files do not load**; OHLC columns are required.

---

## [0.3.0] — 2026-08-04

**Module 004 — Enterprise Logging Framework** and **Module 005 — Database
Layer.** The logging subsystem gains a `TRACE` level, asynchronous delivery,
rotation with compression and retention, per-logger policy, operation middleware
and crash reports; the platform gains its relational store, with seventeen
repositories, a Unit of Work and a checksummed migration system.

Still no trading logic: these are the instrumentation the engine will report
through and the store it will persist to.

### Added

**Logging levels (`aqrp.observability.logging.levels`)**
- `TRACE` at numeric 5, registered idempotently, with a `trace()` free function
  rather than a monkey-patched `Logger` method.
- `level_from_name`: the single place a level name becomes a number; an
  unrecognised name is refused rather than defaulted.

**Log handlers (`aqrp.observability.logging.handlers`)**
- `AsyncLogHandler`: one background drain thread behind a bounded queue. Drops
  and counts rather than blocking the producer, and reports both.
- `CompressingRotatingFileHandler` and `DailyRotatingFileHandler`: size or
  midnight-UTC rotation, with background gzip and age-based purging.
- `compress_file`, `purge_old_logs`, `rolled_file_age`.

**Logger policy (`aqrp.observability.logging.manager`)**
- `LoggerFactory`: injectable logger creation, namespace-scoped, with bound
  default fields.
- `LoggerManager`: per-logger levels and filters that are *recorded* and can be
  reversed. `logging` has no undo; without one, an override leaks into every
  test that follows.

**Middleware (`aqrp.observability.logging.middleware`)**
- `LoggingMiddleware`: started/completed/failed records with one spelling of
  every field, a duration, and promotion to `WARNING` past a slow threshold.
- `logged_operation`, `log_calls`.

**Crash reports (`aqrp.observability.logging.crash`)**
- `CrashReporter`: `sys.excepthook` *and* `threading.excepthook`, chained rather
  than replaced, writing context, traceback and resource state as JSON.
  `KeyboardInterrupt` is passed through untouched.

**Resource sampling (`aqrp.observability.logging.resources`)**
- `ResourceSampler`, `ResourceSample`: CPU time, utilisation, thread count and —
  where the platform can measure it — memory. Unmeasurable fields are omitted,
  never fabricated as zero. No new dependency.

**Context (`aqrp.observability.logging.context`)**
- `research_scope`, `request_scope`, `correlation_id`, `new_correlation_id`,
  `new_request_id`, and named constants for the five recurring identifiers.

**Database layer (`aqrp.database`)** — 11 modules, 17 repositories
- `Database`: connection pool, retry, statement execution, statistics, health
  checks. Registered as a lifecycle component: first started, last stopped.
- `UnitOfWork` / `atomic` / `transactional`: the only place a transaction
  begins or ends. Savepoint nesting, rollback on any `BaseException`, and
  whole-transaction retry for deadlocks.
- `Repository`: CRUD, bulk insert and update, streaming reads, filtering,
  sorting, pagination, search, duplicate detection and integrity verification —
  implemented once.
- Seventeen repositories: research sessions, experiments, strategies,
  indicators, trades, orders, signals, optimisation jobs, validation results,
  Monte Carlo results, walk-forward results, metrics, reports, charts,
  knowledge, memory, failure history.
- `Query`: an immutable specification of filters, sorting, pagination and
  search. Column names are validated; every value is a bound parameter.
- `SqliteDialect` and `PostgresDialect`: the only modules that know SQL differs
  between backends.
- `migrate`, `plan_migrations`, `verify_migrations`: numbered migrations applied
  in one transaction, recorded with a checksum. A database newer than the code
  is refused rather than opened.
- `backup`, `restore`, `vacuum`, `integrity_check`, `table_statistics`, `prune`.

**Ports (`aqrp.ports.repository`)**
- `ReadRepository`, `WriteRepository`, `TransactionScope`, `UnitOfWorkFactory`,
  `HealthCheck` — deliberately narrower than the implementation.

**CLI**
- `aqrp db status|migrate|history|check|backup|vacuum`.
- `aqrp doctor` now probes the database, reporting an uncreated schema as a
  warning naming the command that fixes it, and checksum drift as a failure.

### Changed

- `LogLevel` widened to include `TRACE`. Widening a `Literal` only accepts what
  was previously rejected, so every existing configuration still validates.
- `LoggingConfig` gained `audit_file`, `database_file`, `asynchronous`,
  `queue_size`, `capture_resources`, `crash_reports`, `crash_report_dir` and
  `logger_levels`; `RotationConfig` gained `when`, `compress` and
  `retention_days`. All default to the previous behaviour.
- The audit channel now has its own sink. It previously shared the application
  log, which meant an audit trail could be lost to a level change.
- `configure_logging` applies per-logger levels and installs crash reports;
  `shutdown_logging` reverses both.
- `production.yaml` enables daily rotation, compression, 90-day retention,
  asynchronous delivery and the database channel. `testing.yaml` disables crash
  reports and the audit and database sinks.
- `bootstrap.wiring` registers `Database` as a singleton and a
  `UnitOfWorkFactory`; `create_application` registers the database as the first
  lifecycle component.
- The module dependency graph in `ARCHITECTURE.md` is now generated from
  `architecture.yaml` rather than maintained by hand, so it cannot drift.

### Fixed

- `Repository.stream` opened its cursor on a borrowed connection and therefore
  could not see its own transaction's uncommitted writes. It now uses the unit's
  connection. Found by an integration test; a repository method that cannot see
  its own transaction is a trap rather than an optimisation.
- `Repository.add_all` required every record to carry identical keys, which
  rejected the ordinary case of an omitted optional column. It now writes the
  union of the columns supplied, and still refuses a missing *required* column
  with the field named rather than the constraint.
- `latest()` and `latest_version()` ordered on `created_at` alone, which is not
  a total order for rows written in one batch. Both now tiebreak on the
  monotonic surrogate key.
- `_verify_snapshot` guarded only the `connect` call. SQLite reads no header
  until a statement runs, so a junk file passed verification and the live
  database was moved aside anyway.
- `integrity_check` propagated the read failure it was supposed to report. On a
  corrupt database it now records each unreadable table and continues, because
  that is precisely when an operator needs the full picture.
- `Database.schema_version` incremented the error counter on every start-up
  against a fresh database. It now checks for the table first; a health report
  showing an error for the normal case teaches operators to ignore the counter.

### Architecture

- **ADR-0008** — hand-rolled persistence with a JSON payload column: why no
  ORM, why the payload rule, why no foreign keys, and what each costs.
- **ADR-0009** — the roadmap renumbered to 29 modules. Logging is 004, the
  database is 005, and everything from the former 004 shifts up by two.
  Appending would have made the database a dependency of modules numbered below
  it, which the contract forbids and the tests assert.
- `S608` is suppressed for `src/aqrp/database/**` and replaced by a stronger
  check: `tests/architecture/test_database_contract.py` parses the package and
  fails on any interpolation into SQL that is not a validated identifier or a
  dialect constant.

### Known limitations

- The PostgreSQL *connection* path is unexercised; no driver is installed in the
  verification environment. The dialect's generated SQL is tested.
- Payload fields cannot be filtered on.
- No cross-table foreign keys; orphans are detected by a sweep.
- Asynchronous logging can lose queued records on a hard kill.
- `peak_memory_mib` is Unix-only.

---

## [0.2.0] — 2026-08-04

**Module 002 — Core Types & Domain Models** and **Module 003 — Configuration
Engine.** Forty-six domain models with serialisation, schema generation and
schema versioning; the configuration engine completed with a manager, a cache,
semantic validation, module sections, secret providers and an encryption seam.

Still no trading logic: these are the types the engine will move and the
settings it will read.

### Added

**Domain model foundation (`aqrp.domain.base`)**
- `DomainModel`: validation at construction, dict/JSON round-tripping,
  type-directed deserialisation, generated JSON Schema 2020-12, content
  fingerprinting, and versioned envelopes with a migration hook.
- `SchemaVersionError`: a record written by a newer schema version is refused
  rather than silently mis-read.

**Domain models (`aqrp.domain`)** — 46 models, 21 enumerations
- Market structure: `Exchange`, `Market`, `Session`, `SessionSchedule`.
- Market data: `Tick`, `Quote`, `Spread`, and `Candle` as an alias of `Bar`.
- Execution: `OrderRequest`, `Order`, `OrderResult`, `Position`, `Trade`.
- Research inputs: `Signal`, `EntrySignal`, `ExitSignal`, `Indicator`,
  `Feature`, `FeatureVector`, `StrategyRule`, `Strategy`, `StrategyTemplate`.
- Research outputs: `Experiment`, `ExperimentResult`, `OptimizationJob`,
  `OptimizationResult`, `Checkpoint`, `ValidationResult`, `WalkForwardResult`,
  `MonteCarloResult`, `BootstrapResult`.
- Measurement: `PerformanceMetrics`, `RiskMetrics`, `TradeStatistics`,
  `Portfolio`.
- Knowledge and artefacts: `Dataset`, `DataQuality`, `ResearchSession`,
  `KnowledgeRecord`, `FailureRecord`, `Report`, `ReportSection`, `Chart`.
- Enumerations covering order side and type, signal and strategy type, market
  regime, trend direction, validation and experiment status, risk level,
  optimisation method, exit reason and session type.

**Configuration engine (`aqrp.config`)**
- `ConfigManager`: owns configuration over time - cache, explicit reload,
  change subscribers, strict validation. Reload resolves fully before swapping,
  so a failed reload leaves the running configuration intact.
- `ConfigCache`: keyed on the modification time and size of every consulted
  file, present or absent, rather than on a time-to-live.
- `ConfigValidator`: semantic checks pydantic cannot express, returned as a
  graded report with a remedy on every finding.
- `ConfigSectionRegistry`: typed per-module and per-plugin configuration
  sections, validated eagerly at start-up.
- `aqrp.config.versioning`: `schema_version`, migration chain, and refusal to
  read a file written by a newer platform.
- `aqrp.config.environment`: advisory detection of CI, containers, notebooks
  and virtual environments; never suggests `production`.
- `aqrp.config.providers`: `SecretProvider` protocol with environment, file and
  composite implementations.
- `aqrp.config.encryption`: the encryption seam. Ships no cryptography by
  design; `NullCipher` reports `encrypts = False` and an encrypted value is
  refused while it is installed.

**Configuration model**
- `PlatformConfig.schema_version` and `PlatformConfig.modules`, with
  `section()` and `has_section()` accessors.
- Profiles `research` and `benchmark`, with `config/research.yaml` and
  `config/benchmark.yaml`.
- `Profile.is_deterministic` and `Profile.keeps_output`.

**Composition root**
- Semantic configuration validation runs at start-up, after logging is
  configured and before anything is wired. Production is strict.
- `ConfigManager` and `ConfigSectionRegistry` are container bindings, so a
  plugin can register its own typed configuration section.
- The run manifest now records the execution environment.

### Changed

- **The roadmap was renumbered.** Modules 002 and 003 are now Core Types &
  Domain Models and Configuration Engine; every previously declared module
  shifted by two, and the roadmap runs to 027. The old Module 002 (Data Layer)
  is now 004. Recorded in
  [ADR-0006](docs/adr/0006-renumber-the-roadmap-for-domain-models-and-configuration.md);
  the reason is dependency ordering, not relabelling - the domain model and the
  configuration engine must precede the data layer that consumes them.
- **The profile set grew from three to five**, revising the reasoning in
  ADR-0003. Both new profiles carry a behavioural guarantee the platform
  enforces in code, which is what distinguishes them from the "staging" and
  "demo" profiles ADR-0003 rejected.
- `Bar`, `Instrument` and `Timeframe` now derive from `DomainModel`, gaining the
  serialisation surface. Their construction behaviour, validation and error
  types are unchanged; the per-class `__post_init__` bodies moved to the
  `_normalise` and `_validate` hooks.
- `ports.experiments.RunStatus.state` is typed as `ExperimentStatus` rather than
  `str`. `ExperimentStatus` is a `StrEnum`, so passing a plain string still
  works and still compares equal; this is a type-level refinement that removes
  a duplicated vocabulary.
- `BarSeries` gained `to_dict`, `from_dict`, `fingerprint`, `__eq__` and
  `__hash__`.

### Fixed

- `DomainModel.to_dict` widens an integer held in a `float`-declared field. Left
  alone, `Instrument(contract_size=100_000)` and the same instrument rebuilt
  from its own payload fingerprinted differently, which would have broken the
  duplicate detection an optimiser relies on. Found by the model sweep.

### Notes

- No Module 001 public API was removed or given different behaviour. The three
  original profile values still resolve; `PlatformConfig` gained fields, all
  with defaults; the loader, models and CLI behave identically for any input
  that worked at 0.1.0.

---

## [0.1.0] — 2026-08-03

**Module 001 — Foundation & Architecture.** The first release: the structure,
contracts and cross-cutting services every later module builds on. No trading
logic is included by design.

### Added

**Architecture**
- `architecture.yaml`: the executable architecture contract — eleven layers,
  their permitted dependencies, and the roadmap-module ownership of every
  package.
- `aqrp.architecture`: a checker that parses the source with `ast` and reports
  layer violations, import cycles, undeclared packages and missing packages. It
  runs in pre-commit, in CI, in the test suite and as `aqrp architecture check`.

**Kernel (`aqrp.core`)**
- `PlatformError` taxonomy with derived stable codes, structured context and
  JSON serialisation.
- `Result` / `Ok` / `Err` for expected, recoverable failure, with `collect` and
  `partition`.
- `Clock` abstraction with `SystemClock`, `FrozenClock` and `SimulationClock`;
  naive datetimes are rejected platform-wide.
- Occurrence and content identifiers, with validation that prevents path
  traversal.
- Deterministic seed derivation (`SeedScope`), giving order-independent,
  parallel-safe, individually re-runnable random streams.
- `LifecycleManager` with ordered start-up, reverse shutdown, roll-back on a
  failed start and aggregated shutdown failures.
- `Registry`, `Container` (three lifetimes, cycle detection, sealing) and a
  synchronous `EventBus`.

**Utilities (`aqrp.utils`)**
- Project-root discovery, containment-checked path joining, atomic writes.
- UTC-only timestamp and explicit-unit duration handling.
- BLAKE2b content fingerprinting for values, files and file sets.
- JSON/YAML serialisation with platform-wide type conventions.
- Naming-convention conversion, mapping operations, dynamic import, decorators.

**Domain (`aqrp.domain`)**
- `Timeframe` parsing every spelling in common use into one comparable value.
- `Instrument` with contract specification, tick quantisation and price-to-money
  conversion.
- `Bar` and `BarSeries` with invariants enforced at construction.

**Configuration (`aqrp.config`)**
- Seven-layer precedence chain with recorded provenance and a fingerprint.
- Typed model with `extra="forbid"` and `frozen=True`.
- Three closed profiles, with production-only guarantees enforced by the model.
- Secret references (`env:`, `file:`, `literal:`) resolved to `SecretStr`.

**Observability (`aqrp.observability`)**
- Five logging channels routed to dedicated sinks, plus an error sink.
- JSON Lines and human formatters; ambient context via `contextvars`.
- Idempotent single-owner logging configuration.
- Metrics registry (counter, gauge, bounded-memory histogram) and timing
  instrumentation that records to both metrics and the performance channel.

**Ports and infrastructure**
- `DocumentStore`, `BlobStore`, `BarRepository`, `InstrumentRepository`,
  `ExperimentStore` protocols with their guarantees written into the contract.
- Filesystem adapters and the `Workspace` that owns the runtime output tree.

**Extensibility, composition and interfaces**
- Plugin contract, entry-point and explicit-module discovery, dependency
  ordering, API-version checking and a recorded registry.
- `create_application`: the single start-up sequence, and `build_container`:
  the dependency graph written out explicitly.
- The `aqrp` CLI: `version`, `paths`, `doctor`, `config` (show/validate/
  sources/schema), `plugins` (list/discover), `architecture`
  (check/layers/modules). Every command supports `--json`.

**Engineering**
- Four-tier test suite (unit, integration, architecture, performance) with an
  85% branch-coverage gate and executable docstring examples.
- Layered dependency declarations and lock files.
- Pre-commit gate, GitHub Actions CI, Docker image and Compose stack.
- Full document set, five architecture decision records and text diagrams.

### Notes

- Twenty-four packages are declared, documented and reserved for later modules.
  They contain a scope statement and their binding boundary rules, no
  implementation, and the architecture checker enforces that the set on disk
  matches the contract exactly.
- The split between the `configuration` (3) and `observability` (4) layers was
  made during this module, after the checker rejected an import the original
  single `platform` layer had permitted. See
  [ADR-0005](docs/adr/0005-split-configuration-and-observability-layers.md).

[Unreleased]: https://github.com/aqrp/platform/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/aqrp/platform/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/aqrp/platform/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/aqrp/platform/releases/tag/v0.1.0
