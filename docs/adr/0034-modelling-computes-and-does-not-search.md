# ADR-0034 — Modelling computes and does not search

* **Status.** Accepted
* **Date.** 2026-08-21
* **Supersedes.** Nothing.
* **Amends.** The declared dependencies of Module 024, which
  [ADR-0032](0032-research-orchestration-is-module-023.md) left as `[11, 20]`. It adds
  the boundary `modelling-computes-and-does-not-search` to `architecture.yaml`.

## Context

Module 024 is the first module in the platform that *fits* anything.

Every module before it computes something determined by its inputs. A feature is a
function of bars. A backtest is a replay. A metric is an arithmetic summary. A
perturbation is a stated scenario applied. None of them has parameters that are chosen
by looking at data.

A model does. That is what a model is, and it changes the shape of the risk.

The nine boundaries below this one (ADRs 0017, 0023, 0025, 0026, 0027, 0028, 0029,
0031, 0033) are all versions of one argument: *a layer that can reach upward into
research can choose what it evaluates, and a choice nobody recorded is invisible in the
artefact.* That argument applies here too, but it is not the dangerous one. The
dangerous one runs **downward**, and it is specific to a fitting layer:

**A model fitted against a trading result is a model fitted to noise, and it scores
beautifully.** If `aqrp.ml` could import `aqrp.engine`, `aqrp.statistics` or
`aqrp.robustness`, then a feature set, a hyperparameter or a decision threshold could be
chosen because of what it did to a P&L. Every artefact this platform produces would look
identical: the same dataset identity, the same seed, the same recorded configuration,
the same fitted parameters. Nothing anywhere would say that the configuration was
reached by looking at the answer.

This is not hypothetical. It is the ordinary way quantitative machine learning goes
wrong, and it goes wrong most often through three specific doors:

1. **Hyperparameter search.** Twenty ridge penalties tried; the one with the best
   held-out R² kept; the other nineteen never recorded. The reported R² is now a maximum
   over twenty draws, and nothing corrects for that because nothing counted them.
2. **Feature selection from a fitted result.** A lasso zeroes four coefficients; the
   caller refits on the six survivors; the reported fit is now conditioned on a
   selection made from the same data.
3. **Threshold tuning.** A classifier's decision threshold moved from 0.5 until F1
   peaked. A one-dimensional search, usually not thought of as one.

Each of the three is a search. Each produces a trial count. Module 021 exists precisely
because a search that does not record its trial count is not auditable, and its ADR
(0029) makes the argument in full. The question this record answers is whether the
*modelling* layer should be allowed to do any of it.

## Decision

**1. Module 024 fits exactly the configuration it is handed, and measures what came
out.**

A `ModelSpec` names a registered model and states every hyperparameter. `fit()` takes
one request and runs it once. There is no `fit_many`, no `fit_grid`, no `fit_folds`
that returns a winner, and no argument anywhere that accepts a range, a list of
candidates or a domain.

**2. Twelve capabilities are forbidden, by name, and the list is machine-readable.**

Grid, random, Bayesian or evolutionary hyperparameter search. Automated tuning of any
kind. Generating or expanding a configuration space. Selecting a best model. Ranking or
scoring models against each other. Feature selection that changes the fitted model.
Reading a trading result to choose a model. Deciding a decision threshold from a metric.
Generating a trading strategy or rule. Generating trading parameter combinations.
Running an autonomous experiment loop. Modifying a research plan.

`aqrp.ml.guard.FORBIDDEN_CAPABILITIES` holds the list and every refusal quotes it back.

**3. The prohibition is enforced at three moments, not asserted once.**

*At specification time.* `check_spec` refuses a model name claiming a tuning capability
and a hyperparameter whose value is a list of candidates or a mapping holding a domain
key. `build_model` repeats the check at the factory, because a specification can be
constructed by a path that skipped the first.

*On collections.* `check_no_selection` refuses to be handed more than one result. It is
blunt, and deliberately so: it makes "this module never chooses between models" a
property somebody has to delete code to violate, rather than one that holds until the
first convenience helper.

*On the package itself.* `verify_no_search_surface` walks `aqrp.ml.__all__` and every
public method of every exported class — 1,148 names at the time of writing — and refuses
any name matching a forbidden fragment. It fails if somebody adds `tune_hyperparameters`
in two years, and it is written to be run.

**4. `ml` may not import the evaluation layers, and that is the substantive half.**

`must_not_import: [engine, execution, portfolio, strategies, statistics, robustness,
optimization, experiments, research, knowledge, memory, agents]`, with
`forbid_later_modules: true`.

The boundary is therefore shaped like Modules 017 and 018 — which are also denied the
layers beneath them — rather than like Modules 019 to 021, which are permitted them
because reading completed evidence is their job. Module 024 never reads completed
trading evidence at all. It reads a dataset and a target column; the target is a Module
017 `LABEL`, computed by the dataset engine from bars, not a P&L computed by the backtest
engine from a strategy.

The prohibition on `optimization` deserves separate mention, because the optimiser is
exactly the module a caller reaches for when they want several configurations tried. An
import edge would let the layer that fits a model also decide which models exist — and
the trial count would then be produced by the layer with the most reason to under-report
it. The dependency runs the other way: Module 021 may call this one.

**5. Module 024's declared dependencies become `[17, 18]`.**

The roadmap recorded `[11, 20]`, which predates Module 017. Module 011 is not a direct
dependency because a supervised frame is assembled from a Module 017 `Dataset`, whose
columns already carry the Module 011 recipes and whose schema already carries the roles
and horizons every leakage check reads — the edge runs through 017. Module 020 is not a
dependency because it perturbs completed trading results, which decision 4 forbids this
module to read at all. Module 018 is added because a fit records the validation report
the caller ran.

**6. Leakage prevention reuses Module 017's vocabulary and does not restate it.**

`ColumnRole.LABEL` is already the platform's only forward-looking role.
`DatasetSchema.decision_time()` is already the answer to "what may a rule read?".
`ColumnSpec.horizon` already says how far a label looks. `DatasetSplit` already carries
purged and embargoed row counts. Every one of the seven leakage checks in
`aqrp.ml.leakage` is a question asked of those values. A second leakage framework with
its own opinion about what a label is would be a second answer to a question the
platform has already answered, and the two would drift.

**7. No external ML library is added.**

The catalogue — a baseline, OLS, ridge, lasso, logistic regression and a decision tree —
is implemented in numpy, which the platform already depends on. The dependency policy in
`CODING_STANDARDS.md §dependencies` requires a written justification for every direct
dependency, and "so the model count is higher" is not one. A caller who needs a gradient
booster implements `FittableModel`, registers a factory, and gets the same identity
register, leakage checks, artefact and evaluation — but reports
`DeterminismLevel.UNKNOWN` unless they assert otherwise, because nothing here can vouch
for somebody else's library.

## Consequences

**Every solver in the catalogue is deterministic, and each says how.** OLS and ridge are
closed form. Lasso is cyclic coordinate descent over the features in *schema order*, from
a zero start, for a bounded number of passes. Logistic is IRLS from a zero start with a
bounded step count. The tree considers every feature at every node, enumerates thresholds
in ascending order, and breaks ties by **lower feature index, then lower threshold** — a
total rule, stated, because a tree is made of tie-breaks and the usual implementations
take whichever split the loop reached first.

**Four things are refused that most libraries return.** A rank-deficient design matrix
(the minimum-norm solution is one of infinitely many and depends on the algorithm).
Perfectly separable classes in a logistic fit with no penalty (the likelihood has no
maximum). A missing value at fit time under a policy that did not permit one. A
prediction matrix whose *columns* differ from the fitted schema even when its width
matches.

**Metrics report a status rather than a number when a number would mislead.**
`UNDEFINED` for a metric that applies but could not be computed — an empty sample, a
constant target for R², one class present for ROC-AUC. `NOT_APPLICABLE` for one with no
meaning for the task. Returning `0.0` for either is how a nonsense number reaches a
report and stays there.

**There is no composite score anywhere.** No weighted quality, no model rating, no
`passed`. Whether an R² of 0.02 is worth having depends on the question, and this module
does not know the question.

**A fit result is returned for a failure, not raised.** Except one: a specification that
asks this layer to search raises, because a caller who wrote a hyperparameter list has
made a category error about which module they are calling, and burying that in a result
field would let it pass review.

**Module 021 gains its natural client and loses nothing.** A caller wanting eight
configurations tried hands eight specifications to the optimiser, which records all
eight. That is one more line in the caller's code than a loop here would have been, and
it is the line that makes the trial count exist.

**Module 023 can orchestrate a modelling stage without an import edge.** Stages dispatch
through a name-to-handler registry, so an `aqrp.ml` handler is registered by the caller.
`aqrp.research` still does not import `aqrp.ml`, and ADR-0033 forbids it permanently.

## Alternatives considered

**Allow a small, honest hyperparameter search — "just a grid, and we will record it".**
Rejected, and it is the alternative worth naming because it is the reasonable-sounding
one. The recording is the hard part, not the searching: Module 021 is large mostly
*because* recording every candidate — including the duplicates, the infeasible ones and
the failures — is where the difficulty lives. A second, smaller implementation here would
either duplicate that machinery or skip it, and the version that skips it is the one that
would get written.

**Allow feature selection, since a lasso already zeroes coefficients.** Rejected. The
lasso zeroing a coefficient is a consequence of a penalty the caller declared; *reading*
those zeros and refitting on the survivors is a second fit conditioned on the first, over
a subset chosen from the same data. The zeros are reported as a fact about the fit, and
what a caller does with the fact is visible in the caller's own code.

**Let the module read a Module 019 performance result, for "model selection in context".**
Rejected. This is the failure this record exists to prevent, stated as a feature.

**Add scikit-learn and adapt it.** Rejected for now, on the dependency policy rather than
on principle. The protocol seam is deliberately open so a caller can do it in their own
code; what this module will not do is take on a large surface it cannot vouch for and
then report `DETERMINISTIC` about fits it did not perform.

**Implement multiclass logistic regression by one-vs-rest.** Rejected as silent
over-delivery: it fits *several* models when asked for one, which makes a fit count in a
budget wrong. `TaskKind.MULTICLASS_CLASSIFICATION` exists, the decision tree supports it,
and logistic multiclass is deferred rather than approximated.
