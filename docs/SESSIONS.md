# Market sessions

How the platform answers *what was the market doing when this bar happened?*

Module 008 owns [`aqrp.sessions`](../src/aqrp/sessions). This document is the
reasoning and the operator's reference; the docstrings are the API.

---

## 1. Why this exists

A price series is not a uniform sequence of observations. The same instrument
behaves differently at 03:00 and at 14:00, and the difference is larger than most
of the effects a study is trying to measure. Averaging the Tokyo and London
sessions together does not produce "the market" — it produces a market that does
not exist, and a rule validated against it has been validated against nothing.

Everything here follows from three facts that are inconvenient and true.

**A session is a rule, not a pair of instants.** London opens at 08:00
Europe/London. The *UTC instant* that maps to changes twice a year, on dates that
differ between hemispheres, and for three weeks each spring the London–New York
gap is four hours rather than five. Storing the instant would be wrong for ten
months of the year.

**Two local times are not instants.** `02:30` on the US spring-forward Sunday
never occurs. `01:30` on the fall-back Sunday occurs twice. A session rule that
lands on either has to say which it means; guessing produces a boundary that is
an hour wrong on one day a year, which is indistinguishable from a vendor fault.

**Holidays cannot be a table.** A table has an end. A rule answers for 2031.

---

## 2. The three layers

```python
from aqrp.sessions import SessionEngine, get_calendar, session_features

calendar = get_calendar("XNYS")  # which days, and how long
engine = SessionEngine.for_forex()  # which windows, and where in them
features = session_features(chunk, engine)  # one column per session
```

| Layer | Module | Answers |
|---|---|---|
| Zones | `zones` | What is the offset, and what does this wall clock mean? |
| Calendars | `calendars` | Does the venue trade today, and until when? |
| Definitions | `definitions` | When does this session open, in its own zone? |
| Catalogues | `catalogue` | Which sessions apply to what is being traded? |
| Engine | `engine` | Which session is this instant in, and when is the next? |
| Metadata | `metadata` | The same question for seven million bars at once. |
| Profiles | `profiles` | What does each session *do*, expected and measured? |

---

## 3. Timezones and the four clocks

Four reference frames, and code that mixes them silently is the single most
common source of a boundary that is right for ten months of the year.

| Frame | What it is |
|---|---|
| `UTC` | The platform's storage and comparison frame. Every datetime crossing a module boundary is in this frame. |
| `LOCAL` | The researcher's wall clock. Display only. |
| `BROKER` | The clock the data vendor stamps bars with. |
| `EXCHANGE` | The venue's clock, in which its published hours are quoted. |

```python
from aqrp.sessions import TimeZoneContext, TimeReference

frames = TimeZoneContext(local="Europe/Berlin", broker="UTC+2", exchange="America/New_York")
frames.convert(moment, TimeReference.BROKER)
```

**Fixed offsets are accepted alongside IANA names.** `UTC+2`, `GMT-5`,
`+03:00`, `UTC+05:30`. Most MetaTrader servers run on a clock that is not any
IANA region, and refusing to name it would leave every such deployment
converting by hand.

### Daylight saving

The IANA database does not expose its transition table through the standard
library, so `dst_transitions` finds them by scanning: day by day first, then
bisecting the day that changed. About four hundred offset lookups per year,
against the half million an exhaustive scan would need.

```python
>>> [t.kind.value for t in dst_transitions("Europe/London", 2026)]
['spring_forward', 'fall_back']
```

### The two ill-defined local times

| Case | What happens | Policy |
|---|---|---|
| Nonexistent — the hour a spring-forward skips | The wall clock never occurs | `SHIFT_FORWARD` (default), `SHIFT_BACKWARD`, `RAISE` |
| Ambiguous — the hour a fall-back repeats | The wall clock occurs twice | `EARLIER` (default), `LATER`, `RAISE` |

Both shifting policies move the wall clock **by the width of the gap**, not to
the nearest surviving instant. That is deliberate: shifting an open forward to
the first instant that exists and a close back to the last one would silently
change the session's *length* on one day a year. Moving both by the gap preserves
it.

A session open uses `SHIFT_FORWARD` and a session close uses `SHIFT_BACKWARD`,
so no session ever extends past the day it belongs to.

---

## 4. Trading calendars

Holidays are **rules**. Four shapes cover every statutory holiday the supported
venues observe:

| Rule | Example |
|---|---|
| `FixedHoliday` | Christmas Day, Independence Day |
| `WeekdayHoliday` | Thanksgiving (4th Thursday), Memorial Day (last Monday) |
| `EasterHoliday` | Good Friday (−2), Easter Monday (+1) |
| `OffsetHoliday` | The day after Thanksgiving, measured from Thanksgiving |

Five weekend observances: `NONE`, `NEAREST_WEEKDAY` (the US federal
convention), `NEXT_MONDAY` (the UK one), `NEXT_MONDAY_OR_TUESDAY` (Boxing Day),
`PREVIOUS_FRIDAY`.

### The shipped calendars

| Code | Venue | Zone |
|---|---|---|
| `XNYS` / `XNAS` | NYSE / Nasdaq | America/New_York |
| `XLON` | London Stock Exchange | Europe/London |
| `XETR` / `XPAR` | Xetra / Euronext Paris | Europe/Berlin, Europe/Paris |
| `XTKS` / `XHKG` / `XSES` | Tokyo / Hong Kong / Singapore | Asia/* |
| `XASX` | Australian Securities Exchange | Australia/Sydney |
| `CMES` / `IFUS` | CME Group / ICE Futures US | America/Chicago, America/New_York |
| `FOREX` | Interbank foreign exchange | UTC |
| `CRYPTO` | Digital assets, continuous | UTC |

```bash
aqrp sessions calendars
aqrp sessions holidays XNYS --year 2026
```

### What the calendars deliberately omit

**One-off closures are not rules and are not guessed.** A national day of
mourning, a hurricane, an exchange outage: none is generated by any rule, and
inventing one would be worse than omitting it. Every calendar's `notes` says what
it leaves out, and `aqrp sessions holidays` prints them.

The known gaps: the lunar holidays at `XHKG` and `XSES` (published annually, not
computable from a solar rule); the astronomical equinox holidays at `XTKS`
(approximated to their long-run dates); every weather and funeral closure.

The supported way to add them:

```python
amended = get_calendar("XLON").with_extra_holidays("State funeral", [date(2022, 9, 19)])
```

`with_extra_holidays` returns a **new** calendar. A shared built-in cannot
acquire one deployment's closures.

---

## 5. Session definitions

Seven kinds, and the distinction is what lets a study say "exclude the overlaps"
without enumerating which sessions overlap.

| Kind | Meaning |
|---|---|
| `MACRO` | A global FX centre: Sydney, Tokyo, London, New York |
| `EXCHANGE` | A venue's trading phase: pre-market, regular, post-market |
| `OVERLAP` | A window two macro sessions share |
| `TRANSITION` | The handover between two centres |
| `KILL_ZONE` | A narrow window an intraday methodology operates in |
| `RANGE` | A window whose extremes are the object of interest |
| `CUSTOM` | Anything a user defined |

Only `MACRO` and `EXCHANGE` are **primary** — they tile the day rather than nest
inside it, which is why "which session is this bar in?" has one answer among them
and several among the rest.

### The shipped conventions, stated as conventions

There is no venue that opens the foreign-exchange market. The macro session
times are **the platform's stated convention**, quoted in each centre's own zone:

| Session | Local hours | Zone |
|---|---|---|
| Sydney | 07:00–16:00 | Australia/Sydney |
| Tokyo | 09:00–18:00 | Asia/Tokyo |
| London | 08:00–17:00 | Europe/London |
| New York | 08:00–17:00 | America/New_York |
| London–New York overlap | 08:00–12:00 | America/New_York |
| Tokyo–London transition | 07:00–09:00 | Europe/London |
| Asian range | 00:00–07:00 | Europe/London |
| Asian kill zone | 20:00–00:00 | America/New_York |
| London kill zone | 02:00–05:00 | America/New_York |
| New York kill zone | 07:00–10:00 | America/New_York |
| London close kill zone | 10:00–12:00 | America/New_York |

Every one carries the convention in its `description`. The kill zones are
**labels, not claims**: the platform marks the windows so a study can condition
on them, and says nothing about whether conditioning on them pays.

**Nothing in the engine privileges a shipped definition.** The built-ins are
constructed through the same public constructor as anything a user writes:

```python
from datetime import time
from aqrp.sessions import SessionEngine, utc_window

engine = SessionEngine.for_forex().with_sessions(utc_window("my_window", time(9, 0), time(11, 0)))
engine.state(moment).has("my_window")
```

---

## 6. The engine

```python
engine = SessionEngine.for_forex()
engine = SessionEngine.for_exchange("XNYS")
engine = SessionEngine.for_asset_class(AssetClass.FUTURE, "CMES")
```

| Question | Method |
|---|---|
| What is happening now? | `state(moment)` |
| Is it open? | `is_open(moment)` |
| Which label? | `label(moment)` |
| Which sessions contain it? | `active_windows(moment)` |
| When does X next open / close? | `next_open(name, moment)`, `next_close(name, moment)` |
| How long until? | `minutes_until_open(...)`, `minutes_until_close(...)` |
| What is the current / next / last occurrence? | `current`, `next_window`, `previous_window` |
| What opened on this date? | `sessions_on(day)` |
| Over this range? | `windows_between(start, end, names)` |
| When did the trading week open and close? | `trading_week(moment)` |

**Nothing consults the wall clock.** Every method takes the instant it is asked
about. An engine that read "now" from the system would answer differently during
a backtest than during a replay of it, which is a look-ahead hazard that only
appears in production.

```bash
aqrp sessions at 2026-08-03T14:00Z
aqrp sessions day 2026-08-03
```

---

## 7. Labelling a whole series

A twenty-year one-minute series is about seven million bars. Calling `state` on
each would take minutes per session per study, which means it is never done.

`aqrp.sessions.metadata` does it in `searchsorted` calls over a few thousand
window boundaries. Measured on an idle machine: **~830,000 bars/second** for
eleven sessions and ~7,300,000 for two. Under load the same suite measures three
to four times slower, which is what these figures are worth - the trend matters
and the absolute value does not.

```python
from aqrp.sessions import session_labels, session_masks, session_features

masks = session_masks(chunk.timestamps, engine, ["london", "new_york"])
labels = session_labels(chunk.timestamps, engine)
features = session_features(chunk, engine)
```

`session_features` produces the shape a feature pipeline consumes:

| Feature | Meaning |
|---|---|
| `in_<session>` | `1.0` inside, `0.0` outside |
| `session_progress` | How far through the primary session, `-1` when closed |
| `session_minutes_into` / `session_minutes_until_close` | Elapsed and remaining |
| `session_count` | How many windows of any kind contain the bar |
| `is_open` | `1.0` when a tradable session contains the bar |
| `is_weekend` / `is_holiday` / `is_half_day` | The calendar's classification |

**`-1` rather than `nan` for the closed bars.** These arrays are compared
constantly, and `nan` compares false with itself — which silently drops every
closed bar from a filter written the obvious way.

**The vectorised and scalar paths must agree.** They do, bar for bar, and there
is a test that walks a series comparing them. It caught a real disagreement
during construction: the two broke ties between equally long overlapping sessions
differently, which mislabelled four hours of every day.

---

## 8. Profiles: expected against measured

Two kinds of statement, kept apart on purpose.

**The expected profile** ships with the definition — London is deeper than
Sydney — as a coarse ordinal, because anything finer would be a number invented
rather than measured.

**The measured profile** is arithmetic over an actual series: bars, share of the
day's range, share of volume, realised volatility.

```python
from aqrp.sessions import expected_profiles, forex_catalogue, measure_sessions

table = measure_sessions(chunk, engine)
table.disagreements(expected_profiles(forex_catalogue()))
```

A non-empty disagreement list is **a finding about the instrument, not a fault**.
A pair whose Tokyo session is its most active one exists, and a study that
assumed otherwise has now been told.

```bash
aqrp sessions profile EURUSD_M1.csv
```

`SessionStatisticsTable.coverage` is the diagnostic worth watching: a low value
means the catalogue and the data disagree about when the market is open, and
every session-conditional result computed from that pairing is measuring the
disagreement.

---

## 9. Configuration

```yaml
sessions:
  default_catalogue: forex      # forex | crypto | exchange
  default_exchange: ""          # required for the exchange catalogue
  local_timezone: UTC
  broker_timezone: UTC+2
  window_cache_days: 1024
  extra_holidays:
    XLON: ["2022-09-19"]
```

An `exchange` catalogue without a venue is refused at load. There is no such
thing as "the equity session" — Tokyo's and New York's share no hour of the day.

---

## 10. Verified behaviour

* Session boundaries hold their **local** time across every 2026 transition in
  Europe/London, America/New_York, Asia/Tokyo and Australia/Sydney.
* The NYSE 2026 holiday list matches the published one exactly, including the
  Saturday Independence Day observed on Friday 3 July and the three early closes.
* The London–New York gap is four hours between the US and European transitions
  and five hours outside them.
* The vectorised and scalar labelling paths agree bar for bar over a
  half-week of thirty-minute bars.
* An NYSE half day produces a 210-minute regular session and a full-length
  pre-market, because a venue that shuts at 13:00 does not run its post-market
  at the usual hour.

---

## 11. Known limitations

**Lunar and lunisolar holidays are not computed.** Lunar New Year, Hari Raya,
Vesak Day, Deepavali, Ching Ming, Tuen Ng, Mid-Autumn and Chung Yeung follow
calendars the platform does not implement. `XHKG` and `XSES` say so in their
notes and are otherwise correct; add them per year with `with_extra_holidays`.

**The Tokyo equinox holidays are approximate.** They are astronomical and shift
between the 20th and 23rd. The long-run dates are used and the calendar says so.

**One calendar per venue, not per product.** CME's complexes differ on Good
Friday and on the holiday-eve closes; the conservative full closure is used.
Register a product-specific calendar where the difference matters.

**A CFD has no venue of its own.** The platform models the underlying's hours
and records that the issuer's may be narrower. Inventing a broker-specific
schedule would be a fiction the results could not be corrected for.

**The macro session times are a convention.** Every vendor publishes a slightly
different set. Each definition says so; a deployment that disagrees replaces
them.
