# ADR-0021 — The engine notifies a portfolio observer

**Status.** Accepted (Module 015).
**Supersedes.** Nothing. **Extends.** [ADR-0018](0018-the-engine-declares-the-protocols-it-consumes.md),
[ADR-0019](0019-module-014-extends-two-module-013-seams.md).

---

## Context

Module 015 owns portfolio state and the risk rules applied to it. Its central
requirement is that risk is evaluated **before** execution and portfolio state is
updated **from actual fills**:

```
STRATEGY → ORDER INTENT → RISK → APPROVED → EXECUTION → FILL → PORTFOLIO UPDATE
```

Module 013 already provides the first half. `RiskControls.check` is applied after
sizing and before submission, there is no path from a strategy to the order book
that skips it, and a portfolio-level control satisfies the same
`RiskControl` protocol as the built-in ones. Nothing new is needed there.

The second half is missing. `RiskContext` — everything a risk control may read —
carries account **aggregates**: equity, balance, used and free margin, gross
exposure, drawdown, the count of open positions and the quantity held in the one
instrument being traded. It carries no per-instrument breakdown, no group or
currency, no net exposure, no timestamp, and no notification that a fill has
happened.

Four of Module 015's thirteen limits cannot be enforced from that:

| Limit | What it needs that `RiskContext` lacks |
|---|---|
| `max_concentration` | absolute exposure of **every** instrument |
| `max_group_exposure` | the same, aggregated by declared group |
| `max_net_exposure` | signed exposure across the book |
| `max_daily_loss` | a clock, and equity observed at every bar |

`max_daily_loss` is the decisive one. A day's loss is measured from the equity at
the day's first instant, and a control that only sees the bars on which an order
happened to be submitted cannot know what that was. Approximating it from "the
first order of the day" would produce a limit that reads differently depending on
when the strategy chose to trade, which is not a limit.

## Options considered

**1. Widen `RiskContext`.** Add `timestamp`, `net_exposure` and a per-symbol
exposure mapping. Three additive, defaulted fields; no new concept. Rejected: it
solves three of the four limits and not the fourth. The daily boundary needs
equity at *every* bar, and a risk control is only called when there is an order.
Adding fields that get 75% of the way there, while `max_daily_loss` silently
measures something else, is worse than not adding them.

**2. Have the strategy forward fills.** `StrategyLifecycle.on_fill` already
exists. Rejected outright: it makes the portfolio's correctness depend on the
strategy cooperating, which is the exact inversion the risk layer exists to
prevent. A limit a strategy can disable by not implementing a hook is not a
limit.

**3. Post-run reconstruction only.** Replay the finished result's fill ledger
into a portfolio and measure everything then. Rejected as the *sole* mechanism:
it measures perfectly and enforces nothing, so a run cannot be stopped by its own
drawdown limit. It is retained as a second path — `portfolio_from_result` — for
auditing runs produced before the portfolio existed.

**4. A `PortfolioObserver` protocol.** Chosen.

## Decision

`aqrp.engine.protocols` declares one new protocol:

```python
@runtime_checkable
class PortfolioObserver(Protocol):
    def on_fill(self, fill: Fill, spec: TradingSpec) -> None: ...
    def on_mark(self, state: AccountState, prices: Mapping[str, float]) -> None: ...
```

`BacktestRequest` gains one field, `observers: tuple[Any, ...] = ()`. The engine
notifies them at exactly two points:

* at the end of `_settle_fill`, after the position book and the account have
  moved, so an observer maintaining its own book applies the same leg to the same
  prior state the engine did;
* at the end of `_mark`, after the accounting identities have been asserted, so
  an observer never sees a state the engine itself would have refused.

Both hooks are optional — the engine partitions the observers by hook once, at
construction, and a run with none iterates two empty tuples.

The protocol is declared in Module 013 for ADR-0018's reason, unchanged:
`aqrp.ports` is the *infrastructure* inversion point and may not name a layer-6
type, and `Fill`, `TradingSpec` and `AccountState` are all layer-6 types. The
consumer declares the abstraction; Module 015 satisfies it.

## Consequences

**An observer is told, never asked.** The engine ignores every return value and
calls no method that could refuse, resize, reorder or delay anything. A run with
observers attached produces byte-identical fills to the same run without them,
and that is asserted by test rather than merely intended.

**Observers are in the manifest.** `BacktestRequest.configuration()` records each
observer's class, the hooks it implements and its fingerprint when it publishes
one. This looks redundant given the paragraph above and is not: the *pair* of an
observer and a risk control that reads it does change a run — that is the whole
point — and a result whose record could not name the pair would not be
reproducible. `PortfolioRiskControl` is one object filling both roles precisely
so the pairing cannot be got wrong.

**One limitation is accepted and named rather than engineered around.**
`RiskContext` still carries no stop loss, so the two stop-based limits —
`max_order_risk` and `max_portfolio_risk` — cannot be evaluated for an order
inside a run. `PortfolioRiskControl` **refuses to be constructed** with either
configured, naming the reason. Both are fully enforceable on the standalone path,
where the caller supplies a `ProposedOrder` carrying its stop. Silently passing
every order through a limit that could not be measured was the alternative, and
it is the failure mode this platform is built to avoid.

**The seam is narrow and additive.** One protocol, one defaulted request field,
two call sites. Every existing run behaves identically: `observers` defaults to
empty, and the manifest key it adds is empty for every run that does not use it.
Guarded from both directions by `tests/architecture/test_portfolio_boundary.py`,
which pins the observer's method set and asserts the engine calls nothing else on
it.
