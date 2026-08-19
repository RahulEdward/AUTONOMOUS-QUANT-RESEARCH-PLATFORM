# Optimisation

Module 021 — `aqrp.optimization`. The controlled search layer above the evaluation
stack.

It answers one question:

> **Which of the configurations the caller declared satisfy the constraints the
> caller declared, and how do they rank under the objectives the caller declared?**

It is the first module in the platform that is *allowed* to search. Everything in it
exists so that a search leaves a record: what could have been tried, what was tried,
what each attempt produced, what was refused and why, and how many attempts the
winner is the maximum of. It never widens a domain, never infers an objective's
direction, never invents a weight, never turns a constraint into a penalty, never
picks a winner nobody asked for and never selects against a held-out segment. The
separation is declared in `architecture.yaml` under `boundaries:`, machine-checked as
a `boundary` violation, and recorded in
[ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md).

---

## Contents

* [Where it sits](#where-it-sits)
* [Purpose, and what optimisation is not](#purpose-and-what-optimisation-is-not)
* [The search space](#the-search-space)
* [Conditional parameters](#conditional-parameters)
* [Search methods](#search-methods)
* [Budgets](#budgets)
* [Objectives](#objectives)
* [Constraints](#constraints)
* [Multi-objective search](#multi-objective-search)
* [The evaluation pipeline](#the-evaluation-pipeline)
* [Validation and robustness gates](#validation-and-robustness-gates)
* [Anti-overfitting controls](#anti-overfitting-controls)
* [Nested validation](#nested-validation)
* [Data snooping](#data-snooping)
* [Multiple testing — a stated limitation](#multiple-testing--a-stated-limitation)
* [Early stopping](#early-stopping)
* [Failure handling](#failure-handling)
* [Selection](#selection)
* [The result](#the-result)
* [Reproducibility and identity](#reproducibility-and-identity)
* [Caching](#caching)
* [Parallelism](#parallelism)
* [CLI](#cli)
* [Limitations](#limitations)

---

## Where it sits

```text
DATA → DATASET (017) → VALIDATION (018) → STRATEGY (016) → BACKTEST (013/014/015)
                                                                    ↓
                                                        PERFORMANCE (019)
                                                                    ↓
                                                        ROBUSTNESS (020)
                                                                    ↓
                                                        OPTIMISATION (021)
                                                                    ↓
                                                   FUTURE ML / RESEARCH (022+)
```

Module 021 orchestrates the layers below it and reimplements none of them. It reads
Modules 013, 014, 015, 016, 017, 018, 019 and 020; it may import none of 022 and
above, and it may not import `ml` at all — Bayesian optimisation is a fitted
surrogate model, and a search layer that could import a model could grow one inside
itself.

---

## Purpose, and what optimisation is not

Optimisation is **not** "find the configuration with the highest backtest profit".
A run is the seven-part declaration below, and a result that cannot name all seven
is not reproducible:

| Part | Type | Default |
| --- | --- | --- |
| Search space | `SearchSpace` | none — required |
| Objectives | `tuple[ObjectiveSpec, ...]` | empty; a run may measure and select nothing |
| Constraints | `tuple[ConstraintSpec, ...]` | empty |
| Evaluation protocol | `EvaluationSpec` | none — required |
| Budget | `BudgetSpec` | unbounded (refused for a stochastic searcher) |
| Stopping rules | `StoppingSpec` | none |
| Selection policy | `SelectionPolicy` | `RETURN_ALL_FEASIBLE` — no winner |

plus a **searcher** and a **seed**, both recorded whether or not the method draws
from randomness.

```python
from aqrp.optimization import (
    BudgetSpec,
    ConstraintSpec,
    EvaluationSpec,
    ObjectiveSpec,
    OptimizationEngine,
    OptimizationRequest,
    OptimizationSpec,
    ParameterSpec,
    SearchSpace,
    SelectionPolicy,
)

spec = OptimizationSpec(
    space=SearchSpace(
        parameters=(
            ParameterSpec.integer("fast", low=5, high=20, step=5),
            ParameterSpec.integer("slow", low=30, high=60, step=10),
        )
    ),
    searcher_id="grid",
    seed=20260819,
    evaluation=EvaluationSpec.train_validation_test(dataset_id="eurusd-m1", purge_bars=32),
    objectives=(ObjectiveSpec.maximise("sharpe", metric_id="risk.sharpe"),),
    constraints=(ConstraintSpec.at_least("trades", metric_id="trade.count", threshold=30.0),),
    budget=BudgetSpec(max_candidates=200, max_parallel=4),
    selection=SelectionPolicy.top_k(5, objective_id="sharpe"),
)

result = OptimizationEngine().optimize(OptimizationRequest(spec=spec, context=context))
```

`OptimizationSpec` is a frozen, fingerprinted value; the live objects — the bars,
the strategy factory, the analysers, the cache — live on `OptimizationContext`. That
split is what lets a run record its whole identity without carrying a gigabyte of
market data inside it.

---

## The search space

A `SearchSpace` holds one `ParameterSpec` per varying quantity. Five kinds:

| Kind | Domain | Enumerable | Sampled |
| --- | --- | --- | --- |
| `INTEGER` | `[low, high]` with a required `step` | yes | yes |
| `REAL` | `[low, high]` with an optional `step` | only with a step | yes |
| `CATEGORICAL` | declared names | yes | yes |
| `DISCRETE` | declared numbers, unevenly spaced if wanted | yes | yes |
| `BOOLEAN` | exactly `(False, True)` | yes | yes |

Every parameter carries a **stable identifier**, its **domain**, an optional
**published default**, its **activation conditions**, its **provenance** — the same
`Provenance` vocabulary Module 020 records on a perturbation, reused rather than
re-invented — and a **fingerprint** over all of it. The space's own `ss-` identifier
is the digest of its parameters, so two spaces written in different orders with the
same parameters are the same space.

**A real interval with no step cannot be enumerated**, and asking is refused rather
than silently discretised:

```python
ParameterSpec.real("threshold", low=0.5, high=2.0).enumerate()
# SearchSpaceError: a real search-space parameter cannot be enumerated without a step
```

A grid over a continuum is not a grid, and inventing sixteen points would be this
module choosing the resolution of somebody else's study.

**A resolved `Configuration` is fully explicit.** Every active parameter has a value
somebody supplied; every inactive one is *listed* as inactive; a value that came from
a published default is listed in `defaulted`. `SearchSpace.resolve` refuses an active
parameter with no value unless the caller passed `fill_defaults=True`, and then says
which ones took one. There is no hidden default anywhere.

Malformed spaces are refused where they are built: inverted bounds, a non-positive
step, an empty domain, a duplicate value, two parameters sharing an identifier, a
condition naming an undeclared parameter, a cycle among conditions.

---

## Conditional parameters

A parameter may declare activation conditions that read **another parameter's
assigned value** and nothing else:

```python
space = SearchSpace(
    parameters=(
        ParameterSpec.categorical("indicator", ("ema", "sma")),
        ParameterSpec.integer("period", low=10, high=30, step=10).when(
            Condition.equals("indicator", "ema")
        ),
        ParameterSpec.real("threshold", low=0.5, high=1.5, step=0.5).when(
            Condition.equals("indicator", "sma")
        ),
    )
)

space.cardinality()  # 6, not 18
```

produces exactly:

```text
indicator='ema', period=10   | inactive: ('threshold',)
indicator='ema', period=20   | inactive: ('threshold',)
indicator='ema', period=30   | inactive: ('threshold',)
indicator='sma', threshold=0.5 | inactive: ('period',)
indicator='sma', threshold=1.0 | inactive: ('period',)
indicator='sma', threshold=1.5 | inactive: ('period',)
```

Four operators — `EQUALS`, `NOT_EQUALS`, `IN`, `NOT_IN` — and a parameter with
several conditions is active only when **all** of them hold. A condition cannot read
a metric, a result or an outcome, which is what keeps a conditional space a
declaration rather than a feedback loop.

The activation graph is checked for cycles when the space is built, and the
enumeration order is the topological one with ties broken by identifier — which is
what makes a grid's ordering identical on every machine. Supplying a value for a
parameter its own conditions exclude is refused, not ignored.

---

## Search methods

A searcher proposes configurations. It never sees an objective, a constraint or a
metric, and there is no method by which it could ask for one. The protocol is
**ask/tell**:

```python
class Searcher(Protocol):
    spec: SearcherSpec

    def start(self, space, *, seed, budget, options) -> None: ...
    def ask(self, count: int) -> tuple[Configuration, ...]: ...
    def tell(self, results: Sequence[CandidateResult]) -> None: ...

    is_exhausted: bool
```

Grid and random ignore `tell` entirely; an adaptive method reads it. The engine's
loop, its budget enforcement, its identity derivation, its caching and its recording
are all indifferent to which kind it is holding — which is the point of the seam.

### Grid search — `grid`

Visits exactly the configurations the declared domains contain, nesting the
parameters in dependency order and walking each domain in declaration order. A
conditional parameter is enumerated only in the branches where it is active.
Enumeration is lazy, so a budget of fifty over a grid of four hundred thousand does
fifty candidates' worth of work.

**Limitations, printed by the CLI beside the definition:** cannot enumerate a real
interval with no step; coverage is exactly the declared domain and says nothing about
values outside it; and a run whose budget is smaller than the grid did not cover the
domain at all — which is why the termination reason must be read before coverage is
quoted.

### Random search — `random`

Requires an explicit seed **and** an explicit candidate budget: a stochastic search
with no bound does not terminate, and choosing a sample size for the caller would be
choosing how many trials their multiple-testing correction has to account for.

The draw for candidate *n* comes from its **own** generator,
`derive_seed(seed, "optimization", "random", space_id, n)` — Module 001's keyed
digest — rather than from one generator advanced *n* times. Three properties follow:
candidate *n* is the same whether it was drawn first or four-hundredth; a parallel
run draws exactly what a sequential one does; and a resumed study continues the same
sequence.

Each active parameter consumes exactly one uniform variate, in dependency order; an
inactive one consumes none. The mapping from variate to value is arithmetic and lives
in `ParameterSpec.sample`, so the sequence depends on this module rather than on the
standard library's implementation of `choice` or `randrange`.

Duplicates are redrawn by default — deterministically, from the next draw index — up
to `max_attempts` (100), with the attempt count recorded; a caller who wants the raw
sequence sets `unique=False`. Both appear in the searcher options, which are part of
the run's identity.

The result records the generator by name (`python.random.Random (Mersenne Twister
MT19937)`), the Python version, the derivation expression, the draw count and the
distinct count.

### Not implemented, and why

`SearchFamily` names five families. `ADAPTIVE` (Bayesian and relatives), `POPULATION`
(evolutionary, swarm) and `MULTI_FIDELITY` (successive halving, Hyperband) are
declared and **not built here**. Bayesian optimisation is deferred to Module 022
rather than merely postponed: a surrogate is a fitted model, models belong to the ML
layer, and the boundary forbids importing one. Population and multi-fidelity methods
change how budget is *allocated between* candidates, and the budget model here
deliberately spends equally.

---

## Budgets

`BudgetSpec` bounds a run and the engine enforces it — before asking the searcher for
more candidates, and again after every result.

| Bound | Meaning |
| --- | --- |
| `max_candidates` | how many candidates may be generated |
| `max_evaluations` | how many may actually be evaluated (a duplicate or a cache hit is generated and not evaluated) |
| `max_failures` | how many failures the run tolerates |
| `max_seconds` | wall clock, **checked between candidates** |
| `max_parallel` | how many evaluations run at once; never changes what is produced |

A bound of zero is refused: it is a specification mistake rather than a way of asking
for nothing. The batch the engine requests is narrowed by whatever the candidate and
evaluation bounds still allow, so a parallel run cannot overshoot a bound a
sequential one would have respected.

**Wall clock is not enforced inside a candidate.** Nothing in the pipeline can
interrupt a running backtest, so a per-candidate limit would be a promise the
architecture cannot keep. An evaluator that genuinely can interrupt itself raises
`EvaluationTimeoutError` and the candidate is recorded `TIMEOUT`.

---

## Objectives

An objective is a Module 019 metric, a **declared direction** and the segment the
metric is read from:

```python
ObjectiveSpec.maximise("sharpe", metric_id="risk.sharpe")
ObjectiveSpec.minimise("dd", metric_id="drawdown.maximum")
```

**The direction is never inferred from the metric.** Module 019 records a `direction`
on every metric specification and states in its own docstring that the field is
renderer metadata and that nothing branches on it. Nothing branches on it here
either: turnover is minimised in one study and maximised in another, and only the
caller knows which.

Every Module 019 metric is available — `OptimizationEngine.available_objectives()`
returns all 137 of them, with definitions and units. Typical choices:

* maximise `risk.sharpe`, `risk.sortino`, `return.cagr`, `trade.profit_factor`,
  `trade.expectancy`;
* minimise `drawdown.maximum`, `risk.volatility`, `cost.total`, and any turnover or
  cost metric the run measures.

**There is no default objective.** A specification with none is legal and produces a
run that evaluates candidates, records everything and selects nothing — which is
exactly what a caller sweeping a space to see its shape should get.

**An undefined metric is not a zero.** Each objective value carries its own status:
`DEFINED`, `UNDEFINED` (the metric ran and has no value), `NOT_MEASURED` (nobody
computed it) or `NOT_EVALUATED` (the candidate never reached that stage). A candidate
whose objective is not `DEFINED` is not comparable and is never ranked; the count of
such candidates appears on the selection, because "eleven of four hundred could not
be compared" is a fact a ranked table hides.

---

## Constraints

A constraint is a metric, an operator, a threshold and a segment, evaluated
**independently of every objective**:

```python
ConstraintSpec.at_least("trades", metric_id="trade.count", threshold=30.0)
ConstraintSpec.at_most("dd", metric_id="drawdown.maximum", threshold=0.25)
```

Six operators: `AT_LEAST`, `AT_MOST`, `GREATER_THAN`, `LESS_THAN`, `EQUAL_TO`,
`NOT_EQUAL_TO`, the last two against a declared tolerance.

A candidate is `SUCCESS` (feasible) or `INFEASIBLE`. Objective values are recorded
either way — the shape of a study's infeasible region is frequently its most useful
output — and an infeasible candidate is never selected however good its objective is.

**Every violation records its reason**, not a boolean:

```text
trades violated: trade.count = 11 is not at_least 30
```

**There is no penalty coefficient anywhere.** A penalty is a second objective whose
weight nobody wrote down, and under one "Sharpe 1.9 with four trades" and "Sharpe 1.1
with four hundred" could change places because of a number that appears in no
artefact.

**An undefined metric does not satisfy a constraint.** A constraint on a metric the
run could not measure, or did not compute at all, is *not satisfied*, with that as
its reason. The convenient alternative makes the least measurable candidates the
feasible ones.

---

## Multi-objective search

Three policies, and all three require the caller to supply what they need.

**Pareto frontier.** Every feasible candidate that no other feasible candidate
dominates, where domination is "at least as good on every objective and strictly
better on one", measured on direction-signed values. Nothing is dropped and nothing
is weighted; the frontier has no "best" and `Selection.best` returns an empty string
under it, because a frontier's first entry is first only because it was generated
first.

**Lexicographic.** Ordered by the highest-priority objective, ties broken by the
next. Every objective must carry an explicit `priority`, and two objectives may not
share one — a tie in priority is an ordering nobody stated.

**Weighted scalarisation.** A weighted sum of direction-signed values under weights
the caller supplied on each objective. Every objective must carry a `weight`; equal
weighting is *not* assumed, because weights are the whole content of a scalarised
trade-off. The expression is recorded in full, term by term:

```text
1 x (+risk.sharpe=1.42) + 2 x (-drawdown.maximum=0.0113)
```

and a candidate for which any weighted objective is undefined has **no** score rather
than a partial sum.

The frontier is computed and recorded under *every* policy whenever the run declares
two or more objectives — a caller who scalarised is entitled to see what the
trade-off looked like.

**No proprietary score exists.** There is no `profit × Sharpe ÷ drawdown` anywhere,
and no place to put one: the only composite in the package is the weighted sum above,
under weights that appear in the record.

---

## The evaluation pipeline

```text
Candidate → Configuration → Strategy (016) → Backtest (013/014/015)
         → Statistics (019) → Robustness (020, if requested) → SegmentMeasurement
         → Objectives → Constraints → CandidateResult
```

Every step is delegated. `aqrp.optimization.pipeline` builds no equity curve,
computes no metric, models no cost, applies no perturbation and defines no threshold;
it calls `run_strategy`, `analyse_backtest` and `RobustnessAnalyzer` and turns what
they return into a small record. If a number in an optimisation result disagrees with
the module that owns it, that is a bug here and nowhere else.

**The strategy factory belongs to the caller.** The context holds a
`Callable[[Configuration], Strategy]`; this module hands it a resolved configuration
and runs whatever comes back, unchanged. It has no opinion about what a parameter
means and never edits or overrides one.

**The evaluator never sees an objective.** `CandidateEvaluator.measure` receives the
candidate, the segment, the protocol, the context and a tuple of **metric
identifiers** — no direction, no threshold, no weight, no policy. A component that
could see which way "better" runs is a component that could be written to produce it.
The engine reads objectives and constraints off the measurements afterwards.

**One statistics configuration for the whole run**, recorded on every measurement.
Candidates measured under different annualisation conventions are not comparable, and
a search that ranked them would be ranking the conventions.

A `SegmentMeasurement` keeps the metric values, the identifiers of the artefacts that
produced them (the backtest manifest digest, the `ps-` performance record, the `vr-`
validation report, the `rr-` robustness analysis), the strategy fingerprint the
factory actually produced, and the warnings each module raised — not copies of the
artefacts themselves.

The pipeline is replaceable: implement `CandidateEvaluator` and every other property
of a run is unchanged.

---

## Validation and robustness gates

Two gates, each `REQUIRED`, `OPTIONAL` or `DISABLED`. There is no fourth member
meaning "apply it if it happens to be configured".

**Module 018 — data validation.** Under `REQUIRED`, every measured segment must carry
a `ValidationReport` and that report must pass its own gate. A missing report, or one
whose blocking findings stand, refuses the run **before the first candidate** with
`GateUnsatisfiedError` naming the segment, the report and the blocking rules.

**Module 020 — robustness.** Under `REQUIRED`, the context must supply experiments;
a run with none is refused at the start. Where the gate runs, each candidate's
robustness analysis identifier and its **failure count** — scenarios that failed plus
thresholds the caller declared that were breached — are recorded on the measurement.
Counted, never scored: Module 020 publishes no index and this module does not invent
one on its behalf.

A gate that quietly became optional is the failure the policy exists to prevent, so a
run never reports candidates and mentions afterwards that a required gate did not
run.

---

## Anti-overfitting controls

These are **structural**, not advisory.

**Segments carry roles.** An `EvaluationSegment` names a chronological slice with
Module 017's own `SplitRole` — `TRAIN`, `VALIDATION` or `TEST` — the dataset identity
and version it came from, and the `purge_bars` and `embargo_bars` that separated it
from its neighbours. `SplitRole.is_selection_surface`, which Module 017 wrote for
exactly this purpose, is what this module reads.

**Held-out access is a declared policy.**

| Policy | Measured? | May appear in an objective, constraint or stopping rule? |
| --- | --- | --- |
| `FORBIDDEN` (default) | no | no |
| `REPORT_ONLY` | yes, marked held out everywhere | no |
| `ALLOWED` | yes | yes — and every result carries a warning saying the figure is in-sample |

Under `FORBIDDEN` the held-out segment is not measured at all: a number that was
never computed cannot leak into a decision.

**The refusal happens at specification time.** An objective, constraint or
early-stopping threshold naming a held-out segment raises `HeldOutAccessError` when
`OptimizationSpec` is constructed — before any candidate exists — because a refusal
that arrived after the search had already read the test segment would come too late.

```text
HeldOutAccessError: the search may not select against a held-out segment
  (segment_id='test', role='test', purpose="objective 'sharpe'", test_access='report_only')
```

**Walk-forward is a list of segments, not a mode.** A fold is an integer on the
segment; a walk-forward protocol declares several folds, each with its own train and
validation segments and its own purge and embargo. Nothing is generated: the caller
declares the folds, the same way Module 020 requires every perturbation to be written
down, and for the same reason — a fold boundary chosen after seeing which boundary
produced the best result is indistinguishable in every artefact from one somebody
planned.

**Purge and embargo are recorded**, per segment, and are part of the segment's
fingerprint and therefore of every evaluation identity: a purged split and an
unpurged one produce the same table and different evidence.

---

## Nested validation

The protocol represents the whole nested scheme as **segments with roles**, so an
outer/inner design is a specification rather than a mode:

```text
outer TEST (held out, FORBIDDEN or REPORT_ONLY)
    ↓
inner optimisation over TRAIN segments
    ↓
selection against VALIDATION segments
```

Module 024 will drive the outer loop; this module supplies what such a loop needs and
does not collapse the segments into one objective. A `TEST` result is marked held out
on every record and in every serialisation, and selection against it is refused
unless the caller declared otherwise.

---

## Data snooping

Every run records, whether or not anybody asks:

* candidates **generated**, **evaluated** and **distinct**;
* successes, infeasible, failed, skipped and duplicate counts;
* **objective evaluations** and **constraint evaluations**;
* segments measured, and how many of those were held out;
* the space's cardinality and the coverage that implies (or `None` when it cannot be
  enumerated — never an estimate, because a coverage figure gets quoted as exact);
* the seed, the searcher, and all three gate policies;
* the termination reason.

`DATA_SNOOPING_NOTE` is embedded in every result document:

> An optimisation result is evidence about a search, not about a strategy. The search
> space, the objectives, the constraints, the evaluation protocol and the budget were
> all chosen by the caller, and a space narrowed after seeing which values did well is
> indistinguishable, in this document, from one written down in advance.

---

## Multiple testing — a stated limitation

**No correction is applied here.** No deflated Sharpe ratio, no probability of
backtest overfitting, no family-wise adjustment, no p-value, no significance claim of
any kind. This module produces the honest trial count that every one of those needs
and leaves the inference to the layer that will own it — exactly as Module 020 records
its trial count and adjusts nothing.

`MULTIPLE_TESTING_NOTE` is embedded in every result document:

> No multiple-testing correction is applied. This run evaluated the number of
> candidates recorded in its search statistics, and the selected candidate's metrics
> are the maximum over that many trials rather than an unbiased estimate of anything.

What a later module receives from here: the trial count, the distinct-configuration
count, the objective and constraint evaluation counts, the seed and searcher, the
segment roles and access policy, and the full candidate table — everything a
selection-bias analysis needs and nothing it would have to reconstruct.

---

## Early stopping

Every early-stopping rule is explicit, and every one is in the run's identity:

| Rule | Effect |
| --- | --- |
| `thresholds` | stop when a **named objective** meets an operator and a value |
| `max_consecutive_infeasible` | stop after N infeasible candidates in a row |
| `max_consecutive_failures` | stop after N failures in a row |
| `stop_at_first_feasible` | stop at the first candidate satisfying every constraint |
| `fail_fast` | stop on the first failure instead of recording and continuing |

**A run never stops because a candidate was unprofitable.** No rule in the module
reads a P&L, a Sharpe ratio or a drawdown by itself; the only value-sensitive rules
are thresholds on objectives the caller declared. An objective with no value never
meets a threshold, so a run does not stop early because a candidate could not be
measured.

The whole batch in flight is recorded even when its first result ends the run: work
that was done is evidence, and discarding it would understate the trial count.

---

## Failure handling

Six statuses, and only one of them means "evaluated and within every constraint":

| Status | Meaning |
| --- | --- |
| `SUCCESS` | measured end to end; every constraint holds |
| `INFEASIBLE` | measured end to end; at least one constraint does not |
| `INVALID` | the configuration could not be turned into a run |
| `ERROR` | something raised during evaluation |
| `TIMEOUT` | the evaluator reported exceeding its time |
| `SKIPPED` | never evaluated — a duplicate, with that as its reason |

Every failure carries a `FailureRecord`: the **stage** (`GENERATION`, `RESOLUTION`,
`STRATEGY`, `BACKTEST`, `STATISTICS`, `VALIDATION`, `ROBUSTNESS`, `OBJECTIVE`,
`CONSTRAINT`), the **classification** (`SPECIFICATION`, `DATA`, `EVALUATION`,
`RESOURCE`, `TIMEOUT`, `UNKNOWN`), the reason in full, the exception's type and the
segment it failed on.

A configuration a strategy refuses — a crossover with `fast >= slow`, say — is
recorded `INVALID` with the rule's own refusal as its reason, and the search
continues. One failed candidate never ends a run unless `fail_fast` was configured.
An exception the pipeline did not classify is recorded `UNKNOWN` rather than assigned
to the nearest plausible class.

---

## Selection

Six policies. **No default picks a winner.**

| Policy | Requires | Chooses |
| --- | --- | --- |
| `RETURN_ALL_FEASIBLE` (default) | nothing | every feasible candidate, in generation order; no winner |
| `BEST_FEASIBLE` | one objective, or a named one | the single best |
| `TOP_K` | an explicit positive `k` | the best K |
| `PARETO_FRONTIER` | two or more objectives | every non-dominated candidate; no winner |
| `LEXICOGRAPHIC` | a priority on every objective, all distinct | an ordering |
| `WEIGHTED_OBJECTIVE` | a weight on every objective | an ordering by the recorded expression |

A policy missing what it needs is refused when the specification is built, not when
the run ends.

**Only feasible candidates are ever selected**, and a candidate whose objectives are
not all defined is not ranked — it is counted in `not_comparable` on the selection.

**Ties are deterministic and the keys are recorded.** The ranking key is the tuple of
direction-signed objective values, then any tie-break objectives the caller named,
and finally the candidate identifier — which is itself derived from the
configuration, so the ordering depends on nothing but the inputs. Every ranked
candidate appears in `selection.ranking` with its rank, its keys and its raw values,
so a reader can see why the order is what it is.

---

## The result

`OptimizationResult` carries:

* `identity` — `or-`, plus the config, space, searcher, seed, strategy, datasets,
  evaluation fingerprint, objective and constraint identifiers, context fingerprint
  and engine version;
* `spec` — the whole specification, so the record is self-describing;
* `candidates` — **every** candidate result, in generation order, or
  `candidates_reference` when a caller persisted them elsewhere (never a silent
  truncation);
* `selection` — what was chosen, the ranking keys, the frontier, and what could not
  be compared;
* `statistics` — the search counts above;
* `termination` — `SEARCH_EXHAUSTED`, `MAX_CANDIDATES`, `MAX_EVALUATIONS`,
  `MAX_FAILURES`, `WALL_CLOCK`, `OBJECTIVE_THRESHOLD`, `CONSECUTIVE_INFEASIBLE`,
  `FIRST_FEASIBLE` or `FAIL_FAST`;
* `warnings` — a truncated enumeration, a disabled gate, permitted held-out access, a
  run with no objective, and anything the execution configuration could not describe;
* `notes` — the standing limitations, always;
* `execution` — timings, parallel width, cache statistics, searcher record. Excluded
  from every fingerprint.

`describe()` and `to_json()` render it, with `candidates_omitted` stated whenever the
document holds fewer candidate records than the run did.

---

## Reproducibility and identity

Five identities, all derived from inputs alone, none reading a clock and none
containing a measured value:

| Identity | Prefix | Derived from |
| --- | --- | --- |
| `search_space_id` | `ss-` | every parameter, domain, condition, provenance |
| `optimization_config_id` | `oc-` | space, searcher and options, seed, objectives, constraints, protocol, budget, stopping, selection |
| `candidate_id` | `cd-` | the space and the resolved values, and nothing else |
| `evaluation_id` | `ev-` | candidate, segment (dataset **version**, fold, purge, embargo), strategy, statistics config, execution config, gates, engine version |
| `optimization_result_id` | `or-` | the specification, the context fingerprint, the engine version |

`candidate_id` is deliberately independent of the run: the same configuration
proposed by a grid today and a random search tomorrow is one candidate with one
identifier, which is what makes a cross-run cache possible and lets a later module
see that two studies tried the same thing.

The result identifier is known **before the first candidate runs**, which is exactly
when a cache or a resumable study needs it. `OPTIMIZATION_ENGINE_VERSION` is in every
identity and every cache key.

The execution configuration is fingerprinted by asking each backtest option for its
own `fingerprint()` — the convention Module 013's cost models, risk controls and
sizers already follow. An option that cannot describe itself contributes its class
name **and raises a warning**; a caller who needs an exact key supplies
`execution_fingerprint` directly. Hashing a `repr` that embeds a memory address would
produce a key that changed every process.

---

## Caching

`EvaluationCache` is a bounded LRU store of `SegmentMeasurement` values keyed on the
evaluation identity, which already covers all eight of: candidate, segment, dataset
**version**, strategy, statistics configuration, execution configuration, gate
policies and engine version.

A dataset rebuild therefore invalidates everything about it, which is the single most
important property of the key: a rebuild that changed one bar changes every metric
and changes nothing else a cache could notice.

There is no global cache — one is constructed and handed to an engine or a context,
exactly as Modules 017, 019 and 020 do. A cache hit is **recorded** on the
measurement (`EvaluationSource.CACHE`) and counted in the statistics, and cache hits
are excluded from the result's fingerprint: a run served entirely from a cache did
exactly what the run that filled it did.

---

## Parallelism

`BudgetSpec.max_parallel` sets the width. Four properties hold at any width:

* the candidates proposed are the same — they come from the specification and the
  seed, never from a result;
* their identities are the same — derived from configurations alone;
* the recorded order is the same — results are reassembled in **proposal order**,
  never completion order, before anything reads them, including `Searcher.tell`;
* the selection is the same — ranking is on values with ties broken by identifier.

The executor returns exceptions alongside results rather than raising, so one failed
candidate never cancels a batch. Threads rather than processes: a process pool would
require every caller's strategy factory to be picklable, which is a constraint on
other people's code this module has no standing to impose. A caller who wants process
parallelism implements `EvaluationExecutor` over their own pool.

---

## CLI

```bash
aqrp optimize list-searchers            # what methods exist, and which family each is
aqrp optimize show random               # one method's definition and its limitations
aqrp optimize describe -i "fast=5:20:5" -i "slow=20:40:10" \
    -o "risk.sharpe:maximize" --constraint "trade.count:at_least:30"
aqrp optimize run bars.csv --strategy ma_crossover --symbol EURUSD \
    -i "fast=5:15:5" -i "slow=20:30:10" -o "risk.sharpe:maximize" \
    --annualise hourly-24-7 --select best
```

`--json` on any of them emits a machine-readable document.

`describe` runs nothing: it resolves a specification and prints the parameters, the
domains, the cardinality, the first configurations in enumeration order, the
objectives with their declared directions, the constraints, the budget, the gates and
the `oc-` identifier the whole thing fingerprints to.

`run` performs a real search over a registered Module 016 strategy and a CSV series.
Its argument list is long on purpose: there is no default objective, no default
direction, no default constraint and no default selection policy, so anything the
caller wants must be typed and therefore appears in the shell history beside the
result. An objective written without a direction is refused rather than assumed.

There is deliberately no command that widens a domain, tunes a threshold, picks an
objective or selects against a held-out segment.

---

## Limitations

**No multiple-testing correction, and no significance claim.** Stated on every
result. The trial count is recorded; nothing is adjusted on the strength of it.

**No Bayesian, evolutionary or multi-fidelity search.** Two methods are implemented.
The ask/tell protocol exists so the others can be added without the engine changing;
Bayesian optimisation additionally waits for Module 022 because a surrogate is a
model.

**No per-candidate timeout enforcement.** The wall-clock budget is checked between
candidates. Nothing here can interrupt a running backtest.

**No persistence.** A result is returned in memory. Writing one to a store is Module
023's subject; `candidates_reference` is the field a caller who persisted them
elsewhere fills in.

**Coverage is exact or unknown, never estimated.** A space that cannot be enumerated
— a real interval with no step, or one larger than the counting bound — reports
`None` rather than an approximation.

**The execution fingerprint is only as exact as the objects allow.** An option
without a `fingerprint()` contributes its class name, and the run warns that it did.

**A search proves nothing about a strategy.** It reports what a declared set of
configurations produced on declared data under declared conditions. Everything about
that declaration was chosen by somebody, and this module records the choices rather
than validating them.

**Nothing here validates that the caller's factory honours the configuration.** A
factory that ignored its argument would produce identical measurements for every
candidate; the strategy fingerprint recorded on each measurement is what makes that
visible.

---

## See also

* [ARCHITECTURE.md](ARCHITECTURE.md) — where the module sits and what it may import
* [STATISTICS.md](STATISTICS.md) — every metric an objective or constraint may name
* [ROBUSTNESS.md](ROBUSTNESS.md) — the robustness gate's scenario model
* [VALIDATION.md](VALIDATION.md) — the data-validation gate
* [DATASETS.md](DATASETS.md) — splits, purge and embargo
* [ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md) — why the
  boundary is shaped this way
* [ADR-0028](adr/0028-robustness-validates-and-does-not-search.md) — the layer below,
  and the trial count this one inherits
