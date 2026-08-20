# Robustness

Module 020 — `aqrp.robustness`. The validation layer above the measurement layer.

It answers one question:

> **Does this result's observed performance remain credible when the assumptions,
> the sample, the costs, the execution conditions and the market regime are varied
> in the ways the caller specified?**

It does not answer "which strategy is best", does not search for a profitable
strategy, does not optimise parameters, does not rank a universe and does not
select a winner. Those are Modules 021–027. The separation is declared in
`architecture.yaml` under `boundaries:`, machine-checked as a `boundary` violation,
and recorded in
[ADR-0028](adr/0028-robustness-validates-and-does-not-search.md).

---

## Contents

* [Where it sits](#where-it-sits)
* [Purpose, and the distinction from optimisation](#purpose-and-the-distinction-from-optimisation)
* [The baseline](#the-baseline)
* [The scenario model](#the-scenario-model)
* [The perturbation model](#the-perturbation-model)
* [The check catalogue](#the-check-catalogue)
* [Sample and temporal stability](#sample-and-temporal-stability)
* [Cost, slippage, spread and commission sensitivity](#cost-slippage-spread-and-commission-sensitivity)
* [Trade influence, sides, instruments and ordering](#trade-influence-sides-instruments-and-ordering)
* [Parameter sensitivity](#parameter-sensitivity)
* [Regime stability](#regime-stability)
* [Data-quality and missing-data sensitivity](#data-quality-and-missing-data-sensitivity)
* [Degradation](#degradation)
* [Pass/fail thresholds](#passfail-thresholds)
* [Fragility](#fragility)
* [Data snooping](#data-snooping)
* [Multiple testing — a stated limitation](#multiple-testing--a-stated-limitation)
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
                                                        FUTURE RESEARCH (021+)
```

Module 020 consumes completed evidence and produces a report about it. It reads
Modules 013, 014, 016, 017, 018 and 019; it may import none of 021 and above.

---

## Purpose, and the distinction from optimisation

The single most important property of this package is the difference between two
questions that produce **byte-identical tables**:

| Validation — what this module does | Optimisation — what it refuses |
|---|---|
| Does performance survive +50% slippage? | What slippage value produces the best result? |
| Does it survive removing the top 5 winners? | How many winners can it survive losing? |
| What did `period = 10, 20, 30` produce? | Which period maximises Sharpe? |
| What did the caller's three date windows show? | What is the best start date? |
| Does it hold in the regimes the caller labelled? | Which regime should this trade in? |

Nothing in the artefact distinguishes the left column from the right. Only the
recorded [provenance](#data-snooping) does. So the package is built so that the
right column is **not expressible**:

1. **No generator API.** There is no `sweep`, `grid`, `range`, `product`,
   `expanding` or `split` anywhere. Nine multipliers means nine
   `PerturbationSpec` values the caller wrote. *A scenario the caller did not
   write down cannot exist.*
2. **No applier can see a measurement.** The function that derives a perturbed
   view is handed a specification and a context and has no path to a number.
   `RobustnessContext.measure` exists for the analyser; no applier calls it.
3. **No score, no ranking, no selection.** Nothing returns a best of anything, and
   scenarios are ordered by identifier, never by what they produced.
4. **This module does not run strategies.** It has no access to a strategy runner
   and cannot vary a parameter — see [parameter sensitivity](#parameter-sensitivity).

---

## The baseline

Every analysis identifies exactly **one immutable baseline**, and every scenario in
the result points at it.

`Baseline` records:

| Field | What it pins down |
|---|---|
| `source` + `source_digest` | Which result, which version, and a digest over its measured columns |
| `source_result_id` | The Module 019 `ps-` measurement, when the caller had one |
| `strategy_id` / `strategy_version` / `strategy_fingerprint` | Which rule, which revision, which bound parameters and universe |
| `dataset_id` / `dataset_version` | Which dataset, and which *build* of it |
| `validation_report_id` / `validation_status` | Which Module 018 report certified the data |
| `currency` | What every monetary figure is in |

Two properties:

* **It identifies rather than contains.** No columns. The equity curve lives on the
  `RobustnessContext`; the baseline is the record, and a record carrying a
  gigabyte could not be stored beside a result.
* **It is never silently replaced.** Every scenario carries the same
  `baseline_id`. A report whose baseline moved partway through is a table whose
  rows cannot be compared with each other, and nothing in the table would say so.

```python
baseline, series = Baseline.from_backtest(result, strategy=spec, dataset=dataset_identity)
context = RobustnessContext.of(series, config=RobustnessConfig(), baseline=baseline)
```

`Baseline.from_backtest` reads the result and modifies nothing. Nothing anywhere in
this package writes to a `BacktestResult`, a `PerformanceResult`, a `StrategySpec`,
a `Dataset` or an execution history.

---

## The scenario model

A **scenario** is one perturbation applied to the baseline. It is the unit a report
is made of, and every one of them is independently inspectable.

`ScenarioResult` carries:

* `scenario_id` — deterministic, derived from the perturbation **and** the baseline
* `experiment_id`, `check_id`, `family` — where it came from and what it asks
* `perturbation` — the whole specification, as data
* `provenance` — predefined / user-specified / data-dependent / undeclared
* `status` — evaluated / skipped / undefined / failed
* `execution_path` — how the view was produced (see below)
* `values` + `reasons` — every metric, and why any of them has no number
* `degradations` — the movement from the reference, per metric, per form
* `thresholds` — what each applicable rule concluded
* `reference_id` + `reference_is_baseline` — **what it was compared against**
* `observations`, `trades`, `warnings`, `detail`

### Four statuses, and none of them is a pass

| Status | Meaning |
|---|---|
| `EVALUATED` | It applied and the metrics were measured. |
| `SKIPPED` | An input the perturbation declares was not in the baseline. |
| `UNDEFINED` | It applied and left too little to measure. |
| `FAILED` | It raised. The reason is recorded; the run continued. |

A skipped or failed scenario is a first-class row: it appears in the report, it is
counted separately, and it is never hidden. *"Nobody could test this" and "this
survived the test" are different facts.*

### Execution paths

How much of a number was measured and how much was rebuilt:

| Path | Meaning |
|---|---|
| `BASELINE` | The source's own observations, unaltered. |
| `OBSERVATION_VIEW` | A subset of the source's own equity curve. Nothing reconstructed. |
| `TRADE_PATH` | A curve rebuilt from trade records. The intra-trade path is **not** in it. |
| `RECOSTED` | Module 014 re-priced the recorded order stream; decisions held fixed. |
| `COST_ADJUSTED` | Recorded costs scaled; the incremental charge moves the curve. |
| `SUPPLIED` | A completed result the caller produced and registered. |

---

## The perturbation model

A `PerturbationSpec` is a **value**: a kind from a closed vocabulary, a JSON-ready
parameter mapping, a provenance, a name. No callable, no closure, no live object —
so it fingerprints, serialises, and can be re-run from its own record.

Eleven kinds: `identity`, `date_window`, `index_window`, `rolling_window`,
`label_subset`, `exclude_observations`, `trade_subset`, `trade_reorder`,
`cost_multiplier`, `cost_model`, `supplied_result`.

Everything reduces to **three derivation primitives** in `views.py`, none of which
touches its input:

**1. `mask_view`** — keep the observations a boolean mask selects. Windows,
segments, regimes, sessions and exclusions are all this.

**2. `trade_view`** — keep a subset of trades. This *invalidates the recorded
equity curve*: the curve is what happened, and what happened included the withheld
trade. So a path is reconstructed (`TradeReconstruction.NET_PNL_PATH`: cumulative
net P&L of the retained trades at their exit instants) and every such view carries
a warning naming what that leaves out.

**3. `cost_adjusted_view`** — scale recorded cost components and charge the
increment where it was incurred.

### The mask policy

A masked selection generally leaves several disconnected blocks, and the return
between two blocks happened **outside** the selection. There is no treatment right
for every question, so there are two, both explicit, both in the identity:

| Policy | Behaviour |
|---|---|
| `DROP_SPANNING` *(default)* | Keep the selected observations; the gap-crossing return contributes **zero**. The derived curve's returns are exactly the source's returns *inside* the selection. |
| `HOLD_FLAT` | Keep every observation; hold equity flat outside the selection. Preserves calendar duration; dilutes every sample size with zeros. |

**There is no forward fill and no interpolation, and there never will be.** Both
invent the very observations whose absence a missing-data test asks about, and a
strategy that survives on manufactured data has not survived anything.

---

## The check catalogue

Twenty-one checks spanning all fifteen robustness dimensions. `aqrp robustness
list` renders them; `aqrp robustness show <id>` prints each one's definition **and
its limitations**, at equal weight.

| Check | Family | Needs |
|---|---|---|
| `check.baseline.identity` | sample stability | — |
| `check.sample.date_window` | sample stability | — |
| `check.sample.index_window` | sample stability | — |
| `check.sample.rolling_window` | sample stability | — |
| `check.sample.session` | sample stability | labels |
| `check.temporal.segment` | temporal stability | — |
| `check.dates.start_end` | date-window sensitivity | — |
| `check.cost.multiplier` | cost sensitivity | recorded costs |
| `check.cost.slippage` | slippage sensitivity | recorded costs |
| `check.cost.spread` | spread sensitivity | recorded costs |
| `check.cost.commission` | commission sensitivity | recorded costs |
| `check.cost.recost` | cost sensitivity | order stream + cost model |
| `check.influence.trades` | trade influence | trades |
| `check.sides.long_short` | side stability | trades |
| `check.instruments.symbol` | instrument sensitivity | trades |
| `check.order.resequence` | trade-order sensitivity | trades |
| `check.regime.labels` | regime stability | labels |
| `check.parameters.supplied` | parameter sensitivity | supplied result |
| `check.quality.exclude_findings` | data-quality sensitivity | validation report |
| `check.quality.exclude_explicit` | data-quality sensitivity | — |
| `check.missing.treatment` | missing-data sensitivity | — |

A check whose declared input the baseline does not hold is **skipped with that as
its reason**, never silently omitted.

---

## Sample and temporal stability

Date windows, index windows, rolling windows, session subsets, trade subsets and
chronological segments (train / validation / test). All caller-specified;
chronological order is preserved and never restored.

```python
RobustnessExperiment.of(
    name="out of sample",
    family=CheckFamily.TEMPORAL_STABILITY,
    scenarios=[
        PerturbationSpec.date_window(t0, t1, name="TRAIN"),
        PerturbationSpec.date_window(t1, t2, name="VALIDATION"),
        PerturbationSpec.date_window(t2, None, name="TEST"),
    ],
    provenance=Provenance.PREDEFINED,
)
```

Windows are **half-open** (`start <= t < end`), so adjacent segments partition the
timeline without sharing an observation — which is what a train/test declaration
needs in order to claim that no observation is in two segments.

This module **reports stability only**. It does not create a split, does not fit
anything on a train segment, and does not tune against a test segment. A segment
measured after a parameter was chosen on it is not out-of-sample however it is
labelled.

The **start/end-date test is the sharpest anti-overfitting boundary in the module**:
`PerturbationSpec.date_window` refuses a naive datetime and a backwards window, and
there is no code path anywhere that could compute a "best" start date.

---

## Cost, slippage, spread and commission sensitivity

Two mechanisms, one rule: **this module runs no cost model.** Module 014 owns what
trading costs.

### The re-costing path (preferred)

`recost(stream, model)` re-prices the **recorded order stream** under a cost model
the caller registered by name. Decisions are held fixed — same orders, same
quantities, same reference prices — and only the economics move. Both re-costings
carry the same `stream_digest`, so the report can *assert* that decisions were held
fixed rather than claim it.

```python
context = RobustnessContext.of(
    series,
    config=config,
    baseline=baseline,
    order_stream=order_stream_from_result(result, specs=specs),
    cost_models={"wide": TransactionCostModel(spread=FixedSpread(points=0.10))},
)
PerturbationSpec.cost_model("wide", name="wide spread")
```

### The multiplier path (fallback)

Scales the components the source **actually recorded**, charging each trade's
increment from that trade's exit instant onward so the drawdown path reflects
*when* the cost was paid.

A `Trade` records exactly two components: commission and slippage. So:

* a spread/impact/fee multiplier reaches the ledger and the curve but not the
  individual trade, and the scenario says so;
* over a bare `BacktestResult` — which nets impact and venue fees into its fill
  prices — those components are **not recorded at all**, and the scenario is
  **skipped** saying so.

> `impact × 2` reporting "no change" would say the strategy is insensitive to
> market impact, when the truth is that impact was never in the result.

**Neither path lets the strategy react.** A rule whose stop distance depends on the
spread is a rule whose orders change when the spread does; answering *that* needs a
re-run of the engine. Every cost view carries this as a warning.

Nothing optimises a multiplier. There is no bisection, no solver, and no function
returning the spread at which a strategy breaks even.

---

## Trade influence, sides, instruments and ordering

Seven selection rules, each needing a number the caller supplied: `TOP_WINNERS`,
`TOP_LOSERS`, `NAMED_TRADES`, `LEAVE_ONE_OUT`, `PERIOD`, `SIDE`, `SYMBOL`.

```python
PerturbationSpec.trades(TradeSelection.TOP_WINNERS, count=5, name="drop top 5 winners")
```

Nothing searches for `count`. **A predefined stress test and a data-mined one
produce identical tables**; only the recorded provenance separates them, and this
module records what it was told and never implies more.

These scenarios run on the reconstructed path, and their degradation is computed
against **the baseline reconstructed the same way** — `DerivedView.reference`
carries it, `ScenarioResult.reference_is_baseline` records which comparison was
used. Comparing a rebuilt curve against the source's recorded curve reports the
reconstruction as though it were the perturbation, and on a strategy holding
positions for weeks the reconstruction is the larger of the two.

**Reordering is a control, not a stress test.** Order-independent statistics — the
trade count, win rate, profit factor, expectancy — must be *unchanged* by
re-sequencing; one that moves indicates a defect, not a fragility. Every
order-dependent statistic changes by construction and the view says so. The trades
themselves are never re-stamped (that would create a record whose exit precedes its
entry); only the order in which P&L accumulates onto the baseline's own instants
moves.

Reporting each side or instrument separately implies **no ranking and no
selection**: the books shared capital, exposure and risk limits in the run that
produced them, so a single side's reconstructed path is an attribution, not a
backtest of that side alone.

---

## Parameter sensitivity

**Module 020 does not run strategies.** It cannot vary a parameter, enumerate a
range, or call Module 013.

A parameter scenario is a **completed result the caller produced**, registered on
the context by name and labelled with the values that produced it:

```python
context = RobustnessContext.of(
    series,
    config=config,
    baseline=baseline,
    supplied={
        "period-10": observations_from_backtest(run_backtest(request_for(period=10))),
        "period-30": observations_from_backtest(run_backtest(request_for(period=30))),
    },
)
RobustnessExperiment.of(
    name="period",
    family=CheckFamily.PARAMETER_SENSITIVITY,
    scenarios=[
        PerturbationSpec.supplied("period-10", name="period=10", parameters={"period": 10}),
        PerturbationSpec.supplied("period-30", name="period=30", parameters={"period": 30}),
    ],
    provenance=Provenance.PREDEFINED,
)
```

This is the feature, not a workaround. A robustness engine that could run a
strategy under a parameter it chose is one step from a grid search, and a grid
search whose evaluations are not all recorded is exactly the machine Module 021
exists to build *with* recording.

**Every evaluated configuration is recorded and none is selected.** No best, no
rank, no argmax, no "recommended" flag anywhere in the result.

Two guards: a supplied result in a different currency is **refused**; one covering a
materially different span (>10%) is **warned about** rather than refused, because a
rule with a longer warm-up legitimately starts later.

---

## Regime stability

**This module discovers no regime.** It fits no classifier, thresholds no
volatility series and detects no change point.

> "The strategy performs strongly in the trending regime" means nothing when the
> trending regime was defined by looking for the periods where the strategy
> performed strongly.

A regime is a caller-supplied label array — one label per observation, of the
caller's own devising:

```python
context = RobustnessContext.of(
    series,
    config=config,
    baseline=baseline,
    labels={"regime": ("TREND", "TREND", "RANGE", ...)},
)
PerturbationSpec.labels(["TREND"], name="trend regime")
```

Sessions are Module 008's: where the caller labelled the replay, `Observations`
already carries `session_ids` and the context serves them under `session`; where
they did not, the scenario is skipped rather than a venue calendar being guessed.

Because regime blocks are discontinuous, a regime view warns that **elapsed
calendar time still spans the gaps** — an annualised metric over a regime view is
scaled over the whole period, not the regime's share of it. Stated rather than
corrected: correcting it would mean this module choosing an annualisation, which is
Module 019's to be told.

---

## Data-quality and missing-data sensitivity

Either the caller lists rows / instants / ranges directly, or names the Module 018
**findings** whose spans define the exclusion:

```python
PerturbationSpec.exclude_findings(
    name="drop flagged bars",
    rule_ids=["GAP.SUSPICIOUS"],
    severities=["error"],
)
```

The resolved finding identifiers, the match count and the span count all reach the
scenario record, so a reader can disagree with the exclusion as well as with the
strategy.

A finding's **instants** are used; its **row indices are deliberately not** — they
index the dataset the validator checked, which is not in general the result's
observation timeline, and treating one as the other would remove observations
chosen by coincidence.

Module 018 is read, **never re-run and never re-tuned**. A robustness layer that
could adjust a validation threshold could adjust it until the data that hurt the
strategy was classified as bad — the same failure ADR-0026 forbids from the other
direction.

An exclusion that matches nothing, or everything, is **skipped** rather than
measured: the first is a scenario claiming to have tested something it did not, the
second a mis-specification rather than a finding.

---

## Degradation

Three forms, none of them a verdict:

| Form | Definition | Undefined when |
|---|---|---|
| `ABSOLUTE` | `scenario − reference` | either value is missing |
| `PERCENTAGE` | `(scenario − reference) / \|reference\|` | reference is zero |
| `RATIO` | `scenario / reference` | reference is zero |

Default: absolute and percentage. Percentage is a **fraction** — `-0.34` is a 34%
fall.

* **No direction is asserted.** `risk.sharpe` falling 0.4 and `drawdown.maximum`
  rising 0.4 are both signed movements; neither is labelled a deterioration.
  Module 019 records a metric's `direction` as a *string constant* so nothing can
  branch on it, and this module inherits that: the moment a degradation carries a
  "worse" flag, a summary can sort by it, and a sorted list of scenarios is a
  ranking.
* **No form is chosen.** The configuration names which are computed; every one
  computed is reported. Picking the form that made a scenario look most stable
  would be post-hoc selection.
* **An undefined comparison carries its reason.** Never a zero, never an infinity.
  A non-finite result is reported as *having no value*, because an infinite
  degradation sorts above every finite one and means only that a denominator was
  small.

---

## Pass/fail thresholds

**There is no default threshold anywhere in this module.** Not a minimum Sharpe,
not a maximum drawdown, not a maximum tolerable degradation. A caller supplying
none gets numbers and no verdict — the intended output, not an incomplete one.

```python
config = RobustnessConfig(
    thresholds=(
        ThresholdRule.at_least("risk.sharpe", 0.5),
        ThresholdRule.at_most("drawdown.maximum", 0.25),
        ThresholdRule.at_least("trade.count", 30),
        ThresholdRule.at_least("risk.sharpe", -0.30, form=DegradationForm.PERCENTAGE),
    ),
)
```

A rule judges either a **level** (`risk.sharpe >= 0.5`) or a **movement**
(`risk.sharpe percentage >= -0.30`). These are different claims and `form` says
which.

Every evaluation records four things: the rule, the scenario, the observed value,
the outcome. That is what makes a threshold auditable — a reader can disagree with
the threshold as well as with the strategy.

> **A rule that cannot be evaluated is `UNDEFINED`, never a pass.** This is the
> single most consequential line in the module. A scenario that destroyed the trade
> ledger is exactly the one whose profit factor cannot be computed, so treating an
> unmeasurable metric as satisfying its threshold would make the most fragile
> scenarios the ones that pass.

**Failing scenarios are never hidden.** `RobustnessResult.threshold_failures()` and
`.failures` return them directly, and they are in every rendering.

---

## Fragility

`FragilitySummary` reports deterministic counts and order statistics:

`scenario_count`, `evaluated_count`, `skipped_count`, `undefined_count`,
`failed_count`, `experiment_count`, `comparison_count`, `thresholds_applied /
passed / failed / undefined`, `by_family`, `by_provenance`, `by_execution_path`,
and per metric: `measured`, `undefined`, `minimum`, `maximum`, `median`,
`worst_degradation`, `best_degradation`, `median_degradation`.

**There is no robustness score.** No weighted index, no 0–100 rating, no letter
grade, no composite. Two reasons:

1. The moment a single number summarises ninety scenarios, two strategies can be
   sorted by it — and a robustness layer that sorts strategies is a selection
   mechanism, which the boundary forbids.
2. The weights in such a score are free parameters. Whoever picks them decides
   which fragilities matter, and picking them after seeing the scenarios is an
   optimisation nobody would recognise as one.

`worst_degradation` names the extreme of a distribution, not a judgement. Undefined
and skipped scenarios are counted, never dropped: "38 of 40 passed" over a run
where twelve could not be evaluated is false in the direction that flatters.

---

## Data snooping

Every scenario records where its configuration came from:

| Provenance | Meaning |
|---|---|
| `PREDEFINED` | Declared by the platform before any result was seen. |
| `USER_SPECIFIED` | Named by the caller, who asserts it was chosen without seeing the result. |
| `DATA_DEPENDENT` | Chosen after inspecting performance. **Not independent evidence.** |
| `UNDECLARED` | The caller did not say. Treated as unknown, never as predefined. |

Two decisions:

* **Provenance is in the scenario's fingerprint.** The same window declared
  predefined and declared data-dependent are two different pieces of evidence, and
  a cache serving one for the other would erase the distinction the field exists to
  record.
* **`UNDECLARED` is not upgraded to innocent.** The result warns how many such
  scenarios it holds. The flattering default is available and is not taken.

A `DATA_DEPENDENT` scenario is never refused and never counted as independent
evidence. `RobustnessResult.data_dependent()` returns them, and
`DATA_SNOOPING_NOTE` is embedded in every result document.

---

## Multiple testing — a stated limitation

**This module applies no multiple-testing correction of any kind.**

It reports how many scenarios, checks and comparisons it holds — and nothing more.
No deflated Sharpe ratio, no probability of backtest overfitting, no adjusted
threshold, no p-value, **no significance claim in any form**.

A set of ninety scenarios evaluated against a threshold *will* produce failures by
chance. Nothing here adjusts for that. `MULTIPLE_TESTING_NOTE` is written into
every result document — in the stored artefact, not only in this page, because a
result read five years from now will be read without this page.

What the module *does* provide is the precondition: `RobustnessExperiment.trial_count`
is an honest count of configurations evaluated, aggregated **per question** rather
than across unrelated ones. A count aggregated across unrelated questions is worth
nothing.

The inferential layer — deflated Sharpe, PBO, permutation tests, combinatorial
purged cross-validation — is deferred to a later module built on this one. Building
it here would compute a correction inside the layer being corrected, and a
correction whose trial count comes from the same code that chose the trials is not
a correction. See [ADR-0028 §5](adr/0028-robustness-validates-and-does-not-search.md).

---

## Reproducibility and identity

Four deterministic identifiers, each derived from inputs alone:

| Identifier | Prefix | Covers |
|---|---|---|
| `robustness_config_id` | `rc-` | metric set, Module 019 conventions, degradation forms, mask policy, reconstruction, thresholds |
| `scenario_id` | `sc-` | the perturbation's full specification (including provenance) **+ the baseline** + engine version |
| `experiment_id` | `rx-` | family, name, provenance, check, every scenario fingerprint, + the baseline |
| `robustness_result_id` | `rr-` | baseline, configuration, every experiment, engine version |

The baseline is in the scenario identity deliberately: *"slippage × 2" is not an
identity*. The same perturbation over two results is two different scenarios, and a
cache keyed on the perturbation alone would serve one strategy's number for the
other.

**No clock reaches any identity.** `created_at` and `duration_ms` are
`ExecutionMetadata`, excluded from every fingerprint, and are the only fields that
differ between two runs over the same inputs. **No measured value reaches any
identity** either — which is what lets a result be looked up *before* it is
produced, which is exactly when a cache needs it.

Verified end to end: the same baseline, configuration and experiments produce the
same `result_id`, the same scenarios in the same order and the same `fingerprint()`,
hot and cold, with and without a cache, across processes.

---

## Caching

`RobustnessCache` is bounded, LRU, **never global**, and constructed by the caller —
exactly as Modules 017, 018 and 019 do it.

The key covers six things and all six are necessary:

1. the baseline's whole fingerprint (source identity + version + **column digest** +
   strategy + dataset build),
2. the robustness configuration including thresholds,
3. Module 019's configuration,
4. the set of experiments,
5. the **check registry's fingerprint** — so a result produced under an older
   definition of a check invalidates,
6. the engine version.

Separately, `RobustnessContext` memoises **one measurement per distinct view**,
keyed on the view's content digest. Ninety scenarios over one baseline measure the
baseline once; two scenarios deriving the same view share a measurement. In the
worked example, 14 scenarios cost 13 measurements.

---

## Parallelism

Scenarios are independent by construction: each derives its own view from a
read-only baseline, and no applier writes anything. The scenario layer is therefore
safe to evaluate concurrently.

**Result ordering is deterministic regardless.** Rows are sorted by
`(experiment_id, scenario_id)` — never by arrival, never by what a scenario
produced.

---

## CLI

```bash
aqrp robustness list
```

```bash
aqrp robustness show check.influence.trades
```

```bash
aqrp robustness analyze curve.csv --window 0:300 --window 300:600 --slippage 1.5 --annualise trading-days
```

```bash
aqrp robustness policy --min-sharpe 0.5 --max-drawdown 0.25
```

`--json` on any of them emits a machine-readable document.

* `list` / `show` touch no data — `show` prints each check's **limitations** beside
  its definition, at equal weight.
* `analyze` supplies **no scenarios of its own**: naming none is an error, not a
  default set. A CSV curve carries no trades, no recorded costs and no order
  stream, so the influence, side and re-costing families are *skipped with that as
  their reason*. A caller with a real `BacktestResult` uses the library.
* `policy` says explicitly when no threshold was supplied and the analysis
  therefore carries no verdict.

There is **no search command, no optimise command, no rank command and no select
command.** Those are not omissions to be filled in later; they are the boundary.

---

## Limitations

Stated here and on every result, because a robustness report read without them is a
stronger claim than the method supports.

1. **No multiple-testing correction, and no significance claim.** See
   [above](#multiple-testing--a-stated-limitation).
2. **A reconstructed curve is not the recorded curve.** Trade-influence, side and
   instrument scenarios rebuild the path from closed trades; the intra-trade path,
   the unrealised excursion and every non-trade equity movement are absent.
   Mitigated by comparing against a reference reconstructed the same way — not
   eliminated.
3. **Re-costing cannot say what the rule would have *done*.** Only what its
   recorded decisions would have cost. A strategy whose stops depend on the spread
   needs a re-run of Module 013.
4. **Cost multipliers are exact in total and approximate in timing** for the
   components no `Trade` records (spread, impact, fees) — those are charged at the
   final observation. Supply Module 014 breakdowns or an order stream for exact
   timing.
5. **Unrecorded cost components cannot be tested at all.** A bare `BacktestResult`
   nets impact and venue fees into its fill prices; those scenarios skip.
6. **A masked view's elapsed time still spans the gaps.** An annualised metric over
   a regime view is scaled over the whole period. Stated, not corrected.
7. **Overlapping windows are not independent samples**, and no claim is made about
   a set of them.
8. **Attribution is not a backtest.** A single side's or instrument's reconstructed
   path shared capital and limits with the rest of the book in the run that
   produced it.
9. **The module cannot tell a predefined stress test from a data-mined one.** Only
   the recorded provenance separates them, and it is the caller's declaration.
10. **A supplied result is trusted.** Currency and span are checked; nothing else
    can be. Two results produced under different data or different cost assumptions
    will be compared as though they differed only in the labelled parameter.
11. **No tests yet.** Module 020 shipped as a build-only phase; its unit,
    integration, adversarial and performance tiers are deferred to the
    platform-wide validation pass. What exists is the doctested examples, a passing
    architecture contract, and the manual end-to-end exercise recorded in the build
    ledger.

---

## See also

* [ADR-0028 — Robustness validates, and does not search](adr/0028-robustness-validates-and-does-not-search.md)
* [ADR-0027 — Statistics measure, and do not rank](adr/0027-performance-statistics-measure-and-do-not-rank.md)
* [ADR-0026 — Data validation is Module 018](adr/0026-data-validation-is-module-018.md)
* [STATISTICS.md](STATISTICS.md) — every metric this module reports
* [EXECUTION.md](EXECUTION.md) — the re-costing path
* [VALIDATION.md](VALIDATION.md) — the findings the data-quality checks read
