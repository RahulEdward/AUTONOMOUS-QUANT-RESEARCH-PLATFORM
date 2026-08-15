# ADR-0019 — Module 014 extends two Module 013 seams rather than duplicating them

* **Status:** accepted
* **Date:** 2026-08-13
* **Supersedes:** nothing
* **Amends:** [ADR-0018](0018-the-engine-declares-the-protocols-it-consumes.md)

---

## Context

[ADR-0018](0018-the-engine-declares-the-protocols-it-consumes.md) put the
execution and cost protocols in `aqrp.engine.protocols` and predicted that
"nothing here needs to change for [Module 014] to arrive". That prediction was
right about seven of the eight protocols and wrong about two details of the
eighth. Building Module 014 found them, and this record says what they were, why
the alternatives were worse, and exactly how far the change goes.

Module 014 has to model five cost components, not three:

```
spread      →  price channel  ┐
slippage    →  price channel  ├─ Module 013 applies one price adjustment
impact      →  price channel  ┘
commission  →  charge channel ┐
fees        →  charge channel ┴─ Module 013 applies one charge
```

and it has to express two things the reference models never needed:

1. **a commission that varies by instrument.** `CommissionModel.commission`
   received `price`, `quantity` and `contract_size` and no symbol. The spread and
   slippage protocols both receive the bar (which carries the symbol) and the
   trading spec, so per-instrument spread and per-instrument slippage were
   already expressible; commission alone was not.
2. **a charge levied on one side only.** Several regulatory fees apply to sales
   and not to purchases. Without the direction, a schedule either charges both
   sides — overstating a round trip — or neither.

Separately, the ledger needed a word for an order refused because the bar could
not absorb it. `RejectionReason` had `UNTRADEABLE_BAR`, which says the bar is
unusable at *any* size, and `CANCELLED`, which is what a strategy asking to
cancel produces. A fill-or-kill order killed by thin liquidity is neither.

---

## Decision

**Two additive extensions to Module 013, and nothing else.**

### 1. Optional context on the commission protocol

`CommissionModel.commission` gains two **optional** parameters, `symbol` and
`side`. `CostModel.charge` gains the same two and forwards them — but only to a
model whose signature declares them, resolved **once at construction** by
`optional_commission_arguments` and stored on the bundle.

```python
# Module 013's four reference models are unchanged and are called as before:
def commission(self, *, price, quantity, contract_size) -> float: ...


# Module 014's symbol-aware schedule declares what it needs, and receives it:
def commission(self, *, price, quantity, contract_size, symbol="", side=None) -> float: ...
```

The engine passes `symbol=order.symbol, side=side` at its one charge call site.

### 2. One new rejection reason

`RejectionReason.INSUFFICIENT_LIQUIDITY`. The engine never produces it; Module
014's liquidity models and its fill-or-kill rule do.

### 3. What was *not* changed

**The engine keeps three cost buckets.** Market impact rides the slippage
channel through `CompositeSlippage`; fees ride the commission channel through
`ChargeSchedule`. `Fill`, `Account`, `FillLedger.totals` and the engine's
end-of-run cost reconciliation are untouched.

---

## Why signature inspection rather than just changing the signature

Adding a required parameter to a protocol every third party implements is a
breaking change: a model written against the old signature raises
`TypeError: unexpected keyword argument 'symbol'` on the first fill of a run
that had been working. Module 013 is complete and its protocols are public
surface, and the platform's compatibility rule is explicit — *a later module
never requires changes to an earlier one*, so anything added after a module
ships must be optional.

Three ways to make it optional were considered.

**Call with the arguments and catch `TypeError`.** Rejected. A `TypeError`
raised *inside* a model — a unit mismatch, a `None` where a float was expected —
would be caught by the same handler and silently reinterpreted as "this model
does not want the symbol", after which it would be called again without it and
would return a *different, plausible number*. A bug that changes a cost and
raises nothing is the worst failure mode in this package.

**Require every model to declare `**kwargs`.** Rejected: it is the same breaking
change wearing a different hat, and it makes every implementation's signature
say less about what it reads.

**Inspect once, forward what is accepted.** Chosen. `inspect.signature` is
called at `CostModel` construction — once per run, not once per fill, which
matters on a ten-million-bar replay — and the result is a tuple stored on the
frozen bundle, excluded from its equality and its fingerprint because it is a
property of a model already recorded there. A model accepting `**kwargs` gets
everything; a model accepting neither is called exactly as it was before this
record existed.

---

## Why fees and impact ride existing channels

The alternative is a fourth and fifth bucket in the engine: `Fill.fee`,
`Account.fees_paid`, a fourth line in `FillLedger.totals`, a fourth term in the
balance identity, and a fourth reconciliation before a result is returned.

That is a real change to Module 013's **accounting**, which is the part of the
engine whose identities are asserted on every bar and whose correctness the
whole platform rests on. It would be justified if the decomposition were
otherwise lost. It is not, for a reason specific to this design: every cost
model here is a **pure function of the fill**, so
`TransactionCostModel.breakdown` recomputes all five components from the
recorded fill exactly — and a test asserts that the engine's three buckets equal
the breakdown's five, summed the same way, over a full run.

So the choice is between changing the engine's asserted accounting identities to
carry information that is already recoverable, or not changing them. The costs:

* **What is lost.** A caller reading `result.costs()` mid-run sees
  `commission` including fees and `slippage` including impact. The five-way
  split requires one call to `recost`.
* **What is gained.** Module 013's accounting is untouched, and a Module 014
  cost model runs on an engine that predates it.

The second is worth more. The gap is stated in `docs/EXECUTION.md` under known
limitations and in `PROJECT_STATUS.md`, not left to be discovered.

**This is reversible.** If Module 015 needs per-bar fee accrual — which it will,
for financing — it owns the accounting layer and can add the bucket then, with
the identities it is already changing. Doing it now would be paying that cost
before knowing its shape.

---

## Consequences

* **`aqrp.engine.costs.optional_commission_arguments` is public surface.** It is
  the single rule for what a commission model is called with, shared by the
  engine's `CostModel.charge` and Module 014's `call_commission_model`, so the
  two cannot drift apart.
* **Every existing commission model still works, unmodified**, including
  third-party ones. Asserted by test with a model whose signature predates this
  record.
* **`RejectionReason` grew a member.** Additive on a `StrEnum`; no existing
  branch changes, and `OrderLedger.rejection_reasons` tallies it like any other.
* **The engine's cost reconciliation is unchanged** and still passes, because
  the composites are transparent to it.
* **Module 014 asked for no new access to `ExecutionContext`** and got none. The
  closed set stayed closed; every field its execution model reads was already
  there.
