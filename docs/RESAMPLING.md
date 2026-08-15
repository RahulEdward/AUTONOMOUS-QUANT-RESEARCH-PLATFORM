# Resampling

How the platform converts between timeframes, and why every conversion carries a
receipt.

Module 009 owns [`aqrp.resampling`](../src/aqrp/resampling). This document is the
reasoning and the operator's reference; the docstrings are the API.

---

## 1. Why this is dangerous

Resampling is the operation most quietly responsible for wrong research results,
because **it always produces something plausible**.

* A daily bar built by dividing the epoch by 86,400 is an hour out of phase for
  half the year, and looks exactly like a daily bar.
* A four-hour bar built from two of the sixteen one-minute bars it should contain
  is six numbers indistinguishable from a real one.
* A series stamped at the bar's close and read as though stamped at its open is
  shifted by one bar, which looks like an extraordinarily good signal.
* A conversion that spans the weekend gap and one that does not produce different
  returns, and neither says which it did.

None of these fails. All of them produce a series a study will happily run on.

So three things are true of everything here:

```python
from aqrp.resampling import resample

result = resample(chunk, "4h", "15m")
result.metadata.completeness  # what each bar was actually built from
result.report.describe()  # what the conversion did, as a record
result.chunk  # and only then, the bars
```

---

## 2. What can be converted into what

Three timeframe classes, and conflating them is how a resampler produces monthly
bars that are all 30 days long.

| Class | Members | Boundaries computed by |
|---|---|---|
| `TICK` | The tick sentinel | Nothing — a tick is an event. Source only. |
| `FIXED` | 1s … 4h | Integer arithmetic on epoch nanoseconds |
| `CALENDAR` | Daily, weekly, monthly | A local date in a stated timezone |

The rule: **a source must nest evenly inside its target.**

| Conversion | Allowed when |
|---|---|
| tick → anything | Always. Ticks have no interval of their own to straddle. |
| fixed → fixed | The target is a whole multiple of the source |
| fixed → calendar | The source divides a day, which lines its grid up with midnight |
| calendar → calendar | Days into weeks or months; whole multiples of one unit |
| calendar → fixed | Never |
| anything → tick | Never |

```python
>>> can_resample(parse_timeframe("15m"), parse_timeframe("1h"))
True
>>> require_resample(parse_timeframe("7m"), parse_timeframe("1h"))
ValidationError: source timeframe does not divide the target evenly
```

**Weeks do not nest into months.** A month is not a whole number of weeks, and
aggregating one into the other would put a bar's first days in one month and its
last in another.

### The one case the predicate cannot settle

A fixed source against a calendar target in a **non-UTC** zone. Whether a
four-hour bar straddles a New York midnight depends on the zone's offset, which
changes twice a year. The predicate allows it; the engine checks the actual
bucket opens against the source grid and records a note:

```
note: 5 of 6 bucket boundaries do not fall on the 4h grid, so those bars cover a
nominal rather than an exact 1d; source bars are attributed by their open and
none is split
```

**A source bar is never split.** It goes to the bucket its *open* falls in, so
totals stay conserved either way. The note says when the interval is nominal
rather than exact.

---

## 3. Boundaries

Every resample is two steps: decide the grouping, then reduce over it. Separating
them is what lets one kernel serve three kinds of boundary — the kernel never
learns what a month is.

### Fixed

Integer arithmetic on epoch nanoseconds. A four-hour bar is exactly
14,400,000,000,000 nanoseconds, always. An `anchor` shifts the phase, so a
four-hour grid can start at 21:00 rather than midnight.

### Calendar

**A day is not 86,400 seconds.** On the two days a year a local clock moves it is
82,800 or 90,000. So the local date is computed first, the grouping is done on
*that*, and only then is each group's opening instant converted back to UTC.

```python
result = resample(chunk, "1d", "1h", timezone="America/New_York")
result.metadata.source_bars  # ... 24, 24, 23, 24 ...  across the spring forward
```

The local dates themselves are vectorised: the zone's transitions over the span
are a handful of instants, `searchsorted` gives every bar its offset, and adding
it turns the timestamp into a local wall clock. Measured at **~16,000,000
bars/second** over twenty years of New York.

### Session-anchored

The daily bar a desk actually uses. An FX day starts at the New York close and an
index-future day starts the previous evening; a statistic computed against a UTC
midnight boundary is measuring a different day's news.

```python
from aqrp.sessions import SessionEngine

engine = SessionEngine.for_forex()
Resampler(ResampleRule.of("1d", "1m", session="london"), engine).resample(chunk)
```

**Bars outside every occurrence are dropped, not folded into a neighbour.** A
print during an exchange halt belongs to no session bar; attaching it to the next
one would move it into a period it did not occur in. The count is on the report.

---

## 4. The rule

A resample has more parameters than its two timeframes, and every one changes
the numbers. `ResampleRule` carries all of it in one frozen value, so a
conversion is reproducible from a record rather than from the arguments someone
happened to pass.

| Field | What it decides |
|---|---|
| `target` / `source` | The conversion, and whether it is legal |
| `timezone` | Where a calendar day begins |
| `session` | Which session's occurrences become the buckets |
| `anchor` | The phase of a fixed grid |
| `week_start` | Which weekday a week begins on (Sunday is `6`) |
| `label` | `OPEN` (default) or `CLOSE` |
| `partial` | `KEEP` (default), `DROP`, `DROP_LAST` |
| `min_completeness` | What counts as a complete bar |
| `columns` | Aggregation policies for auxiliary columns |

**`label` defaults to `OPEN`.** A bar stamped at its open has a timestamp known
before its prices are, which is the property that makes look-ahead detectable.

`rule.describe()` is what gets written into an experiment record: two runs that
produce different numbers must differ in something that was written down.

---

## 5. Auxiliary columns

`BarChunk` carries OHLCV and nothing else, so spread, tick volume and real volume
travel alongside as named arrays with a declared aggregation each.

| Column | Policy | Why |
|---|---|---|
| `tick_volume`, `real_volume`, `trades` | `SUM` | They are counts |
| `spread`, `vwap` | `MEAN` | They are rates; summing would grow with bar size |
| `spread_max` / `spread_min` | `MAX` / `MIN` | Worst- and best-case bounds |
| `open_interest`, `bid`, `ask` | `LAST` | State carried to the close |

```python
Resampler(rule).resample(chunk, {"spread": spreads, "tick_volume": ticks})
```

**A column with no declared policy is refused.** Choosing one silently is how a
column that should have been summed gets averaged, and the result looks plausible
at every scale.

---

## 6. Per-bar metadata

An aggregated bar looks exactly like a bar that was delivered. That is the
problem this solves.

| Field | Meaning |
|---|---|
| `source_bars` | How many source bars went into it |
| `expected_bars` | How many should have |
| `completeness` | The fraction |
| `is_partial` | Whether it fell short of the threshold |
| `follows_gap` | Whether the bucket before it was empty |
| `first_source` / `last_source` | The earliest and latest source timestamps |

**The expectation is the bucket's own duration divided by the source's**, not the
target's nominal length. This is the only definition that is right in every case
the engine produces:

* a nine-hour London session bar expects 540 one-minute bars, not 1,440;
* a New York day on the spring-forward Sunday expects 23 hours, not 24;
* an exchange half day expects the hours the venue was actually open.

Dividing the nominal length instead would mark every one of those partial, which
is the same as marking none of them.

`follows_gap` is distinct from `is_partial` on purpose: a bar can be complete and
still follow a hole, and a study that discards partial bars would otherwise not
notice the hole beside them.

---

## 7. Four execution modes, one answer

Every mode produces identical bars. That property is not free, and it is the
reason it is tested at a million rows rather than at a hundred: a study's numbers
must not change because a file was read in chunks.

| Mode | Method | For |
|---|---|---|
| Vectorised | `resample` | The whole series in memory. The reference. |
| Chunked | `resample_stream` | One chunk at a time, however large the file |
| Streaming | `StreamingResampler.push` | One bar at a time, live or event-driven |
| Parallel | `resample_many` | Several series across threads |

The chunked mode's difficulty is the **boundary**: a chunk almost never ends on
a bucket boundary, so its last bucket is carried into the next chunk rather than
emitted. Getting that wrong produces a spurious extra bar at every chunk
boundary — invisible at a glance, fatal to a return series. There is a regression
test for exactly this.

The streaming mode **emits a bar only once it cannot change**. The forming bucket
is readable through `current()` and is never returned by `push()`, because a
system that acted on a bar that later changed acted on information it did not
have.

Parallelism is across *series*, never within one. Splitting a single series means
deciding where its buckets fall, which is the work.

---

## 8. Validation

Six invariants, checked against the input rather than by inspecting the output
alone.

| Check | What it asserts |
|---|---|
| `conservation` | Every source bar was aggregated or reported dropped |
| `extremes` | Each high is the max of its source highs; each low the min |
| `endpoints` | Each open is its first source bar's; each close its last |
| `volume` | Volume sums, to floating-point tolerance |
| `ordering` | Timestamps strictly increase and land on bucket boundaries |
| `containment` | `low <= open, close <= high` |

```python
verdict = validate_resample(chunk, result, resampler.plan(chunk.timestamps))
verdict.summary()  # 'valid: 6 checks passed over 1,000,000 source bars'
```

The point is not that the kernel is suspected — it is that the *inputs* are. A
duplicate timestamp, an inverted bar, a session catalogue that does not match the
data: each produces output that looks entirely normal.

Off by default; it costs roughly what the conversion does. Worth paying once
against a new vendor's data.

```bash
aqrp sessions resample EURUSD_M1.csv 1h --check
```

---

## 9. Ticks

Ticks become a degenerate series in which every "bar" is one print with
`open == high == low == close`, and that series goes through the ordinary
plan-and-reduce path. One kernel, one set of invariants.

```python
resample_ticks(timestamps, ResampleRule.of("5m"), prices, volumes)
resample_ticks(timestamps, rule, bid=bids, ask=asks, use=TickPrice.MID)
```

**Which price becomes the bar is explicit and has no default that quietly picks
one.** A bar series built from the bid and a strategy that buys at the close is a
strategy that never pays a spread; a backtest that fills at the mid has assumed
away the spread entirely.

**Volume is a count when there is nothing to sum.** A quote feed has no traded
size, so omitting the column gives ones — a tick volume, which is what
MetaTrader's `<TICKVOL>` already is. Reporting zero would make every
volume-conditioned rule silently inert.

**Duplicate timestamps are normal here**, unlike in a bar series, and the sort is
stable so two prints at one instant keep the order the exchange sent them.

---

## 10. Measured performance

On the development workstation, one-minute source bars.

| Operation | Rate |
|---|---|
| 1M bars → 5m | ~8,500,000 bars/s |
| 1M bars → 1h | ~16,000,000 bars/s |
| 1M bars → 4h | ~12,500,000 bars/s |
| 1M bars → 1d (calendar) | ~6,300,000 bars/s |
| 10M bars → 1h | ~23,000,000 bars/s |
| Ticks → 1m | ~17,500,000 bars/s |
| Output validation | ~165,000,000 bars/s |
| Chunked, from a streaming source | ~8,900,000 bars/s |
| 4 series, 1 worker → 4 workers | 22.8M → 31.4M bars/s (1.38×) |

Reproduce with `pytest -m performance -s tests/performance/test_session_benchmarks.py`.

These are **measurements, not budgets**, taken on an otherwise idle machine. The
same suite run alongside the rest of the performance tier measures three to four
times slower on the same hardware, which is what the numbers are worth: the trend
across releases means something and the absolute value does not. The assertions
in the suite are floors an order of magnitude below the figures above, so only a
real regression fails and a busy CI runner does not.

---

## 11. Configuration

```yaml
resampling:
  timezone: UTC
  week_start: 0        # Monday; a foreign-exchange week starts on Sunday, 6
  label: open          # open | close
  partial: keep        # keep | drop | drop_last
  min_completeness: 0.0
  validate_output: false
  parallel_workers: 1
```

---

## 12. Known limitations

**No parallelism within a single series.** A series cannot be split without first
deciding where its buckets fall, which is the work. Parallelism is across series.

**A streaming session-anchored resample plans per bar.** Each pushed bar queries
the session engine for its bucket. Correct, and slower than the vectorised path
by a wide margin; use the chunked mode for anything historical.

**`week_start` applies to weekly buckets only.** Monthly buckets always begin on
the first of the month, and daily buckets on local midnight.

**Sub-second timeframes are supported but not benchmarked at scale.** The
boundary arithmetic is integer nanoseconds throughout, so precision is exact; the
performance figures above are all from one-minute sources.

**Bars are attributed by their open, never split.** For a fixed source against a
misaligned calendar target this makes the output bar cover a nominal rather than
an exact interval. The engine says so on the report rather than refusing.
