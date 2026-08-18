# Performance statistics

Module 019. The measurement layer: it turns a completed result into 137 typed,
deterministic, reproducible statistics, and it refuses to do anything else.

```python
from aqrp.statistics import (
    AnnualisationPolicy,
    PerformanceAnalyzer,
    PerformanceRequest,
    RiskFreePolicy,
    StatisticsConfig,
)

config = StatisticsConfig(
    annualisation=AnnualisationPolicy.trading_days(),
    risk_free=RiskFreePolicy.constant(0.02),
)
report = PerformanceAnalyzer(config).analyze(result)

report.value_of("risk.sharpe")  # a number, or None
report.get("trade.profit_factor")  # the value, with its status and its reason
report.undefined  # what the mathematics could not answer
report.not_applicable  # what the source never recorded
report.warnings  # what the run had to assume
```

---

## 1. Charter

**What did this result do?** That is the whole scope.

The package **does not**: generate, mutate, rank, score, select or optimise a
strategy; search a parameter space; compare two results; return a best of
anything; choose a benchmark, a period, a subset or a grouping; or modify the
result it is handed. Those belong to Modules 020–027, which sit above it and call
into it, and the prohibition is machine-checked
([ADR-0027](adr/0027-performance-statistics-measure-and-do-not-rank.md)).

It sits at the bottom of everything that draws a conclusion. Every number this
platform will ever rank, deflate or correct for multiple testing is produced here,
which is why a statistic that could itself be *selected* would make every
correction above it meaningless.

---

## 2. The three statuses

Every metric value carries a `MetricStatus`, and the three are kept apart because
collapsing them — or worse, collapsing any of them into `0.0` — makes a report say
the same thing about completely different situations.

| Status | Meaning | Example |
|---|---|---|
| `DEFINED` | There is a number. | A Sharpe ratio over 252 returns. |
| `UNDEFINED` | Every input was present; the mathematics has no answer. | A profit factor with no losing trade. |
| `NOT_APPLICABLE` | An input the metric declares was never in the source. | A win rate over a result with no trades. |

An `UNDEFINED` and a `NOT_APPLICABLE` value both carry a `reason` naming the
condition. `MetricValue.or_default(x)` exists for a caller who has decided what an
absent statistic means in *their* context; nothing inside this package calls it.

```python
report.get("trade.profit_factor")
# trade.profit_factor = undefined (no trade lost money, so the denominator is zero)
```

---

## 3. Conventions

### 3.1 Annualisation — undeclared until you declare it

`AnnualisationPolicy` starts at `AnnualisationBasis.UNDECLARED`. While it is
there, **every annualised metric reports `UNDEFINED`** with "no annualisation
convention was declared" as its reason. There is no 252, 365 or 8 760 anywhere in
the package that is not attached to a constructor a caller invoked *by name*.

| Constructor | Basis | Periods per year |
|---|---|---|
| `AnnualisationPolicy()` | `UNDECLARED` | — every annualised metric undefined |
| `.trading_days(252)` | `PERIODS_PER_YEAR` | 252 |
| `.calendar_days(365)` | `PERIODS_PER_YEAR` | 365 |
| `.hours_24_7(8760)` | `PERIODS_PER_YEAR` | 8 760 |
| `.per_year(n)` | `PERIODS_PER_YEAR` | whatever you say |
| `.calendar_time(days_per_year=365)` | `CALENDAR_TIME` | implied by the elapsed span |

The inconvenience is the mechanism. The same hourly return series annualised at 252
rather than 8 760 reports a volatility 5.9 times too small and a Sharpe ratio 5.9
times too large, and nothing in the number says so.

**Scaling rules.** Dispersion scales by `sqrt(periods_per_year)` — the
square-root-of-time rule, which assumes serially uncorrelated returns and is stated
in the definition of every metric that uses it. Return scales geometrically:
`(1 + total)^(periods / n) - 1` under `Compounding.GEOMETRIC`, or `mean * periods`
under `ARITHMETIC`. Alpha scales arithmetically, because compounding a regression
intercept is not defined.

**`return.annualised` and `return.cagr` are two horizons of one idea.** The first
uses the declared period count; the second uses the elapsed wall-clock span. They
agree for a regularly sampled series and differ for an irregular one, which is why
both are registered and each names its horizon.

### 3.2 Risk-free rate — zero, and it says so

`RiskFreePolicy` defaults to `RiskFreeBasis.ZERO`, and the result records
`"zero risk-free rate"`. Zero is a convention; absence is not.

| Constructor | Basis |
|---|---|
| `RiskFreePolicy.zero()` | the excess return is the return |
| `.constant(0.04)` | one rate for the horizon, annual by default |
| `.from_series([...])` | one rate per observation |

An annually quoted rate is de-annualised **geometrically** — `(1+r)^(1/n) - 1` — to
match the geometric compounding the return statistics use. A rate that cannot be
resolved (an annual quote with no declared convention, a series of the wrong
length) makes every excess-return metric `UNDEFINED` rather than silently zero.

### 3.3 Everything else on the configuration

| Field | Default | What it moves |
|---|---|---|
| `sample_variance` | `True` (`n-1`) | every variance, volatility, Sharpe, tracking error |
| `downside_threshold` | `0.0` | downside deviation, Sortino |
| `omega_threshold` | `0.0` | Omega |
| `tail_confidence` | `0.95` | VaR, CVaR |
| `quantiles` | `(0.05, 0.25, 0.5, 0.75, 0.95)` | every distribution summary |
| `excess_kurtosis` | `True` (3 subtracted) | every kurtosis |
| `zero_denominator` | `UNDEFINED` | every ratio |
| `non_finite` | `UNDEFINED` | any series with a `nan` |
| `equity` | `TRUNCATE` | any curve reaching zero |
| `confidence_level` | `0.95` | optional intervals |
| `with_uncertainty` | `False` | whether intervals are computed |
| `raise_on_metric_error` | `False` | whether a raising metric aborts the run |

`config.lines()` renders the ones a reader must see; `config.describe()` renders
all of them; `config.config_id` fingerprints them.

---

## 4. The metric model

Every metric declares itself. `MetricSpec` carries:

* **`metric_id`** — stable, namespaced, never renamed. `risk.sharpe` is what a
  stored row, a report column, a cache key and a caller's selection all name.
* **`name`**, **`definition`** — the definition is written in full: the divisor,
  the threshold, the quantile rule. `"Sharpe ratio"` says nothing; *"mean excess
  return over the standard deviation of the excess return, times the square root of
  the declared periods per year; excess is over the declared risk-free rate and the
  divisor is the sample one"* says everything.
* **`category`** — a **separate axis** from the namespace. `risk.sharpe` lives in
  the `risk` namespace because that is where a reader looks, and in the
  `RISK_ADJUSTED` category because that is how it is computed.
* **`unit`** — `fraction`, `ratio`, `currency`, `count`, `observations`, `seconds`,
  `days`, `years`, `dimensionless`.
* **`requires`** — the declared inputs. A metric whose inputs are not all present
  is answered `NOT_APPLICABLE` **without running**.
* **`annualised`**, **`needs_benchmark`**, **`needs_trades`** — the three
  dependencies a caller most often needs to filter on.
* **`direction`** — renderer metadata only. A string constant, not an enum:
  an enum invites a branch, and a module that could branch on "higher is better"
  could sort by it.
* **`version`** — changes when the *quantity* changes, reaches the metric-set
  fingerprint, and invalidates every cached result produced under the old
  definition.

### The registry

```python
from aqrp.statistics import default_registry

registry = default_registry()
len(registry)  # 137
registry.require("risk.sharpe")  # or MetricNotFoundError, listing the namespace
registry.in_namespace("drawdown")
registry.of_category(MetricCategory.RISK_ADJUSTED)
registry.fingerprint()  # over every definition and version
```

A registry is **built, not discovered** — no entry points, no plugin scan, no
import-time side effect — and is handed to an analyser, so one caller's addition
never changes what another measures. Registration refuses a blank identifier, a
namespace outside the eight declared ones, and a duplicate.

---

## 5. The 137 metrics

### `return` — 15

`initial_equity`, `final_equity`, `net_pnl`, `equity_growth`, `total`,
`cumulative`, `log_cumulative`, `annualised`, `cagr`, `arithmetic_mean`,
`geometric_mean`, `log_mean`, `best_period`, `worst_period`,
`positive_period_share`.

`return.total` is `final/initial − 1`; `return.cumulative` compounds the return
series. They agree when the curve never reached zero and differ when it did,
because the return series is truncated there and the endpoints are not.

### `risk` — 19 (12 `RISK`, 7 `RISK_ADJUSTED`)

Dispersion and tail: `volatility`, `volatility_annualised`, `downside_deviation`,
`downside_deviation_annualised`, `upside_deviation`, `semi_variance`,
`value_at_risk`, `conditional_value_at_risk`, `tail_ratio`, `gain_to_pain`,
`loss_period_share`, `worst_loss`.

Risk-adjusted: `sharpe`, `sortino`, `calmar`, `omega`, `martin`,
`return_over_drawdown`, `return_over_volatility`.

**Every denominator, named.**

| Metric | Numerator | Denominator |
|---|---|---|
| `risk.sharpe` | mean excess return | standard deviation of the **excess** return |
| `risk.sortino` | mean excess return | downside deviation of the **raw** returns about the threshold |
| `risk.calmar` | annualised geometric return | maximum fractional drawdown |
| `risk.martin` | annualised geometric return | Ulcer index |
| `risk.omega` | summed excess above the threshold | summed shortfall below it |
| `risk.return_over_drawdown` | compounded horizon return | maximum drawdown |
| `risk.return_over_volatility` | mean per-observation return | its standard deviation |

Value at risk is **historical**: the negated return quantile at `1 − confidence` by
linear interpolation, floored at zero. No distribution is fitted and normality is
never assumed.

### `drawdown` — 15

`maximum`, `current`, `average`, `count`, `unrecovered`, `average_duration`,
`longest`, `longest_days`, `recovery_longest`, `decline_longest`,
`time_underwater`, `ulcer_index`, `pain_index`, `deepest_depth`,
`recovery_factor`.

**The path is kept whole.** Every peak-to-peak episode is reconstructed with its
peak, trough, recovery and whether it recovered at all, and every aggregate reads
that reconstruction rather than re-scanning the curve.

* An episode is **peak-to-peak**, not peak-to-trough. Splitting at the trough would
  report the recovery as a separate positive episode and halve every duration.
* The last episode may be **open**. A run ending below its high-water mark has an
  episode with no recovery, reported as unrecovered — never as "recovered at the
  last observation", which is the most flattering error available here.
* `drawdown.average` is **episode-weighted**; `drawdown.pain_index` is
  **observation-weighted**. They are different statistics under different names.
* A drawdown **above 1.0** means the account went below zero. The fraction is
  `1 − equity/peak` and nothing clamps it, because clamping would hide a ruin.

### `trade` — 25

`count`, `winners`, `losers`, `breakeven`, `win_rate`, `loss_rate`,
`breakeven_rate`, `average`, `median`, `average_winner`, `average_loser`,
`largest_winner`, `largest_loser`, `gross_profit`, `gross_loss`, `net_profit`,
`profit_factor`, `expectancy`, `payoff_ratio`, `consecutive_wins`,
`consecutive_losses`, `forced_exits`, `average_duration`, `median_duration`,
`max_decline`.

* **Read from trade records, never from bar returns.** A win rate inferred from the
  sign of bar returns counts bars rather than decisions and produces a plausible
  number for a strategy that never closed a position. With no trades, all 25 are
  `NOT_APPLICABLE`.
* **Net of costs.** A trade that is gross-positive and net-negative is a loss.
* **Break-even is its own count.** `win_rate + loss_rate + breakeven_rate = 1`;
  the first two alone do not sum to one.
* **`gross_profit` is gross of the losses, not gross of costs.** The long-standing
  name; every figure here is net of costs.
* **Streaks are in closing order**, and a break-even ends both.
* **`trade.max_decline` is in currency.** The cumulative P&L path starts at zero
  and has no denominator, so a fractional trade-sequence drawdown reports something
  enormous and plausible. It is a trade-sequence measure and is **not** the equity
  curve's drawdown: it ignores open marks and the time between closes.
* **`expectancy` is the currency form.** The R-multiple form needs to be told what
  one unit of risk was, and this package is not told.

### `distribution` — 26

Eleven shape measures over the **return** sample and eleven over the **trade P&L**
sample, plus five quantile levels each: `mean`, `median`, `variance`, `stdev`,
`skewness`, `kurtosis`, `minimum`, `maximum`, `p05`, `p25`, `p50`, `p75`, `p95`.

Skewness is the **adjusted Fisher-Pearson** sample estimator; kurtosis is the
bias-corrected fourth moment, **excess** by default. Quantiles use NumPy's `linear`
method — the seventh of the nine standard definitions — named in every definition,
because the estimate moves between them. A constant sample has **no** skewness or
kurtosis: `UNDEFINED`, not zero.

A caller wanting other levels sets `config.quantiles` and reads
`report.get(...)`/the distribution summary rather than expecting new identifiers:
an identifier that appeared with a configuration setting would make the metric-set
fingerprint depend on it.

### `exposure` — 13

`time_in_market`, `average_gross`, `maximum_gross`, `average_leverage`,
`maximum_leverage`, `long_time_share`, `short_time_share`, `long_notional_share`,
`short_notional_share`, `traded_notional`, `turnover`, `concentration`,
`herfindahl`.

**Three tiers, and each metric declares which it is in.**

| Tier | Declares | Metrics |
|---|---|---|
| Recorded column | `EXPOSURE` | time in market, gross, leverage |
| Reconstructed from trades | `TRADES` | long/short shares, turnover, concentration |
| Not available at all | — | intraday exposure, exposure of a position never closed |

The reconstruction maps each completed trade's entry and exit instants onto the
observation timeline by binary search. It describes **what closed**: a position
still open when the run ended is not in the trade ledger and is in none of these
figures. Every reconstructed metric says so in its definition.

### `cost` — 11

`commission`, `spread`, `slippage`, `impact`, `fees`, `total`, `fills`,
`share_of_gross_profit`, `share_of_notional`, `per_trade`, `per_fill`.

**Recorded economics are analysed; nothing is re-modelled.** Module 014 owns what
trading costs. A statistics layer that re-derived a spread would eventually derive
a different one, and a report whose cost line disagrees with the equity curve
beside it is worse than one with no cost line.

**An unrecorded component is absent, not zero.** A `BacktestResult` carries
commission, spread and slippage on every fill and nets **market impact and venue
fees** into its fill prices. Both are `NOT_APPLICABLE` and a warning says so,
unless the caller supplies Module 014's breakdowns:

```python
from aqrp.execution import order_stream_from_result, recost

report_014 = recost(order_stream_from_result(result, specs=specs), model)

request = PerformanceRequest.of(result, breakdowns=[item.breakdown for item in report_014.fills])
```

`cost.total` covers the **recorded** components only, and `report.costs.recorded`
names which those were.

### `benchmark` — 13

`return`, `excess_return`, `active_return`, `tracking_error`,
`tracking_error_annualised`, `information_ratio`,
`information_ratio_annualised`, `beta`, `alpha`, `alpha_annualised`,
`correlation`, `up_capture`, `down_capture`.

**No automatic benchmark selection, ever.** The caller supplies a
`BenchmarkSeries`; with none, all 13 are `NOT_APPLICABLE`.

**Alignment is required, not performed.** The benchmark must hold exactly one
return per strategy return, in the same order. A mismatch produces a warning naming
both lengths and no comparison — nothing is resampled, forward-filled, reindexed or
truncated, because each of those is a modelling decision belonging to the caller.

Beta is the OLS slope of strategy **excess** on benchmark **excess**; alpha is the
per-observation intercept it implies; the information ratio is the
**active-return** form (mean active return over tracking error), not the
Sharpe-with-a-benchmark form.

---

## 6. Edge-case policy

Every case below has a deterministic answer. None of them produces a fake zero.

| Case | What happens |
|---|---|
| **Empty result** | Every metric `NOT_APPLICABLE`. 137 of them. |
| **One observation** | No return series. Equity metrics defined; return metrics `UNDEFINED` with "the equity curve holds 1 observation(s); a return needs two". |
| **Zero trades** | All 25 trade metrics and the trade half of the distribution family `NOT_APPLICABLE`. |
| **All winning trades** | `gross_loss = 0`; `profit_factor` and `payoff_ratio` `UNDEFINED`. |
| **All losing trades** | `gross_profit = 0`; `cost.share_of_gross_profit` `UNDEFINED`. |
| **All zero returns** | Volatility `0.0` (a real answer); Sharpe, Sortino and `return_over_volatility` `UNDEFINED`; skewness and kurtosis `UNDEFINED`. |
| **Zero volatility** | Sharpe `UNDEFINED` — "the excess return has no dispersion". |
| **Zero drawdown** | Calmar, Martin, `return_over_drawdown`, `recovery_factor` `UNDEFINED`; `drawdown.average` `UNDEFINED` (no episode); `drawdown.maximum` `0.0`. |
| **Zero gross loss / gross profit** | `UNDEFINED`, never `inf`. |
| **Negative or zero equity** | Under `EquityPolicy.TRUNCATE` (default) the return series ends at the last positive observation and a warning records where; under `UNDEFINED` nothing return-derived is reported. The **drawdown** is computed over the whole curve regardless, so the fall that caused the ruin is not hidden — and its fraction may exceed 1.0. |
| **NaN / infinity** | Under `NonFinitePolicy.UNDEFINED` (default) every return-derived metric is `UNDEFINED` and a warning counts the bad observations; `EXCLUDE` drops them and records how many; `RAISE` refuses. Nothing is interpolated or filled. |
| **Irregular timestamps** | Accepted; nothing is resampled. Use `AnnualisationPolicy.calendar_time()`, under which the elapsed span is the horizon and the observation count implies the frequency. |
| **Out-of-order timestamps** | `SourceUnusableError`. Refused, never sorted: sorting would produce statistics describing a series nobody has. |
| **A metric raises** | Converted to `UNDEFINED` naming the exception, so one estimator does not suppress the other 136. `raise_on_metric_error=True` propagates instead. |
| **Unknown metric identifier** | `MetricNotFoundError`, whose context lists the registered identifiers in the same namespace. |

---

## 7. Breakdowns

All three are **caller-supplied**. None is chosen, and none is ranked.

**Long / short.** On by default. `report.trades` maps `TradeSide` to a summary and
contains only the sides the result actually traded — a long-only rule has *no*
short statistics rather than short statistics that are all zero. Each side carries
its own counts, rates, gross/net P&L, profit factor, distributions and
`max_decline`.

**Groupings.** `TradeGroupBy.SYMBOL | SIDE | STRATEGY | EXIT_REASON | TAG` — a
closed set of *recorded attributes*, not callables, so a grouping fingerprints and
reproduces and cannot be an arbitrary predicate that selects a favourable subset
without leaving a trace. Groups come back in **sorted key order**. Under `TAG` a
trade with three tags appears in three groups, so the counts sum to more than the
trade count; that is what a tag means.

**Time.** `PeriodGrain.HOUR | DAY | WEEK | MONTH | QUARTER | YEAR | SESSION`.
Every grain but the last is a pure function of the UTC instant and reproduces
exactly (`2026-03`, `2026-W12`, `2026-Q1`). `SESSION` uses labels the caller
supplied with the observations, and reports nothing when they did not: a session
boundary is a venue calendar's, which this package does not own and will not
invent.

A bucket's **return** compounds the returns *within* it — the move across a
boundary belongs to the later bucket — so the buckets multiply back to the whole-run
return exactly. A bucket's **drawdown** resets its peak at the bucket start, so it
answers "how far did it fall during March?" rather than "how far below the all-time
high was it during March?".

---

## 8. Aggregation

**Ratios are never averaged.** A portfolio Sharpe is not the mean of the daily
Sharpes, and nothing in this package computes one that way. Every ratio at every
level of aggregation is computed from the underlying series:

* period statistics recompute from the bucket's own observations;
* side and group statistics recompute from that subset's own trades;
* the whole-run statistics recompute from the whole return series.

The one place where aggregation is genuinely additive — the cost ledger — sums
recorded lines, and says which lines it summed.

---

## 9. Uncertainty

`ConfidenceInterval` records a sample size, a standard error, a level and the
**method** that produced them. Every `MetricValue` carries a `sample_size` whether
or not an interval was computed, because a Sharpe ratio over nine observations and
one over nine hundred are not the same claim.

`config.with_uncertainty` is **off by default**: an interval is an extra claim, and
a report that always carried one would invite the significance test this module
refuses to perform. Nothing here declares a strategy statistically significant,
and nothing branches on an interval. `ConfidenceInterval.includes(x)` exists for a
reader; no code in the package calls it.

---

## 10. No look-ahead

For time-series statistics: chronological order is **preserved**, never restored.
Nothing sorts, shuffles or resamples. The `i`-th return is the move from
observation `i` to observation `i+1`, computed from those two observations and from
nothing later.

For aggregate statistics: they operate on the **completed** result. A maximum
drawdown, a Sharpe ratio and a win rate are properties of the whole run and are not
online statistics; nothing here pretends otherwise, and a caller wanting an
expanding-window view computes one by calling this package repeatedly over
prefixes.

---

## 11. Identity and reproducibility

Three identifiers, each derived from inputs alone and none reading a clock.

| Identifier | Prefix | Covers |
|---|---|---|
| `StatisticsConfig.config_id` | `sc-` | every convention |
| `metric_set_id(specs)` | `ms-` | every selected metric's full spec, including version |
| `PerformanceIdentity.result_id` | `ps-` | source id + version + column digest, config, metric set, benchmark, engine version |

`PerformanceRequest.request_id` (`pq-`) covers the same plus the breakdowns asked
for.

> Same source result + same configuration + same metric definitions ⇒ same
> `result_id`, same values in the same order, same `fingerprint()`.

The **column digest** matters as much as the identifier: two results that share an
identifier but hold different numbers are never confused, which an identifier alone
cannot prevent. `ExecutionMetadata` — the creation time, the elapsed milliseconds —
is excluded from every fingerprint and is the only thing that differs between two
runs of one measurement.

---

## 12. Caching

Optional, bounded, LRU, and **never global**: a `PerformanceCache` is constructed
and handed to an analyser.

```python
from aqrp.statistics import PerformanceAnalyzer, PerformanceCache

cache = PerformanceCache(max_entries=200)
analyzer = PerformanceAnalyzer(config, cache=cache)
```

The key covers six things and all six are necessary: source identity, source
version, column digest, configuration fingerprint, metric-set digest, benchmark
fingerprint — plus the engine version. A performance cache that returns the wrong
numbers is far worse than no cache: it produces a plausible Sharpe ratio for the
wrong strategy and nothing downstream can tell.

`cache.invalidate_source(source_id)` drops everything about one source; it is belt
to the key's braces rather than the mechanism that keeps the cache correct.

---

## 13. Complexity

| Family | Cost |
|---|---|
| Return derivation | `O(n)`, once per context |
| Drawdown path and episodes | `O(n)` time, `O(n + k)` space, once |
| Return moments and quantiles | `O(n)` per moment, `O(n)` per quantile by introselect |
| Trade statistics | `O(t)`; grouping `O(t log g)` |
| Exposure | `O(n)` column + `O(t log n)` reconstruction |
| Costs | `O(1)` over an already-summed ledger |
| Benchmark | `O(n)` |
| Period breakdown | `O(n)` total across all buckets |
| One metric, given the context | `O(1)`–`O(n)`; every derived series is computed once and cached |

Numerically: sums are pairwise (arrays) or exact (`math.fsum`, Python sequences);
variance is two-pass and centred, never `E[x²] − E[x]²`; higher moments are
computed from already-centred deviations; the drawdown running maximum is one pass;
a compounded return goes through logarithms when every gross return is positive, to
avoid the underflow a long series of small returns produces.

---

## 14. CLI

```bash
aqrp statistics list                       # the catalogue
aqrp statistics list --namespace drawdown  # one family
aqrp statistics list --annualised          # what needs a convention
aqrp statistics show risk.sharpe           # one metric, in full
aqrp statistics conventions --annualise trading-days --risk-free 0.02
aqrp statistics compute equity.csv --annualise trading-days --grain month
```

`compute` reads a CSV with a `timestamp` column and an `equity` column, in
chronological order. That is the honest input: this package measures completed
results and the CLI has no backtest command to produce one. A caller with a real
`BacktestResult` uses the library, where the trades, the exposure column and the
recorded costs come with it.

`--annualise` takes a **name** — `none`, `trading-days`, `calendar-days`, `weekly`,
`monthly`, `hourly-24-7`, `calendar-time` — so that choosing 252 is visible in the
command line. An unknown name is refused, not defaulted.

`--json` on any command emits the machine-readable form. There is deliberately no
command that ranks, selects or searches.

---

## 15. Limitations

Stated rather than approximated. Each of these is something this module could
produce a plausible number for and does not.

* **Autocorrelation is not corrected for.** Annualisation uses the
  square-root-of-time rule throughout. Over autocorrelated returns the annualised
  volatility is understated and the Sharpe ratio overstated. A Newey-West or
  variance-ratio correction is a modelling choice, and one applied silently is a
  number nobody can reproduce.
* **Nothing is deflated.** No deflated Sharpe ratio, no probability of backtest
  overfitting, no multiple-testing correction. Those need the trial count, which is
  Module 020's to record — and a correction computed here would be computed by the
  layer being corrected.
* **No significance is declared.** Standard errors and intervals are offered;
  no verdict is.
* **Market impact and venue fees are absent unless supplied.** A `BacktestResult`
  nets them into its fill prices. See §5, `cost`.
* **Exposure between observations is unknown.** The reconstruction is at
  observation granularity; a position opened and closed within one bar contributes
  one observation of occupancy.
* **Open positions are outside the trade statistics.** The trade ledger records
  what closed. A strategy ending with half its book open has trade statistics
  describing the other half.
* **Sessions are not derived.** `PeriodGrain.SESSION` needs caller-supplied labels.
* **Benchmarks are not aligned.** A mismatch is reported, not repaired.
* **Multi-currency results are not converted.** Every monetary figure is in the
  result's own currency, carried on `SourceRef`.
* **Nothing is online.** Every aggregate describes the completed result. An
  expanding-window view is repeated calls over prefixes.

---

## 16. What Modules 020+ inherit

* **Module 020 (robustness)** inherits the measurement it cannot influence. Deflated
  Sharpe and probability of backtest overfitting rest on `risk.sharpe`, and the
  boundary is what makes the correction mean something: the trial count can be
  recorded honestly only if the statistic was not itself a trial.
* **Module 021 (optimisation)** inherits `PerformanceResult` as the objective's
  input, and inherits the rule that it must name the metric it is optimising by its
  stable identifier — which is recorded, and therefore auditable.
* **Module 023 (experiment tracking)** inherits `PerformanceIdentity`. "This result
  was measured, under these conventions, by these metric definitions" is a join
  rather than a claim.
* **Module 028 (reporting)** inherits `MetricSpec.direction`, `MetricSpec.unit` and
  the three statuses — everything a renderer needs, and nothing it could sort by
  without saying so.
