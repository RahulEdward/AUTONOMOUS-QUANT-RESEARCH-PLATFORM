# Data quality engine

Deciding whether a series is sound, saying precisely what is wrong with it, and
repairing only what can be repaired without inventing prices.

## The three rules

**Analysis and cleaning are separate.** Detection produces findings; cleaning
produces a new series and an audit. A pipeline that repaired as it detected
would make "what was wrong with this data?" unanswerable after the fact.

**Nothing is modified silently.** Every correction is recorded with what it did,
how many rows it touched, why, and whether it **invented data**. A dataset that
scores well after cleaning must be traceable to what produced that score.

**A skipped rule says so.** "No spread problems" and "spread was never checked"
are different statements, and only one is reassuring. Every rule that does not
run reports the reason.

---

## In one page

```python
from aqrp.quality import analyse, clean, score_report

report = analyse(chunks)
score = score_report(report)

print(score.summary())  # '100.0/100 (excellent), 500,000 bars'
print(report.summary())  # '0 fatal, 0 warning, 3 informational'
```

If it is not usable, clean it and look at what changed:

```python
cleaned, cleaning = clean(chunks)

print(cleaning.summary())  # '500,001 -> 500,000 bars, 1 removed'
for line in cleaning.audit.lines():
    print(line)
# deduplicated 1 row: rows shared a timestamp with an earlier row; the first was kept
```

Or from the command line:

```bash
aqrp data check EURUSD_H1.csv --minimum-score 90
```

which exits non-zero below the threshold.

---

## Findings

Twenty-six kinds, in three severities.

**Fatal** — the data cannot be used. Not a deduction: any scheme where enough
clean data outvotes one impossibility would eventually let one through.

| Kind | Means |
|---|---|
| `duplicate_timestamp` | two bars claim the same instant; every lookup by time is ambiguous |
| `out_of_order` | a bar precedes its predecessor; a return was computed backwards |
| `inverted_range` | `high < low` |
| `open_out_of_range` / `close_out_of_range` | a price outside its own bar |
| `non_positive_price` | zero or negative; poisons every log return downstream |
| `negative_spread` | the ask below the bid |

**Warning** — real, quantified, and deducted from the score in proportion to how
much of the series it affects.

| Kind | Means |
|---|---|
| `missing_bar` | bars absent from an otherwise regular series |
| `unexplained_gap` / `broker_gap` | a discontinuity a calendar does not account for |
| `price_spike` | a log return beyond `spike_sigma` standard deviations |
| `bad_tick` | a spike that immediately reverses — an error rather than an event |
| `range_outlier` | a bar whose high-low range dwarfs the series' |
| `constant_price` | a run of identical closes; a stale quote republished |
| `abnormal_spread` | a spread far outside its own distribution |
| `stale_feed` | a run of zero-volume bars |
| `session_mismatch` | bars outside the declared trading session |
| `dst_discontinuity` | a one-hour jump on a sub-hourly series |
| `irregular_cadence` | no discoverable interval |
| `unaligned_timestamp` | five-minute bars landing at 09:03 |

**Informational** — noticed, reported, and costing nothing.

| Kind | Means |
|---|---|
| `weekend_gap` / `holiday_gap` | a market that closes is not a defect |
| `flat_bar` | `open == high == low == close`; normal in thin instruments |
| `volume_spike` | usually real — an expiry, a rebalance, a news release |
| `zero_volume` | many FX feeds report none at all |
| `timeframe_mismatch` | the file name says `H1` and the data says thirty minutes |

Every finding carries a **confidence**. A finding from a threshold is a
judgement and says so: `inverted_range` is 1.0 because it is arithmetic;
`price_spike` is below 1.0 because eight sigma is an opinion about a market.

---

## Rules

Eleven, in four families. Each declares when it does *not* apply.

| Rule | Family | Skipped when |
|---|---|---|
| `ordering` | structure | never — it applies to every series |
| `continuity` | structure | no discoverable cadence, or an irregular one |
| `cadence` | structure | the series is daily or longer: no intraday grid |
| `ohlc_integrity` | OHLC | never |
| `flatness` | OHLC | never |
| `spread` | OHLC | the source has no spread column |
| `price_anomaly` | statistical | too few bars, or no meaningful return variation |
| `volume_anomaly` | statistical | the source reports no volume |
| `session` | calendar | no trading session was declared |
| `daylight_saving` | calendar | the interval is an hour or longer |
| `timeframe` | calendar | no cadence, or no declared timeframe to compare against |

Two of those skips are worth explaining, because both were bugs first:

**`daylight_saving` on hourly bars.** A spring-forward removes exactly one hour.
On an hourly series that is one missing bar, and nothing in the timestamps can
distinguish it from a vendor dropping a bar. Reporting it would be a guess with
a confident label.

**`price_anomaly` on a near-constant series.** A series whose returns vary by a
millionth of a basis point is a straight line as far as any market is concerned,
and the only thing an eight-sigma test finds in it is floating-point noise. The
floor is absolute, not merely non-zero.

**Statistics are measured once, from the whole series.** A rule computing its own
standard deviation per chunk would judge each chunk against itself, so a chunk
that is *entirely* anomalous would look normal — which is exactly the case worth
catching.

---

## Cleaning

Six operations, each independently switchable:

| Operation | Invents data | Notes |
|---|---|---|
| sort chronologically | no | stable, so the choice is reproducible |
| remove duplicates | no | keeps the **first**; neither is provably right, but the first is what a chronological read encounters |
| drop impossible bars | no | there is no correct value to substitute for a high below a low |
| clamp out-of-range open/close | no | to the bar's own high or low |
| align timestamps to the grid | no | rounds **down**, never to nearest |
| interpolate bad ticks | **yes** | off by default, capped, and flagged |

Two of those choices are load-bearing.

**Alignment rounds down.** Rounding to nearest would move a bar's open *after*
prices the bar already contains — a look-ahead bias introduced by a cleaning
step, which is the worst possible place to introduce one.

**Interpolation is off, capped and flagged.** Every interpolated bar is a price
that was never traded, and a backtest over invented bars measures the
interpolation as much as the strategy. It is off by default; when enabled it
refuses past `max_interpolated_share` (1% by default), because a dataset that is
thirty per cent synthetic is a simulation; and the report says
`CONTAINS INVENTED DATA` for as long as it exists.

```python
from aqrp.quality import CleaningOptions

CleaningOptions.conservative()  # never alters a value: sort and deduplicate only
CleaningOptions.none()  # changes nothing; useful for measuring
```

**Missing bars are never filled.** Absent data is not wrong data. A gap survives
cleaning and is still reported afterwards, which is the honest outcome.

---

## Scoring

```python
score = score_report(report)
score.value  # 0.0 - 100.0
score.usable  # False if anything fatal
score.grade  # 'excellent' | 'good' | 'acceptable' | 'poor' | 'unusable'
score.reason  # 'mainly missing_bar (-4.2), bad_tick (-0.8)'
```

Four properties, each chosen against a specific failure:

* **Anything fatal forces zero.** Not a large deduction — zero.
* **Deductions are proportional to the share of bars affected.** Ten thousand
  missing bars in ten million is a 0.1% gap; in twenty thousand it is a broken
  dataset. An absolute count cannot tell those apart.
* **Confidence scales the deduction.** A tentative finding costs less than a
  certain one, which is what stops a sensitive threshold from dominating.
* **Expected gaps and a mismatched label cost nothing.** A weekend is not a
  defect, and a file named wrongly is a naming problem.

An empty series is unusable, and an unusable dataset never passes a threshold —
including a threshold of zero.

---

## Streaming

For a series too large to materialise:

```python
from aqrp.quality import QualityAnalyzer, QualityReport, measure_series

statistics = measure_series(chunks)  # one bounded sample
report = QualityReport()

for chunk in QualityAnalyzer().analyse_stream(chunks, statistics=statistics, report=report):
    consume(chunk)  # chunks pass through unchanged

print(score_report(report).summary())
```

The chunks are yielded unchanged: analysis observes, it does not transform. A
finding kind is reported **once** across the whole series rather than once per
chunk, and a gap straddling a chunk boundary is seen because each chunk knows
its predecessor's last timestamp.

---

## Configuration

```yaml
quality:
  spike_sigma: 8.0
  range_sigma: 8.0
  volume_sigma: 10.0
  spread_sigma: 6.0
  bad_tick_reversion: 0.8
  constant_price_run: 10
  zero_volume_run: 20
  min_bars_for_statistics: 100
  minimum_score: 70.0
  clean_on_load: false
  interpolate_bad_ticks: false
```

Every one of these is a judgement rather than a fact, which is why they are
configuration at all: a four-sigma return is extraordinary in an equity index
and ordinary in a crypto pair.

---

## Known limits

* **These rules use no exchange calendar.** Holiday and session findings are
  inferred from the data's own shape, and `session_hours` must be declared. The
  calendars themselves exist in [`aqrp.sessions`](SESSIONS.md) as of Module 008;
  wiring them into these rules would change what a completed module reports, so
  it is deliberately left to the caller — label the series first, then judge it.
* **DST is detected, never repaired.** Correcting it needs the named-region
  timezone [`aqrp.sessions.zones`](SESSIONS.md) provides. The detection stays as
  a *finding*: a discontinuity the quality engine silently repaired would be a
  correction nobody could review.
* **Percentiles in a profile are estimates**, from reservoir sampling, and are
  labelled as such.
* **Spread rules need a spread column.** The loader recognises `bid`, `ask` and
  `spread` roles, but a `BarChunk` carries only OHLCV; a caller wanting spread
  rules supplies the array to the `RuleContext` itself.

## Related

* [Market data loader](DATA.md) — where the series comes from.
* [ADR-0010](adr/0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md)
  — why loading and quality are two modules and not one.
