# ADR-0026 — Data validation is Module 018, and it judges data rather than profitability

* **Status.** Accepted
* **Date.** 2026-08-18
* **Supersedes.** Nothing.
* **Amends.** The roadmap ordinals 018–034 and the package ownership recorded for
  the former Module 019.

## Context

Modules 006 to 017 turn vendor files into a fingerprinted
`instrument × timestamp × column` dataset. Every layer above them — performance
statistics, robustness testing, optimisation, machine learning, orchestration —
computes on that dataset and reports numbers derived from it. None of them can
detect the failures that matter most, because none of those failures produces an
error:

* a bar whose high is below its low is a perfectly ordinary row;
* a split whose purge is one bar narrower than the label horizon is a perfectly
  ordinary set of segments;
* a label that reached the feature set is a perfectly ordinary column;
* an unapplied stock split is a perfectly ordinary fifty per cent move.

Each produces a plausible equity curve, a plausible metric and a plausible
report. The platform therefore needs a quality-control layer between Module 017
and everything above it, and it needs one *before* the first module that draws a
conclusion from a dataset — which is Module 018 in the roadmap's topological
ordering.

Two problems had to be resolved before it could be built.

**The ordinal 018 was taken.** It named Performance Statistics, which is planned
rather than built.

**The package name `validation` was reserved.** It belonged to the planned
Module 019, *Validation & Robustness* — walk-forward analysis, combinatorial
purged cross-validation, deflated Sharpe, probability of backtest overfitting.
`architecture.yaml` enforces that every top-level package is produced by exactly
one roadmap module, so two modules could not both claim it.

## Decision

**1. Data validation is Module 018 and owns `aqrp.validation`.**

It sits directly above Module 017 and directly below every module that draws a
conclusion. Its scope is one question — *can this dataset be trusted for the
intended research purpose?* — answered as a typed, deterministic, reproducible
report over composable rules.

**2. The planned tail 018–034 is renumbered 019–035.**

Every module moved was `planned`. No completed module (001–017) was renumbered,
merged or removed, so the platform's standing change-control rule is untouched.
The ordinals remain a topological order of the dependency graph: data validation
depends on 007, 008, 010, 011, 012 and 017 and on nothing above it, so 018 is
where it belongs and appending it would have put an edge in the wrong direction.

**3. The former Module 019 becomes Module 020 and owns `aqrp.robustness`.**

Its name is now *Strategy Validation & Robustness*, and the rename is a
clarification rather than a concession to the collision. The two modules ask
different questions of different objects:

| | Module 018 | Module 020 |
|---|---|---|
| Object | a **dataset** | a **result** |
| Question | is the data sound? | is the number real? |
| Evidence | schemas, timestamps, prices, calendars, splits | walk-forward, CPCV, permutation, deflated Sharpe |
| Failure | the data is wrong | the strategy is overfit |

Calling both of them "validation" was the ambiguity; the package names now carry
the distinction. `src/aqrp/robustness/` is created as a reserved stub carrying
the scope and boundary, exactly as `validation` was before this ADR.

**4. Module 018 may not import the evaluation layers below it, nor any research
module above it.**

Declared in `architecture.yaml` as the boundary
`validation-judges-data-not-profitability`, enforced as a `boundary` violation,
and forbidding `engine`, `execution`, `portfolio`, `strategies`, `statistics`,
`robustness`, `optimization`, `ml`, `experiments`, `research`, `knowledge`,
`memory`, `agents` and every package owned by a later module.

## Consequences

**A dataset can be refused before anything computes on it.** The gate is
explicit — `report.require_valid()` — and it fails closed: a fatal finding stops
consumption under every profile, and the research, backtest and strict profiles
additionally block on errors.

**The validator cannot be tuned against a P&L.** This is the whole force of the
boundary and it is the same argument ADR-0025 makes for Module 017, applied one
layer up. A validator that could read a backtest result could have its thresholds
moved until it certified whatever made money, and a threshold fitted to a return
series is indistinguishable in every artefact from a threshold somebody wrote
down in advance. Consequently: no rule in this package searches, ranks or
optimises anything; every threshold is configuration with a documented default
chosen to be quiet rather than accurate; and no default was chosen by measuring
anything.

**An anomaly is never a verdict.** Distribution-based rules report under a
distinct `ANOMALY` category, at a warning, with a confidence below 1.0 and with
the threshold that produced them in the finding. A twelve-sigma return is what an
index does when a war starts, and a validator that refused it would refuse the
days a study most wants.

**Nothing is corrected.** Not sorted, not de-duplicated, not repaired, not cast,
not filled. Correction is an explicit transformation with an audit trail and it
lives in Module 007's cleaning pipeline. A validator that silently sorted a
series would produce a dataset that passed and a manifest that no longer
described the file it was built from.

**Documentation and cross-references moved.** `docs/ROADMAP.md`,
`docs/ARCHITECTURE.md` and every prose reference of the form "Modules 019–026"
were renumbered with the ordinals. The cost is a one-time edit across the planned
tail; the alternative — leaving data validation numbered 035 — would have put a
module that nothing depends on above eighteen modules that depend on it.

**A three-way naming proximity now exists**: `quality` (Module 007, one series),
`validation` (Module 018, one dataset) and `robustness` (Module 020, one result).
The boundary between the first two is the object they judge, and it is stated at
the top of both packages. This is the accepted cost of the decision; the
rejected alternative was naming this package `datavalidation`, which avoided the
collision and left `validation` meaning "result validation" — a worse outcome,
because *validation* unqualified is what a reader looking for data checks will
try first.

## Alternatives rejected

**Append data validation as Module 035.** Zero renumbering, and the repository
has a precedent for appending (ADR-0013 placed the columnar store at the end).
Rejected because the precedent's justification does not apply: the store was
appended precisely because *nothing depends on it*, whereas every evaluation and
research module depends on the data being sound.

**Keep `validation` for the planned robustness module and name this
`datavalidation`.** Rejected as above: it optimises for not touching a planned
module at the cost of the name a reader will reach for first.

**Fold the checks into Module 007's `quality` package.** Rejected because the
objects differ. Module 007 judges a `BarChunk` — one series, no schema, no
features, no labels, no splits, no identity. More than half of Module 018's rules
have nothing to read on a bar chunk, and the half that would fit would drag
Module 007 into depending on Modules 010, 011, 012 and 017, all of which sit
above it.
