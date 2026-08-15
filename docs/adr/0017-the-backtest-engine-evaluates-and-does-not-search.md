# ADR-0017 — The backtest engine evaluates one strategy and does not search

* **Status:** accepted
* **Date:** 2026-08-12
* **Supersedes:** nothing
* **Amends:** nothing

---

## Context

The platform's stated purpose is the autonomous discovery, validation and
productionisation of trading strategies. Modules 016 and 018–025 will generate
hypotheses, mutate them, explore parameter spaces, rank the survivors and learn
from what they found. Some of them will do so across thousands or millions of
candidates.

Module 013 sits underneath all of that. Every one of those modules will get its
numbers from it.

There is a natural and entirely reasonable-sounding pressure on a module in that
position. A caller wants to sweep a parameter, and the engine already has the
data loaded, the indicators computed and the loop warm — so the sweep goes
*inside* the engine, where it is fastest. A caller wants the better of two exit
rules, and the engine can evaluate both in one pass. A caller wants a result
that is not obviously broken, so the engine drops the trades that could not have
been filled. Each step is locally sensible. The end state is an engine that
decides what it evaluated, and nobody can reconstruct what it rejected.

That end state is unrecoverable rather than merely untidy. Selection bias
introduced by a search that was not recorded cannot be corrected afterwards,
because the information needed to correct it — how many candidates were tried,
and which — was never written down. A backtest is worth exactly as much as the
account of how it was produced.

The layer contract does not prevent this on its own. Layer 6 declares
`allow_intra_layer`, so `engine` importing `optimization`, `ml` or `research` is
a permitted import today. The rule that is needed is not "what may this package
import" but "what must this package never import, whatever the layer says".

---

## Decision

**Module 013 is an evaluation layer, not a research layer. It executes exactly
the one strategy and the one configuration it is handed, and returns a
deterministic, auditable result.**

Concretely, the engine must never:

* generate, discover, mutate or evolve a strategy;
* search, sweep or optimise a parameter — including walk-forward, genetic and
  Bayesian search, and hyperparameter tuning;
* rank strategies, or select a "best" one;
* apply AI or ML to strategy discovery;
* silently change entry rules, exit rules, stops, targets, sizing, execution
  assumptions or cost assumptions;
* remove, filter or re-weight trades to improve a result.

Any parameter change arrives from the caller as a new, separately identifiable
`BacktestRequest`. Two configurations are two backtests, both recorded.

The pipeline the engine sits in the middle of:

```
strategy generation → future research modules → ONE explicit strategy
                                                       ↓
                                            MODULE 013 BACKTEST ENGINE
                                                       ↓
                                              DETERMINISTIC RESULT
                                                       ↓
                                   future validation / research modules
```

**The prohibition is executable.** `architecture.yaml` gains a `boundaries:`
section, and the first boundary declares that `engine` may not import
`strategies`, `optimization`, `validation`, `ml`, `experiments`, `research`,
`knowledge`, `memory` or `agents`, and additionally may not import any package
owned by a roadmap module numbered after 013. `aqrp.architecture.checker`
reports a breach as a `boundary` violation, which fails
`scripts/check_architecture.py`, `aqrp architecture check`, the pre-commit hook,
CI, and `tests/architecture/test_research_boundary.py`.

---

## Why a new kind of rule, rather than the layer table

The layer table is **permissive**: a layer enumerates what its members *may*
import, and `allow_intra_layer` is a single switch covering every pairing inside
the layer. Expressing "engine may import sessions but never optimization" in
that vocabulary requires turning `allow_intra_layer` off for layer 6 and
enumerating each of the twenty-two application packages' permitted siblings —
roughly four hundred entries, most of them noise, and every one of them a thing
somebody must get right when adding a package.

A boundary is the **prohibitive** counterpart, and it is checked even where the
layer table permits the import. Two instruments, because there are two kinds of
rule: what a package is built on, and what it must never reach for.

`forbid_later_modules: true` is the part that matters most in the long run. A
denylist of nine package names is correct today and silently wrong the day
somebody adds Module 034 — Strategy Hypothesis Generator. Module numbers are a
topological order of the dependency graph, so a research module is by
construction numbered after the engine it calls, and forbidding the whole
forward set keeps the rule true without anyone having remembered to maintain it.

---

## The alternatives, and why they were rejected

**A documented convention.** Write the rule in `ARCHITECTURE.md` and rely on
review. This is what the platform rejected in ADR-0001 for layering, for the
same reason: an architecture that is only described is wrong within a quarter.
The pressure described above is strongest exactly when review is weakest — under
a deadline, in a large diff, from a contributor who is optimising something real.

**Put the sweep in the engine and record it.** Keep the loop where the data is
hot, and have the engine emit a record of every candidate it evaluated. This is
faster than the alternative and it is a real cost being paid: a caller sweeping
a hundred parameters re-enters the engine a hundred times and reloads or re-uses
its data through the ordinary interface.

It was rejected because it makes the trustworthy layer and the searching layer
the same code. The property that makes Module 013 useful to Module 022 is not
that it is fast — it is that its result does not depend on anything Module 022
did. An engine that can search has to be *audited* to show that this particular
run did not, on every run, forever. An engine that cannot search is audited once,
here, by a test.

The performance argument is also weaker than it looks. The expensive part of a
sweep is the loop, not the entry; the engine is designed so N configurations are
N independent calls, which is what makes them independently cacheable,
independently reproducible and trivially parallel in the caller — and a caller
that owns the parallelism is Module 022's job, which is why
`research.max_workers` is validated and unused today.

**A runtime guard rather than a static one.** Have the engine refuse at run time
to be called in a loop, or detect that its caller is a search. Unimplementable in
any honest form — a loop over one-strategy calls is exactly the legitimate usage
Module 022 needs — and it would put the check in the code path it is meant to be
independent of.

---

## Consequences

* **The engine defines the protocols it consumes; it does not import their
  implementations.** The strategy it executes and the execution model it hands
  orders to arrive as protocols satisfied by Modules 016 and 014, both of which
  are numbered after 013 and are therefore forbidden imports. Those protocols
  live in `aqrp.ports` or in `engine` itself. This is the same inversion the
  platform already applies to market data.
* **The N-strategy API shape is decided now and implemented never here.** The
  engine's entry point takes one `BacktestRequest` and returns one result.
  Submitting N is N calls, made by a caller that owns the loop, the ordering and
  the record of what it tried.
* **Determinism is a contract, not an aspiration.** For the same dataset and
  dataset hash, strategy version, configuration, execution model, cost model,
  seed and engine version, the result is identical to the documented numerical
  tolerance. A profitable run and an unprofitable run are executed identically;
  the engine has no notion of a preferred outcome.
* **`validation` is on the denylist, which may read oddly.** Module 018 owns
  walk-forward analysis and Monte Carlo resampling — both of which are searches
  over configurations, whatever they are called. They belong above the engine
  and they call it.
* **A boundary must cite a decision record that exists**, checked when the
  contract loads. A prohibition whose reason has been deleted is a prohibition
  somebody deletes next.
* **A `TYPE_CHECKING`-guarded import still breaches a boundary.** Importing
  `Optimizer` for a type annotation means the engine's surface mentions the
  optimiser, which is the coupling the rule exists to prevent.
* The rule is enforced from today, while `engine` is still empty. That is the
  cheapest moment it will ever be enforced at, and the only one at which it costs
  nothing to satisfy.
