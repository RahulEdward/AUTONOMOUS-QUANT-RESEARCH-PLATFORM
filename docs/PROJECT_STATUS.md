# Project status

Current state of the platform. Updated at the close of every module and whenever
a gate result changes.

* **Version:** 0.8.0
* **As of:** 2026-08-15
* **Complete:** Modules 001–015
* **Next module:** 016 — Strategy Framework (not started)

---

## Gate results

All verified on the current tree.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | clean |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in 300 source files |
| Architecture | `python scripts/check_architecture.py` | 300 modules, 1,387 internal imports, **0 violations** (layer, boundary, cycle, package) |
| Tests | `pytest -m "not performance"` | **4352 passed**, 5 skipped, 139 deselected |
| Tests (all tiers) | `pytest` | **4491 passed**, 5 skipped (performance tier included) |
| Coverage | branch, gate 85% | **90.43%** overall; **99.54%** for `execution`, **92.79%** for `portfolio`, **92.27%** for `engine`, **99.45%** for `indicators` |
| Configuration | all five profiles | Resolve, validate, and fingerprint distinctly |
| Docstring examples | `tests/unit/test_doctests.py` | Every example executes and matches |

### Measured performance

From `pytest -m performance`, on an idle development workstation. These are
*measurements*, not budgets — the number that matters is the trend. The
session and resampling figures are the lower of two runs that agreed within
about 20%; the same suite run alongside the rest of the performance tier
measures three to four times slower, which is why every assertion is a floor an
order of magnitude below.

| Operation | Rate |
|---|---|
| Delimited (CSV) load | ~85,000 bars/s |
| Columnar (Parquet) load | ~3,200,000 bars/s |
| Quality analysis | ~3,000,000 bars/s |
| Cleaning (conservative) | ~74,000,000 bars/s |
| Streaming 1M rows | peak 24.3 MiB |
| Parquet, 4 threads vs 1 | 1.2–1.5× (recorded, not asserted) |
| Session labelling, 11 sessions | ~830,000 bars/s |
| Session masks, 2 sessions | ~7,300,000 bars/s |
| Session features | ~590,000 bars/s |
| Session statistics | ~930,000 bars/s |
| Local dates, 20 years of one zone | ~16,000,000 bars/s |
| Resample 1m → 1h | ~16,000,000 bars/s |
| Resample 10M bars, 1m → 1h | ~23,000,000 bars/s |
| Resample 1m → 1d (calendar) | ~6,300,000 bars/s |
| Ticks → 1m | ~17,500,000 bars/s |
| Chunked resample, streaming source | ~8,900,000 bars/s |
| Resample validation | ~165,000,000 bars/s |
| Resample 4 series, 4 threads vs 1 | 1.38× |
| Adjust one million bars | ~19,100,000 bars/s |
| Invert one million bars | ~18,400,000 bars/s |
| Stitch 8 contracts, 2M bars | ~3,700,000 bars/s |
| Validate a stitched series | ~7,900,000 bars/s |
| `rolling_mean`, window 5 / 500 | ~25,300,000 / ~20,200,000 bars/s |
| `rolling_std`, window 100 | ~9,300,000 bars/s |
| `rolling_slope`, window 20 | ~29,400,000 bars/s |
| `ewm_mean`, span 20 | ~15,300,000 bars/s |
| `rolling_median`, window 20 | ~2,500,000 bars/s |
| Four features x 1M bars | ~10,900,000 values/s |
| Whole catalogue, 77 columns x 1M bars | ~4,900,000 values/s |
| Streaming 2M bars, peak frame | ~4,100,000 bars/s, 1.5 MiB |
| Features, 4 workers vs 1 | 1.57× (recorded, not asserted) |
| `sma`, 1M bars | ~29,500,000 bars/s |
| `sma`, period 20 / 200 | ~22,000,000 / ~20,200,000 bars/s |
| `ema` / `atr` / `rsi` / `adx`, 1M bars | ~10.8 / ~8.2 / ~4.8 / ~2.2 M bars/s |
| Bollinger bands, 5 outputs x 1M bars | ~26,300,000 values/s |
| Whole indicator catalogue, 54 columns x 1M bars | ~10,500,000 values/s |
| Indicator cache, cold vs warm | 539 ms -> 0.5 ms |
| Indicator stream, 20-bar buffer | ~140 us/bar |
| Backtest, flat replay | ~30,000 bars/s |
| Backtest, one position held throughout | ~26,000 bars/s |
| Backtest, 5,000 trades over 100,000 bars | ~18,000 bars/s |
| Backtest with two precomputed indicators | ~25,000 bars/s |
| Backtest, trade processing | ~3,100 trades/s |
| Backtest, one million bars | 34.7 s |
| Backtest, five million bars | 183.7 s, 191 MiB of equity columns |
| Equity curve | 40 bytes/bar |
| Backtest, streamed vs precomputed indicators | 11x |
| Execution, matching orders against bars | ~250,000 orders/s |
| Execution, full five-component cost breakdown | ~125,000 fills/s |
| Execution, engine charge channel | ~206,000 fills/s |
| Execution, commission forwarding | ~639,000 calls/s |
| Re-costing, 100K fills | ~53,000 fills/s |
| Re-costing, 1M fills | ~54,000 fills/s (18.5 s) |
| Re-costing, report comparison | ~10,400,000 compares/s |
| Cost layer overhead on a full run | 1.02× |
| Portfolio, 100K fills across 50 instruments | ~97,700 fills/s (1.0 s) |
| Portfolio, 1M fills across 50 instruments | ~43,500 fills/s (23.0 s) |
| Portfolio, risk checks with 7 limits | ~10,300 checks/s |
| Portfolio, marks with 4 open positions | ~6,300 marks/s |
| Portfolio, snapshot with `to_dict()`, 16 positions | ~2,000 snapshots/s |
| Portfolio, marks with 10,000 open positions | 0.21 s each (~4.8 marks/s) |

Scaling, measured rather than assumed: re-costing is 11.1× for 10× the fills;
matching is 1.00× against an order already 500M filled versus one not started;
a full engine run with all five cost components is 9.6× for 10× the bars. The
engine's linearity survived Module 014 intact. Applying portfolio fills is
linear in their number and **flat in the book size** — a fill is O(1) and does
not build a snapshot — marking is linear in the open positions, and a risk check
does not slow as the audit trail grows. The 1M-fill figure is 2.2× the 100K
figure per unit of work, which is garbage-collector pressure from the 250,000
immutable trade records the run accumulates rather than a super-linear path.
Repeated runs of the execution and portfolio benchmarks vary by roughly 30% on
this machine, which is why every assertion is a floor an order of magnitude
below.

Reproduce them all:

```bash
python scripts/validate_foundation.py
```

---

## Module progress

| # | Module | Status | Complexity |
|---:|---|---|:---:|
| 001 | Foundation & Architecture | **complete** | L |
| 002 | Core Types & Domain Models | **complete** | XL |
| 003 | Configuration Engine | **complete** | L |
| 004 | Enterprise Logging Framework | **complete** | L |
| 005 | Database Layer | **complete** | XL |
| 006 | Enterprise Market Data Loader | **complete** | XL |
| 007 | Data Cleaning & Data Quality Engine | **complete** | L |
| 008 | Market Session Engine | **complete** | XL |
| 009 | Resampling Engine | **complete** | L |
| 010 | Contract Roll & Corporate Actions Engine | **complete** | XL |
| 011 | Feature Engineering Engine | **complete** | XL |
| 012 | Indicator Engine | **complete** | L |
| 013 | Backtest Engine Core | **complete** | XL |
| 014 | Execution & Transaction Cost Models | **complete** | L |
| 015 | Portfolio Accounting & Risk | **complete** | L |
| 016 | Strategy Framework | planned | XL |
| 017 | Performance Statistics | planned | L |
| 018 | Validation & Robustness | planned | XL |
| 019 | Optimization Engine | planned | XL |
| 020 | Machine Learning Layer | planned | XL |
| 021 | Experiment Tracking & Reproducibility | planned | L |
| 022 | Research Orchestration | planned | XL |
| 023 | Knowledge Base | planned | L |
| 024 | Long-Term Memory | planned | M |
| 025 | Autonomous Research Agents | planned | XL |
| 026 | Reporting & Charting | planned | L |
| 027 | REST API & Dashboard Backend | planned | L |
| 028 | Monitoring & Telemetry | planned | M |
| 029 | Benchmarking Suite | planned | M |
| 030 | MetaTrader 5 Expert Advisor Export | planned | L |
| 031 | Public SDK & Plugin Ecosystem | planned | M |
| 032 | Deployment & Operational Hardening | planned | L |
| 033 | Columnar Time-Series Store | planned | M |

**14 of 33 complete.** `aqrp architecture modules` prints this from the contract.

> The roadmap has been renumbered four times. At 0.2.0, Modules 002 and 003
> became the domain model and the configuration engine
> ([ADR-0006](adr/0006-renumber-the-roadmap-for-domain-models-and-configuration.md));
> at 0.3.0, Modules 004 and 005 became the logging framework and the database
> layer ([ADR-0009](adr/0009-renumber-the-roadmap-for-logging-and-database.md));
> at 0.4.0, the single "Data Layer" module was split into the loader (006) and
> the quality engine (007)
> ([ADR-0010](adr/0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md)).
> Each time the reason was dependency ordering, not relabelling: the roadmap's
> edges must point at earlier modules, and appending would have made a
> foundational module a dependency of something numbered below it. ADR-0010 also
> answers ADR-0009's suggestion that a third conflict should end the ordinals,
> and explains why it does not. At 0.5.0 the single "Market Model" module became
> the session engine (008) and the resampling engine (009), with its contract-roll
> and corporate-action work moved to a new 010
> ([ADR-0012](adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)).
> At 0.6.0 the planned Module 010 was split - the rolls and actions stayed at 010
> and the deferred time-series store became a new Module 033
> ([ADR-0013](adr/0013-split-the-instrument-lifecycle-module.md)) - and the two
> planned computation modules were transposed, so that the indicator engine is
> built on the feature engine rather than the other way round
> ([ADR-0014](adr/0014-features-before-indicators.md)). Neither change touched a
> completed module, so neither required an ADR under the standing rule; both have
> one because each rejects a real alternative.

---

## What works today

**Command line**

```bash
aqrp doctor                    # diagnose a deployment end to end
aqrp config show|validate|sources|schema
aqrp architecture check|layers|modules
aqrp plugins list|discover
aqrp db migrate|status|check|history|backup|vacuum
aqrp data inspect|load|check|convert
aqrp sessions at|day|calendars|holidays|profile|resample
aqrp instruments roots|contract|expirations|adjust
aqrp features list|describe|build
aqrp indicators list|search|inspect|validate|run|benchmark
aqrp paths
aqrp version
```

Every command accepts `--json`.

**Domain model** — 46 models and 21 enumerations covering market structure,
market data, execution, signals, indicators, features, strategies, experiments,
optimisation, validation, metrics, portfolios, datasets, knowledge and
artefacts. Every one validates at construction, round-trips through JSON,
publishes a JSON Schema and carries a versioned storage envelope.

```python
from aqrp.domain import Bar, Strategy, WalkForwardResult

Bar.from_envelope(bar.to_envelope()) == bar  # True
Strategy.json_schema()["required"]  # published schema
```

**Configuration engine** — five profiles, a manager with caching and explicit
reload, semantic validation as a graded report, typed module sections, schema
versioning, environment detection, secret providers and an encryption seam.

```python
from aqrp.config import ConfigManager

manager = ConfigManager.create(profile="research")
manager.registry.register("data", DataConfig, owner="module-006")
manager.validate_sections()
manager.reload()
```

**Logging framework** — six channels, a `TRACE` level, asynchronous delivery
behind a bounded queue, daily or size rotation with compression and retention,
per-logger policy that can be undone, operation middleware and automatic crash
reports on every thread.

```python
from aqrp.observability.logging import LoggingMiddleware, research_scope

with research_scope(experiment_id="exp-1"):
    with LoggingMiddleware(logger, slow_threshold_ms=5000).operation("sweep"):
        ...  # started / completed / failed, with duration and context
```

**Database layer** — SQLite and PostgreSQL dialects, a connection pool, a Unit
of Work owning every transaction boundary, one generic repository inherited by
seventeen concrete ones, checksummed migrations, and backup, restore, vacuum and
integrity tooling.

```python
from aqrp.database import Database, atomic, migrate
from aqrp.database.repositories import ExperimentRepository, TradeRepository

migrate(database)
with atomic(database) as unit:
    unit.repository(ExperimentRepository).add({...})
    unit.repository(TradeRepository).record_batch(trades)  # atomic together
```

Verified at 50,000 trades written in one transaction and streamed back without
materialising the result.

**Market data loader** — ten source formats, dialect and column sniffing with
evidence on every decision, streaming readers with chunking, cancellation,
checkpoints and resume, a size-bounded cache, one-pass profiling, and an
eleven-kind rejection taxonomy thresholded on rate rather than count.

```python
from aqrp.data import DataLoader, LoadOptions

for chunk in DataLoader(LoadOptions()).stream("EURUSD_M1.csv"):
    ...  # one chunk in memory, whatever the file's size
```

Verified across CSV, MetaTrader 5, European semicolon/comma-decimal,
TradingView epoch, headerless, gzip, zip, Parquet, Arrow IPC and SQLite - the
same series out of every one. See [DATA.md](DATA.md).

**Data quality engine** — eleven rules in four families, twenty-six finding
kinds in three severities, a cleaning pipeline whose every correction is
audited, and a 0-100 score that anything fatal forces to zero.

```python
from aqrp.quality import analyse, clean, score_report

report = analyse(chunks)
if not report.is_usable:
    chunks, cleaning = clean(chunks)
    print(cleaning.audit.lines())  # every correction, or nothing happened
```

Verified on a clean weekend-observing FX series (100.0, informational findings
only) and on the same series with six injected faults (unusable, each fault
named, and usable again after cleaning). See [QUALITY.md](QUALITY.md).

**Market session engine** - four reference frames, daylight-saving transition
discovery, trading calendars as rules across thirteen venues, seven kinds of
session definition, catalogues for all seven asset classes, and a vectorised
labelling path.

```python
from aqrp.sessions import SessionEngine, session_features

engine = SessionEngine.for_forex()
engine.state(moment).label  # 'london'
engine.minutes_until_close("london", moment)
features = session_features(chunk, engine)  # one column per session
```

Verified against every 2026 clock change in four zones, and against the published
NYSE 2026 calendar. A million bars label in about a second across eleven
sessions. See [SESSIONS.md](SESSIONS.md).

**Resampling engine** - eighteen timeframes from tick to monthly, three kinds of
bucket boundary, four execution modes that agree, per-bar provenance and
six-invariant output validation.

```python
from aqrp.resampling import resample

result = resample(chunk, "1d", "1m", timezone="America/New_York")
result.metadata.completeness  # what each bar was actually built from
result.report.summary()  # and what the conversion did
```

Verified that a New York day is 23 hours on the spring-forward Sunday and 25 on
the fall-back, that February has 28 days and 29 in a leap year, and that the four
modes produce identical bars at a million rows. Ten million bars convert at about
15 million bars/second. See [RESAMPLING.md](RESAMPLING.md).

**Contract roll and corporate actions engine** - futures expirations as rules
across six roots, seven roll triggers with confirmation and a delivery buffer,
one invertible adjustment algebra covering rolls and thirteen corporate-action
kinds, per-bar contract provenance, and identity timelines through ticker changes
and delistings.

```python
from aqrp.instruments import PreparationSpec, RollRule, RollTrigger, prepare_continuous

result = prepare_continuous(
    quotes,
    PreparationSpec(
        "ES",
        roll=RollRule(
            trigger=RollTrigger.OPEN_INTEREST,
            confirmation_days=3,
        ),
    ),
)
result.continuous.symbols()  # which contract each bar came from
result.unadjusted()  # what was actually printed
result.report.lines()  # every correction, and everything skipped
```

Verified that a random six-factor schedule round-trips to 1e-12, that the three
adjustment methods disagree materially over a year of ES contracts, and that the
same split applied twice raises. See [INSTRUMENTS.md](INSTRUMENTS.md).

**Feature engineering engine** - eighty-nine features in twelve families over one
vectorised kernel set, a dependency graph with composed warm-up, three execution
modes that agree, a fingerprinted specification and a byte-bounded cache.

```python
from aqrp.features import FeatureContext, FeaturePipeline

pipeline = FeaturePipeline.of(
    "returns.log",
    ("volatility.atr", {"window": 14}),
    ("transform.zscore", {"window": 60}, ("volatility_atr_14",)),
)
result = pipeline.build(FeatureContext(chunk=bars))
result.frame.trimmed().to_matrix()  # inputs only; labels excluded
pipeline.fingerprint()  # the identity of this feature set
```

Verified that all 84 non-label features agree with themselves on a truncated
series - the check that finds look-ahead in a feature nobody thought about - and
that a label does not, so the check is known to be capable of failing. See
[FEATURES.md](FEATURES.md).

**Indicator engine** - thirty-eight published conventions producing fifty-four
columns, every one of them a *binding* to Module 011's kernels rather than a
second implementation, with a derived warm-up, a declared streaming guarantee and
a bar-at-a-time path that replays the vectorised computation.

```python
from aqrp.indicators import INDICATORS, IndicatorPipeline, IndicatorStream

INDICATORS.metadata("macd")  # version, parameters, outputs, formula, reference
result = IndicatorPipeline.of("rsi", ("macd", {"fast": 8, "slow": 21})).build(context)
result.values("macd", "histogram")  # by name and output
IndicatorStream(INDICATORS.bind("rsi")).update(...)  # one bar at a time
```

Verified against two independent references - explicit loops written from the
published formulas, and a forty-bar series whose every value is closed-form - and
swept against a truncated series with a forward-looking control asserted to fail
the sweep. Every declared warm-up equals the measured one exactly, across all 54
columns. See [INDICATORS.md](INDICATORS.md).

**Backtest engine** - the replay loop. A strategy is called once per bar with a
view of the market it cannot read past, its orders become live on the next bar,
and the result carries the manifest that identifies it.

```python
from aqrp.engine import BacktestRequest, CostModel, TradingSpec, run_backtest

result = run_backtest(
    BacktestRequest(
        data={"EURUSD": bars},
        strategy=Crossover(),
        specs={"EURUSD": TradingSpec.forex("EURUSD")},
        indicators=(("sma", {"period": 10}), ("sma", {"period": 30})),
        costs=CostModel.retail_forex(),
    )
)
result.summary()  # what happened
result.manifest.fingerprint()  # and what produced it
```

Verified against reference fixtures in which every expected figure is derived by
hand from the prices; against a truncation invariant checked at four cut points,
with a control asserted to fail it; and against an adversarial suite of `nan`
prices, gaps, ambiguous bars, insolvency and impossible orders. It evaluates and
does not search, and that is machine-checked in both directions. See
[BACKTEST.md](BACKTEST.md).

Three runnable examples are in [`examples/`](../examples).

---

## What Module 014 delivered

**Execution and transaction-cost models.** The distance between deciding to
trade and having traded, as separate composable objects rather than one class:
three spread models, three slippage models, three market-impact models, three
commission shapes, three fee shapes, six liquidity constraints, three latency
models and a time-in-force policy — each with one responsibility and its own
fingerprint.

```python
from aqrp.execution import (
    ExecutionProfile,
    ParticipationLimit,
    ReferenceExecutionModel,
    TransactionCostModel,
    order_stream_from_result,
    recost,
)

profile = ExecutionProfile(
    execution=ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.05)),
    costs=TransactionCostModel(spread=FixedSpread(points=0.0002)),
)
result = run_backtest(profile.apply(request))

# and then, without replaying a bar:
stream = order_stream_from_result(result, specs=specs)
dearer = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.0006)))
```

The headline capability is that last pair of lines. A recorded order stream is
re-priced under a different cost model without re-running the strategy: the
stream's digest proves the decisions did not move, and the economics do. That is
the comparison a researcher usually means, and re-running the engine does not
give it — a rule reacting to different costs is a different experiment.

The open decision Module 013 left — what happens to a partially filled order's
unfilled remainder — is resolved: it follows the order's time in force, keeps
its original terms, is never re-priced, and never fills once cancelled. That
last property is enforced twice, because Module 013's expiry sweep cannot reach
the second matching pass that same-bar fill timing performs at one index
([ADR-0020](adr/0020-a-partially-filled-remainder-follows-its-time-in-force.md)).

Two minimal seams were opened in Module 013 and are recorded in
[ADR-0019](adr/0019-module-014-extends-two-module-013-seams.md): the commission
protocol gained two *optional* arguments, forwarded only to a model that
declares them and resolved once per run rather than once per fill; and
`RejectionReason` gained `INSUFFICIENT_LIQUIDITY`. Nothing else in Module 013
changed, its accounting still carries three cost buckets, and a commission model
written before this module still works unmodified — asserted by test.

Verified against 89 reference figures derived by hand from the fixture prices;
against an equivalence sweep showing the reference execution model reproduces
`ImmediateExecutionModel` exactly under its defaults; against symmetry checks
across sides, sizes, prices and win/loss; and against 109 adversarial tests of
negative costs, extreme costs, missing volume, huge and tiny orders, unseeded
stochastic models and malformed schedules. See [EXECUTION.md](EXECUTION.md).

---

## What Module 015 delivered

**The book of record, and the gate in front of it.** What is held, what it is
worth, and whether the next order may proceed — answered *before* execution, and
updated from fills rather than from orders.

```python
control = PortfolioRiskControl(
    PortfolioConfig(
        initial_capital=100_000.0,
        instruments=InstrumentRegistry.from_specs(specs, groups={"ES": "index"}),
        limits=RiskLimits(
            max_gross_exposure=2.0,
            max_concentration=0.4,
            max_daily_loss=0.03,
            max_drawdown=0.20,
        ),
    ),
    started_at=start,
    strategy_id=rule.strategy_id,
)

result = run_backtest(
    BacktestRequest(
        data=bars,
        strategy=rule,
        specs=specs,
        risk=RiskControls.of(control),  # the gate
        observers=(control,),  # the book
    )
)
```

One object fills both roles on purpose: a gate reading a different book from the
one the fills moved would be enforcing limits against a portfolio that does not
exist.

The property that matters most is that **risk is evaluated on the projected
portfolio** — current state plus proposed order. A book at 80% of its exposure
limit passes every check that reads the current state, and so does the order
that takes it to 110%; a rule reading only the current state permits its own
limit to be exceeded exactly once, per limit, per run.

Thirteen configurable limits, each an independent object carrying its unit, its
current value, its projected value and its configured limit — plus two that are
not policies and are always applied. Four deterministic risk states in which
only the two *loss* limits halt, a halt never refuses a protective exit, and a
reversal counts as risk-increasing because it ends with exposure the other way.

Module 013's accounting engine is **reused rather than reimplemented**: its
three identities are asserted on every mark by the same code that asserts them
inside a backtest, and the integration suite reconciles equity, realised profit,
commission, spread, slippage and used margin against a real run. Positions come
in two explicit models — netting by default, hedging as a separate policy with a
stated FIFO close rule — never mixed.

Nothing is fabricated: no correlation without data, no exchange rate without a
source, no sector inferred from a ticker, no stop invented for an order that
declared none, no invalid limit clamped into range, no duplicate fill absorbed.
Each of those is reported as what it is — unavailable, unknown, unmeasurable, or
an error.

One narrow Module 013 seam was opened and is recorded in
[ADR-0021](adr/0021-the-engine-notifies-a-portfolio-observer.md): a
`PortfolioObserver` protocol with exactly two hooks and one defaulted request
field. An observer is *told*, never asked — the engine ignores every return
value, and a test reads the engine's own source to prove it. `RiskContext` was
deliberately **not** widened, and the ADR records why the three alternatives
were rejected.

Verified against seventeen reference fixtures whose every expected value was
derived by hand from the arithmetic; against adversarial attempts to split an
order past a cap, evade a limit through a second instrument, launder a halt with
a zero-size order, rewind the drawdown peak with a stale mark, or credit the
account with a negative cost; and against look-ahead tests that inject a future
fill, a future price and a future exchange rate and prove none of them reaches
an earlier figure. See [PORTFOLIO_RISK.md](PORTFOLIO_RISK.md).

---

## What does not exist yet

Trading logic executes, is realistically costed, and is bounded by portfolio
limits. There is no strategy *framework* (016), no statistics suite (017), no
validation machinery (018), no optimisation (019), no ML (020), no agents,
reporting, API or MT5 export.

The engine ships reference implementations of the cost, sizing and risk
protocols because it cannot run without them. Module 014 extended the cost and
execution ones into a catalogue; Module 015 has now extended the sizing and risk
ones into portfolio-level equivalents. The engine's own `FixedQuantitySizer`,
`MarginCheck` and friends remain, and are still the right default for a run that
wants no portfolio.

What Modules 002–013 delivered are the *types* those modules will move, the
*settings* they will read, the *log channels* they will report through, the
*store* they will persist to, the *data* they will run on, the *time* they will
run in, the *series* they will read, the *inputs* they will model and the
*conventions* they will name them by —
deliberately, and in that order, because each is harder to retrofit than the one
after it. A domain model added after the code that uses it is a domain model
shaped by whatever was convenient at the time; a persistence layer added
afterwards is a schema shaped by whatever was already in memory.

The database schema anticipates that work: `trades`, `signals`,
`optimization_jobs`, `validation_results` and the rest exist and are queryable,
but nothing writes to them yet — including the engine, which returns its result
in memory and leaves persistence to Module 021.

Sixteen packages remain declared and documented with their scope and boundary
rules, and contain no implementation.

---

## Package implementation status

| Layer | Package | State |
|---|---|---|
| 0 kernel | `core` | implemented |
| 1 utility | `utils`, `architecture` | implemented |
| 2 domain | `domain` | **complete for Modules 001–002**, plus `BarChunk` from 006 ([ADR-0011](adr/0011-the-columnar-chunk-is-a-domain-type.md)) |
| 3 configuration | `config` | **complete for Modules 001–003** |
| 4 observability | `observability` | **complete for Modules 001 and 004** |
| 5 ports | `ports` | storage, market-data, experiment and repository contracts declared |
| 6 application | `quality` | **complete for Module 007** |
| 6 application | `sessions` | **complete for Module 008** |
| 6 application | `resampling` | **complete for Module 009** |
| 6 application | `instruments` | **complete for Module 010** |
| 6 application | `features` | **complete for Module 011** |
| 6 application | `indicators` | **complete for Module 012** |
| 6 application | `engine` | **complete for Module 013** |
| 6 application | `execution` | **complete for Module 014** |
| 6 application | `portfolio` | **complete for Module 015** |
| 6 application | `strategies`, `optimization`, `validation`, `statistics`, `ml`, `research`, `agents`, `knowledge`, `memory`, `experiments`, `benchmarking`, `reporting`, `charting` | declared |
| 7 infrastructure | `infrastructure` | filesystem adapters implemented |
| 7 infrastructure | `database` | **complete for Module 005** |
| 7 infrastructure | `data` | **complete for Module 006** |
| 7 infrastructure | `monitoring`, `mt5`, `timeseries` | declared |
| 8 extensibility | `plugins` | implemented |
| 8 extensibility | `extensions` | declared |
| 9 composition | `bootstrap` | implemented |
| 10 interfaces | `interfaces` | CLI implemented; API declared |
| 10 interfaces | `sdk` | declared |

---

## Known limitations

**The encryption seam ships no cryptography.** `NullCipher` protects nothing and
reports `encrypts = False`; an encrypted value is refused while it is installed.
Key management and algorithm choice are deployment properties, and bundling a
primitive would bind every future deployment to it. See
[`aqrp/config/encryption.py`](../src/aqrp/config/encryption.py).

**Dynamic reload is manual, not watched.** `ConfigManager.reload` must be
called. A file watcher that swapped configuration mid-run would change a study's
parameters halfway through, which produces a number describing nothing.

**No configuration migrations exist yet.** `CONFIG_SCHEMA_VERSION` is 1 and
`aqrp.config.versioning.MIGRATIONS` is empty. The machinery is in place and
tested so that the first schema change is a two-line addition rather than a
design exercise under pressure. The *database* schema is at version 1 with its
initial migration applied and checksummed.

**PostgreSQL is implemented but unproven.** `PostgresDialect` generates correct
DDL, placeholders, upserts and pagination, and its output is unit-tested by
comparison against SQLite's. No live connection has been exercised, because no
driver is installed in the verification environment. `connect` fails with a
`DatabaseError` naming the package to install rather than an obscure
`ImportError`. Treat it as ready to try, not as tested.

**Payload fields cannot be queried.** Anything filtered, sorted or joined on
gets a real column; everything else lives in a JSON `payload` and is read back
whole. PostgreSQL's `JSONB` operators would support filtering it and SQLite's
would not, and a query that works on one backend and not the other is worse
than one that works on neither. See
[ADR-0008](adr/0008-hand-rolled-persistence-with-a-json-payload-column.md).

**No cross-table foreign keys.** Tables refer to each other by indexed domain
identifier. `integrity_check` sweeps for orphans and reports them instead. The
trade is deliberate — bulk-load ordering and partial archives — and is recorded
in ADR-0008 §3.

**Asynchronous logging can lose records on a hard kill.** The queue is bounded
and drops are counted and reported by `aqrp doctor`, but a `SIGKILL` discards
whatever is still queued. Off by default for that reason; production accepts the
trade.

**Memory figures are Unix-only.** `resource.getrusage` does not exist on
Windows, so `peak_memory_mib` is omitted rather than fabricated there. CPU time
and thread counts are available everywhere. Adding `psutil` would close the gap
and was rejected: a native extension to decorate a log line is a bad trade.

**One accounting model, and Module 015 kept it.** Balance is settled cash,
equity is balance plus unrealised, and margin is notional over leverage. At
`leverage = 1.0` this is a cash account, so one model covers both — but a
cash-equities account's *settled* cash does not fall when a position is opened,
and a report expecting it to will still be disappointed.
`PortfolioSnapshot.to_domain()` produces the cash-after-buying view for a
consumer that needs it.

**There is still no margin call.** An account reaching zero equity is recorded,
warned about, and allowed to continue so the rest of the series stays visible.
Module 015 *reports* a maintenance deficit (`MarginReport.is_deficient`) and
halts new risk past a drawdown or daily-loss threshold, but it liquidates
nothing: forced liquidation is a venue's decision and a strategy's response, and
a risk engine that closed positions on a flag would be trading.

**Stop-based portfolio limits cannot be enforced inside a run.** `RiskContext`
carries no stop loss, so `PortfolioRiskControl` refuses to be constructed with
`max_order_risk` or `max_portfolio_risk` configured, rather than passing every
order through a limit it cannot measure. Both are fully enforceable on the
standalone path. See
[PORTFOLIO_RISK.md §20](PORTFOLIO_RISK.md#20-known-limitations).

**Marking a very large book is expensive.** A portfolio snapshot builds an
immutable record per position, including the domain-model conversion; at 10,000
open positions that is about 0.21 s per mark. It is linear and measured, and
`PortfolioEngine.equity` is the cheap path for a caller that only needs the
number.

**No financing, borrow cost, dividend accrual or roll financing.** Module 014
names these as unmodelled and Module 015 can express them as `CashEvent` values,
but neither has a hook that fires on a bar where nothing trades. The gap is
unchanged and now has two modules pointing at it.

**The engine's own execution model still models no latency, no queue position
and no venue rejection.** `ImmediateExecutionModel` fills whatever the bar's
range allows, in full, with no delay. That is unchanged and deliberate: Module
014's `ReferenceExecutionModel` supplies latency, liquidity constraints and
venue refusals, and reproduces the Module 013 model exactly under its defaults.
Queue position remains unmodelled anywhere — a bar carries no book.

**A liquidity cap is per order, not a shared per-bar budget.** Two orders on the
same bar may each take the full participation cap, so a run with many
simultaneous orders in one instrument fills more than a single book would have
allowed. Keeping every cost model a pure function of order, bar and instrument
is Module 014's completion criterion and what makes re-costing possible; a
shared budget would make a fill depend on which other orders happened to exist.
The error is in the optimistic direction and is stated in
[EXECUTION.md](EXECUTION.md) §15.

**The engine's in-run cost view is three buckets, not five.** Module 014's fees
ride the commission channel and its market impact rides the slippage channel, so
`result.costs()` shows `commission` including fees and `slippage` including
impact. `recost` recovers the exact five-way split, and an integration test
asserts the two reconcile. Adding a fourth bucket would change Module 013's
asserted accounting identities to carry information already recoverable
([ADR-0019](adr/0019-module-014-extends-two-module-013-seams.md)).

**No per-bar cost accrual.** Overnight financing, borrow cost on a short,
dividend adjustments and futures roll financing accrue on bars where nothing
trades, and the engine has no hook that fires there. They are named in
`aqrp.execution.fees.UNAVAILABLE`, appear in every fee schedule's fingerprint,
and belong to Module 015.

**Sub-bar latency does not exist.** A bar series contains no path inside its
interval, so `LatencyModel` returns whole bars and a sub-bar delay costs one
whole bar, rounded up. On a daily series that is a day. A study needing
realistic latency needs intraday data, not a finer model.

**A market-impact coefficient is not shipped.** `LinearImpact` and
`SquareRootImpact` have no default `coefficient`. The functional forms are
published; the constants are venue-, instrument- and period-specific and must be
estimated from execution records the platform does not have.

**A protective stop does not go through the execution model.** Module 013
evaluates stops, targets and trailing stops in its own exit step, so Module
014's `GapPolicy` governs stop *orders* and not protective *levels*, which
always use the engine's conservative reading.

**A stop-limit order is tested against one bar.** The stop must trigger and the
limit must be touched within the same bar. With no path inside a bar there is no
way to know whether the limit was reachable *after* the trigger, and assuming it
was is the optimistic reading.

**There is no `aqrp backtest` command.** Every other completed module ships CLI
commands; this one cannot, because a backtest needs a strategy and a strategy is
a Python object rather than a string. It arrives with Module 016.

**One domain model remains a specification rather than an implementation.**
`Strategy` describes; it does not compute. Its executable protocol arrives with
Module 016 — and the *engine's* strategy protocol, which is a different type with
a different job, is declared in `aqrp.engine.protocols`
([ADR-0018](adr/0018-the-engine-declares-the-protocols-it-consumes.md)). `Feature` is backed by `aqrp.features.FeatureSpec` and `Indicator`
by `aqrp.indicators.BoundIndicator`, which are the executable forms; the domain
models remain the *recorded* forms a stored experiment carries.

**Lunar holidays are not computed.** `XHKG` and `XSES` ship their solar-dated
closures only; Lunar New Year, Hari Raya, Vesak Day and the rest follow calendars
the platform does not implement. Both say so in their `notes`, and
`with_extra_holidays` is the supported way to add them per year. The Tokyo
equinox holidays are astronomical and are approximated to their long-run dates.

**One trading calendar per venue, not per product.** CME's complexes differ on
Good Friday and on the holiday-eve closes; the conservative full closure is used.
A deployment where that matters registers a product-specific calendar.

**A CFD has no venue of its own.** The platform models the underlying's hours and
records that an issuer's may be narrower. Inventing a broker-specific schedule
would be a fiction the results could not be corrected for.

**No parallelism within a single resampled series.** A series cannot be split
without first deciding where its buckets fall, which is the work; parallelism is
across series. The chunked mode is the answer for one large file, and it produces
identical bars.

**Monetary values are `float` in the domain.** Prices, quantities and P&L are
floats throughout, matching `Bar` and the numeric stack. The schema follows
suit: money columns are `REAL`, and `ColumnType.DECIMAL` exists for the
settlement figures that will need it. Quantisation with `Decimal` at settlement
is Module 015's responsibility — one representation with a single conversion
point rather than two meeting in the middle of every calculation.

**Streaming is exact only for bounded-window features.** An exponential average,
a running maximum and a cumulative sum depend on every earlier bar, so a chunked
build converges to the whole-series answer geometrically rather than matching it.
The five affected definitions declare `unbounded_memory` and
`FeaturePipeline.unbounded_features` lists them; a study that needs those exactly
builds the whole series.

**A difference-adjusted history can go below zero.** That is the documented cost
of the Panama method over a long series, and it is reported as a warning rather
than refused — refusing would silently force every caller onto the ratio method.
A logarithm or a percentage return over the affected stretch is undefined.

**Corporate actions must be supplied.** The platform ships no vendor feed and no
reader for one. `ActionSchedule` is the shape; obtaining the data is a
deployment's concern, and an unsupplied action is a series with an uncorrected
step in it that nothing can detect.

**Rolls need per-contract history, not a continuous file.** A vendor's
pre-stitched continuous series cannot be re-rolled, because the individual
contracts' prices and volumes are what a roll rule reads. A deployment with only
a stitched file can adjust it but cannot change its roll.

**The filesystem stores remain the artefact path.** `DocumentStore` and
`BlobStore` hold per-run artefacts; the database holds what must be queried
*across* runs. Neither replaces the other, and Module 006 will decide which
ingested data lands where.

**`research.max_workers` is not yet acted on.** Validated, and required to be
explicit in production and to be 1 in deterministic profiles, but no parallel
executor consumes it until Module 022. `resampling.parallel_workers` is acted on
today, across series.

**Lock files are hand-maintained in `pip-compile` format.** They pin the exact
versions these modules were verified against; `pip-tools` is not installed in
the verification environment, so `make deps-compile` is untested.

---

## Environment verified against

| | |
|---|---|
| Python | 3.12.10 (CPython) |
| Platform | Windows 11 |
| pydantic | 2.13.4 |
| PyYAML | 6.0.3 |
| typer / rich | 0.27.0 / 15.0.0 |
| numpy / pandas | 2.4.6 / 3.0.5 |
| pytest | 9.1.1 |
| ruff / mypy | 0.16.1 / 2.3.0 |

CI additionally runs the suite on Linux and macOS.

---

## Entry points for the next module

Module 016 (Strategy Framework) begins from:

* `aqrp.engine.protocols.Strategy` — three required members and four optional
  hooks, checked once before a run starts rather than on the first bar. Module
  016 implements this protocol; nothing in Module 013 should be extended in its
  place ([ADR-0018](adr/0018-the-engine-declares-the-protocols-it-consumes.md));
* `aqrp.engine.context.StrategyContext` — the whole surface a rule is given, and
  the whole reason look-ahead is unexpressible. A declared-input strategy
  specification has to reduce to calls on this object;
* `aqrp.portfolio.ProposedOrder` and `PortfolioEngine.evaluate` — the standalone
  risk path, where a strategy that *does* declare its stops gets
  `max_order_risk` and `max_portfolio_risk` enforced. `PortfolioRiskControl`
  refuses to be built with either configured, because `RiskContext` carries no
  stop loss; a strategy framework that carries stops through to the portfolio is
  what closes that gap, and it should close it by declaring them rather than by
  widening `RiskContext`;
* `aqrp.portfolio.sizing` — four sizing models consuming an explicit
  `SizingRequest` that carries no history. A parameter space over a sizing
  fraction belongs to 016 and 019; the sizer itself must stay a pure function,
  which an architecture test asserts;
* `aqrp.execution.fees.UNAVAILABLE` — the four holding costs Module 014 states
  it cannot model, because each accrues on a bar where nothing trades. Module
  015 can express them as `CashEvent` values but has no hook that fires on a
  quiet bar either; a per-bar accrual hook remains the cleanest place to add
  them, and it is still unowned;
* `architecture.yaml` — set module 016's `status` to `in_progress`. `strategies`
  is forbidden to `engine`, `execution` **and** `portfolio`, and not the other
  way round: 016 imports all three, which is the declared direction.

Module 015 left no decision open. Two limitations it inherited are named rather
than closed: `RiskContext` carries no stop loss, and Module 014's four holding
costs still have no accrual hook. Both are recorded in
[PORTFOLIO_RISK.md §20](PORTFOLIO_RISK.md#20-known-limitations).

See [`ROADMAP.md`](ROADMAP.md) for its deliverables and completion criteria, and
[`DEVELOPMENT_WORKFLOW.md`](DEVELOPMENT_WORKFLOW.md#7-adding-a-module) for the
shape of starting one.
