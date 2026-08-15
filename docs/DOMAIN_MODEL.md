# Domain model

The API reference for `aqrp.domain` — every model Module 002 delivered, what it
is for, and the rules that govern all of them.

Everything here is a **value**: immutable, validated at construction,
serialisable, hashable, and versioned for storage. Nothing here knows about
files, databases, vendors or configuration.

---

## 1. The contract every model satisfies

Every model derives from `DomainModel`, which supplies:

| Capability | API | Notes |
|---|---|---|
| Validation | automatic | `_normalise` then `_validate` at construction |
| Re-validation | `validate()` | For values that bypassed construction |
| Copy | `replace(**changes)` | Re-validated; original untouched |
| Dict | `to_dict()` / `from_dict()` | Sorted, stable, JSON-ready |
| JSON | `to_json()` / `from_json()` | Byte-identical for equal models |
| Versioned storage | `to_envelope()` / `from_envelope()` | Refuses records it cannot read faithfully |
| Migration | `upgrade()` | Override when `SCHEMA_VERSION` increments |
| Schema | `json_schema()` | JSON Schema 2020-12, generated from the annotations |
| Identity | `==`, `hash()`, `fingerprint()` | Content-based |

```python
from aqrp.domain import Bar
from datetime import UTC, datetime

bar = Bar(
    timestamp=datetime(2026, 8, 3, tzinfo=UTC), open=1.0850, high=1.0875, low=1.0840, close=1.0860
)

Bar.from_dict(bar.to_dict()) == bar  # True
Bar.from_envelope(bar.to_envelope()) == bar  # True
bar.fingerprint()  # stable content digest
```

### Storage: use envelopes

`to_dict` is for transport. **`to_envelope` is for storage**, because a bare
record cannot say which code wrote it:

```json
{"model": "aqrp.domain.market_data.Bar", "version": 1, "data": {...}}
```

`from_envelope` refuses a record written by a newer schema version rather than
silently discarding a key it does not recognise, and applies any declared
migration for an older one. Incrementing `SCHEMA_VERSION` without writing an
`upgrade` migration fails loudly on the first old record read.

### Three rules when adding a model

1. **Import field types at runtime**, not under `if TYPE_CHECKING`.
   Deserialisation resolves annotations with `typing.get_type_hints`; a
   type-checking-only import fails with a `NameError` on the first stored record
   read back.
2. **Call parent hooks by name** — `Signal._validate(self)`, never
   `super()._validate()`. `@dataclass(slots=True)` rebuilds the class, so
   zero-argument `super()` raises `TypeError`.
3. **A mapping field must not be compared.** Mark it `compare=False` and carry a
   content digest beside it, or hold the data as a sorted tuple of pairs.
   Otherwise the model is unhashable, and
   `tests/unit/test_domain_models.py` will say so.

See [ADR-0007](adr/0007-frozen-dataclasses-for-domain-models.md) for why the
models are frozen dataclasses rather than pydantic.

---

## 2. Market structure

| Model | What it is |
|---|---|
| `Exchange` | A venue: timezone, session schedules, holidays |
| `Market` | An asset class on a venue, in a currency |
| `SessionSchedule` | A recurring window in venue-local time |
| `Session` | One concrete occurrence, in UTC |
| `Instrument` | Symbol plus contract specification |
| `Timeframe` | A bar interval, parsed from any spelling |

Local time becomes an instant in exactly one place — `Exchange.sessions_on` —
which is what keeps a daylight-saving transition from shifting a study's session
boundaries.

```python
nyse.sessions_on(date(2026, 8, 3))[0].opens_at  # 2026-08-03T13:30:00+00:00
nyse.is_open(datetime(2026, 8, 3, 15, tzinfo=UTC))  # True
```

`Timeframe.parse` accepts `M15`, `15m`, `15min`, `15 minutes`, `H4`, `4 hours`,
`D1`, `MN1` — all producing one comparable value, so `"1h"` and `"H1"` never
become two cache keys for one dataset.

---

## 3. Market data

| Model | What it is |
|---|---|
| `Bar` (alias `Candle`) | Price aggregated over an interval |
| `BarSeries` | An ordered, validated sequence for one instrument and timeframe |
| `Tick` | A single trade print |
| `Quote` | Best bid and offer — what an order actually meets |
| `Spread` | Crossing cost in price, points and basis points |

`Candle` **is** `Bar` — the same class under the vendor-facing name, not a
parallel type with its own invariants to keep in step.

Invariants refused at construction: naive timestamps, `low > high`, an open or
close outside the range, negative volume, a crossed quote (`ask < bid`), and a
series that is not strictly increasing in time.

`Bar.timestamp` is the bar's **opening** time throughout. A rule referencing a
bar by its close time is one off-by-one away from look-ahead bias.

---

## 4. Execution

| Model | What it is |
|---|---|
| `OrderRequest` | What the strategy asked for |
| `Order` | What the venue is working |
| `OrderResult` | What happened, with commission and slippage |
| `Position` | Current exposure |
| `Trade` | A completed round trip |

Three order models rather than one, because a recorded order stream can then be
re-costed under a different execution model without re-running the engine, and
because slippage is a *measured* difference between the requested reference
price and the achieved price rather than an assumption.

Quantity is always positive; direction is carried by `side`, so a negative
quantity can never silently invert a trade.

```python
position.unrealised_pnl(1.0860)  # routes through contract_size
trade.net_pnl  # after costs — the only figure to quote
trade.is_winner  # net, not gross
```

A protective level on the wrong side of the entry is refused: a stop above the
entry on a long position would trigger immediately and turn a strategy into a
fee generator.

---

## 5. Research inputs

| Model | What it is |
|---|---|
| `Signal` / `EntrySignal` / `ExitSignal` | What a strategy decided, and why |
| `Indicator` | An indicator **specification** |
| `Feature` | A model input or label specification |
| `FeatureVector` | Feature values at one instant |
| `StrategyRule` | One condition and the signal it emits |
| `Strategy` | A complete, concrete rule specification |
| `StrategyTemplate` | The parameterised family a search explores |

**These are specifications, not executable objects.** The protocols that compute
an indicator or run a strategy arrive with Modules 008 and 013. Keeping the
description separate is what lets a recorded experiment state exactly which rule
produced it and rebuild that rule without the original code object.

Two properties make look-ahead checkable rather than reviewable:

```python
signal.is_same_bar_executable  # False unless the rule read the open
feature.is_leak_free  # False for anything with lookahead_periods > 0
```

`Feature` refuses `lookahead_periods > 0` unless `is_label=True`, and `Strategy`
refuses to assemble with a leaking input feature — so a leak cannot survive into
something an optimiser evaluates.

`Strategy.identifier` is content-derived and **excludes the name**: renaming a
strategy does not make it a different rule, and an optimiser must recognise the
duplicate.

---

## 6. Research outputs

| Model | What it is |
|---|---|
| `Experiment` | A research question, with a mandatory hypothesis |
| `ExperimentResult` | One run's outcome plus its reproducibility envelope |
| `OptimizationJob` / `OptimizationResult` | A search and what it found |
| `Checkpoint` | A resumable point in a long run |
| `ValidationResult` | One gate's verdict, with its evidence |
| `WalkForwardResult` | Out-of-sample performance across folds |
| `MonteCarloResult` | Position in a simulated null distribution |
| `BootstrapResult` | A confidence interval around a statistic |

`Experiment.hypothesis` is mandatory: an experiment without one cannot be
falsified, and a search without one is data dredging with extra steps.

`ExperimentResult.is_reproducible` is false unless both the configuration
fingerprint and the code version are recorded. A result failing it is treated as
unusable rather than as evidence.

`WalkForwardResult.efficiency` — out-of-sample return over in-sample return — is
the platform's headline overfitting signal. `is_leak_controlled` is false unless
the split both purged overlapping observations and applied an embargo.

`BootstrapResult.excludes_zero` is the honest statement of significance: an
interval containing zero means the statistic is not distinguishable from no
effect, whatever the point estimate says.

---

## 7. Measurement and knowledge

| Model | What it is |
|---|---|
| `PerformanceMetrics` | Headline performance, net of costs |
| `RiskMetrics` | Tail measures, drawdown, leverage, graded `level` |
| `TradeStatistics` | Distribution over completed trades |
| `Portfolio` | Holdings and value at an instant |
| `Dataset` / `DataQuality` | What data was read, and what was wrong with it |
| `ResearchSession` | A bounded stretch of work with a budget |
| `KnowledgeRecord` | A durable claim with its evidence |
| `FailureRecord` | Something that did not work, and why |
| `Report` / `ReportSection` / `Chart` | Generated artefacts, with provenance |

`PerformanceMetrics.periods_per_year` travels with the numbers, and
`is_comparable_with` refuses to compare two metric sets that disagree on the
annualisation convention or the currency — the most common way two strategies
are ranked wrongly.

`Portfolio.check_identity` verifies cash-plus-exposure against an independently
computed equity, so an accounting drift surfaces at the snapshot that first
exhibits it.

`FailureRecord` exists because negative results are the majority of what a
research programme learns. `is_dead_end` distinguishes "this idea is dead" from
"this implementation was wrong" — very different instructions to the next
researcher.

`Report.has_provenance` and `Chart.is_deterministic` are false without the run
id, configuration fingerprint and data fingerprint. An artefact failing them may
be read; it may not be cited.

---

## 8. Enumerations

Closed vocabularies, all `StrEnum` so they serialise as readable values.

**Market** — `AssetClass`, `SessionType`, `MarketRegime`, `TrendDirection`
**Execution** — `Side` (alias `OrderSide`), `OrderType`, `TimeInForce`,
`OrderStatus`, `PositionStatus`, `ExitReason`
**Research** — `SignalType`, `StrategyType`, `OptimizationMethod`,
`ValidationStatus`, `ExperimentStatus`, `RiskLevel`, `PriceField`
**Presentation** — `ReportFormat`, `ChartType`

Several carry behaviour that exists to be written once rather than branched on
at every call site:

```python
Side.BUY.sign  # +1 — position arithmetic
Side.BUY.opposite  # the side that closes it
RiskLevel.HIGH.rank  # 3 — StrEnum sorts lexically, which is wrong
SignalType.ENTRY_LONG.side  # Side.BUY
ExitReason.MARGIN_CALL.is_strategy_driven  # False
ValidationStatus.NOT_RUN.is_acceptable  # False — never treated as a pass
PriceField.CLOSE.is_known_only_at_close  # True — the look-ahead check
AssetClass.CRYPTO.trades_continuously  # True — no session boundary
```

`MarketRegime.UNKNOWN` is the default. Never assume `TRENDING`.
