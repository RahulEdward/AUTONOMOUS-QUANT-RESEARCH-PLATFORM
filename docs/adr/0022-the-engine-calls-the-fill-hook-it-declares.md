# ADR-0022 — The engine calls the fill hook it declares

**Status.** Accepted (Module 016).
**Supersedes.** Nothing. **Extends.** [ADR-0018](0018-the-engine-declares-the-protocols-it-consumes.md),
[ADR-0019](0019-module-014-extends-two-module-013-seams.md),
[ADR-0021](0021-the-engine-notifies-a-portfolio-observer.md).

---

## Context

Module 016's requirements include fill feedback, in a specific and defensible
form:

> A strategy may receive actual fill/position updates. It must never assume that
> an order intent was filled.

That is not decoration. A rule that assumes its intent became a position will
double up after a rejection, will hold a phantom short after a partial fill, and
will size its next entry against exposure it does not have. The only defence is
for the rule to learn what *actually* executed, from the engine, rather than
from what it asked for.

Module 013 already declares the hook. `StrategyLifecycle.on_fill` has been in
`aqrp/engine/protocols.py` since Module 013 shipped, documented as "React to one
executed leg", and `OPTIONAL_STRATEGY_HOOKS` names it, so `describe_strategy`
records it in the run manifest and a reader of a manifest can see that a run's
strategy had one.

**The engine never calls it.** `BacktestEngine` calls `on_start`, `on_trade` and
`on_finish` through `_call_hook`; `on_fill` appears in the manifest and in the
protocol and in no call site. A strategy implementing it gets a manifest entry
saying the hook existed and no notifications at all — which is worse than not
declaring the hook, because the record asserts something untrue.

Two further facts shape the fix.

**The context's position snapshots are refreshed once per bar**, immediately
before `on_bar`, and a fill is settled *earlier* in the bar than that. A hook
called at settlement time would therefore be handed the exposure the rule had at
the start of the bar, not the exposure the leg just produced — which makes the
notification actively misleading for the one question it exists to answer.

**The account snapshot cannot honestly be re-taken mid-bar.** Marking asserts
the three accounting identities, and doing so at an instant the loop does not
otherwise recognise would make an intra-bar arithmetic state a checkpoint the
engine has to defend. The equity a rule reads inside a fill hook is legitimately
this bar's mark, taken before the fill.

## Options considered

**1. Route fill feedback through `PortfolioObserver`.** The seam exists
([ADR-0021](0021-the-engine-notifies-a-portfolio-observer.md)) and delivers
exactly the right object at exactly the right moment. Rejected, and not
narrowly: ADR-0021's central property is that an observer is *told, never
asked*, and that a run with observers attached produces the same fills as the
same run without them — asserted by test. A strategy that reacts to a fill
changes what is submitted next. Making a strategy an observer would falsify the
one invariant that makes the observer seam safe, and the test asserting it would
have to be deleted to make room.

**2. Leave the hook uncalled and have Module 016 infer fills.** A rule can
compare `context.position(symbol)` between bars and reconstruct what must have
happened. Rejected: the reconstruction is wrong in exactly the cases that matter.
Two legs inside one bar look like one; a fill followed by a protective exit in
the same bar looks like nothing happened; and the *price* of the leg — which is
what a rule needs to place a stop relative to its actual entry — is not
recoverable from a position snapshot at all.

**3. Delete the hook from the protocol.** Honest, and it removes the false
manifest entry. Rejected: it removes the capability rather than the discrepancy,
and Module 016 needs the capability. It would also be a breaking change to a
completed module's public protocol, which is a much larger act than making a
declared hook work.

**4. Call the hook, and refresh only what can honestly be refreshed.** Accepted.

## Decision

`BacktestEngine._settle_fill` calls the strategy's `on_fill` hook after the
position book and the account have moved and after the portfolio observers have
been told, refreshing the context's *position* snapshots first and leaving the
account snapshot as this bar's mark.

Two additions, both narrow:

* `StrategyContext.refresh_positions(positions)` — replaces the position
  snapshots without touching the account state. Four lines, and the mirror of
  the existing `refresh`, which replaces both.
* three lines in `_settle_fill`, guarded on the hook's presence, so a strategy
  without one pays a single set-membership test per leg.

The ordering is fixed and stated: **book and account move, observers are told,
then the strategy.** The rule that produced the order learns about it last, so a
portfolio-level risk control has already seen the leg before the rule can react
to it. `on_trade` continues to fire where it always has, inside the settlement
that closes a round trip and therefore before `on_fill` for the same leg.

One consequence is worth stating rather than discovering: intents queued from
`on_fill` are drained by the bar's ordinary `_drain_intents` step, because every
path that settles a fill runs before the strategy is called. The exception is the
end-of-data liquidation, which happens after the loop's last drain — so
`_discard_pending` was added to report anything still queued once the run has
been closed out, rather than dropping it silently. That completes a promise the
engine's own documentation already made about `on_finish`.

## Consequences

**A declared hook now does what it says.** The manifest entry stops asserting
something untrue, and a rule can react to what actually executed rather than to
what it asked for.

**No result moves.** A strategy without an `on_fill` hook takes exactly the same
path it did before; the two Module 016 additions are inert for it. The existing
engine suite passes unchanged, which is the evidence rather than the intention.

**The observer invariant survives intact.** ADR-0021's "told, never asked" and
its test are untouched, because the strategy is notified through the strategy
protocol rather than through the observer one.

**The account state inside `on_fill` is documented, not silently approximate.**
It is this bar's mark, taken before the fill. A rule needing the post-fill
equity has it on the next bar, which is also when it could next act on it.

**The seam is pinned.** `tests/architecture/test_strategy_boundary.py` asserts
that the engine calls exactly these hooks on a strategy, that `refresh_positions`
does not touch the account, and that the notification order is book, observers,
strategy. A seam that can widen unnoticed is a seam that will.
