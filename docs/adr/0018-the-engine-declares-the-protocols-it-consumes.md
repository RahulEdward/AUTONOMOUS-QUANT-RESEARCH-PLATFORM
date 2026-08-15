# ADR-0018 — The engine declares the protocols it consumes

* **Status:** accepted
* **Date:** 2026-08-12
* **Supersedes:** nothing
* **Amends:** nothing

---

## Context

Module 013 executes a strategy and hands its orders to an execution model.
Neither exists: the strategy framework is Module 016 and the execution and
transaction-cost models are Module 014, both numbered above the engine and both
forbidden imports under
[ADR-0017](0017-the-backtest-engine-evaluates-and-does-not-search.md).

So the engine has to depend on an abstraction. The question ADR-0017 left open is
*where that abstraction lives*. Two candidates:

1. `aqrp.ports` (layer 5), the platform's declared inversion point;
2. `aqrp.engine` itself (layer 6), owned by the module that consumes it.

The question is not stylistic. It decides which package Module 016 imports, what
`ports` is allowed to mean, and whether the engine's internal vocabulary leaks
downward into a layer the whole platform depends on.

---

## Decision

**The engine declares them, in `aqrp.engine.protocols`.** `Strategy`,
`StrategyLifecycle`, `ExecutionModel`, `SpreadModel`, `SlippageModel`,
`CommissionModel`, `PositionSizer` and `RiskControl` are `typing.Protocol`
classes owned by Module 013. Modules 014 and 016 satisfy them structurally.

```
Module 016 strategies ──implements──▶ aqrp.engine.protocols.Strategy
Module 014 execution  ──implements──▶ aqrp.engine.protocols.ExecutionModel
                                              ▲
                                              │ consumed by
                                     MODULE 013 BACKTEST ENGINE
```

The dependency arrow points at the engine from above, which is the direction the
roadmap already declares (`016 depends_on 013`, `014 depends_on 013`) and the
direction the boundary requires.

`aqrp.ports` keeps its existing meaning and gains nothing. The engine still
reads market data through `ports.market_data.BarRepository` when a caller hands
it a repository rather than a chunk — that part of the inversion is unchanged.

---

## Why not `ports`

**Because the layer rules forbid it, and the reason they forbid it is the real
argument.**

Layer 5 may import only the kernel, the utilities and the domain. A `Strategy`
protocol is not a bare callable: its method receives a `StrategyContext`, which
carries the cursor-bounded `MarketView`, the indicator and feature views, the
account state and the order-collecting surface. Every one of those is a layer-6
concept the engine owns.

Putting `Strategy` in `ports` therefore forces one of two things:

* `ports` imports `engine` — a layer violation the checker rejects; or
* `StrategyContext` and everything it transitively names moves into `domain` —
  which puts a **mutable, order-collecting, cursor-advancing** object into the
  layer whose defining property is that it is immutable and would still be true
  if the platform were rewritten in another language.

The second is the dangerous one, because it type-checks. The domain layer is
what a stored experiment record is made of; a `StrategyContext` is a thing that
exists for the duration of one bar. They have opposite lifetimes and opposite
mutability, and the only thing they would have in common is that somebody needed
an import to resolve.

**And because `ports` already means something specific.** Its docstring is
explicit: everything above depends on the protocols declared there, and
"everything that talks to the outside world — files, databases, vendor APIs,
terminals — implements them from `aqrp.infrastructure`." A strategy talks to no
outside world. A commission model talks to no outside world. Neither is ever
implemented by an adapter, neither is ever substituted for a vendor, and neither
has the property that makes a port a port: that it exists to keep business logic
free of vendor code. Filing them there would make `ports` mean "protocols,
generally", and a layer that means everything constrains nothing.

The distinction is testable and is now a test: `ports` must contain no protocol
naming an application-layer type, and the engine's protocols must not be
importable from `ports`.

---

## Why the consumer owning the interface is right independently

Even with no layer rule, this is the correct placement. The engine is the party
that *calls* a strategy, so the engine is the party that knows what it needs
from one: which methods, in which order, with which guarantees about what the
argument may be read for. An interface owned by the implementer drifts toward
whatever the implementer found convenient; an interface owned by the caller
states a requirement.

It also makes the boundary self-evident when read from either side. Module 016
will import `aqrp.engine` and see a protocol; Module 013 imports nothing and
sees a protocol. There is no third package to keep in sync, and no arrangement
in which the engine could acquire a dependency on a strategy implementation
without the checker noticing.

---

## The alternatives, and why they were rejected

**A new layer-5 package, `aqrp.contracts`, for non-infrastructure protocols.**
Cleaner-sounding than overloading `ports`, and it fails for the same reason:
layer 5 still cannot name `StrategyContext`, so the context still has to move
down. It also adds a package, a roadmap module owner and a layer entry to solve
a problem that has a zero-cost solution.

**Passing plain callables** — `Callable[[StrategyContext], None]` — instead of a
protocol. This removes the placement question entirely and removes with it
everything the engine needs from a strategy that is not "call it once per bar":
the identity and version that go in the reproducibility manifest, the optional
lifecycle hooks, and the ability for `isinstance` to reject an object that
merely happens to be callable. The manifest is the specific loss that decided
it: a run whose record cannot name the strategy version that produced it is not
reproducible, and a bare lambda has no version.

**Defining the protocol in `domain` alongside the existing `Strategy` model.**
`aqrp.domain.strategy.Strategy` already exists — and it is the *recorded* form,
the specification a stored experiment carries, deliberately not executable
(`PROJECT_STATUS.md` lists this as a known limitation). Giving the same name in
the same layer a second, executable meaning would make "a Strategy" ambiguous in
exactly the documents where it must not be. The engine's protocol and the
domain's model stay separate types with separate jobs, and the engine's
`RunManifest` records the strategy's identity and version so a run can be tied
back to the stored specification.

---

## Consequences

* **Module 016 imports `aqrp.engine`.** That is an intra-layer import the
  contract permits and the roadmap already declares. The reverse remains
  forbidden and machine-checked.
* **Module 014 imports `aqrp.engine`** for the same reason. The engine ships
  *reference* implementations of the cost and execution protocols — a fixed
  spread, a fixed and a proportional slippage, three commission shapes and one
  execution model — because a protocol with no implementation cannot be tested
  and an engine with no cost model cannot run. Module 014 owns the *catalogue*:
  latency, queue position, partial fills driven by traded volume, rejections,
  market impact. This is the same division ADR-0015 drew between Module 011's
  kernels and Module 012's conventions, and it is stated in `docs/BACKTEST.md`
  so 014 does not re-implement what it should be extending.
* **`ports` is unchanged**, and a test now pins the property that justified
  leaving it alone.
* **A strategy is structurally typed.** It need not inherit anything, so a
  future Module 016 base class, a dataclass and a hand-written object in a test
  are all strategies if they satisfy the protocol. The engine validates the
  object against the protocol at submission and raises a typed
  `StrategyContractError` naming the missing member, rather than failing on the
  first bar with an `AttributeError`.
* **The protocols are part of Module 013's public surface** and therefore change
  under the platform's compatibility rule: a later module never requires changes
  to an earlier one, so a method added to `Strategy` after 016 ships must be
  optional.
