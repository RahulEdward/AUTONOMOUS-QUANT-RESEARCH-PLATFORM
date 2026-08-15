# ADR-0014 — Feature engineering precedes the indicator engine

* **Status:** accepted
* **Date:** 2026-08-07
* **Supersedes:** nothing
* **Amends:** [ADR-0012](0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)

---

## Context

The roadmap ordered the two computation modules Indicator Engine (011) then
Feature Engineering Framework (012), with an edge from the first to the second:
features were to be built *on* indicators, and `features`' package docstring said
so.

That edge is the wrong way round, and the reason is visible the moment either
one is specified concretely.

**An indicator is a named feature with a published convention.** RSI(14) is a
14-period rolling mean of positive and negative price changes, combined by a
fixed formula, computed on a Wilder rather than a simple average. Every noun in
that sentence — rolling mean, price change, exponential average with a stated
decay — is a feature-engineering primitive. There is no computation an indicator
performs that a feature pipeline does not already have to perform for something
else, and there is a great deal a feature pipeline performs that no indicator
needs: winsorisation, cross-sectional ranking, lag construction, label
construction, scaling, a dependency graph, a cache keyed on a fingerprint.

**Building indicators first therefore duplicates the kernels.** The indicator
engine would grow its own rolling mean, its own true range, its own exponential
average and its own warm-up accounting, and the feature engine — arriving a
module later and needing all four for things that are not indicators — would
either import them from a package whose public surface is a catalogue of named
studies, or write them again. The first makes the indicator engine's *internals*
a public API by accident; the second is the duplicate implementation the standing
quality gate forbids.

**The dependency the other way is real and narrow.** An indicator engine built on
a feature engine declares the inputs it needs, the warm-up it requires and the
window it reduces over, and gets the vectorised path, the incremental path, the
dependency graph, the cache and the leak check for free. What it adds is the
part that is genuinely its own: the named conventions, the reference values those
conventions must match to 1e-9, and the incremental update rule.

Module 011 was also, separately, the module the platform needed next. Modules 013
(engine), 016 (strategies) and 020 (ML) all consume features; only 016 consumes
indicators.

---

## Decision

Module 011 becomes **Feature Engineering Engine**, owning `features`,
complexity **XL**.

Module 012 becomes **Indicator Engine**, owning `indicators`, complexity **L**,
and depends on 011.

The dependency edge between them is inverted: `indicators` may import `features`,
and `features` may not import `indicators`. Both are layer 6, which declares
`allow_intra_layer`, so the edge is legal and one-directional in the same way
`resampling` → `sessions` is.

Module 016 (Strategy Framework) depends on both, unchanged. Module 020 (Machine
Learning Layer) depends on 011, which is now the feature engine — the module it
always meant.

Both modules were **planned** when this was decided, so under the standing rule
in [ADR-0012](0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)
a swap of two planned ordinals needs only the ordinary record. This ADR exists
because inverting a dependency edge is a design decision with a rejected
alternative, which the general rule in
[`ARCHITECTURE.md` §6](../ARCHITECTURE.md) requires be recorded regardless of
which modules it touches.

---

## The boundary between the two, stated once

The line is **convention**, not computation.

`features` (011) owns every *computation*: the rolling kernels, the transforms,
the graph, the cache, the pipeline and the catalogue of families — price,
return, volatility, momentum, trend, volume, range, gap, session, time, regime,
liquidity, statistical, correlation. A feature is identified by a fingerprint of
its factory name and parameters, and nothing in the package claims that any
particular parameterisation is standard.

`indicators` (012) owns every *published convention*: that RSI is 14 periods on a
Wilder average, that MACD is 12/26/9, that Bollinger bands are two standard
deviations of a 20-period simple mean, and that each of those matches a named
reference implementation to 1e-9. It also owns the incremental update path, which
a feature pipeline does not need — a pipeline computes a whole series at once and
a live engine updates one bar at a time.

The test of which package something belongs in: *would a practitioner argue about
the parameter?* A rolling standard deviation has no canonical window and is a
feature. A Bollinger band has a canonical window, and being wrong about it makes
the output not-a-Bollinger-band, which is an indicator.

Module 011 ships `momentum` and `volatility` families that include
Wilder-averaged true range and a relative-strength computation. Those are the
*kernels*; they take their window as a parameter and make no claim about which
one is right. Module 012 will bind them to their conventions and to the reference
values that prove the binding, and will not reimplement them. This paragraph is
the commitment that it will not.

---

## What was rejected

**Keeping the original order and letting the feature engine wait.** It would have
delayed the module that Modules 013, 016 and 020 all consume behind the one only
016 consumes, in order to preserve an edge that is itself the error.

**Merging the two into one module.** They have different completion criteria and
the criteria are what makes each provable. The feature engine's is that a set
reconstructs bit-identically from its recorded specification; the indicator
engine's is that every indicator matches a reference implementation to 1e-9 and
that its incremental and vectorised paths agree exactly. One module would have
had one criterion, and the weaker of the two would have won. The dependency is
also strictly one-directional, which — as with `sessions` and `resampling` —
argues for two modules rather than one
([ADR-0012](0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)).

**Renumbering the modules after 012 as well.** Nothing required it: the swap is a
transposition of two adjacent ordinals, every dependency edge in the roadmap
still points at a lower number, and `tests/architecture/test_contract.py` proves
it on every commit.

**Putting the rolling kernels in `utils` (layer 1).** They are numerically
opinionated — the variance kernel centres before accumulating because the naive
cumulative-sum form loses precision on a price series, and the choice is a
judgement about the data rather than a general-purpose helper. `utils`'
membership test is "could this be lifted into a standalone library without
dragging a platform concept with it", and a kernel tuned for a float64 price
level of 1.08 does not pass it.

---

## Consequences

* `architecture.yaml` swaps the names, packages, complexities and dependencies of
  modules 011 and 012. `features` is owned by 011 and `indicators` by 012.
* `src/aqrp/features/__init__.py` no longer describes itself as depending on
  indicators; `src/aqrp/indicators/__init__.py` now declares the dependency and
  states the convention/computation boundary above.
* `ROADMAP.md` §Phase III reorders the two entries and records the boundary.
* Module 016's dependency list is unchanged (`[11, 12, 13, 14, 15]` still names
  both); Module 020's `[12, 18]` becomes `[11, 18]`, which is the same module it
  always meant.
* `tests/architecture/test_contract.py` asserts the completed prefix is 1–11.
