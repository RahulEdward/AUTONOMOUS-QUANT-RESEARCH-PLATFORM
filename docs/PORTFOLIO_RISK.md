# Portfolio accounting and risk

**Module 015.** What is held, what it is worth, and what may be traded next.

A backtest engine answers *what would this rule have decided* and an execution
model answers *what would those decisions have cost*. Neither answers the third
question a real account has to: **may this order proceed at all, given
everything already held?** That question is about the portfolio rather than
about the trade, it has to be answered before execution rather than after, and
it is the one this module owns.

```
STRATEGY
    ↓
ORDER INTENT
    ↓
MODULE 015  RISK / PORTFOLIO      evaluated on the PROJECTED portfolio
    ↓
APPROVED / REJECTED
    ↓
MODULE 014  EXECUTION
    ↓
FILL
    ↓
MODULE 015  PORTFOLIO UPDATE      state moves from the fill, never the order
```

---

## 1. What Module 015 is

The book of record for a simulation, and the gate in front of it.

* **Positions** — netting and hedging as two explicit models, never mixed
* **Capital** — cash, equity, used and available capital, portfolio value
* **Exposure** — gross, net, long, short, per instrument, per asset class, per
  declared group
* **Leverage** — gross and net, with the zero-equity case answered rather than
  divided through
* **Margin** — initial, maintenance, used, free, utilisation, margin level
* **Drawdown** — current, maximum, peak-to-trough duration, recovery duration
* **Daily risk** — the day's opening equity, its high-water mark, its loss
* **Risk limits** — thirteen, each an independent object with its own unit
* **Risk states** — `NORMAL`, `WARNING`, `RESTRICTED`, `HALTED`
* **Sizing** — fixed quantity, fixed notional, percentage of equity, risk per
  trade
* **Correlation** — observed or configured, never fabricated
* **Snapshots and an audit trail** — immutable, reproducible, complete

## 2. What Module 015 is not

It holds state and applies rules. **It does not decide what to trade.** No
strategy generation, mutation, ranking or selection; no signals; no forecasts;
no parameter search; no walk-forward; no machine learning; no research
orchestration. Declared in `architecture.yaml` under `boundaries:`, enforced as
a `boundary` violation by the architecture checker, and tested from both sides
in `tests/architecture/test_portfolio_boundary.py`.

The reason is sharper here than one layer down. A cost model chosen to flatter a
result leaves no trace in the equity curve; a **limit** relaxed to admit the
trade it was about to refuse leaves no trace anywhere at all — the run simply
looks like one that was never near its limits.

## 3. Where it sits

```
Module 017 statistics  ─────┐
Module 016 strategies  ─────┤
                            ├──▶  MODULE 015 PORTFOLIO  ──▶  MODULE 014 EXECUTION
                            │              │                        │
                            └──────────────┴────────────────────────┴──▶  MODULE 013 ENGINE
```

Module 015 imports `aqrp.engine` and satisfies its `RiskControl` and
`PortfolioObserver` protocols. It does **not** import `aqrp.execution`, and
`aqrp.execution` may not import it — Module 014 holds no portfolio state, which
is its own completion criterion.

---

## 4. The position model

Two models exist and the portfolio uses exactly one.

| | **Netting** (default) | **Hedging** |
|---|---|---|
| Positions per instrument | one | any number, either side |
| A buy against a short | reduces it | opens a leg, unless the fill is an exit |
| Two opposing legs | impossible | net exposure 0, gross exposure 2 |
| Margin on a hedge | one position's | **both legs'** |
| Closing order | by quantity | oldest leg first (FIFO) |
| Reversal | close + open, one trade | refused — there is no single position to reverse |

Netting is the default because it is what
`aqrp.engine.positions.PositionBook` implements and what
`aqrp.domain.portfolio.Portfolio` accepts: the domain model refuses two records
for one symbol, since a netted portfolio holding them would double-count the
instrument in every risk calculation.

**A hedging fill must say whether it opens or closes.** In a netted book a buy
against a short can only mean one thing. In a hedged book it can mean two, and
the data does not say which — so `FillEvent.is_exit`, which Module 013 already
records on every fill, decides it. A book that guessed would silently turn every
scale-in into a scale-out.

**Extension point.** Both books satisfy `PositionLedger`. A third model — a
venue with per-account sub-books, say — implements that protocol and needs no
change above it.

## 5. Accounting

Module 013's accounting engine is **reused, not reimplemented**.
`aqrp.engine.accounting.Account` holds the cash and its three identities are
asserted by the same code that asserts them inside a backtest:

```
equity   = balance + unrealised
balance  = initial_capital + realised − commission + external_cash
free     = equity − used_margin
```

What Module 015 adds is the vocabulary above it and one term Module 013 does not
need:

| Portfolio term | Module 013 term | Definition |
|---|---|---|
| portfolio value | equity | `balance + unrealised` |
| used capital | used margin | Σ initial margin over open positions |
| available capital | free margin | `equity − used capital` |
| external cash | — | deposits, withdrawals, financing |

**Nothing is redefined.** `PortfolioSnapshot.check()` asserts the same
identities, in the same direction, so a portfolio that disagreed with the engine
feeding it fails at the snapshot rather than in a report a week later. The
integration suite asserts equality of equity, realised profit, commission,
spread, slippage and used margin against a real run.

**External cash is never profit.** A backtest has none, so the identity is
exactly Module 013's. A live account does, and folding a deposit into realised
profit would make it a winning trade to every statistic downstream —
`net_pnl` subtracts it explicitly.

## 6. Exposure

Every formula, stated once:

| Figure | Formula |
|---|---|
| gross | `Σ abs(notional_i)` |
| net | `Σ notional_i` (signed) |
| long / short | the positive and negative halves, both reported positive |
| instrument | `abs(notional_i)`, and `/ equity` as a fraction |
| group / asset class | the group's **net**, made absolute |
| gross leverage | `gross / equity`, `0.0` when equity ≤ 0 |
| net leverage | `abs(net) / equity`, `0.0` when equity ≤ 0 |
| concentration | `max(abs(notional_i)) / gross` |
| Herfindahl | `Σ (abs(notional_i) / gross)²` |

Net leverage is **absolute**: a book net short by twice its capital is as
exposed as one net long by twice, and a signed figure compared against a
positive cap would let one of them through.

Groups net before they are made absolute, because a group holding a long and an
offsetting short is not concentrated in that group. Instruments do not — gross
is a sum of magnitudes by definition.

The Herfindahl index is offered *alongside* the largest share rather than
instead of it. Its reciprocal reads as an effective number of positions: one
position gives `1.0`, *n* equal positions give `1/n`. The largest share misses a
book of twenty similar positions; the index misses a book of one large position
and forty tiny ones.

**Classification is never inferred.** An instrument whose group was not declared
aggregates under `unknown`, visibly, as its own bucket. A book that is forty per
cent unclassified should look like one rather than like a book with a small
technology weighting.

**An unknown instrument is refused, not defaulted.** Module 013 falls back to a
generic specification and warns, which is right for an engine replaying whatever
it is handed. It is wrong here: the generic contract size is one, and a position
sized against that is wrong by five orders of magnitude for spot FX while
looking entirely plausible.

## 7. Margin

The default model is Module 013's: `notional / leverage`, initial and
maintenance equal. It is the only model whose figures are guaranteed to agree
with the engine's own asserted accounting; a portfolio configured with another
will legitimately differ, and the reconciliation test says which is which.

`NotionalMargin` covers a venue quoting a flat percentage. Both satisfy
`MarginModel`, which is the extension point for a real schedule.

Two ratios, because two different questions get asked and quoting one as the
other is off by the other:

* **utilisation** = `used / equity` — how much of the account is committed;
  rises toward one as the book fills up;
* **margin level** = `equity / maintenance` — how far from a margin call; falls
  toward one as the account approaches it, and is what venues quote.

**No broker's rules are invented.** There is no SPAN implementation, no exchange
margin table, no overnight multiplier and no concentration add-on. Those are
real, they differ by venue and by year, and a shipped constant would carry the
authority of a measurement while being a guess.

**A deficit is reported; nothing is liquidated.** `MarginReport.is_deficient`
says the account is below its maintenance requirement. Forced liquidation is a
venue's decision and a strategy's response, and a risk engine that closed
positions on this flag would be making a trading decision nobody asked it to.

## 8. Risk limits

Thirteen limits, each an independent object with its own unit, plus two that are
not policies and are always applied.

| Rule | Unit | Applies to |
|---|---|---|
| `margin` | currency | always — arithmetic, not policy |
| `complete_valuation` | count | always, unless switched off |
| `max_daily_loss` | fraction of the day's open | **halts** |
| `max_drawdown` | fraction of peak equity | **halts** |
| `max_leverage` | multiple of equity | restricts |
| `max_gross_exposure` | fraction of equity | restricts |
| `max_net_exposure` | fraction of equity | restricts |
| `max_instrument_exposure` | fraction of equity | restricts |
| `max_group_exposure` | fraction of equity | restricts |
| `max_position_quantity` | contracts or lots | restricts |
| `max_position_notional` | currency | restricts |
| `max_open_positions` | count | restricts |
| `max_concentration` | fraction of gross | restricts |
| `max_capital_allocation` | fraction of equity | restricts |
| `max_order_risk` | fraction of equity | restricts |
| `max_portfolio_risk` | fraction of equity | restricts |

Evaluation order is a table (`aqrp.portfolio.rules.RULE_ORDER`), not a chain of
conditionals, so it is written in one place — and an architecture test walks it
against `RiskLimits`, so a limit added to the configuration without a rule to
enforce it fails the build. That is the one failure mode of a risk configuration
nobody notices, because its symptom is that everything passes.

**Risk is evaluated on the projected portfolio.**

```
current portfolio + proposed order = projected portfolio
```

A book at 80% of its exposure limit passes every check that reads the current
state, and so does the order that takes it to 110%. A rule reading only the
current state permits its own limit to be exceeded exactly once, per limit, per
run.

**Every rule applies to risk-increasing orders only.** A reduction moves every
limit in the safe direction, and a rule that refused one would trap the position
that caused the breach. Non-increasing orders are still *evaluated* and still
appear in the decision's record, marked as passing with the reason.

**Orders already accepted are counted.** Only a fill moves the portfolio, so
five orders submitted on one bar would each pass a 100% cap alone and breach it
together once they all filled. `Commitments` carries what working orders have
already committed, and `project` starts from that rather than from the book.
Two sources feed it and neither double-counts the other: Module 013 reserves
margin, position count and held size against every working order and puts them
on `RiskContext`; `PortfolioRiskControl` tallies the *exposure* of what it has
approved since the last mark, because the engine computes no pending exposure at
all. The tally is reset on each mark rather than decremented on each fill — an
approved order that never filled would otherwise be counted forever, and the
control cannot see a cancellation.

**Nothing is repaired and nothing is resized.** A rule refuses or permits; it
never returns "the largest size that would have passed". Silently shrinking an
order changes the rule being tested and makes the strategy's behaviour a
function of the risk configuration.

**A rule that cannot be evaluated says so.** A stop-based limit against an order
with no stop is *unmeasurable* — neither a pass nor a breach — and the decision
records it as such. Treating it as a pass would let an unbounded-loss order
through a limit that exists to bound losses.

## 9. Order risk and stop-loss methodology

`ProposedOrder.stop_risk()` returns `(price − stop) × sign × quantity ×
contract_size`, or **`None`** when no usable stop was declared. `None` rather
than zero: an order without a stop has unbounded loss, and reporting that as
zero risk is the single most flattering mistake a risk report can make. A stop
on the wrong side of the price is also `None` — it is not a stop, and treating
it as one would report a *profit* as the risk.

`PortfolioSnapshot.open_risk()` returns two things: the measurable total, and
the list of held instruments that have no stop. A limit reading only the first
is refusing to see the second, which is why `max_portfolio_risk` reports
unmeasurable when any position is unprotected.

Four sizing methodologies are supported through `PortfolioSizer`:

| Sizer | Basis |
|---|---|
| `FixedQuantitySizing` | a constant size |
| `FixedNotionalSizing` | `notional / (price × contract_size)` |
| `PercentEquitySizing` | `equity × fraction / (price × contract_size)` |
| `RiskPerTradeSizing` | `equity × risk / (stop distance × contract_size)` |

`RiskPerTradeSizing` **requires a stop** and returns an unavailable result with
a reason when it has none. It never falls back to a notional rule: a size that
risks an unknown amount is the failure it exists to prevent.

**Nothing escalates after a loss.** Every sizer is a pure function of its
configuration and its request, and `SizingRequest` carries no history — so a
sizer that wanted to grow after a loss could not find out there had been one.
There is no martingale, no recovery multiplier and no hook to add one; an
architecture test asserts the request's field set.

## 10. Drawdown

Computed from the **equity curve** and from nothing else. Not from the trade
count, not from the losing streak, not from realised profit: a portfolio holding
one position that has halved is in a fifty per cent drawdown having closed no
trades at all.

| Figure | Definition |
|---|---|
| peak equity | the highest equity reached; only ever rises |
| current, absolute | `peak − equity`, never negative |
| current, fraction | `absolute / peak`, `0.0` when the peak is not positive |
| maximum | the deepest episode, with its own peak and trough |
| peak-to-trough | `trough_at − peak_at` for that episode |
| recovery | `recovered_at − trough_at`, **`None` when not yet recovered** |

A portfolio still underwater at the end of a run has no recovery duration.
Reporting the run's remaining length as one would understate every recovery in
the sample.

## 11. Daily risk

**The day is the UTC calendar day.** The platform already answered this once,
for a day order's lifetime, in [BACKTEST.md](BACKTEST.md); adopting a different
day here would halt on a loss the order book had already carried into tomorrow.

`DayBoundary.UTC_OFFSET` offers a fixed offset for a book whose day genuinely
starts elsewhere. It is an *offset*, not a named timezone: a named zone carries
daylight-saving transitions, and a daily loss limit whose window silently
lengthened by an hour twice a year is a limit nobody can audit.

**The day's starting equity is the first equity observed inside it**, not the
last of the previous day. On a continuous series those are the same value;
across a weekend, a halt or a missing session they are not, and measuring from
the stale point would charge the day with a move that happened while nothing was
tradeable.

Two loss figures are reported and they answer different questions:
`loss_fraction` measures from the day's open, `intraday_loss_fraction` from the
day's high-water mark. A day that opened up four per cent and gave it all back
has lost nothing against one and four per cent against the other.

## 12. Risk states

| State | Meaning | Permits |
|---|---|---|
| `NORMAL` | nothing near a limit | everything |
| `WARNING` | at or past `warning_ratio` of a limit | everything |
| `RESTRICTED` | a shape limit is breached | reducing, neutral |
| `HALTED` | a **loss** limit is breached | reducing only |

States are a deterministic function of the snapshot and the limits. There is no
hysteresis, no timer and no memory: two portfolios with equal snapshots and
equal limits are in the same state, always. Hysteresis would be defensible and
would also make the state depend on the path taken to reach it.

A state can change with no order at all — prices move and equity falls, so a
book inside its caps this morning can be past them this afternoon having traded
nothing. That is what the assessment is for.

**Only the two loss limits halt.** Everything else restricts, because a book
that is too concentrated needs to be *reduced*, and a state that refused the
reduction would be actively harmful.

**A halt never closes anything.** Liquidating on a threshold is a strategy
decision. What the portfolio owns is the refusal to add.

### Risk-increasing, neutral, reducing

| Order | Held | Classification |
|---|---|---|
| buy 1 | flat | increasing |
| buy 1 | long 5 | increasing |
| sell 1 | long 5 | **reducing** |
| sell 5 | long 5 | **reducing** |
| sell 6 | long 5 | **increasing** — it ends short |
| any 0 | anything | neutral |

**A reversal is risk-increasing.** It closes *and* opens exposure the other way,
and the portfolio ends the transaction with a position it did not have.
Classifying it by its first half would let a halted portfolio flip from long to
short, which is not what "stop increasing risk" means to anyone who wrote the
limit. The classification comes from the arithmetic, never from the caller's
`reduce_only` claim.

Module 013's reduce-only safety behaviour is preserved: a closing order is never
refused for margin, which is how a backtest otherwise holds a losing position
forever.

## 13. Correlation

**Observed and configured correlation are different things and are never
mixed.** `ReturnWindow` estimates a sample covariance from returns the portfolio
has actually seen; `StaticCorrelation` carries a matrix somebody supplied. Both
satisfy `CorrelationSource` and both stamp `observed` or `configured` on every
estimate.

* returns are simple: `r_t = p_t / p_{t−1} − 1`
* covariance is the **sample** covariance, dividing by `n − 1`
* weights are signed notional over equity, so a hedge reduces variance
* portfolio variance is `w' C w`; volatility is its square root, **per period**
  and not annualised — the period is the caller's
* marginal contribution is `(Cw)_i / sigma`; component contribution is
  `w_i (Cw)_i / sigma`, and the components sum to `sigma` exactly

**Nothing is fabricated.** With fewer than `minimum_observations`, the estimate
is *unavailable* — a result with `available=False` and a reason, not a matrix of
zeros and not an identity matrix. Both fillers are worse than nothing: an
identity matrix says the positions are independent, which is the most flattering
assumption available, and a study reading it cannot tell it from a measurement.

The window is bounded. A covariance over ten years of one-minute bars is a
covariance over a market that no longer exists, and an unbounded buffer would
make a long run's memory unbounded too.

## 14. Currency and valuation

A portfolio holding an instrument quoted in EUR and one quoted in JPY has no
equity until somebody says what a euro is worth. The two wrong answers are
equally available: add the numbers as though they were the same currency, or
invent a rate. This module does neither.

| Policy | Behaviour |
|---|---|
| `REPORT` (default) | name the instrument in `unvaluable`, exclude it from the totals, refuse new risk |
| `REJECT` | raise `ValuationUnavailableError` |
| `ASSUME_PARITY` | convert at `1.0` and **flag every figure as assumed** |

**No policy invents a rate.** `HistoricalRates` returns the last rate observed
**at or before** the instant asked for — one comparison, and the whole
look-ahead defence. A source that interpolated between the surrounding two would
give the portfolio a number that did not exist yet, and the equity curve it
produced would be smoother and better than the truth.

A single-currency portfolio never consults a rate source, so its absence is not
a limitation. `PortfolioConfig.unreachable_currencies()` names the currencies a
book would need and cannot reach, before a single fill.

## 15. Events, ordering and integrity

Three events, and no more:

| Event | Changes | De-duplicated on |
|---|---|---|
| `FillEvent` | positions, cash, realised profit | `fill_id` |
| `MarkEvent` | equity, exposure, drawdown, daily, state | — |
| `CashEvent` | external cash | `cash_id` |

**Nothing moves the portfolio except a fill.** An order that was approved and
never filled changes nothing. A portfolio updated from submissions would report
exposure it does not have, and every limit checked against it would be checked
against a position that never existed.

Marks are deliberately not de-duplicated: marking twice at one instant is
idempotent, and re-marking after a fill on the same bar is normal.

Ordering is checked, not assumed. An event belonging to an earlier replay index
than the last applied is **refused**. Several events may share one index — a bar
produces its fills and then its mark — and only a move backwards is refused. A
stale mark would rewind the equity curve while leaving the peak behind it, which
understates every drawdown after it.

**Nothing is silently repaired.** A negative quantity, a non-finite price, a
negative cost, a duplicate fill, an undeclared instrument, a hedged close larger
than the book: each raises `PortfolioIntegrityError` at the event that first
exhibits it. Financial state that has been quietly corrected is state whose
record no longer explains it.

## 16. Snapshots and the audit trail

A snapshot is the unit of record: immutable, complete, and deterministic in its
contents rather than in its timing. Two portfolios fed the same events under the
same configuration produce equal snapshots field for field, including the
ordering of every collection — which is why positions are sorted and every
mapping is built in sorted key order.

Every risk decision carries:

* the order, as proposed, frozen;
* the portfolio snapshot it was evaluated against, frozen;
* the projected portfolio, as a mapping;
* one `RuleResult` per rule evaluated, each with its **rule name, unit, current
  value, projected value, configured limit, headroom and utilisation**;
* the decision, and — when refused — which rule refused it and by how much;
* the order identifier, the instrument and the timestamp.

There is no code path that returns "risk failed". Nothing on a decision is a
live reference: a decision holding a handle to the book would change its own
history every time the next fill arrived.

`RiskAuditTrail` can be bounded (`retain=`) for a run that produces millions of
decisions. The counts are accumulated rather than derived from what is still
held, so they stay exact whatever is retained.

## 17. Reproducibility

Same event stream + same `PortfolioConfig` → same positions, exposure, equity,
drawdown, risk states and risk decisions. Asserted by replaying a fixed
multi-instrument stream into two portfolios and comparing `to_dict()` field for
field, and by evaluating a fixed order list twice.

`PortfolioEngine.fingerprint()` hashes the portfolio version, the start instant
and the whole configuration — every limit, the position model, the valuation
policy and its source, the margin model, the trading-day convention, every
instrument's terms and group, and the correlation source. Two portfolios whose
fingerprints differ are not comparable.

Numerical tolerance: `1e-6` relative, matching `aqrp.engine.accounting` and
`aqrp.domain.portfolio`.

## 18. Using it

### Inside a backtest

```python
from datetime import UTC, datetime

from aqrp.engine import BacktestRequest, RiskControls, run_backtest
from aqrp.portfolio import (
    InstrumentRegistry,
    PortfolioConfig,
    PortfolioRiskControl,
    RiskLimits,
)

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
    started_at=datetime(2026, 1, 1, tzinfo=UTC),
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

control.portfolio.snapshot().exposure.by_group
control.portfolio.audit.rejection_reasons()
```

The control is attached **twice** on purpose: once as a risk control so every
order passes through the limits, once as an observer so the book is moved by
every fill. They are one object because they must share one portfolio — a gate
reading a different book from the one the fills moved would be enforcing limits
against a portfolio that does not exist.

### Auditing a finished run

```python
from aqrp.portfolio import portfolio_from_result

portfolio = portfolio_from_result(result, specs=specs, groups=sectors)
portfolio.snapshot().exposure.by_group
portfolio.snapshot().drawdown.peak_to_trough
```

Nothing is enforced — the run is over — and everything is measured. This works
on a result produced before the portfolio existed, and it reproduces the
in-run portfolio's positions, realised profit, costs and trade identifiers
exactly.

### Standalone

```python
decision = portfolio.evaluate(
    ProposedOrder(
        order_id="o1",
        symbol="ES",
        side=Side.BUY,
        quantity=2.0,
        price=5_000.0,
        spec=spec,
        timestamp=now,
        stop_loss=4_980.0,
    )
)
decision.approved, decision.breached_rule, decision.reason
```

---

## 19. Performance

Measured on an idle development workstation (Windows 11, CPython 3.12), single
threaded. The floors asserted in `tests/performance/test_portfolio_benchmarks.py`
sit an order of magnitude below these, for the reason the rest of the
performance tier gives: a tight budget on shared CI hardware fails for reasons
that have nothing to do with the code.

| Workload | Measured |
|---|---|
| 100,000 fills across 50 instruments | 1.0 s — **97,700 fills/s** |
| 1,000,000 fills across 50 instruments | 23.0 s — **43,500 fills/s** |
| Risk checks, 7 limits configured | **10,300 checks/s** |
| Marks, 4 open positions | **6,300 marks/s** |
| Snapshots with `to_dict()`, 16 positions | **2,000 snapshots/s** |
| Marks with 10,000 open positions | 0.21 s each — **4.8 marks/s** |

Scaling is measured rather than assumed:

* applying fills is **linear in their number** and **flat in the book size** —
  a fill is O(1) and does not build a snapshot;
* marking is **linear in the open positions**;
* a risk check does not get slower as the audit trail grows;
* the return window is bounded in memory and in time;
* rebuilding a portfolio from a result is linear in its fills.

The 1M-fill figure is 2.2× the 100K figure per unit of work. That is not a
super-linear path: a quarter of those fills close a position, so the run
accumulates 250,000 immutable `Trade` records, and the cost is garbage-collector
pressure from linear memory growth. A caller that does not need the trade ledger
should replay in windows.

**The snapshot is built on demand and cached.** A fill invalidates it; reading
it rebuilds it. This was a measured fix rather than a design guess: rebuilding
eagerly on every fill made the per-fill path O(open positions), and
`test_applying_fills_is_flat_in_the_book_size` is the regression benchmark that
stops it coming back.

---

## 20. Known limitations

Stated rather than worked around. Each is a thing this module could appear to do
and does not.

**Stop-based limits cannot be enforced inside a Module 013 run.**
`RiskContext` carries no stop loss, so `max_order_risk` and
`max_portfolio_risk` could neither be measured nor honestly reported as
satisfied. `PortfolioRiskControl` **refuses to be constructed** with either
configured, naming the reason — silently passing every order through a limit it
could not measure was the alternative. Both are fully enforceable on the
standalone path, where the caller supplies a `ProposedOrder` carrying its stop.

**A projection assumes the fill and nothing else.** It moves the position, the
exposure, the margin and the position count. `ProposedOrder.estimated_cost`
defaults to `0.0`, so a portfolio that ignores it may approve an order that
leaves it fractionally past a limit — and the fraction is the commission. This
is an omission the caller can close, not an assumption the module makes.

**The exposure commitment is bar-scoped.** `PortfolioRiskControl` tallies the
exposure of the orders it approved since the last mark and resets on each mark,
which is exact within a bar and omits an order still *resting* from an earlier
one. Module 013 has the same gap — its `_pending_exposure` reserves margin and
position count for working orders and computes no pending gross exposure — so
an exposure cap can be breached only by a resting order that survives a bar and
fills later, never by a burst. Closing it fully needs the engine to publish its
live order book, which ADR-0021 deliberately did not ask for. Margin, position
count and per-instrument size are exact in both cases, because those come from
Module 013's own reservation.

**Marking is expensive with very many open positions.** A snapshot builds an
immutable record per position, including the domain-model conversion; at 10,000
open positions that is about 0.21 s per mark. It is linear, and it is real. A
study marking a 10,000-position book on every bar of a million-bar series should
read `PortfolioEngine.equity` — which is O(open positions) without record
construction — and take snapshots only where it needs them.

**A rebuilt portfolio marks open positions at their last fill.** A
`BacktestResult` carries fills, not bars, so `portfolio_from_result` has no
closing price for an instrument whose last fill opened a position. Every
realised figure is exact; the final *unrealised* figure for such a position is
zero. Supply a final `MarkEvent` if that matters.

**Trade identifiers depend on the strategy identity.** A `Fill` does not carry
one and `Trade.trade_id` is content-addressed over it, so a portfolio told
nothing produces trades whose economics match the engine's exactly and whose
identifiers do not. `PortfolioRiskControl(strategy_id=...)` and
`portfolio_from_result` (which reads the manifest) both close this.

**No broker-specific margin.** No SPAN, no exchange table, no overnight
multiplier, no concentration add-on. `MarginModel` is the extension point.

**No financing or carry.** Overnight swap, borrow cost and dividend accrual are
not modelled. `CashEvent` is where a caller supplies them.

**Correlation is per-period and not annualised.** The period belongs to the
caller's bar spacing, and annualising here would require a convention this
module has no business choosing.

**The state assessment has no hysteresis.** A portfolio oscillating around a
limit will oscillate between states. That is deliberate — see §12 — and a study
that wants dwell-time smoothing should compute it from the snapshots.

**A hedged book cannot be expressed as a domain portfolio snapshot.**
`PortfolioSnapshot.to_domain()` raises for one, because the domain model refuses
two records for one symbol and aggregating opposing legs would discard the fact
that both exist — which is the whole content of the hedging model.

---

## 21. Could this make an unsafe backtest look valid?

The question this module was reviewed against, answered mechanism by mechanism.

**It cannot make a result more profitable.** The portfolio changes no fill, no
price and no cost — an observer is told, never asked, and the engine ignores
every return value, which is asserted by a test that reads the engine's own
source. The only thing it can do to a run is *refuse orders*, which trades less.
So the failure mode is not inflation; it is **failing to constrain**, and a run
that was never constrained looks exactly like a run that never needed to be.
That is why every mechanism below is about a limit that silently does nothing.

| Could look safe when it is not | What stops it |
|---|---|
| A limit in the configuration that no rule enforces | An architecture test walks `RULE_ORDER` against `RiskLimits`; a limit with no rule fails the build |
| A limit checked against the current state, so the order that breaches it passes | Every rule reads the *projected* portfolio, and the prompt's own 80% + 30% > 100% case is a reference fixture |
| Five orders on one bar, each passing a cap alone | `Commitments` counts what has already been approved; four tests cover it |
| An unprotected position reported as zero risk | `stop_risk()` returns `None`, and `max_portfolio_risk` reports *unmeasurable* rather than passing |
| A book of correlated positions reported as diversified | A missing covariance is `available=False`, never an identity matrix |
| A foreign position silently valued at parity | Excluded and named; new risk refused while the totals are incomplete |
| A hedged book reported at half its true gross | Hedging counts both legs in gross and charges margin on both |
| A drawdown erased by replaying an earlier equity | A stale event is refused; the peak only rises |
| A deposit read as trading profit | `external_cash` is separate and `net_pnl` subtracts it |
| An invalid limit clamped into a permissive one | Refused at construction, never repaired |
| A stop-based limit configured in a run that cannot measure it | `PortfolioRiskControl` refuses to be constructed |
| A sizer that grows after a loss | `SizingRequest` carries no history; asserted structurally |

Two things remain that a careful reader should know rather than discover: a
projection ignores costs unless the caller supplies `estimated_cost`, and the
exposure commitment is bar-scoped so a *resting* order from an earlier bar is
not counted. Both are in §20, and neither can inflate a result — both can only
let one more order through than a stricter reading would.

## 22. Completion checklist

| Gate | Status |
|---|---|
| `ruff format` / `ruff check` | pass |
| `mypy --strict` | pass |
| architecture contract | pass, 0 violations |
| Module 015 unit tests | pass |
| reference fixtures (17) | pass |
| adversarial tests | pass |
| look-ahead tests | pass |
| deterministic replay | pass |
| integration with Modules 013 and 014 | pass |
| performance benchmarks + linearity | pass |
| coverage gate | pass |
| no TODOs, no placeholders | pass |
| no strategy generation, optimisation, ML or research | enforced by boundary |
| no Module 016 dependency | enforced by boundary |

See [ROADMAP.md](ROADMAP.md#module-015--portfolio-accounting--risk) for the
module's dependencies and completion criteria, and
[ADR-0021](adr/0021-the-engine-notifies-a-portfolio-observer.md) for the Module
013 seam this module opened.
