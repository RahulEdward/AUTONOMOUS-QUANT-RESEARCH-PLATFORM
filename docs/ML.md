# Machine learning — Module 024

**Module 024 provides ML infrastructure; it does not do research.**

Everything below is a consequence of that sentence.

`aqrp.ml` fits the model it is handed, on the partitions it is handed, and reports what
it measured. It is deterministic, leakage-safe and reproducible; it chooses nothing.

---

## Contents

1. [What it does and does not do](#1-what-it-does-and-does-not-do)
2. [The data contract](#2-the-data-contract)
3. [Schemas and identity](#3-schemas-and-identity)
4. [Leakage protection](#4-leakage-protection)
5. [The seven stages](#5-the-seven-stages)
6. [Transformations](#6-transformations)
7. [The model catalogue](#7-the-model-catalogue)
8. [Hyperparameters](#8-hyperparameters)
9. [Temporal validation](#9-temporal-validation)
10. [Evaluation](#10-evaluation)
11. [Randomness and determinism](#11-randomness-and-determinism)
12. [Model artifacts](#12-model-artifacts)
13. [Resource budgets](#13-resource-budgets)
14. [Explainability](#14-explainability)
15. [Caching](#15-caching)
16. [The guard](#16-the-guard)
17. [Worked example](#17-worked-example)
18. [Known limitations and deferred capabilities](#18-known-limitations-and-deferred-capabilities)

---

## 1. What it does and does not do

**It does.** Assemble a design matrix and a target from a Module 017 dataset, recording
exactly what building them cost in observations. Refuse seven structural forms of
leakage before a solver runs. Fit preprocessing on the training partition and apply it
everywhere. Fit one fully specified model. Measure it on every partition separately.
Produce an immutable artefact that restores without deserialising code.

**It does not.** Search a hyperparameter space — no grid, no random, no Bayesian, no
evolutionary, no successive halving. Tune anything. Select a best model, rank two
models, or score them against each other. Select features, or act on a coefficient or an
importance. Decide a decision threshold from a metric. Generate a trading strategy, rule
or parameter set. Read a P&L, a Sharpe ratio or an equity curve. Run an autonomous loop,
or modify a research plan.

Those refusals are enforced by [`aqrp.ml.guard`](#16-the-guard) at three separate
moments. The argument for each is in
[ADR-0034](adr/0034-modelling-computes-and-does-not-search.md).

**Where the searching happens.** Module 021. A caller who wants eight configurations
tried hands eight specifications to the optimiser, which records all eight — and that
count is the input to every multiple-testing correction the platform applies. Eight fits
performed in a loop here would produce the same eight numbers with no honest trial count
anywhere.

---

## 2. The data contract

A `SupervisedFrame` is an ordered feature matrix, a target vector, the dataset row
indices they came from, the timestamps of those rows, and optional sample weights.

`build_frame()` assembles one from a Module 017 `Dataset`. Four things never happen
silently:

| Never silently | What happens instead |
|---|---|
| **Shuffle** | Rows keep dataset order. There is no shuffle argument, and unordered row indices are refused. |
| **Resample** | No class rebalancing. Imbalance is a fact about the data. |
| **Impute** | A hole is refused, or the row is dropped and counted, or an explicit `Imputer` fills it from training statistics. |
| **Drop rows** | Dropping is a declared policy, and `FramePreparation` records how many went and to which cause. |

```python
from aqrp.ml import MissingValuePolicy, build_frame

frame = build_frame(
    dataset,
    feature_schema=features,
    target_schema=target,
    rows=dataset.split.rows_of(SplitRole.TRAIN),
    partition="train",
    policy=MissingValuePolicy.DROP_ROWS,
)
frame.preparation.dropped_rows  # counted, not hidden
frame.preparation.dropped_missing_feature
```

`MissingValuePolicy` has three members and **no `AUTO`**: `REFUSE` (the default — the
permissive behaviour has to be asked for), `DROP_ROWS`, `IMPUTE`.

The frame carries **row indices**, which is what lets the leakage check test two
partitions for overlap by identity rather than by hoping their slices were disjoint.

---

## 3. Schemas and identity

`FeatureSchema` is an **ordered** tuple of column names with Module 017's per-column
fingerprints, roles and horizons. `TargetSchema` is the target's name, its task, its
horizon and its class labels.

**Order is part of the feature schema and of nothing else in this package.** A design
matrix is positional: a model handed the same columns in a different order produces
confident nonsense. So a prediction whose schema does not match the fitted one is
*refused*, not reordered — reordering silently would hide that the caller's pipeline
changed.

### The six identity registers

| Register | Prefix | Covers |
|---|---|---|
| `ModelSpecId` | `md-` | Model name, task, hyperparameters (sorted), ordered features, target |
| `TransformId` | `tx-` | The ordered pipeline of steps and their parameters |
| `FeatureSchemaId` | `fx-` | Feature names **in order**, plus Module 017 fingerprints |
| `FitId` | `ft-` | Spec, transforms, schema, target, dataset id **and version**, split id, seed, engine version |
| `ArtifactId` | `ma-` | The fit identity plus the digest of the fitted parameters |
| `EvaluationId` | `ev-` | Artefact, partition, metric names (sorted) |

Two properties matter. **No clock reaches any of them**, so a `FitId` can be computed
*before* the solver runs — which is exactly when a caller wants to ask whether the work
is already done. And `ArtifactId` is deliberately distinct from `FitId`: two artefacts
sharing a fit identity and differing in artefact identity mean the solver is not
deterministic, which is a fact worth being able to discover.

---

## 4. Leakage protection

Seven checks, all structural, all run **before** the solver. Each catches a mistake
whose signature in the results is *excellent accuracy*.

| `LeakageKind` | Refuses |
|---|---|
| `TARGET_IN_FEATURES` | The target among the features — by name, **and by Module 017 fingerprint**, so a renamed copy is caught |
| `FORWARD_LOOKING_FEATURE` | A feature carrying `ColumnRole.LABEL` or a positive horizon |
| `PARTITION_OVERLAP` | Two partitions sharing a row |
| `TEMPORAL_DISORDER` | Non-monotonic instants, or a training partition straddling a held-out one |
| `INSUFFICIENT_PURGE` | A gap narrower than the target's horizon |
| `TRANSFORM_FITTED_ON_HELD_OUT` | A pipeline that learned from anything but the training partition |
| `TEST_LABELS_READ` | Held-out targets in scope during the fit |

**This reuses Module 017's vocabulary rather than restating it.** `ColumnRole.LABEL` is
already the platform's only forward-looking role; `ColumnSpec.horizon` already says how
far a label reads; `DatasetSplit` already carries purge and embargo counts. Every check
is a question asked of those values. A second leakage framework would be a second answer
to a question already answered, and the two would drift.

There is **no strict mode that downgrades these to warnings**, because a leakage warning
is a leakage finding somebody scrolled past.

```python
report = check_schema(features, target).merge(check_frames(frames))
report.raise_if_leaking()  # every finding in the context, not just the first
```

---

## 5. The seven stages

```
DATASET → VALIDATION → TRANSFORM → FIT → PREDICT → EVALUATE → ARTIFACT
```

They are separated because each is a place where the previous stage's mistake becomes
invisible.

| Stage | Sees | Notably does not |
|---|---|---|
| **DATASET** | The whole dataset | — |
| **VALIDATION** | The frames' *shapes and indices* | Read any values; run or judge a Module 018 report |
| **TRANSFORM** | The training partition only, to fit | Fit on validation or test |
| **FIT** | The transformed training matrix and target | See the held-out frames at all |
| **PREDICT** | Every partition, training included | — |
| **EVALUATE** | Each partition separately | Merge partitions, or compare models |
| **ARTIFACT** | Everything recorded | — |

The training partition **is** measured, deliberately: a training figure beside a
held-out one is how overfitting becomes visible, and omitting it hides the comparison a
reader most needs.

**Failure produces a result, not an exception.** A refused fit, a leakage finding, a
singular matrix — each is recorded with its reason and returned as a `FitResult`. The one
exception that *is* raised is a specification asking this layer to search: that is a
category error about which module is being called, and burying it in a result field
would let it pass review.

---

## 6. Transformations

Five transforms: `Standardizer`, `MinMaxScaler`, `Imputer`, `Clipper`, `Selector`.

**Fit on train, apply to everything.** `TransformPipeline.fit()` learns parameters from
the training partition; `FittedPipeline.apply()` uses them on every partition. The fitted
pipeline **records which partition it learned from**, so the claim is checkable rather
than asserted — and a pipeline fitted on anything else is refused by
`TRANSFORM_FITTED_ON_HELD_OUT`.

```python
pipeline = TransformPipeline(steps=(Imputer(), Standardizer(), Clipper()))
```

Order-sensitive: standardising then clipping is not clipping then standardising, and the
`tx-` identity covers the order.

**`Selector` is selection, not search.** It keeps exactly the columns the caller named.
Nothing computes which features are worth keeping.

---

## 7. The model catalogue

Six configurations across four families. Small on purpose — see
[§18](#18-known-limitations-and-deferred-capabilities).

| Name | Family | Task | Solver | Determinism |
|---|---|---|---|---|
| `baseline` | `BASELINE` | either | One pass over the target | Deterministic |
| `linear_regression` | `LINEAR` | regression | `lstsq`, closed form | Deterministic |
| `ridge_regression` | `LINEAR` | regression | Penalised normal equations, closed form | Deterministic |
| `lasso_regression` | `LINEAR` | regression | Cyclic coordinate descent, schema order, bounded | Deterministic |
| `logistic_regression` | `LOGISTIC` | binary | IRLS from zero, bounded | Deterministic |
| `decision_tree` | `TREE` | either | CART, exhaustive splits, stated tie-break | Deterministic |

**Every tie-break is written down**, because a tree is made of tie-breaks: features in
schema order, thresholds ascending, ties broken by lower feature index then lower
threshold. The usual implementations take whichever split the loop reached first, which
depends on floating-point comparison order and is not reproducible.

**Four things are refused that most libraries return:**

- a **rank-deficient design matrix** — the minimum-norm solution is one of infinitely
  many and depends on the algorithm;
- **perfectly separable classes** in an unpenalised logistic fit — the likelihood has no
  maximum, and the message names the remedy (a positive `alpha`);
- a **missing value at fit time** under a policy that did not permit one;
- a **prediction matrix whose columns** differ from the fitted schema, even at matching
  width.

**The baseline is a control, not a competitor.** An R² of 0.02 means nothing alone; beside
a mean-baseline's 0.00 it means the model found two percent of the variance. This module
never performs that comparison — the caller puts the numbers side by side.

**Adding a model.** Implement `FittableModel`, register a factory:

```python
registry = default_registry()
registry.register("my_booster", lambda **kw: MyBoosterAdapter(**kw))
```

It gets the same identity register, leakage checks, artefact and evaluation. It reports
`DeterminismLevel.UNKNOWN` unless its author asserts otherwise, because nothing here can
vouch for somebody else's library.

---

## 8. Hyperparameters

A `ModelSpec` carries a **fully specified** mapping. `resolved()` asks the built model
what it is actually configured with and records the answer, so the identity covers *what
was used*, not what was typed.

**A specification cannot describe a space.** A value that is a list of candidates, or a
mapping holding `low`/`high`/`choices`/`grid`/`range`/`space`/`values`/`distribution`, is
refused by both the guard and the registry:

```python
ModelSpec(model="ridge_regression", hyperparameters={"alpha": [0.1, 1.0]}, ...)
# ForbiddenCapabilityError: a hyperparameter describes a space rather than a value;
# expanding it would be generating configurations, which is a search - that belongs to
# aqrp.optimization (Module 021), which records every candidate it reaches
```

**Not implemented, deliberately:** grid search, random search, Bayesian optimisation,
evolutionary optimisation, successive halving, any automated tuning.

---

## 9. Temporal validation

Three schemes, all chronological:

```python
chronological_folds(rows=1000, test_rows=200, purge=purge_for(horizon))
expanding_window_folds(rows=1000, initial_train_rows=400, test_rows=200)
rolling_window_folds(rows=1000, train_rows=400, test_rows=200)
```

**There is no random K-fold — not even behind a flag.** A financial series is neither
independent nor identically distributed; a random fold puts tomorrow in the training set
and today in the test set, and the resulting accuracy measures autocorrelation. A flag is
something people set. A caller who genuinely needs arbitrary folds uses `explicit_folds()`
and builds the index arrays in their own code, where the decision is visible.

**Nothing here chooses a scheme.** That decision belongs to whoever is asking the
question.

`purge_for(horizon)` computes the minimum purge a target's horizon requires;
`FoldPlan.covers_horizon(h)` checks every fold.

---

## 10. Evaluation

Fifteen metrics in three groups.

| Group | Metrics |
|---|---|
| Classification | `accuracy`, `precision`, `recall`, `f1`, `balanced_accuracy` |
| Regression | `mae`, `mse`, `rmse`, `r2`, `mape` |
| Probability | `log_loss`, `roc_auc`, `brier_score` |

**A metric that cannot be computed returns a status, not a number.**

- `DEFINED` — computed and meaningful.
- `UNDEFINED` — applies here, but the data would not support it (empty sample, constant
  target for R², one class for ROC-AUC, zero denominator for MAPE). **The reason is
  recorded.**
- `NOT_APPLICABLE` — no meaning for this task (precision on a regression).

The last two are different answers with different remedies — a data problem versus a
category error — and returning `0.0` for either is how a nonsense number reaches a report
and stays there.

**Conventions are stated, not assumed.** Precision, recall and F1 are **macro-averaged**,
and every value's `detail` says so. ROC-AUC uses **average ranks for ties**, so a model
predicting one constant probability scores exactly 0.5.

**There is no composite score, no ranking, no `best`.** Every function measures one set
of predictions against one set of observations. Putting two numbers side by side is the
caller's judgement.

**Nothing here knows what a trade is.** No P&L, no Sharpe, no drawdown — that is Module
019's, this layer cannot import it, and a model metric that could see a trading outcome
would be a model fitted to one.

---

## 11. Randomness and determinism

Every model in the catalogue is closed-form or bounded-iteration from a fixed start, so
none needs a seed and `DeterminismLevel.DETERMINISTIC` is earned rather than claimed. A
stochastic model reached through an adapter requires an explicit seed on the
specification and reports `SEEDED`; one that cannot vouch for itself reports `UNKNOWN`.

**No hidden global RNG. No time-based seed.** Same dataset + specification + transforms +
seed + engine version ⇒ same `FitId`, same fitted parameters, same `ArtifactId`.

Timestamps and durations are recorded on results as metadata and reach **no** digest, so
the same fit on two machines on two days produces the same fingerprint.

---

## 12. Model artifacts

A `ModelArtifact` holds the fit identity, model name, family, task, hyperparameters,
fitted parameters, both schemas, the transform state, dataset identity **and version**,
split identity, seed, determinism level, engine version, provenance, and a fingerprint
over all of it.

**It is a document, not a pickle.** Every field serialises to canonical JSON and
round-trips byte-identically. `restore()` rebuilds a model by asking a registry for a
factory and populating it from recorded values. **Nothing serialises or deserialises
executable code**, so an artefact from an untrusted source can do nothing worse than fail
to restore.

**The fingerprint is checked on load**, and an artefact whose recorded fingerprint does
not match its content is refused — it was edited after it was written, and nothing in it
can be believed after that.

**The feature schema is checked before any prediction**, by identity rather than width.

```python
store = FilesystemArtifactStore("var/models")
store.put(result.artifact)
model = restore(store.get(artifact_id))
```

`FilesystemArtifactStore` writes to a temporary file and renames into place, so a process
that dies mid-write leaves the previous artefact intact.

---

## 13. Resource budgets

Six ceilings, all counting **work**: `max_samples`, `max_features`, `max_cells`,
`max_parameters`, `max_iterations`, `max_wall_clock_seconds`.

Every field defaults to `None`, meaning *undeclared* — which is not *unlimited-and-fine*.

**Refusal happens before the allocation** wherever the size is knowable. `max_cells` is
the one worth declaring: ten million rows and a thousand columns are each individually
reasonable and their product is not. A breach yields a `REFUSED` result naming the
dimension, the limit and the observation.

**There is no ceiling expressed in terms of a result**, and this module allocates nothing
across candidate models — deciding which candidate deserves more of a shared budget is
successive halving, which is a search.

---

## 14. Explainability

Model-native, already-computed, deterministic only:

| Family | Explanation |
|---|---|
| Linear | Coefficients per named feature, intercept, zeroed features |
| Logistic | Coefficients on the **log-odds** scale, intercept, threshold, classes |
| Tree | Structure summary and impurity decrease per feature |
| Baseline | The constant, the strategy, and that no feature was used |

**No permutation importance, no SHAP, no partial dependence.** Each is a *second
computation over data*, and the data it would run over is the question: on the training
partition it measures memorisation, on the held-out partition it reads the held-out
partition. Choosing is a research judgement this module does not make.

**Nothing changes the model.** Reading an importance and dropping a feature is a search
over subsets.

**Every explanation carries its caveat** — that a coefficient is comparable only at
shared scale, that log-odds are not probabilities, that impurity decrease favours
high-cardinality features — because the readers most likely to be misled are the ones who
will not have read this page.

---

## 15. Caching

`FitCache` is bounded, LRU, and constructed by the caller. There is no module-level
instance.

**The key is the `FitId`, and that is enough.** It already covers the specification, the
transform pipeline, the ordered schema, the target, the dataset identity **and version**,
the split identity, the seed and the engine version — so a hit cannot cross any of them,
not because the cache checks each but because a change to any produces a different key.

That matters more than it sounds: a dataset rebuilt with one bar corrected keeps its
identity and changes its version, and a cache keyed on identity alone would serve the
model fitted on the old bars forever.

---

## 16. The guard

Enforced at three moments:

**At specification time** — `check_spec()` refuses a model name claiming a tuning
capability and a hyperparameter describing a space.

**On collections** — `check_no_selection()` refuses more than one result. Blunt on
purpose: it makes "never chooses between models" a property somebody must delete code to
violate.

**On the package itself** — `verify_no_search_surface()` walks `aqrp.ml.__all__` and
every public method of every exported class (1,148 names at the time of writing) and
refuses any name matching a forbidden fragment. It fails if somebody adds
`tune_hyperparameters` in two years:

```python
verify_no_search_surface()  # returns every name inspected
```

The twelve forbidden capabilities are in `FORBIDDEN_CAPABILITIES`, and every refusal
quotes them back.

---

## 17. Worked example

```python
from aqrp.ml import (
    FeatureSchema,
    FitRequest,
    ModelSpec,
    ResourceBudget,
    Standardizer,
    TargetSchema,
    TaskKind,
    TransformPipeline,
    build_frame,
    default_registry,
    explain,
    fit,
    restore,
)

features = FeatureSchema.of_dataset(dataset.schema, ["rsi_14", "atr_14", "ret_5"])
target = TargetSchema.of_dataset(dataset.schema, "fwd_ret_1", TaskKind.REGRESSION)

request = FitRequest(
    spec=ModelSpec(
        model="ridge_regression",
        hyperparameters={"alpha": 1.0},
        feature_schema=features,
        target_schema=target,
        transforms=TransformPipeline(steps=(Standardizer(),)),
    ),
    train=build_frame(
        dataset,
        feature_schema=features,
        target_schema=target,
        rows=dataset.split.rows_of(SplitRole.TRAIN),
        partition="train",
    ),
    held_out={
        "test": build_frame(
            dataset,
            feature_schema=features,
            target_schema=target,
            rows=dataset.split.rows_of(SplitRole.TEST),
            partition="test",
        ),
    },
    registry=default_registry(),
    budget=ResourceBudget(max_cells=5_000_000),
    dataset_id=dataset.dataset_id,
    dataset_version=dataset.dataset_version,
    split_id=dataset.split.fingerprint(),
    validation_report=report.describe(),
)

result = fit(request)

result.state  # FitState.FITTED
result.leakage.is_clean  # True — seven checks ran
result.metric("test", "r2")  # a number, or None
result.evaluations["test"].status("r2")  # DEFINED / UNDEFINED / NOT_APPLICABLE
result.fingerprint()  # equal across reruns
explain(restore(result.artifact))  # coefficients + caveat
```

---

## 18. Known limitations and deferred capabilities

**Multiclass logistic regression is deferred, not approximated.** A one-vs-rest wrapper
fits several models when asked for one, which makes a fit count in a budget wrong.
`TaskKind.MULTICLASS_CLASSIFICATION` exists and the decision tree supports it.

**No ensembles.** Bagging, random forests and boosting each fit many models, need a seed,
and have a different budget footprint. A single tree is what ships.

**Weighted impurity is not implemented for the tree.** Supplying weights it would ignore
is *refused* rather than silently accepted.

**No categorical encoding.** The dataset layer produces float columns; a caller with
categories encodes them upstream, where the encoding is part of the dataset identity.

**No external ML library.** The dependency policy requires a written justification per
dependency, and "so the model count is higher" is not one. The protocol seam is open.

**No neural networks, no gradient boosting, no kernel methods.** All are adapter
territory.

**No permutation importance, SHAP or partial dependence** — see [§14](#14-explainability).

**No dedicated test suite.** Module 024 shipped as a **build-only** phase by instruction;
its four tiers are deferred to the platform-wide validation pass. What stands in for them
is 71 doctested examples and a 51-assertion manual smoke check covering the pipeline,
determinism, all seven leakage checks, transform discipline, every model family,
artefact round-trip and tamper detection, prediction schema checking, fold construction,
budgets, the guard, explanations and cache keying. It found three real defects, all
fixed.

---

## See also

- [ADR-0034](adr/0034-modelling-computes-and-does-not-search.md) — why modelling computes
  and does not search, and what refusing costs
- [ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md) — Module
  021's boundary, and why the trial count lives there
- [ADR-0025](adr/0025-a-dataset-is-constructed-not-searched.md) — the dataset boundary
  this one is shaped after
- [`docs/DATASETS.md`](DATASETS.md), [`docs/VALIDATION.md`](VALIDATION.md),
  [`docs/OPTIMIZATION.md`](OPTIMIZATION.md), [`docs/RESEARCH.md`](RESEARCH.md)
