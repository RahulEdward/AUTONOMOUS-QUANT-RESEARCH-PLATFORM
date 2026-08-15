# ADR-0020 — A partially filled order's remainder follows its time in force

* **Status:** accepted
* **Date:** 2026-08-13
* **Supersedes:** nothing
* **Amends:** nothing

---

## Context

`PROJECT_STATUS.md` left exactly one decision open for Module 014:

> whether a partially filled order's *unfilled* remainder keeps its place in the
> book, is re-priced, or is cancelled is a venue property that Module 014 will
> have to state rather than inherit.

Module 013 never had to answer it. Its reference execution model fills whatever
the bar's range allows, in full, so a remainder essentially never existed —
`max_participation` could produce one, and the case was documented as crude
rather than designed. Module 014 makes partial fills ordinary: a participation
cap, a per-bar size cap and a minimum-volume threshold all produce them.

Three sub-questions hide inside the one:

1. **Does the remainder survive?**
2. **At what price does it work?**
3. **Where does it sit relative to other orders?**

and one safety property has to hold whatever the answers:

4. **A cancelled or expired remainder must never fill.**

---

## Decision

**The remainder follows the order's time in force. It keeps its original terms
and its original place, and it is never re-priced.**

| Time in force | Remainder | Enforced by |
|---|---|---|
| `GTC` | rests, unchanged, until filled or cancelled | `TimeInForceRules` |
| `DAY` | rests until the end of the UTC calendar day | Module 013's expiry sweep |
| `IOC` | cancelled on the bar it failed to fill on | `TimeInForceRules` |
| `FOK` | never partially fills at all | `TimeInForceRules` |

The mapping lives in `aqrp.execution.timeinforce.DEFAULT_REMAINDER_POLICIES`, is
overridable per venue, and appears in the run manifest — so two runs that treated
an IOC differently can be told apart.

### The remainder is not re-priced

A limit at 100 that filled half stays a limit at 100.

### The remainder keeps its sequence

Module 013's `OrderBook` iterates in submission order, which is what makes two
replays of one request fill in the same order. A remainder that went to the back
of the queue would make fill order depend on partial-fill history.

### Fill-or-kill is all-or-none

`ReferenceExecutionModel` refuses the order with `INSUFFICIENT_LIQUIDITY` the
moment a bar cannot absorb the whole of it, so no quantity ever trades.

---

## Why not re-price the remainder

It is the plausible alternative and it is wrong here for a reason that is not
about realism.

Some venues do re-price. But re-pricing a resting order is a **decision the
strategy did not make**. The engine's whole boundary (ADR-0017) is that it
executes exactly the rule it is given and never silently changes one; an
execution layer that moved a limit price would be testing a different rule, and
the difference would appear nowhere in the result — the order ledger would show a
limit order, and the fill would show a price the limit did not permit.

A strategy that wants to chase the market can cancel and resubmit, which is
visible in the ledger as two orders. That is the same behaviour, expressed by
the party entitled to decide it.

---

## Why the safety property needed enforcing twice

Module 013 already expires an IOC one bar after activation, in `_expire_orders`,
before any matching. For the default fill timing that is sufficient.

It is not sufficient under `FillTiming.SAME_BAR_CLOSE`. There the engine runs a
**second matching pass at the same replay index**, after the strategy has been
called. An IOC that partially filled in the first pass has not reached a new bar,
so the expiry sweep has not run, and the remainder would be offered the second
pass and could trade again — an "immediate or cancel" order filling twice on one
bar, at two prices.

So the rule is enforced a second time where it cannot be evaded: in
`ReferenceExecutionModel.match`, which refuses any order that has already filled
partly under a `CANCEL` policy. The engine records the refusal and the order
reaches a terminal status. The two mechanisms are independent and the test suite
exercises the same-bar path specifically.

The related Module 013 protection — that a **reduce-only** order is revalidated
at fill time, so a stale protective order cannot open an opposite position after
its position has already closed — is untouched by this module and is asserted by
Module 014's own tests as well, because a partial-fill model that broke it would
be the exact failure that fix exists to prevent.

---

## Why `DAY` is left to the engine, and its limitation restated

A `DAY` order's remainder rests, and Module 013 already expires it after the
last bar sharing its **UTC calendar day**. Module 014 does not reimplement that
and does not switch it to an exchange-local or session-based day.

The limitation is Module 013's, is documented there, and is inherited rather
than papered over: a venue's trading day is a session concept that Module 008
owns, and adopting one here would make an order's lifetime depend on which
calendar a caller happened to attach — a run's fills would change when its
session configuration changed, with nothing in the manifest to say so. A study
trading a venue whose day does not align with UTC uses `GTC` and cancels
explicitly.

`TimeInForceRules.fingerprint` records `day_boundary: utc_calendar_day`, so the
convention is on the run rather than in a document someone has to remember.

---

## Consequences

* **A partial fill is fully recorded.** Order id, fill id, timestamp, quantity
  requested, filled and remaining, reference price, execution price, spread,
  slippage, impact, commission, fees and the execution reason. `RecordedFill`
  carries the decisions; `CostBreakdown` carries the economics.
* **`RemainderPolicy` is a closed enumeration of three members**, so a venue
  model states which it follows rather than implying it.
* **An IOC or FOK order under any non-zero latency never fills.** It is expired
  before the delay elapses. Correct — an immediate order that arrives late is
  cancelled — and documented in `docs/EXECUTION.md`, because a caller who sets a
  latency and finds every IOC cancelled deserves to find the reason.
* **A market order's remainder continues at later opens.** Module 013's model
  returns no fill on any bar but the order's first, which would leave a capped
  market order resting forever. That difference is unreachable without a
  liquidity cap and is stated in `models.py`.
