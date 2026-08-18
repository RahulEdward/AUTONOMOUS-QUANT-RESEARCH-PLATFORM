# Backtesting

Module 013 — `aqrp.engine`. **Complete.**

The event-driven replay loop. It executes exactly the one strategy and the one
configuration it is handed, and returns an accurate, reproducible, auditable
result.

```python
from aqrp.engine import BacktestRequest, CostModel, TradingSpec, run_backtest


class Crossover:
    strategy_id = "sma_crossover"
    version = "1.0.0"

    def on_bar(self, context):
        fast = context.indicators()["indicator_sma_10"]
        slow = context.indicators()["indicator_sma_30"]
        if not fast.is_finite or not slow.is_finite:
            return
        if fast.value > slow.value and not context.is_long():
            context.buy()
        elif fast.value < slow.value and context.is_long():
            context.close()


result = run_backtest(
    BacktestRequest(
        data={"EURUSD": bars},
        strategy=Crossover(),
        specs={"EURUSD": TradingSpec.forex("EURUSD")},
        indicators=(("sma", {"period": 10}), ("sma", {"period": 30})),
        costs=CostModel.retail_forex(),
    )
)

print("\n".join(result.lines()))
result.manifest.fingerprint()  # what produced those numbers
```

---

## 1. What Module 013 is

**A trustworthy backtesting infrastructure layer.** It is the instrument every
later module takes its numbers from, and an instrument is trusted for what it
*cannot* do as much as for what it can.

## 2. What Module 013 is not

The engine does not, and may not:

| | |
|---|---|
| discover strategies | generate strategies |
| optimise strategies | search strategy combinations |
| perform parameter optimisation | perform AI/ML strategy discovery |
| rank thousands or millions of strategies | mutate strategies |
| evolve strategies | perform genetic programming |
| perform hyperparameter optimisation | perform walk-forward optimisation |
| perform Monte Carlo strategy selection | select the "best" strategy |
| automatically modify strategy rules | |

Every one of those is real, planned work belonging to Modules 016 and 019–026,
which sit **above** the engine and call into it.

## 3. Where the engine sits

```
                    strategy generation
                            │
                  future research modules          ← Modules 016, 018-025
                            │
                    ONE EXPLICIT STRATEGY
                            │
                            ▼
              ┌──────────────────────────────┐
              │  MODULE 013 BACKTEST ENGINE  │     ← executes; never chooses
              └──────────────────────────────┘
                            │
                    DETERMINISTIC RESULT
                            │
                            ▼
            future validation / research modules
```

If the engine itself searched, every result it produced would carry an
unrecorded selection step, and selection bias introduced by a search nobody
wrote down cannot be corrected afterwards. Recorded in
[ADR-0017](adr/0017-the-backtest-engine-evaluates-and-does-not-search.md); how
it is enforced is [§10](#10-how-the-boundary-is-enforced).

---

## 4. The loop

One bar at a time, in a fixed order that is the whole of the engine's semantics.

| | Step | What happens |
|---|---|---|
| 1 | **Advance** | The cursor moves; the `SimulationClock` ticks to this bar's opening instant. Everything that asks for "now" sees the bar being processed. |
| 2 | **Expire** | Orders whose time in force has run out are cancelled before they can be matched. |
| 3 | **Match** | Working orders are matched against this bar. They were submitted earlier, so filling them inside this one is legitimate. |
| 4 | **Protect** | Stops, targets and trailing stops are evaluated against this bar's range. |
| 5 | **Observe** | Trailing stops take this bar's extreme, *after* the exits were tested against them. |
| 6 | **Mark** | The account is marked at this bar's close and the accounting identities are checked. |
| 7 | **Decide** | The strategy is called. It has now seen this bar's close. |
| 8 | **Queue** | Its intents are sized, risk-checked and submitted — or recorded as rejections. |

The ordering is not adjustable. Every alternative that has been proposed —
strategy before fills, trailing before exits, marking before protective exits —
moves the result in the same direction, and it is not the conservative one.

## 5. What a strategy sees

`StrategyContext` is the whole of a strategy's world. It holds no reference to
the order book, the position book or the account: it appends *intents*, the
engine drains them, and sizing and the risk controls decide what becomes an
order. A strategy therefore cannot bypass a risk limit, fill its own order or
alter a position's cost basis — not because it is asked not to, but because it
is handed nothing that would let it.

```python
context.market.close.value  # this bar's close
context.market.close[-1]  # the previous bar's
context.market.close.window(20)  # the last twenty, as a NumPy view
context.indicators()["indicator_rsi_14"].value
context.account.equity  # marked at this bar's close
context.position()  # an immutable record, or None

context.buy(quantity=1.0, stop_loss=..., take_profit=..., trailing=...)
context.close(fraction=0.5)
context.set_stop(price)
context.warn("something a reader of the result should know")
```

**Offsets are relative and non-positive.** `view[0]` is now, `view[-1]` is the
previous bar. There is no spelling for "the next bar": a positive offset raises
`LookaheadError` naming the offset and the bar the loop had reached.

---

## 6. The guarantees

### The no-optimisation guarantee

A `BacktestRequest` carries **one** strategy and **one** configuration, and the
engine executes exactly what it receives. It never silently changes a parameter,
an entry or exit rule, a stop, a target, position sizing, an execution
assumption, or the set of trades. Any parameter change arrives as a **new**
request producing a separately identifiable backtest.

### The determinism guarantee

For the same dataset and dataset hash, strategy version, configuration,
execution model, cost model, seed and engine version, the engine produces the
same result to within 1e-9. The only stochastic component it ships,
`RandomSlippage`, derives every draw from the recorded root seed and the fill's
sequence number, and nothing in the package touches the global random state.

**A profitable result and an unprofitable result are executed identically.**
There is no code path that exists because an outcome was bad and none that runs
only when it was good.

### The look-ahead guarantee

Two mechanisms, because either alone is insufficient.

**Structural.** Everything a strategy reads arrives through `SeriesView`, which
refuses a positive offset. This catches every leak written by accident.

**The truncation invariant.** A run over the whole series and a run over a
prefix of it must agree at every instant they share. This catches the leak the
API cannot: a rule that normalises against a statistic of the whole file reads
nothing after the current bar and still depends on every bar in it.

The second is only worth having if it can fail, so the suite includes a control
that *must* fail it — `WholeSeriesNormaliser`, which compares each close against
the mean of the whole series — and asserts that it does.

### The accounting guarantee

Checked on every mark, not at the end:

* `equity == balance + unrealised`
* `free_margin == equity - used_margin`
* `balance == initial + realised - commission`

A drift raises `AccountingError` at the event that first exhibits it. Before a
result is returned, the fills' cost totals are reconciled against the account's
— two figures accumulated independently, one per leg and one per charge, so
their agreement is evidence rather than tautology.

---

## 7. The decisions that change results

Each of these is somewhere a backtester can quietly flatter a strategy. Each is
a named policy, recorded in the run's manifest, and each default is the
conservative one.

### Intrabar ambiguity

An OHLC bar records four prices and no path. When a stop and a target both lie
inside `[low, high]`, the bar is consistent with either having been hit first,
and those produce opposite trades.

| `IntrabarPolicy` | Behaviour |
|---|---|
| `WORST_CASE` | **Default.** Assume the stop was hit first. A result under this policy is a lower bound. |
| `BEST_CASE` | Assume the target. Offered so a study can *measure* the size of the ambiguity by running both. |
| `BAR_DIRECTION` | On an up bar assume `open → low → high → close`; on a down bar the reverse. A heuristic, and labelled one. |
| `REJECT` | Refuse the bar and abort, raising `IntrabarAmbiguityError`. |

This is the single largest source of falsely profitable backtests: a resolution
that silently prefers the target turns every ambiguous bar into a win, and
ambiguous bars are common on any timeframe worth trading.

### Same-bar execution

**Default: `FillTiming.NEXT_BAR_OPEN`.** The strategy is called after a bar has
completed, so it has seen that bar's close. An order it issues becomes live on
the *next* bar, and a market order fills at that bar's open.

`SAME_BAR_CLOSE` fills at the close of the bar the strategy just read. It is
legitimate for a market-on-close order genuinely routed before the auction and
look-ahead for anything else; a run that uses it says so in `result.warnings`.

### Gaps

A gap fills where the market was, not where the order wished it were.

* A bar that **opens beyond a stop** fills at the open — the stop became a
  market order there, usually much worse than the level. An engine that filled
  every triggered stop exactly at its price has silently removed gap risk.
* A bar that **opens beyond a limit** fills at the open too, which is *better*
  than the level: a limit order is a promise about the worst price.

Written once, in `touch_price`, so every stop, limit, protective stop and target
in the engine behaves the same way.

### Trailing stops

A trail ratchets in the favourable direction only, never loosens a fixed stop,
and takes a bar's extreme **after** the exits have been tested against it. A
trail that moved to this bar's high and was then tested against this bar's low
would be reading a path the bar does not contain — always favourably.

### End of data

**Default: `EndOfDataPolicy.CLOSE`.** Open positions close at the final bar's
close with `ExitReason.BACKTEST_END`, marked *forced* so a study can exclude
them: a position closed because the file ended is not a strategy decision, and
counting it as one flatters a rule that holds its losers. `LEAVE_OPEN` reports
them instead, and the trade statistics then describe closed round trips only.

### Where indicator values come from

| `IndicatorMode` | Safe because | Cost |
|---|---|---|
| `PRECOMPUTED` (default) | The whole series is built once and read through the cursor, which refuses an index past the current bar. | The vectorised path, once. |
| `STREAMED` | At bar *i* the value was produced from a bounded buffer containing only bars ≤ *i*, and every later slot is still `nan`. | ~11× slower. |

Both are safe; they answer different objections, and the run records which it
used. `STREAMED` is what to reach for when a *custom* indicator's causality is
the thing in question — the shipped ones already pass Module 011's truncation
sweep. Convergent and anchored indicators do not reproduce their whole-series
values exactly under `STREAMED`, and the result warns when one is used.

---

## 8. Costs, sizing and risk

Three cost components rather than one number, because a strategy killed by the
spread and one killed by commission need different fixes:

* **Spread** — `NoSpread`, `FixedSpread`, `RelativeSpread`
* **Slippage** — `NoSlippage`, `FixedSlippage`, `TickSlippage`,
  `PercentageSlippage`, `RandomSlippage`
* **Commission** — `NoCommission`, `FixedCommission`, `PerUnitCommission`,
  `PercentageCommission`

Every model returns a magnitude and the engine applies it against the direction
of the trade. There is no configuration under which a cost model improves a
fill. A cost large enough to push a price to zero refuses the fill rather than
producing a negative one. A run with no costs at all warns that its result is an
upper bound rather than an estimate.

Sizing (`FixedQuantitySizer`, `SuggestedSizer`, `FixedFractionSizer`,
`RiskPerTradeSizer`) and risk (`MarginCheck`, `MaxPositionSize`,
`MaxOpenPositions`, `MaxLeverageLimit`, `MaxDrawdownLimit`) are applied by the
engine between the strategy and the book. Working orders reserve margin and
count toward the position limit, so a strategy cannot open five positions in one
bar past a limit of one.

**A size the strategy stated explicitly wins over the sizer.** A rule that says
"two contracts" means two; the sizer decides only when the rule proposes
nothing. A refusal at any stage is recorded as a rejected order rather than
dropped — a strategy whose orders never survive must look different in the
result from one that never signals.

### What is here, and what is Module 014's

These are the *reference* implementations. A protocol with no implementation
cannot be tested and an engine with no cost model cannot run. Module 014 owns
the catalogue a real study wants — latency, partial fills driven by traded
volume, venue rejections, market impact, fees — and implements these same
protocols. **It has shipped**: see [EXECUTION.md](EXECUTION.md). Nothing here
should be extended in its place.

One seam here did change for it, additively and without breaking anything:
`CommissionModel.commission` gained optional `symbol` and `side` arguments,
forwarded by `CostModel.charge` only to a model whose signature declares them.
A per-instrument schedule and a regulatory fee levied on sales alone are not
expressible without them, and the spread and slippage protocols already received
both. Every model in this package is called exactly as it was, asserted by test.
See [ADR-0019](adr/0019-module-014-extends-two-module-013-seams.md).

Queue position remains unmodelled here and in Module 014: a bar carries no book.

---

## 9. What a result carries

```python
result.summary()  # the figures a reader wants first
result.lines()  # the same, rendered
result.equity  # columnar: timestamps, equity, balance, drawdown, exposure
result.orders  # every order, including the refused ones
result.fills  # every leg, with its costs broken out
result.trades  # every completed round trip, with its exit reason
result.metrics  # PerformanceMetrics, net of costs
result.trade_statistics  # TradeStatistics, net of costs
result.open_positions  # what was still held
result.warnings  # what the engine had to assume
result.manifest  # what identifies the run
```

**The warnings are not decoration.** They are where the engine says that no
transaction costs were modelled, that an instrument's contract size was
defaulted, that same-bar fills were permitted, that the account went insolvent
at bar 4,812. A headline return read without them is a number without its units.

There is no gross-of-costs return, no figure that excludes losing trades, and no
summary that omits the rejected orders.

### Reproducibility metadata

`RunManifest` is built **before** the first bar — a manifest assembled at the end
could record what the run turned out to use rather than what it was asked to
use, and the difference between those is the class of bug it exists to catch. It
hashes the dataset over its actual bytes rather than over a filename, because
two files with the same name are routinely different.

`result.fingerprint` is one identifier for the whole specification. Two results
with the same fingerprint must be identical; two with different fingerprints are
different backtests, whatever their headline numbers suggest. The interpreter
and NumPy versions are recorded but deliberately excluded from the fingerprint,
so upgrading a machine does not break every comparison across the upgrade.

---

## 10. How the boundary is enforced

Not by convention. `architecture.yaml` declares it and the architecture checker
enforces it:

```yaml
boundaries:
  - name: the-backtest-engine-evaluates-and-does-not-search
    module: 13
    packages: [engine]
    must_not_import:
      [strategies, optimization, validation, ml, experiments, research, knowledge, memory, agents]
    forbid_later_modules: true
```

**The named denylist** forbids every package that searches, ranks, selects or
learns. **`forbid_later_modules`** forbids every package owned by a module
numbered above 013 — which, because the ordinals are a topological order of the
dependency graph, means every research module that does not exist yet.

A breach is a `boundary` violation carrying the boundary's stated reason and its
ADR. It fails `python scripts/check_architecture.py`, `aqrp architecture check`,
pre-commit, CI and
[`tests/architecture/test_research_boundary.py`](../tests/architecture/test_research_boundary.py).
A `TYPE_CHECKING`-guarded import breaches it too.

The suite checks the other direction as well: that no public name in the package
contains `optimi`, `search`, `sweep`, `rank`, `evolve`, `mutate`,
`walk_forward` or their siblings; that `run_backtest` takes one request and
returns one result; that `BacktestRequest` has a `strategy` field and no
`strategies`, `parameter_grid` or `parameter_space`; and that `BacktestEngine`
has exactly one public method.

### Consequences for the design

Modules 014 and 016 are numbered after 013, so `execution` and `strategies` are
forbidden imports. The engine therefore **declares the protocols it consumes**
and never imports their implementations
([ADR-0018](adr/0018-the-engine-declares-the-protocols-it-consumes.md)). This is
the same inversion already applied to market data: the engine never reads a
file, so a backtest and a live loop differ in their adapter, not in their engine.

The boundary is not isolation — `config`, `observability`, `ports`, `data`,
`sessions`, `resampling` and `instruments` are all permitted, and a test asserts
that none of them has crept onto the forbidden list, because over-forbidding
would be its own failure. What the engine *actually* imports is narrower still:
`core`, `utils`, `domain`, `features` and `indicators`, and nothing else. It
reads **no configuration and no observability**, because everything that can
change a number is on the request — so a result's parameters can be read off its
own record rather than off the environment it ran in.

---

## 11. Verified

| Claim | How |
|---|---|
| The arithmetic is right | 23 reference tests in which every expected figure is derived by hand from the fixture's prices, in a comment |
| The identities hold | asserted on every mark, and reconciled between the ledgers and the account before a result is returned |
| Costs are conserved | the sum of every trade's costs equals the account's totals; the sum of every trade's net P&L equals the change in balance |
| No look-ahead through the API | a positive offset raises, at every entry point that returns a price |
| No look-ahead through the data | the truncation invariant, at four cut points, over equity, balance, trades and the strategy's own observations |
| The detector can fail | a whole-series normaliser is asserted to break the invariant |
| Ambiguity is resolved by policy | all four policies tested, and the gap between the optimistic and pessimistic readings measured |
| Gaps cost what they cost | a stop gapped through fills at the open; a target gapped through keeps the better price |
| Determinism | two runs of one request are identical including trade identifiers; eight kinds of change each alter the fingerprint |
| It survives what breaks engines | `nan` prices, inverted bars, duplicate timestamps, zero volume, zero range, missing bars, insolvency, impossible orders, extreme sizes, negative prices, adjustment steps, clock changes |
| It is linear | 10.2× for 10× the bars; 3.8× for 4× the orders |

### Measured performance

On an idle development workstation. Measurements, not budgets.

| Operation | Rate |
|---|---|
| Flat replay | ~30,000 bars/s |
| One position held throughout | ~26,000 bars/s |
| Trading (5,000 trades over 100,000 bars) | ~18,000 bars/s |
| With two precomputed indicators | ~25,000 bars/s |
| Trade processing (a trade on every bar) | ~3,100 trades/s |
| One million bars | 34.7 s |
| Five million bars | 183.7 s, 191 MiB of equity columns |
| Equity curve | 40 bytes/bar |
| Streamed vs precomputed indicators | 11× slower |

---

## 12. Completion checklist

Verified before Module 013 was declared complete.

- [x] **No strategy generation** — enforced by the import boundary and by the
      public-surface tests; nothing in the package constructs a strategy.
- [x] **No strategy optimisation** — `BacktestRequest` has one `strategy` field
      and no parameter space; asserted.
- [x] **No parameter search** — the engine has one public method, which takes
      one request; asserted.
- [x] **No AI/ML discovery** — `ml` is a forbidden import, enforced.
- [x] **No strategy mutation** — the request is a frozen dataclass and the
      engine holds it without replacing any field.
- [x] **No strategy ranking** — one result per call; nothing compares two.
- [x] **No hidden parameter changes** — every policy is on the request and in
      the manifest; the fingerprint changes when any of them does, asserted for
      eight of them.
- [x] **No hidden execution changes** — the fill rules are in one execution
      model with one fingerprint, and the intrabar and timing policies are
      recorded on the result.
- [x] **One explicit strategy/configuration per backtest** — the type makes the
      alternative unexpressible.
- [x] **Deterministic execution** — two runs of one request produce identical
      equity curves and identical trade identifiers; the seeded slippage model
      is reproducible from the seed.
- [x] **Reproducible results** — the manifest is built before the first bar,
      hashes the dataset by its bytes, and names the fields two runs differ in.
- [x] **Future research modules can call the engine** — the API is one call
      returning one result; N strategies are N calls owned by the caller.
- [x] **Module 013 remains independent of future research/search modules** —
      machine-checked on every commit, in both directions.

## 13. Known limitations

**One accounting model.** Balance is settled cash, equity is balance plus
unrealised, margin is notional over leverage. At `leverage = 1.0` this is a cash
account, so the one model covers both — but a cash-equities account's *settled*
cash does not fall when a position is opened here, and a report that expected it
to should read Module 015's `PortfolioSnapshot.to_domain()`, which produces the
cash-after-buying view.

**No margin call.** An account that reaches zero equity is recorded, warned
about, and allowed to continue so the rest of the series stays visible. Forced
liquidation on a margin threshold is a policy and belongs to Module 015 - which
*reports* a maintenance deficit and halts new risk past a drawdown or daily-loss
threshold, and still liquidates nothing.

**No partial fills by liquidity, latency or venue rejection *here*.**
`ImmediateExecutionModel` fills whatever the bar's range allows, in full, with
no delay. `max_participation` is a crude cap and is crude on purpose. The real
models are Module 014's `ReferenceExecutionModel`, which reproduces this one
exactly under its defaults and adds liquidity constraints, latency in whole
bars, venue refusals and a remainder policy per time in force. A capped market
order's remainder rests forever under *this* model, which is the one behavioural
difference between the two and is unreachable without a liquidity cap.

**A protective exit closes the whole position.** Scaling out of a bracket is
done by the strategy, through `context.close(fraction=...)`.

**A day order's day is the UTC calendar day.** A venue's trading day is a
session concept and Module 008 owns it; adopting one here would make a day
order's lifetime depend on which calendar a caller happened to attach. A study
trading a venue whose day does not align with UTC should use
`TimeInForce.GTC` and cancel explicitly.

**Stop-limit orders are tested against one bar.** The stop must trigger and the
limit must be touched, both within the same bar. With no path inside the bar
there is no way to know whether the limit was reachable *after* the trigger, and
assuming it was is the optimistic reading.

**No CLI command.** Every other completed module ships one; this one cannot. A
backtest needs a strategy, and a strategy is a Python object rather than a
string — expressing one on a command line is Module 016's problem, and
`aqrp backtest` arrives with it.

**Features have no streamed mode.** Module 011's incremental path is a chunked
build rather than a bar-at-a-time one, so there is nothing to offer that would
be exact. A study needing a bar-at-a-time feature expresses it as an indicator,
which has one.

---

## 14. Status

| | |
|---|---|
| Package | `aqrp.engine`, 21 files |
| Boundary | declared, enforced, 0 violations |
| Decision records | [ADR-0017](adr/0017-the-backtest-engine-evaluates-and-does-not-search.md), [ADR-0018](adr/0018-the-engine-declares-the-protocols-it-consumes.md) |
| Next module | 016 — Strategy Framework |
| Built on it since | 014 — [Execution & Transaction Cost Models](EXECUTION.md), 015 — [Portfolio & Risk](PORTFOLIO_RISK.md) |

See [`ROADMAP.md`](ROADMAP.md) for what comes next, and
[`PROJECT_STATUS.md`](PROJECT_STATUS.md) for the current gate results.
