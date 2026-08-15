# Instruments

Contract rolls, corporate actions, and what it takes to make a price history
mean one thing over twenty years.

Module 010 owns [`aqrp.instruments`](../src/aqrp/instruments). This document is
the reasoning and the operator's reference; the docstrings are the API.

---

## 1. Why this is dangerous

Every failure in this subject produces a **plausible chart**. That is the whole
problem, and it is why the module is shaped the way it is.

* An uncorrected 2-for-1 split puts a 50% single-bar loss in a series. Every
  volatility estimate computed after it is wrong, and the chart looks normal.
* A split applied **twice** halves the history again. There is no visible
  symptom at all.
* A continuous futures series rolled on the wrong date has wrong returns on
  those dates and right returns everywhere else — four days in a twenty-year
  study, and no way to see which.
* A back-adjusted series and a ratio-adjusted series of the same contracts
  disagree materially over a multi-year window. Both are defensible. A study
  that does not say which it used cannot be repeated.
* A study of Meta that starts at the ticker change finds nine years of history
  and silently misses eight.
* A universe built from tickers that still exist has excluded every company that
  failed, and the resulting backtest is optimistic by an amount nobody measured.

None of these raises. All of them produce a series a study will happily run on.

---

## 2. The one arithmetic

A contract roll and a stock split are the same operation: *the printed price
changed for a reason that is not the market*. So there is one factor type, and
everything in the module produces it:

```text
adjusted        = raw        × price_ratio + price_offset
adjusted_volume = raw_volume × volume_ratio
```

| Event | Becomes |
|---|---|
| 2-for-1 split | `price_ratio=0.5, volume_ratio=2` |
| 1-for-10 reverse split | `price_ratio=10, volume_ratio=0.1` |
| Cash dividend `D` on prior close `P` | `price_ratio=(P−D)/P` |
| Rights issue, `N` new per `M` held at `S` | `price_ratio=TERP/P, volume_ratio=(M+N)/M` |
| Roll, back-adjusted by difference | `price_offset=new−old` |
| Roll, back-adjusted by ratio | `price_ratio=new/old` |

Nothing downstream branches on which kind of event produced a factor, which is
what lets a history carrying a split *and* a roll be adjusted in one pass with
one audit trail.

**A factor applies to every bar strictly before its effective instant.** That is
the definition of back-adjustment, and it is why the most recent bar in a
back-adjusted series always shows the traded price.

**Composition is chronological and associative.** For a bar before three factors
the result is `((p·r₁+o₁)·r₂+o₂)·r₃+o₃`, computed as suffix products in one
vectorised pass. Applying a split and then a dividend gives the same series as
applying both at once, which is what lets a pipeline add a newly announced
action to a series it has already adjusted.

---

## 3. The four guarantees

### Adjustment is invertible

```python
adjusted = AdjustedSeries.raw(chunk).apply(series)
adjusted.unadjusted()  # the traded prices, exactly
```

Every ratio is required to be strictly positive, so `(x − o) / r` is always
defined. A result that cannot be reconciled against a broker statement is a
result nobody will act on, so this is checked on every prepared series and
proved over random schedules in the test suite.

### Adjustment is idempotent by refusal

`AdjustedSeries` carries the fingerprint of every series applied to it and
**raises** rather than applying it twice. This is the failure with no visible
symptom, so it is prevented structurally rather than by convention.

```python
adjusted.apply(same_series)  # DataIntegrityError
```

### What was skipped is as visible as what was done

An action the engine cannot correct — a dividend with no prior bar, a rights
issue with no subscription price — is recorded as a `SkippedAction` with a
reason, and `PreparationResult.is_usable` is **false** while any remain.

A pipeline that silently corrected nine dividends out of ten produces a series
with one uncorrected step and a report that says nine.

### A roll is a record, not a computation performed on the way past

The roll calendar, its trigger, its margin to the delivery notice and the gap it
closed all travel with the series.

```python
series.calendar.events[0].trigger  # what actually fired
series.calendar.statistics().summary()  # and how the rule behaved
series.symbols()  # which contract each bar came from
```

---

## 4. Futures: contracts, expirations, rolls

### Expirations are rules, not a table

A table has an end; a rule answers for 2031. Three shapes cover every listed
contract the platform ships a specification for:

| Rule | Shape | Example |
|---|---|---|
| `NthWeekdayExpiry` | nth (or last) weekday of a month, shifted by trading days | ES: third Friday of the delivery month |
| `DayOfMonthExpiry` | a calendar day, counted from either end, shifted by trading days | CL: three business days before the 25th of the preceding month |
| `ExplicitExpiry` | a stated table, with an optional fallback | a root whose exchange changed the rule |

Every rule resolves against a `TradingCalendar` from
[Module 008](SESSIONS.md). "Three business days before" is meaningless without
one, and a rule that fell back to weekdays would be wrong on every expiry
adjacent to a holiday — which is a large fraction of them, because exchanges
site expirations near month boundaries and month boundaries attract holidays.

Six roots ship, chosen to exercise every rule shape rather than to be a complete
listing:

| Root | Venue | Cycle | Settlement | Expiry rule |
|---|---|---|---|---|
| ES | CME | quarterly | cash | 3rd Friday of the delivery month |
| NQ | CME | quarterly | cash | 3rd Friday of the delivery month |
| 6E | CME | quarterly | cash | 2 business days before the 3rd Wednesday |
| CL | NYMEX | monthly | physical | 3 business days before the 25th of the prior month |
| GC | COMEX | monthly | physical | 3rd-last business day of the delivery month |
| ZN | CBOT | quarterly | physical | 7 business days before the last business day |

A deployment registers its own with `register_specification`.

### The roll deadline, and why it is not the expiry

`FuturesContract.roll_deadline` is the **first notice date** for a physically
settled contract and the **last trading day** for a cash-settled one. Every roll
rule measures backwards from it, so one expression works for both kinds.

Gold is the case that makes this worth having: `GCZ26`'s first notice falls a
month before its last trading day, so a rule measured from expiry would take
delivery of a hundred ounces.

### Triggers

| Trigger | Fires when | Notes |
|---|---|---|
| `VOLUME` | the next contract trades more | earliest and noisiest; leads open interest by one to three days |
| `OPEN_INTEREST` | the next contract holds more positions | what a desk actually uses; needs a vendor that reports it |
| `VOLUME_AND_OPEN_INTEREST` | both, on the same bar | least likely to be dragged by one block trade |
| `CALENDAR_DAYS` | a fixed calendar distance from the deadline | reproducible without any volume data |
| `TRADING_DAYS` | a fixed trading-day distance | stable across holidays, unlike the above |
| `FIRST_NOTICE` | on the deadline itself | latest legitimate roll, no margin for error |
| `AUTOMATIC` | open interest, else volume, else trading days | never appears as an *outcome* |
| `DEADLINE` | *outcome only* — nothing else fired in time | a calendar full of these has a rule doing nothing |

Two safeguards apply whatever the trigger:

* **A trigger must be confirmed.** One day of higher back-month volume is noise;
  `confirmation_days` is the parameter, and the roll fires on the *last* bar of
  the confirming run rather than the first — rolling on the first would use
  information the rule did not yet have.
* **A roll rule always has a deadline.** No roll happens after the roll deadline
  less `buffer_days` trading days. A liquidity trigger that never fires is a real
  case, and without the deadline it produces a series that holds crude oil into
  delivery.

### Choosing an adjustment method

| Method | Preserves exactly | Cost |
|---|---|---|
| `BACKWARD_RATIO` | percentage returns | none; cannot produce a negative price |
| `BACKWARD_DIFFERENCE` | absolute point moves | a long history can go below zero |
| `FORWARD_RATIO` / `FORWARD_DIFFERENCE` | the same, anchored at the *earliest* bar | none |
| `NONE` | the traded prices | every roll is a step in the returns |

Forward adjustment exists for one reason worth knowing: a back-adjusted series
is **rewritten in its entirety by every new roll**, so a cached feature computed
from one is stale everywhere. A forward-adjusted series is not.

Direction is a property of the *series*, not of a factor — `series.forward()`
re-anchors without recomputing anything, so there is one place the arithmetic
can be wrong rather than two that agree until the first mixed history.

---

## 5. Equities: thirteen corporate actions

| Kind | Effect | Handled by |
|---|---|---|
| `CASH_DIVIDEND` | price falls by the dividend | ratio or difference factor |
| `SPECIAL_DIVIDEND` | the same, usually larger | separate flag; some conventions treat it as capital |
| `STOCK_SPLIT` | more shares, lower price | ratio factor, volume scaled |
| `REVERSE_SPLIT` | fewer shares, higher price | ratio factor, volume scaled |
| `BONUS_ISSUE` | free shares | arithmetically a split |
| `RIGHTS_ISSUE` | new shares below market | theoretical ex-rights price |
| `SPINOFF` | value distributed as stock | like a special dividend |
| `SPINOFF_PARENT` | the new entity's own record | vocabulary; no price effect |
| `TICKER_CHANGE` | the market's name changed | identity timeline |
| `SYMBOL_CHANGE` | the *data's* name changed | identity timeline |
| `MERGER` | the series continues under a survivor | identity timeline |
| `ACQUISITION` | holders paid; no later price | terminates the timeline |
| `DELISTING` | the listing ended | terminates the timeline |

**The ex-date is the only date that adjusts.** A dividend has a declaration
date, an ex-date, a record date and a pay date; storing all four is useful, and
adjusting on any but the ex-date is a one-to-three-day error applied to every
bar before it.

**The reference price is the last close *strictly before* the ex-date.** The
dividend detaches between that close and the ex-date's open, so the ex-date's own
open has already lost it. Using it understates every correction by roughly the
yield — small per event, and cumulative over eighty quarters.

**An action is identified by its content.** `CorporateAction.action_id` digests
the fields that determine what the action *does* and excludes provenance, so the
same split from two vendors is one action and two records that *disagree* both
survive.

### Policies

```python
AdjustmentPolicy()  # total return: dividends and splits
AdjustmentPolicy.price_return()  # capital events only — what a chart shows
AdjustmentPolicy.none()  # the traded prices, said explicitly
```

Ratios are the default for distributions. A difference-adjusted equity history
reaches zero and goes below it — eighty quarters of dividends on a stock that
was $3 in 1998 is more than $3 — and a ratio adjustment multiplies, so it cannot.
`dividend_method` allows the subtraction for the studies that need absolute
amounts, and the validation reports the negative prices rather than letting them
through quietly.

### Identity over time

```python
timeline = IdentityTimeline.from_actions(schedule, "FB")
timeline.aliases()  # ('FB', 'META')
timeline.symbol_on(date(2019, 1, 1))  # 'FB'
timeline.is_live_on(date(2030, 1, 1))  # False after a known delisting
```

Chains resolve from **any** name in them, cycles are refused with the chain
named, and a delisting is recorded as a *fact* rather than as an absence — a
series that simply stops is indistinguishable from one whose vendor stopped
supplying it, and the two call for opposite actions.

Survivorship is made **visible rather than corrected**. The platform cannot
manufacture prices nobody kept; what it can do is record that the instrument
existed and ended, so a universe built from live tickers can be told it is
biased instead of being assumed unbiased.

---

## 6. Validation

`validate_adjustment` runs eight checks; `validate_continuous` adds a ninth.

| Check | Severity | Finds |
|---|---|---|
| `reconstruction` | fatal | the printed prices do not come back |
| `ohlc_order` | fatal | high is not the highest, or low not the lowest |
| `timestamps` | fatal | adjustment moved a bar in time |
| `bar_count` | fatal | a bar was added or lost |
| `no_double_application` | fatal | the same series appears twice |
| `volume_consistency` | fatal | volumes do not match the share-count change |
| `roll_continuity` | fatal | an adjusted roll still carries its gap |
| `positivity` | warning | difference adjustment went below zero |
| `factor_coverage` | info | factors outside the series' span correct nothing |

A finding is not a failure. `positivity` on a long difference-adjusted future is
*expected* and reported as a warning, because refusing would silently force
every caller onto the ratio method.

---

## 7. The reproducible pipeline

```python
from aqrp.instruments import PreparationSpec, RollRule, RollTrigger, prepare_continuous

result = prepare_continuous(
    quotes,
    PreparationSpec("ES", roll=RollRule(trigger=RollTrigger.OPEN_INTEREST, confirmation_days=3)),
)

result.chunk  # the bars a study reads
result.unadjusted()  # what was actually printed
result.report.lines()  # every correction, and everything skipped
result.validation.summary()  # and the proof it round-trips
result.spec.fingerprint()  # the identity of this dataset
result.is_usable  # false if anything was skipped or invalid
```

The spec records the policy, the roll rule, the corporate-action schedule's
digest and the source series' digest. Two runs producing different numbers must
differ in something the spec records; if they do not, the spec is what is wrong —
which is a bug with a location rather than a mystery.

`prepare_equity` is the same shape for the equity side, and adds the identity
timeline where the schedule contains one.

---

## 8. Command line

```bash
aqrp instruments roots                                   # shipped specifications
aqrp instruments contract ESZ26                          # resolve one symbol
aqrp instruments expirations CL --first-year 2026 --last-year 2027
aqrp instruments adjust prices.csv --actions actions.json --symbol ACME
aqrp --json instruments expirations ES                   # machine-readable
```

`expirations` is the one to reach for first. A continuous series that rolls on
the wrong date is invisible in a chart and obvious in a table of expirations, and
the table takes a second to produce.

---

## 9. Configuration

```yaml
instruments:
  roll_trigger: automatic          # or volume | open_interest | trading_days | ...
  roll_offset_days: 5
  roll_confirmation_days: 1
  roll_buffer_days: 1
  adjustment_method: backward_difference
  adjust_dividends: true
  adjust_special_dividends: true
  adjust_volume: true
  validate_adjusted: true
```

Every field is a *default*. A caller can prepare a series under any policy it
likes; these exist so a deployment states its house convention once, and so the
convention is part of the recorded configuration rather than of whoever wrote the
script.

---

## 10. What this module deliberately does not do

**No time-series store.** An indexed, retention-managed home for bars is
Module 033's subject, split out by
[ADR-0013](adr/0013-split-the-instrument-lifecycle-module.md). Roll policy and
adjustment policy are judgements about markets and belong in layer 6; a store is
an I/O concern and belongs in layer 7, and one module cannot span both.

**No vendor action feeds.** `ActionSchedule` is the platform's shape; a reader
for a particular vendor's format is an adapter, and putting one here would tie
the arithmetic to whoever supplied the data.

**No product-specific exchange calendars.** One calendar per venue, inherited
from Module 008 along with that module's own recorded limitation.

**No conversion factors or cheapest-to-deliver.** `ZN` ships its dates; the
basket mechanics of a deliverable bond future are a subject of their own.

**No lunar holidays**, and therefore no Asian futures expirations resolved
against them. Inherited from Module 008 and recorded there.

---

## 11. Measured performance

On an idle development workstation. These are *measurements*, not budgets.

| Operation | Rate |
|---|---|
| Adjust one million bars | ~19,000,000 bars/s |
| Invert one million bars | ~18,000,000 bars/s |
| Stitch eight contracts, two million bars | ~3,700,000 bars/s |
| Validate a stitched series | ~7,900,000 bars/s |

Reproduce them with:

```bash
pytest tests/performance/test_feature_benchmarks.py -m performance -s
```
