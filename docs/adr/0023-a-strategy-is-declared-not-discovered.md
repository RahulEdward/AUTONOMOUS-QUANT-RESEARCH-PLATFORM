# ADR-0023 — A strategy is declared, not discovered

**Status.** Accepted (Module 016).
**Supersedes.** Nothing. **Extends.** [ADR-0017](0017-the-backtest-engine-evaluates-and-does-not-search.md).

---

## Context

Module 016 is the first module in the platform allowed to contain an actual
trading rule. Everything below it is deliberately opinion-free: the engine
replays, the execution models cost, the portfolio accounts and refuses. This is
the layer where somebody finally writes *when to buy*.

It is therefore the layer where a search would most naturally grow, and it would
grow for good reasons. A strategy framework already holds a typed parameter
schema with bounds; enumerating that schema is four lines. It already holds a
registry; iterating it and running each entry is six. It already holds a
translator with a sizing policy; trying two of them and keeping the better one is
a natural afternoon's work. None of those additions look like a research module.
All of them are one.

Modules 013, 014 and 015 each carry a boundary against exactly this
([ADR-0017](0017-the-backtest-engine-evaluates-and-does-not-search.md)), and the
argument has been sharpening as the modules climb. The engine could only choose
*what to evaluate*. The execution layer could choose the cost assumptions a
result is read under, and a cost model chosen to flatter leaves no trace in an
equity curve. The portfolio layer could relax the limit that was about to refuse
a trade, which leaves no trace anywhere.

Module 016 is sharper still, and it is worth being precise about why. The layers
below could distort *how a rule was measured*. A strategy layer that could reach
a search module could distort **what the rule is**. A rule selected from ten
thousand candidates and a rule somebody wrote down are indistinguishable in every
artefact the platform produces — the same specification, the same identity, the
same manifest, the same equity curve — and they warrant completely different
confidence. The only thing that separates them is a record of the search, and the
whole point of a boundary here is that the record cannot be skipped, because the
search cannot happen in this layer at all.

There is a second, quieter failure this guards against. A framework that
"helpfully" adjusted a parameter — rounding a period into a bound, snapping a
threshold to a grid, substituting a default for a size it could not compute — is
searching a one-element neighbourhood on the author's behalf. It leaves no
record either, and it is much easier to write by accident than a grid search is.

## Options considered

**1. No boundary; rely on the layer table.** Layer 6 declares
`allow_intra_layer`, so `strategies` importing `optimization` is a permitted
import as far as layering is concerned. Rejected for the reason ADR-0017 gives
about the engine, with more force: the import that must never happen is exactly
the one the layer table permits.

**2. A boundary listing today's research packages.** Better, and insufficient
alone. A research module invented next year would be numbered above 016 and would
not be on the list.

**3. A boundary with `forbid_later_modules`, plus surface tests.** Accepted.

## Decision

A boundary named `a-strategy-is-declared-not-discovered` is declared in
`architecture.yaml`, protecting `strategies` at module 16, naming
`optimization`, `validation`, `ml`, `experiments`, `research`, `knowledge`,
`memory` and `agents`, and setting `forbid_later_modules: true` — which forbids
every package owned by a module numbered above 016, including ones that do not
exist yet.

The prohibition is stated positively as four properties the module holds, each
enforced by test rather than by review:

**One strategy at a time.** `run_strategy` and `build_request` take one rule and
return one result. Neither accepts a sequence of strategies or of
parameterisations; neither returns more than one result; neither compares, ranks
or selects. N strategies are N calls made by a caller who records what they
tried. This is ADR-0017's rule inherited unchanged, one layer up.

**Parameters are exact.** `StrategyParameters.of` validates against the schema
and refuses anything outside it. Nothing is clamped, rounded, coerced or
defaulted-around: a period of twenty is twenty, and there is no method anywhere
in the package that returns a *different* parameterisation of the same rule — no
range, no grid, no neighbourhood, no sampler. A parameter space is a thing
Module 019 constructs from a schema; the schema itself does not know how to
enumerate itself.

**The registry is a lookup, not a candidate pool.** `StrategyRegistry` maps a
name to a class. It has no scoring, no filtering by performance, no sampling, and
no iteration order but its names' sort order — because an order is the first half
of a selection.

**The reference catalogue is fixtures, not advice.** Four rules with published
conventional parameters, each present to exercise a part of the framework the
others do not. Nothing measures them, nothing compares them, and the module makes
no claim that any of them is profitable.

## Consequences

**The import that must never happen cannot.** A breach is a `boundary` violation
reported with this record's reason, on every commit, in CI, in
`aqrp architecture check` and in `tests/architecture/`.

**It stays true without maintenance.** `forbid_later_modules` is derived from the
module ordinals, which are a topological order of the dependency graph, so a
research module invented in a year is forbidden before anyone remembers to add
it.

**Module 016 keeps a real capability it might have been tempted to grow.** Its
parameter schema is genuinely typed and genuinely bounded — which is exactly what
Module 019 will build a parameter space *from*. The boundary does not weaken the
declaration; it fixes which module is allowed to enumerate it.

**Four surface tests back the four properties.** No public name in the package
promises a search; no callable takes a collection of strategies or returns a
collection of results; the package's source contains no rolling arithmetic, no
calendar and no sizing formula, so it cannot quietly reimplement a lower layer
either; and the registry exposes no ordering but its names'.

**The cost is a real constraint on this module.** Convenience that would have
lived here — "run this rule at these three lengths and show me a table" — belongs
above the boundary and will cost an extra module to reach. That is the trade,
made deliberately: the alternative is a platform in which a searched result and a
written-down result look the same six months later.
