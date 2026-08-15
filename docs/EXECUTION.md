# Execution and transaction costs

**Module 014.** The distance between deciding to trade and having traded.

A backtest answers two questions at once — *what would this rule have decided?*
and *what would those decisions have cost?* — and they have different lifetimes.
The decisions are a property of the rule and the data. The costs are a property
of a broker, a venue and a year. This module owns the second, and keeps it
separable from the first.

```
SIGNAL / ORDER INTENT
        ↓
REFERENCE MARKET PRICE      what the order's own terms implied
        ↓
EXECUTION MODEL             liquidity · latency · time in force · gaps
        ↓
FILL                        quantity, and the price the terms met
        ↓
TRANSACTION COSTS           spread · slippage · impact · commission · fees
        ↓
REALIZED ACCOUNTING
```

---

## 1. What Module 014 is

A catalogue of execution and cost models that satisfy Module 013's protocols,
plus the machinery to re-price a recorded run under a different one.

* **Spread** — per instrument, per time of day, from recorded quotes
* **Slippage** — volatility-aware, volume-aware, seeded stochastic
* **Market impact** — a baseline, a linear law and the square-root law
* **Commission** — per symbol, tiered, floored
* **Fees** — exchange, regulatory, clearing, broker, named and categorised
* **Liquidity** — participation caps, per-bar caps, thresholds, minimum volume
* **Latency** — zero, fixed, and a duration quantised to whole bars
* **Time in force** — what happens to an unfilled remainder
* **Re-costing** — one order stream, many cost models

## 2. What Module 014 is not

It models execution. **It does not decide what to trade.** No strategy
generation, mutation, ranking or selection; no parameter search; no
walk-forward; no Monte Carlo discovery; no research orchestration. Declared in
`architecture.yaml` under `boundaries:`, enforced as a `boundary` violation by
the architecture checker, and tested from both sides in
`tests/architecture/test_execution_boundary.py`.

It also holds **no portfolio state**. Every model is a pure function of order,
bar and instrument, which is the module's completion criterion and the property
that makes re-costing possible at all.

## 3. Where it sits

```
Module 016 strategies  ─────┐
Module 015 portfolio   ─────┤
                            ├──▶  MODULE 014 EXECUTION  ──implements──▶  aqrp.engine.protocols
                            │              │
                            └──────────────┴──────────▶  MODULE 013 BACKTEST ENGINE
```

Module 014 imports `aqrp.engine`. The reverse is forbidden and machine-checked.
It satisfies Module 013's `ExecutionModel`, `SpreadModel`, `SlippageModel` and
`CommissionModel` structurally, and declares four protocols of its own —
`FeeModel`, `MarketImpactModel`, `LiquidityModel`, `LatencyModel` — because
nothing below it declares them ([ADR-0018](adr/0018-the-engine-declares-the-protocols-it-consumes.md)).

## 4. Composition

Nothing here is a monolith. Each component has one responsibility, and swapping
one provably leaves the others unchanged.

```python
from aqrp.engine import run_backtest
from aqrp.engine.costs import FixedSpread, FixedSlippage, PerUnitCommission
from aqrp.execution import (
    ExecutionProfile,
    FeeKind,
    FeeSchedule,
    LinearImpact,
    ParticipationLimit,
    PerUnitFee,
    ReferenceExecutionModel,
    TransactionCostModel,
)

profile = ExecutionProfile(
    execution=ReferenceExecutionModel(
        liquidity=ParticipationLimit(maximum_participation=0.05),
    ),
    costs=TransactionCostModel(
        spread=FixedSpread(points=0.0002),
        slippage=FixedSlippage(points=0.0001),
        impact=LinearImpact(coefficient=0.3),
        commission=PerUnitCommission(amount=3.50),
        fees=FeeSchedule((PerUnitFee(kind=FeeKind.EXCHANGE, name="exchange", amount=1.20),)),
    ),
)

result = run_backtest(profile.apply(request))
```

`ExecutionProfile.apply` returns a **new** request. The engine still receives one
strategy and one configuration.

**No populated presets ship.** There is `ExecutionProfile.frictionless()` and
nothing else — no `retail_equity()`, no `us_futures()`. Those rates differ by
broker, by account and by year, and a shipped constant would carry the authority
of a measurement while being a guess.

## 5. The price path

| Stage | Value | Set by |
|---|---|---|
| Reference price | what the order's terms implied | execution model |
| Executable price | reference ± half spread | spread model |
| Fill price | executable ± slippage ± impact | slippage + impact models |
| Charges | commission + fees | commission model + fee schedule |

Every model returns a **non-negative magnitude** and the engine applies it
against the direction of the trade: a buy is filled higher, a sell lower. There
is no configuration under which a cost model improves a fill. Composites check
their components rather than trusting them, so a third-party model returning a
credit is refused rather than quietly paying the strategy.

**Why not a zero-mean slippage draw?** It looks more realistic and is not. The
favourable half of a symmetric draw is *price improvement*, which retail order
flow does not systematically receive; modelling it turns the cost of trading
into a coin flip with zero expectation, and a strategy that trades often enough
is then free.

## 6. Cost breakdown

Nine figures per fill, none of them netted:

```python
breakdown = costs.breakdown(reference_price=100.0, quantity=10.0, side=Side.BUY, spec=spec)

breakdown.reference_price      breakdown.spread_cost
breakdown.executable_price     breakdown.slippage_cost
breakdown.fill_price           breakdown.impact_cost
breakdown.gross_price_impact   breakdown.commission
breakdown.total_cost           breakdown.fees          # named and categorised
breakdown.net_execution_value
```

`gross_price_impact` is computed from the two *prices*, and `price_cost` from
the three *components*. The two must agree, and a test asserts it: a component
applied with the wrong sign is the one class of cost bug that produces plausible
numbers, and this is what catches it.

`net_execution_value` is the signed cash the fill moved — negative for a buy,
positive for a sell, net of every charge. The one figure that reconciles
directly against a broker's statement line.

### The three-bucket seam

Module 013's engine carries three cost buckets (commission, spread, slippage)
and asserts its accounting identities against them on every bar. Module 014 has
five components, so two of them ride existing channels:

* **market impact** is a price effect → joins slippage via `CompositeSlippage`
* **fees** are a charge → join commission via `ChargeSchedule`

Nothing is lost. Both composites are pure functions of the fill, so
`TransactionCostModel.breakdown` reconstructs all five exactly, and an
integration test asserts that the engine's three buckets equal the breakdown's
five over a whole run. The decision, and the alternative that was rejected, are
in [ADR-0019](adr/0019-module-014-extends-two-module-013-seams.md).

**What this costs you:** reading `result.costs()` mid-run shows `commission`
including fees and `slippage` including impact. The five-way split needs one
call to `recost`.

## 7. Partial fills and time in force

The decision `PROJECT_STATUS.md` left open. **An unfilled remainder follows the
order's time in force, keeps its original terms, and is never re-priced.**

| TIF | Remainder | Enforced by |
|---|---|---|
| `GTC` | rests, unchanged, until filled or cancelled | `TimeInForceRules` |
| `DAY` | rests until the end of the UTC calendar day | Module 013's expiry sweep |
| `IOC` | cancelled on the bar it failed to fill on | `TimeInForceRules` |
| `FOK` | never partially fills at all | `TimeInForceRules` |

Three properties, each of which a plausible alternative gets wrong:

**The remainder is not re-priced.** A limit at 100 that filled half stays a
limit at 100. Re-pricing is a decision the strategy did not make, and an
execution layer that made it would be testing a different rule with nothing in
the result to say so.

**The remainder keeps its place.** It retains its submission sequence, so two
orders that could both fill on a bar fill in the same order on every replay.

**A cancelled remainder can never fill.** Module 013 expires an IOC one bar
after activation, which is sufficient under the default fill timing and *not*
under `SAME_BAR_CLOSE`, where the engine matches twice at the same index. So the
rule is enforced a second time in `ReferenceExecutionModel.match`, which refuses
any already-partly-filled order under a `CANCEL` policy. Both paths are tested.

**Fill-or-kill is all-or-none**, which Module 013 alone does not give: it expires
an unfilled FOK after a bar but does not prevent a partial fill first.

A partial fill records order id, fill id, timestamp, quantity requested, filled
and remaining, reference price, execution price, spread, slippage, impact,
commission, fees and the execution reason. `RecordedFill` carries the decisions;
`CostBreakdown` carries the economics. See
[ADR-0020](adr/0020-a-partially-filled-remainder-follows-its-time-in-force.md).

**The reduce-only revalidation is preserved.** Module 013 re-checks a
reduce-only order at fill time, so a stale protective order cannot open an
opposite position after its position has already closed. Module 014 does not
touch it and cannot: its execution model never sees the position book. Asserted
structurally.

## 8. Gaps

A gap fills where the market was, not where the order wished it were.

* A bar that **opens beyond a stop** fills at the open — worse than the level,
  often much worse. `GapPolicy.OPEN`, the default.
* A bar that **opens beyond a limit** fills at the open too, which is *better*
  than the level: a limit is a promise about the worst price. Arithmetic rather
  than policy, and not configurable.

`GapPolicy.LEVEL` fills a gapped stop at its level, as though the gap had not
happened. It exists so a study can **measure** gap risk by running both and
differencing — the same reason `IntrabarPolicy.BEST_CASE` exists. A result under
it is an upper bound, and the model's fingerprint records
`conservative_gaps: false`.

The gap arithmetic itself is Module 013's `touch_price`, reused rather than
re-derived. There is one place in the platform where a resting level meets a
bar, and this is not a second one.

## 9. Liquidity

| Model | Constrains |
|---|---|
| `UnlimitedLiquidity` | nothing — the default, and a named choice |
| `ParticipationLimit` | a fraction of the bar's volume |
| `MaxQuantityPerBar` | an absolute size per bar |
| `MinimumVolume` | refuses a bar too thin to trade in |
| `MaxOrderSize` | refuses an order past a venue threshold |
| `CompositeLiquidity` | the tightest of several; any refusal wins |

A model returns a **capacity and a reason, never a price**. One that could also
move the fill price would be a second, hidden cost channel whose charge appeared
in no breakdown.

**No volume is not zero volume.** An OHLCV bar reporting `0` may mean the
instrument did not trade or may mean the feed does not publish volume — most
retail FX among them — and nothing in the bar distinguishes them.
`LiquidityFallback` states the choice per model and defaults to `IGNORE`. That
default is permissive, which is unusual for this platform and deliberate: the
conservative alternative fails *closed* on perfectly good data, and a backtest
that silently stopped trading is far harder to diagnose than a liquidity model
that plainly did nothing.

## 10. Latency

**Whole bars, and the unit is the point.** A bar series contains no path and no
sequence of events inside its interval. A latency model that accepted
milliseconds and returned a fill price would be inventing precision the data
does not have, and the invented precision would look like rigour.

| Model | Delay |
|---|---|
| `ZeroLatency` | none — Module 013's behaviour |
| `FixedBarLatency` | a stated whole number of bars |
| `DurationLatency` | a wall-clock delay, quantised at construction |

`DurationLatency` requires the bar's duration rather than inferring it: a series
with a session break or a holiday would otherwise change the delay mid-run. Any
non-zero delay shorter than one bar costs **one whole bar**, rounded up —
rounding down would price a real delay at zero, which is the flattering
direction.

**On a daily series, one bar of latency is a day.** A study that wants realistic
latency on daily bars does not want this module; it wants intraday data.

## 11. Re-costing

The module's headline capability, and why Module 013 records a reference price
beside every executed price.

```python
stream = order_stream_from_result(result, specs=specs, data=data)

cheap = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.0002)))
dear = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.0020)))

cheap.prices_the_same_decisions_as(dear)  # True — the digests match
dear.difference(cheap)  # per-component deltas
```

The stream's digest hashes the *decisions* — orders, sizes, instants, reference
prices — and nothing else, so two reports with the same digest priced the same
run. `difference` **refuses** to subtract two reports over different streams:
that number is not a cost difference, and reporting it as one is the specific
mistake the method exists to prevent.

**What it is for.** Asking whether a rule survives a doubled spread costs one
replay rather than two. More importantly it makes the question honest: re-running
the strategy under different costs lets the rule *react* to them, so the second
run is a different experiment.

**What it is not for.** It cannot say what a rule would have *done* under
different costs — only what its recorded decisions would have cost. A strategy
whose stop distances depend on the spread changes its orders when the spread
does, and for that one re-runs the engine.

## 12. Determinism

For identical dataset, order stream, execution configuration, cost
configuration, seed and engine version, results are reproducible.

* Every model publishes a `fingerprint()`; every bundle a `digest()`.
* A model that publishes none still leaves its class name in the manifest —
  vanishing would make two incomparable runs share an identity.
* `StochasticSlippage` **requires** a seed (no default), derives its generator
  through `derive_seed(seed, namespace, sequence)`, and never touches the global
  random state. Asserted.
* The seed is part of the model's identity, so two seeds are two backtests.

## 13. Measured performance

On an idle development workstation. Measurements, not budgets; the assertions in
`tests/performance/test_execution_benchmarks.py` sit an order of magnitude below.

| Operation | Rate |
|---|---|
| Matching orders against bars | ~250,000 orders/s |
| Full five-component breakdown | ~125,000 fills/s |
| Engine charge channel | ~206,000 fills/s |
| Commission forwarding | ~639,000 calls/s |
| Re-costing (100K fills) | ~53,000 fills/s |
| Re-costing (1M fills) | ~54,000 fills/s (18.5 s) |
| Report comparison | ~10,400,000 compares/s |

**Scaling** — linear, measured:

| Check | Result |
|---|---|
| Re-costing, 10× the fills | 11.1× |
| Matching, 500M already filled vs 0 | 1.00× |
| Full engine run, 10× the bars | 9.6× |
| Cost overhead vs a frictionless run | 1.02× |

Writing these found a real defect: the composition wrappers were calling
`inspect.signature` **per fill** rather than per run, contradicting ADR-0019's
own reasoning. Fixing it moved the breakdown from 26,000 to 125,000 fills/s and
the forwarding path from 31,000 to 639,000 calls/s. A benchmark now guards it.

Nothing here caches a cost across fills, deliberately: a stateful cost model
cannot re-cost a recorded stream, which is the capability the module exists for.

## 14. Verified

| Claim | How |
|---|---|
| The arithmetic is right | 89 reference tests in which every expected figure is derived by hand from the fixture's prices, in a comment |
| It reproduces Module 013 | the reference model matches `ImmediateExecutionModel` for 8 order shapes × 4 bar shapes under its defaults |
| The breakdown is self-consistent | `gross_price_impact` (from the prices) equals `price_cost` (from the components), across sides and sizes |
| The three buckets reconcile with the five | asserted over a whole run, with each of the five separately non-zero so the check can fail |
| Costs are symmetric | buy vs sell across 3 prices × 3 sizes; winning and losing long vs short; a mirrored series end to end |
| Re-costing holds decisions fixed | stream digest equal, cost digest different, totals different, recorded fills byte-identical |
| A cancelled remainder never fills | tested on the same bar, under same-bar timing, with unlimited liquidity — every reason to fill but the one that matters |
| Determinism | two runs identical including fills and costs; a seeded model reproduces across runs and through re-costing; 5 cost components each change the digest |
| Invalid states are rejected | 109 adversarial tests: negative costs, extreme costs, zero and missing volume, huge and tiny orders, unseeded stochastic models, malformed schedules, impossible quantities |
| Nothing is silently repaired | every refusal is a typed error naming the parameter; none clamps, clips or rounds |
| It stays in its lane | boundary declared, checked in the contract, and verified against the source tree from both directions |

## 15. Known limitations

**A liquidity cap is per order, not a shared per-bar budget.** Two orders on the
same bar may each take the full participation cap, so a run with many
simultaneous orders in one instrument fills more than a single book would have
allowed. Keeping the models pure functions of order, bar and instrument is what
makes a recorded stream re-costable — the module's completion criterion — and a
shared budget would make a fill depend on which other orders happened to exist.
The error is in the optimistic direction and is not hidden.

**The engine's in-run cost view is three buckets, not five.** Fees ride the
commission channel and impact rides the slippage channel. `recost` recovers the
exact five-way split; `result.costs()` does not show it. See §6 and ADR-0019.

**No per-bar cost accrual.** Overnight financing, borrow cost on a short,
dividend adjustments and futures roll financing are *holding* costs that accrue
on bars where nothing traded, and the engine has no hook that fires there. They
are named in `aqrp.execution.fees.UNAVAILABLE`, appear in every fee schedule's
fingerprint, and belong to Module 015 - which can express them as `CashEvent`
values but has no hook that fires on a bar where nothing trades either, so the
gap is named in both modules. Charging them at execution would penalise
the rule that trades often and subsidise the one that holds — exactly backwards.

**Sub-bar latency does not exist.** See §10.

**A market-impact coefficient is not shipped.** `LinearImpact` and
`SquareRootImpact` have no default `coefficient`, so a caller cannot get a number
out of one without choosing it. The functional forms are published; the constants
are venue-, instrument- and period-specific and must be estimated from execution
records the platform does not have.

**A stop-limit order is tested against one bar.** Module 013's limitation,
inherited deliberately: with no path inside a bar there is no way to know whether
the limit was reachable *after* the trigger, and assuming it was is the
optimistic reading.

**A day order's day is the UTC calendar day.** Module 013's convention, inherited
rather than re-decided. `TimeInForceRules.fingerprint` records
`day_boundary: utc_calendar_day` so the convention travels with the run. A study
on a venue whose day does not align with UTC uses `GTC` and cancels explicitly.
`SessionSpread` bands are stated in UTC for the same reason.

**An IOC or FOK order under any non-zero latency never fills.** Module 013
expires both one bar after activation, so the delay outlives the order. Correct —
an immediate order that arrives late *is* cancelled — but surprising enough to
state.

**A protective stop attached to a position does not go through the execution
model.** Module 013 evaluates stops, targets and trailing stops in its own exit
step and records them into the ledger afterwards. `GapPolicy` therefore governs
stop *orders* and not protective *levels*, which always use the engine's
conservative reading. Nothing is understated by this; the optimistic policy
simply has less reach than it appears to.

**A quote file that does not cover every bar needs a stated fallback.**
`QuotedSpread.fallback` is required and `carry_last` is off by default: carrying
a stale quote across a gap in the data is how a calm afternoon's spread ends up
pricing a crisis.

## 16. Could this make a losing strategy look profitable?

The question the module was reviewed against. Every mechanism that could, and
what stops it:

| Mechanism | Guard |
|---|---|
| A cost model returning a credit | every magnitude checked at the fill, not trusted; refused with a typed error |
| A symmetric slippage draw paying out half the time | draws are one-sided by construction; the reasoning is in §5 |
| A gapped stop filling at its level | `GapPolicy.OPEN` is the default; `LEVEL` is recorded as `conservative_gaps: false` |
| Filling more than the market traded | liquidity caps; and the per-order limitation is documented in §15 rather than hidden |
| A cancelled IOC remainder trading later | enforced twice, including on the same-bar path the engine cannot reach |
| A fill-or-kill order partially filling | refused before any quantity trades |
| A stale reduce-only order opening a position | Module 013's revalidation preserved, proved end to end: a resting exit whose position a stop already closed is refused, and the account stays flat |
| Latency rounded down to zero | rounded **up**; a sub-bar delay costs a whole bar |
| Fees quietly omitted | `UNAVAILABLE` names what is not modelled, in the manifest |
| An impact coefficient invented | no default; a caller must choose one |
| Two incomparable runs sharing an identity | every component fingerprinted, including anonymous third-party ones |

Where a limitation is optimistic and could not be closed without breaking the
module's purity criterion — the per-order liquidity cap — it is stated in §15,
in `liquidity.py`, and in `PROJECT_STATUS.md`.

## 17. Status

| | |
|---|---|
| Package | `aqrp.execution`, 17 files |
| Tests | 408 (124 unit, 89 reference, 109 adversarial, 47 integration, 39 architecture) + 12 benchmarks |
| Coverage | >99% of the package |
| ADRs | [0019](adr/0019-module-014-extends-two-module-013-seams.md), [0020](adr/0020-a-partially-filled-remainder-follows-its-time-in-force.md) |
| Depends on | Module 013 |
| Status | **complete** |
