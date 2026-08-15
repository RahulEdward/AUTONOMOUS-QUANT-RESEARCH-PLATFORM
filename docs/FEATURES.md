# Features

How the platform turns bars into model inputs, and how it turns the *recipe*
into something a study can record, re-run and be held to.

Module 011 owns [`aqrp.features`](../src/aqrp/features). This document is the
reasoning and the operator's reference; the docstrings are the API.

---

## 1. Why this is dangerous

A feature matrix is a wall of floats, and **every way of getting it wrong
produces a wall of floats that looks exactly like a correct one**.

* A column that reads bar `t+1` produces a model that scores extraordinarily
  well and predicts nothing.
* A z-score fitted on the whole sample tells a bar in 2019 what the market did
  in 2024. The backtest improves; the improvement is fictional.
* A 20-bar z-score of a 14-bar average is not meaningful for 33 bars, not 20.
  Trimming by the smaller number feeds a model thirteen rows computed from a
  partial window, and nothing downstream can tell.
* A window longer than the sample produces a column that is entirely warm-up
  followed by three identical values. No error is raised.
* Two columns under different names measuring the same thing are counted twice
  by anything that regularises.

None of these raises. All of them produce a matrix a model will happily fit.

---

## 2. The five properties

### A feature is a fingerprinted specification, not a column of numbers

```python
FeatureSpec.of("volatility.atr", window=14)  # → volatility_atr_14
FeatureSpec.of("transform.zscore", inputs=("volatility_atr_14",), window=60)
```

The spec digests the factory, every parameter and every input. Parameter order is
normalised, so `of("x", a=1, b=2)` and `of("x", b=2, a=1)` are the same spec and
not two cache entries for one computation. That digest is what the cache keys on
and what a run manifest stores.

Names are **derived, not invented**: `volatility.atr` at window 14 becomes
`volatility_atr_14`, so a pipeline built from a list of factories produces
columns whose names say what they are.

### Nothing reads a future bar except the label family, and it says so

The guarantee is structural rather than procedural:

* `FeatureKind.LABEL` is the only forward-looking kind;
* `FeatureMetadata.leaks` is derived from the kind rather than from a flag an
  author can forget;
* `FeatureFrame.to_matrix()` excludes labels **by default**;
* `validate_frame(..., allow_labels=False)` makes any label fatal;
* `transform.lag` refuses a negative shift, so there is no unflagged way to move
  a column forward.

And the check nothing else can make: the test suite computes **every registered
feature** twice — once over a series and once over a truncated prefix — and
requires the overlapping values to agree. A feature that read bar `t+1` would
disagree at the truncation point. That sweep runs on 84 features and finds
look-ahead in a feature nobody thought about.

### Warm-up is accounted for along the whole dependency chain

```python
plan = build_graph(specs, REGISTRY)
plan.warmup["transform_zscore_20"]  # 14 + 19, not 20
frame.trimmed()  # removes exactly that many rows
```

Composed by summing along the chain, because a rolling window over a column
whose first 14 rows are warm-up does not reach a full window until row 33. The
pipeline then records the **larger** of the declared and the measured value: the
declaration is an author's claim, the `nan` prefix is a measurement, and trimming
by the smaller of the two leaves partial values in front of a model.

### Scalers are rolling by default

Every transform uses a trailing window. The whole-sample forms exist only as
`ScalingWindow.EXPANDING` — which uses data up to the current bar and no further
— and as the explicit fit/apply pair the selectors use:

```python
selection = variance_selection(training_frame)  # fitted on training data only
selection.apply(test_frame)  # applied elsewhere
```

Selecting on the whole sample and splitting afterwards is look-ahead no split can
undo. The two-step shape is what makes the mistake visible.

### The execution modes agree

| Mode | Shape | Agreement |
|---|---|---|
| vectorised | the whole series at once | the reference |
| parallel | each dependency level across threads | **identical**, asserted |
| streaming | chunk by chunk with a warm-up overlap | **identical** for bounded windows |

The streaming mode's whole design is the overlap: each chunk is computed with the
previous `warmup` rows prepended and only its own rows emitted, so a rolling
window at a chunk boundary sees the bars it needs.

**The documented exception** is a feature with unbounded memory — an exponential
average, a running maximum, a cumulative sum. No finite overlap reproduces those
exactly; they converge geometrically. Those definitions declare
`unbounded_memory`, `FeaturePipeline.unbounded_features` lists them, and
`stream()` says so where a caller will read it. Naming them is the honest
alternative to a guarantee that quietly does not hold.

---

## 3. The kernels

One implementation of each window computation, used by the whole catalogue and —
since Module 012 — by every published indicator convention. Thirty-three of them:
the twenty-eight this module was built with, plus `rolling_weighted_mean`,
`rolling_argmax`, `rolling_argmin`, `rolling_mean_deviation` and `cumulative_sum`,
which the indicator catalogue needed and which were added *here* rather than
there, because that is what ADR-0014 means.

**Two shapes, chosen per operation.** Cumulative sums for the additive
reductions, which makes a 500-period mean the same price as a 5-period one.
Sliding-window views for the order statistics and shape measures, which is
`O(n·w)` but costs no memory because the view is a stride trick.

**Variance is centred before it is accumulated.** The textbook cumulative form
`E[x²] − E[x]²` on a price series around 4000 subtracts two numbers agreeing to
ten significant figures and leaves about six bits of answer. Subtracting the
series mean first makes the cancellation harmless.

**A `nan` does not poison the column.** A window containing a non-finite value
yields `nan`; a window that does not is unaffected. One `nan` inside a raw
cumulative sum poisons every subsequent value, so the non-finite entries are
counted separately — otherwise the warm-up of a lagged input would turn the rest
of the column to `nan` and look like a broken kernel.

**Warm-up is exactly `w − 1` and is `nan`, never a partial answer.** A partial
answer is a number, it is plausible, and it is measured over a different sample
from every other value in the column.

**The exponential mean is not a Python loop.** The recurrence expands to a
weighted sum, and factoring out `d^t` turns it into one `cumsum` — blocked to
keep the reciprocal weights finite, and *exact* rather than approximate, because
the recurrence is first order.

---

## 4. The catalogue

Eighty-nine features in twelve families. `aqrp features list` prints the live
registry, which is the only reliable answer once a plugin has extended it.

| Family | Answers | Notable members |
|---|---|---|
| `price` | where the level sits | range position, distance from mean, drawdown |
| `returns` | what changed | simple, log, rolling, overnight, intraday |
| `volatility` | how far it travelled | realised, Parkinson, Garman-Klass, Rogers-Satchell, Yang-Zhang, ATR |
| `momentum` | how fast and how persistently | rate of change, relative strength, acceleration, streak |
| `trend` | how straight the path was | slope, R², curvature, efficiency, mean cross |
| `structure` | the bar's own geometry | range, body, wicks, gaps, inside bar |
| `volume` | how much traded, and what it cost | relative volume, VWAP distance, Amihud illiquidity |
| `temporal` | when, and in what market | cyclic time encodings, session position, regime |
| `statistical` | the distribution's shape | mean, median, dispersion, skew, kurtosis, entropy, rank |
| `correlation` | dependence | autocorrelation, cross-correlation, beta, higher timeframe |
| `transform` | reshaping a column | z-score, robust score, rank, winsorise, lag, fill |
| `labels` | **the future** | forward return, forward extremes, triple barrier |

Three design points worth stating outright.

**Six volatility estimators, because each has a different blind spot.**
Parkinson is five times more efficient than close-to-close and blind to gaps;
Rogers-Satchell is the only range estimator unbiased under drift; Yang-Zhang
handles both at the cost of the longest warm-up. None is annualised — that needs
a bars-per-year convention that depends on the instrument's calendar, and Module
017 owns it.

**Time is encoded cyclically, never as an ordinal.** Hour 23 and hour 0 are one
hour apart and a model given the integers sees them as twenty-three apart. Every
periodic quantity emits a sine and a cosine pair.

**Nothing here claims a parameterisation is standard.** A rolling standard
deviation has no canonical window and is a feature; a Bollinger band has one, and
being wrong about it makes the output not-a-Bollinger-band. Module 012 binds
these kernels to their published conventions and proves them against reference
values — see [ADR-0014](adr/0014-features-before-indicators.md).

Those bindings register *here*, under the reserved `indicator` family, so
`aqrp features list --family indicator` is the indicator catalogue seen from this
side and an indicator composes with a feature through the same graph that orders
two features ([ADR-0015](adr/0015-indicators-are-bound-features.md)). Importing
`aqrp.indicators` adds 38 factories to the registry; the twelve families above
are what this module ships on its own.

---

## 5. Labels: the one legitimate look-ahead

```python
("labels.forward_return", {"horizon": 5})
("labels.triple_barrier", {"horizon": 20, "upper": 0.02, "lower": 0.02})
```

`forward_max` and `forward_min` are the pair a stop-and-target study needs and
the pair a forward return hides: two windows ending at the same price, one that
rose ten per cent first and one that fell ten per cent first, have the same
forward return and opposite outcomes.

`triple_barrier` is the only label whose answer depends on the *path*, which is
what makes it the one that matches how a position is actually exited. A tie —
both barriers touched inside one bar — resolves to the **lower** barrier: the
bar's high and low give no ordering within it, and resolving favourably would
produce a label that is optimistic exactly where the market was most volatile.

---

## 6. The dependency graph

A feature set is a graph, not a list.

```python
plan = build_graph(specs, REGISTRY)
plan.order  # a valid computation order
plan.levels  # and the sets that can be computed at the same time
plan.depth  # sequential steps a parallel build cannot avoid
```

Refused **before any work starts**, each with the offending names in the error:

* a specification naming an input nothing produces;
* two specifications producing the same column;
* a feature naming itself;
* a cycle.

That is why a four-minute feature run does not fail at minute three.

---

## 7. Validation

`validate_frame` runs seven checks.

| Check | Severity | Finds |
|---|---|---|
| `leakage` | fatal in an input frame | a column that reads future bars |
| `non_finite` | fatal (infinities) / warning (mostly missing) | a division that escaped the kernels |
| `alignment` | fatal | rows that do not match the bars |
| `warmup` | warning | a column not finite for longer than it declares |
| `constant` | warning | a column that never varies |
| `duplicate` | warning | two names for one measurement |
| `scale` | warning | a column four orders of magnitude from the rest |

It runs by default, because a feature matrix's failures all look like correct
feature matrices — the check has to be the default rather than the diligent
caller's extra step.

---

## 8. Selection and importance

The seam Module 020 plugs into, plus the measures that are properties of the
features themselves rather than of any model.

```python
variance_selection(frame)  # drops columns that barely vary
missingness_selection(frame)  # drops columns mostly absent after warm-up
correlation_selection(frame, threshold=0.95)
mutual_information(frame, target)  # model-free, sees nonlinear relationships
rank_by_importance(scores, keep=20)  # turns any model's scores into a selection
combine(frame, [variance, correlation])  # intersection, first reason kept
```

Deliberately **no wrapper methods**. Recursive elimination and permutation
importance need a fitted model and belong to Module 020; a half-version here
would give the platform two answers to the same question.

Mutual information uses equal-*frequency* bins: a financial series' histogram is
dominated by its centre, and equal-width binning puts 95% of the observations in
two bins and measures nothing.

---

## 9. The custom-feature SDK

There is exactly one path, and the shipped catalogue uses it:

```python
from aqrp.features import FeatureKind, register_feature
from aqrp.features.kernels import rolling_mean, safe_divide, shift


@register_feature(
    "custom.overnight_pressure",
    kind=FeatureKind.GAP,
    summary="Gap size relative to the previous session's average range.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)),
)
def _overnight_pressure(context, spec):
    gap = context.chunk.open - shift(context.chunk.close, 1)
    return {"": safe_divide(gap, rolling_mean(context.true_range(), spec.value("window")))}
```

A deployment's own feature is fingerprinted, ordered, warmed up, validated and
cached exactly as a shipped one is, because there is no second path.

Three declarations do the work. `defaults` is also the declaration of what the
feature *accepts* — a misspelled `windwo=20` is refused rather than silently
using the default. `warmup` is stated because nothing can infer from a function
body that a 14-period average needs 14 bars. `requires` names the auxiliary
columns the feature reads, so a pipeline built against a context that lacks them
fails at construction with the column named.

---

## 10. Using it

```python
from aqrp.features import FeatureCache, FeatureContext, FeaturePipeline, PipelineOptions

pipeline = FeaturePipeline.of(
    "returns.log",
    ("volatility.atr", {"window": 14}),
    ("transform.zscore", {"window": 60}, ("volatility_atr_14",)),
    ("labels.forward_return", {"horizon": 5}),
    options=PipelineOptions(workers=4, cache=FeatureCache()),
)

result = pipeline.build(FeatureContext(chunk=bars))

result.frame.trimmed()  # without the warm-up nobody should model on
result.frame.to_matrix()  # inputs only; the label is excluded
result.frame["returns_log_1"]
result.validation.lines()
result.report.summary()
pipeline.fingerprint()  # the identity of this feature set
```

Streaming a file that does not fit in memory:

```python
for frame in pipeline.stream(DataLoader(LoadOptions()).stream("EURUSD_M1.csv")):
    ...  # one chunk's features, exact for every bounded-window feature
```

Multi-timeframe features, without look-ahead:

```python
context = FeatureContext(
    chunk=minutes,
    higher_timeframes={"1d": TimeframeView("1d", daily, closes=daily_close_instants)},
)
```

`TimeframeView` indexes on the coarse bars' **close** instants, so a 10:00 bar
sees yesterday's daily bar and not the one that will not close until 22:00.
Aligning on opening stamps — the obvious implementation — is a full day of
look-ahead in every multi-timeframe feature built on it.

---

## 11. Command line

```bash
aqrp features list                        # the live registry
aqrp features list --family volatility
aqrp features describe volatility.atr
aqrp features build prices.csv -f returns.log -f trend.slope --workers 4
aqrp --json features list                 # machine-readable
```

`build` exists because the commonest failure — a window longer than the sample —
produces a column of `nan` rather than an error, which one glance at the warm-up
column shows and no amount of reading the specification does.

---

## 12. Configuration

```yaml
features:
  workers: 1
  cache_bytes: 268435456     # 0 disables
  trim_warmup: false
  drop_labels: false
  validate_features: true
  dtype: float64             # narrowing happens last
  stream_rows: 65536
```

Nothing here changes a feature's *value*; everything changes what a build costs
or which rows survive it. That separation is why the pipeline's fingerprint
covers the specifications and not these — two runs differing only in worker count
must produce the same columns.

---

## 13. What this module deliberately does not do

**No named indicators.** RSI(14), MACD(12,26,9) and the Bollinger bands are
conventions, and conventions with reference values to match are Module 012's.
This package ships the computations they are built from and claims nothing about
which window is right — including the seeding rule: `ewm_mean` starts from the
first finite observation, which is right for a feature and is not the EMA a chart
draws. See [INDICATORS.md §5](INDICATORS.md).

**No incremental update path.** A pipeline computes a whole series at once; a
live engine updates one bar at a time. The incremental path lives with the
conventions that need it, in
[`aqrp.indicators.streaming`](../src/aqrp/indicators/streaming.py).

**No cross-sectional ranking across a universe.** `correlation.relative_strength`
is what two series can produce; a rank against three thousand instruments needs
the universe, and that is a research-orchestration concern.

**No model-based selection.** See §8.

**No feature persistence.** The cache is in-process and bounded in bytes. A
feature store on disk is a store, and stores are Module 033's subject.

---

## 14. Measured performance

On an idle development workstation, over one million bars. These are
*measurements*, not budgets.

| Operation | Rate |
|---|---|
| `rolling_mean`, window 5 | ~25,000,000 bars/s |
| `rolling_mean`, window 500 | ~20,000,000 bars/s |
| `rolling_std`, window 100 | ~9,300,000 bars/s |
| `rolling_slope`, window 20 | ~29,000,000 bars/s |
| `ewm_mean`, span 20 | ~15,000,000 bars/s |
| `percentile_rank`, window 20 | ~14,600,000 bars/s |
| `rolling_median`, window 20 | ~2,500,000 bars/s |
| Four features × 1M bars | ~10,900,000 values/s |
| Whole catalogue, 77 columns × 1M bars | ~4,900,000 values/s |
| Streaming 2M bars, 3 features | ~4,100,000 bars/s, peak frame 1.5 MiB |
| Parallel, 4 workers vs 1 | 1.57× (recorded, not asserted) |
| Cache, cold vs warm | 145 ms → 6 ms |

The window-independence of the additive kernels is the figure that matters: a
500-period mean costs 25% more than a 5-period one rather than a hundred times
more, which is the difference between a parameter sweep and an overnight job.

Reproduce them with:

```bash
pytest tests/performance/test_feature_benchmarks.py -m performance -s
```
