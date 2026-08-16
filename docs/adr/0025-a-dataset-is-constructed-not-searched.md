# ADR-0025 — A dataset is constructed, not searched

**Status.** Accepted (Module 017).
**Supersedes.** Nothing. **Extends.**
[ADR-0017](0017-the-backtest-engine-evaluates-and-does-not-search.md),
[ADR-0023](0023-a-strategy-is-declared-not-discovered.md).

---

## Context

Four boundaries already exist, around the engine (013), the execution models
(014), the portfolio (015) and the strategy framework (016). Each protects a
layer that sits underneath every research module and could, if it could reach
upward, quietly choose something that flatters a result. The argument has
sharpened at each level:

* the engine could choose **what was evaluated**;
* the cost models could choose **the assumptions a result is read under**, and a
  cost model chosen to flatter leaves no trace in an equity curve;
* the portfolio could relax **the limit that was about to refuse a trade**, which
  leaves no trace anywhere;
* the strategy framework could choose **what the rule is**, and a rule selected
  from ten thousand candidates is indistinguishable in every artefact from a rule
  somebody wrote down.

Module 017 is the fifth, and it is different in scope rather than in kind. The
four below decide how one rule is expressed and measured. A dataset decides
**what the world was** for every rule measured on it. Every result the platform
will ever produce is a function of a dataset, so a dataset chosen to suit an
answer contaminates not one result but every result derived from it — and
contaminates them in a way that survives every validation gate above, because the
gates all run on the same contaminated substrate.

The temptation here is stronger than in any layer below it, and it does not look
like searching. Consider what a dataset engine already holds: a feature
catalogue, a warm-up account that says which features are costing sample, a
missing-data report that says which instruments have gaps, a split resolver, and
an alignment policy that changes the sample size by a factor of two. Four lines
in this package could:

* drop the features whose warm-up costs the most rows, "to keep the sample";
* choose the alignment policy that yields more rows;
* pick the timeframe with the most complete data;
* move a split boundary so that no segment is uncomfortably short.

Not one of those looks like a research module. All of them are one. Each is a
choice made against a property of the data, made without a record, and each is
the beginning of a search over datasets.

There is a second, quieter failure. A dataset engine that could import the
engine, the cost models, the portfolio or the strategy framework could evaluate a
rule *while building the dataset* — and then the four bullets above stop being
heuristics and become an optimiser with a real objective. A sample selected
because a rule did well on it produces a specification, an identity, a manifest
and a snapshot that are all completely ordinary.

## Options considered

**1. No boundary; rely on the layer table.** Layer 6 declares
`allow_intra_layer`, so `datasets` importing `optimization` is a permitted import
as far as layering is concerned. Rejected for the reason ADR-0017 gives: the
import that must never happen is exactly the one the layer table permits.

**2. A boundary forbidding only the modules above.** This is what ADR-0017 and
ADR-0023 do, and it is not sufficient here. Modules 013–016 are *below* 017 and
so are permitted by `forbid_later_modules`, yet they are precisely the machinery
that would turn a heuristic into an objective function. Rejected as too narrow.

**3. A boundary forbidding the evaluation layers as well as the research
layers.** Accepted.

## Decision

A boundary named `a-dataset-is-constructed-not-searched` is declared in
`architecture.yaml`, protecting `datasets` at module 17. It names `engine`,
`execution`, `portfolio`, `strategies`, `statistics`, `optimization`,
`validation`, `ml`, `experiments`, `research`, `knowledge`, `memory` and
`agents`, and sets `forbid_later_modules: true` — which forbids every package
owned by a module numbered above 017, including ones that do not exist yet.

Forbidding the four layers *below* is the part that distinguishes this boundary
from the ones it extends, and it costs the module nothing: a dataset is defined
by its data and its transformations, and there is no legitimate reason for its
construction to consult a fill model, a position ledger or a trading rule.

The prohibition is stated positively as five properties the module holds:

**The specification is exhaustive and the builder chooses nothing.**
`DatasetSpec` names the universe, the coverage, the timeframe, the alignment
policy, the missing-data policy, the adjustment, every feature, every indicator,
every label and the split. `DatasetBuilder` resolves exactly that declaration.
There is no code path in the package that adds a column, removes one, changes a
policy or moves a boundary in response to anything it observed in the data.

**Nothing is inferred that changes what a study measures.** There is no default
missing-data policy and no default alignment for a multi-instrument universe —
both are required arguments, because a guess is a choice made on the study's
behalf without a record. What is defaulted is inconsequential: the bar columns,
the warm-up policy's recording behaviour, and a specification's own version.

**The failure mode is refusal, never repair.** A gap the policy rejects, an
alignment that selects no instants, a split boundary outside the data, a
reference instrument with no bars, an adjustment the engine could not apply, a
purge narrower than the label horizon — each raises. None is clipped, widened,
narrowed or worked around. A dataset silently adjusted to fit is a study
reporting on a sample nobody chose.

**One specification produces one dataset.** `build_dataset` takes one
specification and one source and returns one dataset. Nothing in the package
accepts a collection of specifications, returns a collection of datasets, or
compares two. N datasets are N calls made by a caller who records what it tried
— ADR-0017's rule, inherited unchanged, four layers up.

**Selection is not scored.** `DatasetSchema`, `WarmupAccount` and
`AlignmentReport` *measure* the dataset — how many rows are usable, which feature
costs the most warm-up, how complete the panel is. None of those figures is used
by this package to decide anything. They are reported, and reported precisely so
that the module above can make the choice *with a record*.

## Consequences

**The import that must never happen cannot.** A breach is a `boundary` violation
reported with this record's reason, on every commit, in CI, in
`aqrp architecture check` and in `tests/architecture/`.

**It stays true without maintenance.** `forbid_later_modules` derives from the
module ordinals, which are a topological order of the dependency graph, so a
research module invented in a year is forbidden before anyone remembers to add
it.

**Module 017 keeps every capability a search would need, and cannot use them.**
The warm-up account names the widest column, the alignment report names the
completeness, and the split resolver reports what a purge removed. That is
deliberate: a search *should* be able to see these numbers. The boundary fixes
which module is allowed to act on them.

**The cost is a real constraint.** Convenience that would naturally live here —
"build this dataset at three timeframes and show me which has the most usable
rows" — belongs above the boundary and will cost an extra module to reach. That
is the trade, made for the same reason ADR-0023 makes it: the alternative is a
platform in which a chosen sample and a declared sample look identical six months
later, and every result derived from either is equally impossible to audit.

**There is one asymmetry worth naming.** A dataset that could reach a research
module is worse than a strategy that could, because the contamination is
*shared*. A searched rule taints one result. A searched dataset taints every
result computed on it, including the validation that was supposed to catch the
searched rule.
