# ADR-0028 — Robustness validates, and does not search

* **Status.** Accepted
* **Date.** 2026-08-19
* **Supersedes.** Nothing.
* **Amends.** Module 020's scope and dependencies, as
  [ADR-0026](0026-data-validation-is-module-018.md) left them. The ordinal and the
  package are unchanged. This record adds the eighth research boundary, widens the
  declared dependencies from `[16, 19]` to `[13, 14, 16, 17, 18, 19]`, and moves
  four capabilities the roadmap listed under 020 out of it — see §5.

## Context

Module 019 produces judgement-shaped numbers. Module 020 is the first module that
*acts* on them: it takes a completed result, applies perturbations, and reports how
the numbers moved. Everything above it — optimisation, ML, orchestration —
consumes that report and decides things on the strength of it.

That position creates four problems which had to be resolved before a line was
written.

**A perturbation can be chosen after the fact, and the artefact looks identical.**
This is the central problem and it is worse here than anywhere below. Module 013
could only ever choose *what* to evaluate; Module 016 could choose what a rule
*was*; Module 019 could choose *which number to report*. A robustness layer can
choose **the test itself** — and "remove the top 5 winners" and "remove however
many winners it takes to break this" produce byte-identical tables. So does "the
result survives +50% slippage" against "+50% is the largest multiplier it
survives". There is no downstream analysis that can recover the difference, because
the information needed to recover it was never written down.

**Withholding a trade invalidates the equity curve, and the replacement is not
neutral.** The recorded curve is what happened, and what happened included the
trade. Any trade-influence scenario must therefore reconstruct a path — and on a
strategy that holds positions for weeks, the difference between the recorded curve
and a curve rebuilt from closed trades is routinely *larger* than the difference
the scenario is testing. Compare a reconstruction against a recorded curve and the
report attributes the reconstruction to the perturbation.

**A masked selection is discontinuous, and the gap has no neutral treatment.** A
regime, a session, an exclusion set: each leaves scattered blocks, and the return
between two blocks happened outside the selection. Dropping the rows and letting
the curve link across the gap attributes an out-of-regime move to the regime.
Holding equity flat preserves the timeline and dilutes every sample size with
zeros. Both are defensible; neither is right for every question; and a module that
picked one silently would be making a modelling choice inside a tool whose purpose
is to expose modelling choices.

**A summary number can be sorted.** A "robustness score" is the obvious deliverable
and it is the one thing this module must not produce, for a reason given in §4.

## Decision

### 1. Module 020 carries the eighth research boundary, and it runs only upward

`aqrp.robustness` may not import `optimization`, `ml`, `experiments`, `research`,
`knowledge`, `memory` or `agents`, nor any package owned by a roadmap module
numbered after 020. Declared in `architecture.yaml` under `boundaries:` and
machine-checked as a fourth class of violation.

Like Module 019 and unlike Modules 017 and 018, it is **permitted** the evaluation
layers below it — the engine, the cost models, the portfolio, the strategy
framework, the dataset engine, the data validator and the statistics engine —
because completed evidence is precisely what it reads. The declared dependencies
widen to `[13, 14, 16, 17, 18, 19]` accordingly: 013 for the source result, 014 for
re-costing, 016 for the strategy identity, 017 for the dataset identity, 018 for
the data-quality findings and 019 for every number.

What the package must never do is stated positively as well: it does not generate,
mutate, rank, score, select or optimise a strategy; does not search a parameter
space, a window, a start date, a multiplier or a threshold; does not run a strategy
at all; does not choose which perturbation to apply; and does not modify the result
it is handed.

**The boundary is backed by a structural property, not only by a rule.** An
*applier* — the function that derives a perturbed view — is handed a specification
and a context, and has no path to a measurement. `RobustnessContext.measure` exists
for the analyser, and no applier in the package calls it. A perturbation that
cannot see a number cannot be chosen to produce a good one, so the prohibition is
enforced by the shape of the call graph and not merely asserted in a docstring.

### 2. Every perturbation is a value the caller wrote down

`PerturbationSpec` is a frozen dataclass: a kind from a closed vocabulary, a
JSON-ready parameter mapping, a provenance, a name. It holds no callable, no
closure and no live object, so it fingerprints, serialises and re-runs.

There is **no API anywhere in the package that generates scenarios**. No `sweep`,
no `grid`, no `range`, no `product`, no `expanding`, no `split`. A caller who wants
nine slippage multipliers writes nine specifications; a caller who wants twelve
rolling windows writes twelve; a caller who wants a train/validation/test split
writes three date windows. All of them appear individually in the result under
their own identifiers.

This is the anti-optimisation mechanism at the specification layer, and the
inconvenience is the point: **a scenario the caller did not write down cannot
exist.**

One consequence is worth naming. Parameter sensitivity is therefore *not* a
scenario this module can run. It cannot vary `period` from 10 to 30, because it
cannot run a strategy. A parameter scenario is a completed result the caller
produced, registered on the context by name and labelled with the values that
produced it; this module measures it and records the configuration. A robustness
engine that could run a strategy under a parameter it chose is one step from a grid
search, and a grid search whose evaluations are not all recorded is exactly the
machine Module 021 exists to build *with* recording.

### 3. Provenance is a first-class field, and an undeclared one is not assumed innocent

`Provenance` has four members: `PREDEFINED`, `USER_SPECIFIED`, `DATA_DEPENDENT`,
`UNDECLARED`. Every scenario carries one, it is in the scenario's fingerprint, and
it is counted in the fragility summary and printed in every rendering.

Two decisions inside this are deliberate.

**The provenance is in the identity.** The same window declared predefined and
declared data-dependent are two different scenarios, because they are two different
pieces of evidence. A cache that served one for the other would erase the
distinction the field exists to record.

**`UNDECLARED` is not `PREDEFINED`.** A caller who says nothing gets "unknown", the
result warns how many such scenarios it holds, and nothing anywhere upgrades
silence to innocence. The flattering default is available and is not taken.

A `DATA_DEPENDENT` scenario is never refused and never counted as independent
evidence. `RobustnessResult.data_dependent()` returns them, and
`DATA_SNOOPING_NOTE` is on every result.

### 4. There is no robustness score, and no default threshold

**No score.** No weighted index, no 0-100 rating, no letter grade, no composite.
The reason is the boundary: the moment a single number summarises ninety scenarios,
two strategies can be sorted by it, and a robustness layer that sorts strategies is
a selection mechanism. Worse, the weights in such a score are free parameters —
whoever picks them decides which fragilities matter, and picking them after seeing
the scenarios is an optimisation nobody would recognise as one.
`FragilitySummary` counts; the reader judges.

**No default threshold.** Not a minimum Sharpe, not a maximum drawdown, not a
maximum tolerable degradation. A caller who supplies none gets numbers and no
verdict, and that is the intended output rather than an incomplete one: there is no
Sharpe ratio that is good for every strategy at every horizon in every currency,
and a published default would be quoted as though there were. Where thresholds
*are* supplied, four things are recorded per evaluation — the rule, the scenario,
the observed value, the outcome — so a reader can disagree with the threshold as
well as with the strategy.

**An unevaluable rule is `UNDEFINED`, never a pass.** This is the most consequential
line in the module. A scenario that destroyed the trade ledger is exactly the one
whose profit factor cannot be computed, so treating an unmeasurable metric as
satisfying its threshold would make the most fragile scenarios the ones that pass.
The same rule applies to scenarios: `SKIPPED`, `UNDEFINED` and `FAILED` are separate
statuses, each carrying a reason, each counted separately, and none of them hidden.

### 5. Four capabilities the roadmap listed under 020 are not in it

The roadmap's Module 020 entry named walk-forward analysis, combinatorial purged
cross-validation with embargo, Monte Carlo permutation, the deflated Sharpe ratio
and the probability of backtest overfitting. Four of those are **deferred**, and
the deferral is a decision rather than an omission.

Every one of them is a **significance claim**: a p-value, a corrected statistic, a
probability. Each rests on a distributional model of what a strategy's returns are,
and each is quoted downstream as though the model were a fact. They also share a
precondition — an honest trial count, aggregated per question — which is precisely
what this module now produces and nothing before it did.

So Module 020 delivers the deterministic layer: explicit perturbations, explicit
comparisons, explicit thresholds, recorded provenance and a recorded trial count,
with **no correction and no significance claim of any kind**. `MULTIPLE_TESTING_NOTE`
is on every result saying so, in the stored document rather than only in the
documentation, because a result read five years from now will be read without the
documentation.

The inferential layer — deflated Sharpe, PBO, permutation tests, CPCV — is deferred
to a later module built on top of this one. Building it here would have meant
computing a correction inside the layer being corrected, and a correction whose
trial count comes from the same code that chose the trials is not a correction.

Walk-forward is a special case: its *mechanism* is here (chronological segments,
rolling windows, out-of-sample measurement), and what is absent is the part that
re-fits a parameter on each fold — which is a search, and belongs to Module 021.

### 6. Reconstruction and masking are named policies, recorded in the identity

`TradeReconstruction.NET_PNL_PATH` is how a curve is rebuilt when the trade set
changes, and every view built that way carries a warning naming what it leaves out
— the intra-trade path, the unrealised excursion, every equity movement not
attributable to a closed trade.

Critically, **such a scenario is compared against the baseline reconstructed the
same way**, not against the source's recorded curve. `DerivedView.reference` carries
that second view, `ScenarioResult.reference_is_baseline` records which comparison
was used, and the report prints it. Without this the reconstruction would be
reported as the perturbation, and it is usually the larger of the two.

`MaskPolicy` has exactly two members. `DROP_SPANNING` keeps the selected
observations and lets the gap-crossing return contribute zero, so the derived
curve's returns are exactly the source's returns *inside* the selection.
`HOLD_FLAT` keeps the whole timeline and holds equity flat outside it. Both are
recorded in the configuration and reach the identity.

There is deliberately **no forward fill and no interpolation**, and there never will
be: both invent the very observations whose absence a missing-data test is asking
about, and a strategy that survives on manufactured data has not survived anything.

### 7. Nothing is re-modelled

Every number comes from Module 019, under one `StatisticsConfig`, through
`PerformanceAnalyzer`. No metric is defined here.

Every cost comes from what the source recorded or from Module 014's `recost`. No
cost model is defined here. Where a caller supplies an order stream, the re-costing
path holds the decisions fixed and re-prices them — the honest comparison, and the
one that costs one replay rather than two. Where they do not, only the components
the source actually recorded can be scaled, and a component it did not record
produces a **skipped** scenario saying so rather than a multiplier applied to a
zero. A bare `BacktestResult` nets market impact and venue fees into its fill
prices, so "impact × 2" over one of those is a multiplier on a number nobody
measured, and reporting "no change" would say the strategy is insensitive to impact
when the truth is that impact was never in the result.

Both paths carry the caveat Module 014's `recosting` module already records: the
decisions are fixed, so the strategy could not react. A rule whose stop distance
depends on the spread is a rule whose orders change when the spread does, and
answering *that* needs a re-run of the engine.

## Consequences

**A caller must run their own parameter variations.** Module 020 will not do it,
and the API offers no way to ask. This will be reported as a missing feature at
least once; §2 is the answer.

**Robustness tables carry more absence than a reader expects.** Over a bare
`BacktestResult` with no order stream, spread and impact scenarios skip, and the
cost family reduces to commission and slippage. That is the source's limitation
surfacing rather than the module's, and it is surfaced rather than filled in.

**Reports have no verdict by default.** A consumer wanting a boolean must supply
thresholds and own them. Module 023's experiment records and Module 028's reports
each have to decide what an absent verdict means in their own context; that is the
right place for the decision and the wrong place for a substituted pass.

**Check identifiers are permanent.** `check.cost.slippage` is what a stored
scenario, a report row, a cache key and a caller's selection all name. A check's
*version* changes when what it computes changes and invalidates every cached result
produced under the old definition; its identifier does not change at all.

**Module 021 inherits a trial count it did not produce.** `RobustnessExperiment.trial_count`
is aggregated per question by the layer that ran the questions, which is the
precondition for every correction the optimiser will eventually need — and the
boundary is what makes it trustworthy: the count can be recorded honestly only if
the scenarios were not themselves selected.
