# Data validation

Module 018. The quality-control layer between a built dataset and everything
that would draw a conclusion from it.

It answers one question:

> **Can this dataset be trusted for the intended research purpose?**

It does not answer whether a strategy is profitable, does not search for a
strategy or a dataset, does not rank anything, and does not repair anything.
That boundary is not a matter of taste — it is recorded in
[ADR-0026](adr/0026-data-validation-is-module-018.md) and enforced by the
architecture checker.

---

## Why it exists

Every failure this module catches produces a *plausible* result rather than an
error:

| The defect | What downstream sees |
|---|---|
| A high below its own low | An ordinary bar, and a range figure with no meaning |
| A duplicate timestamp | An ordinary row, and every window one bar longer than it claims |
| An unapplied stock split | An ordinary fifty per cent move |
| A label in the feature set | An ordinary column, and a model measuring its own answer |
| A purge one bar narrower than the label horizon | An ordinary set of segments, and an out-of-sample score that is not |

None of them raises. None produces a hole. The equity curve, the metrics and
the report all look entirely normal, which is why the checks have to happen
*before* anything computes on the data rather than being inferred afterwards.

---

## Five minutes

```python
from aqrp.validation import DatasetValidator, ProfileName

report = DatasetValidator(ProfileName.RESEARCH).validate(dataset)

report.status  # VALID | VALID_WITH_WARNINGS | INVALID
report.counts  # {"fatal": 0, "error": 1, "warning": 12, "pass": 3}
report.leakage  # the findings nothing downstream could detect
report.anomalies  # evidence, never a verdict
report.skipped_rules  # what nobody could check, and why

report.require_valid()  # or raise DatasetRejectedError with the blocking findings
```

From the command line:

```bash
aqrp validate dataset prices.csv --profile research
```

```bash
aqrp validate rules --profile backtest
```

`aqrp validate dataset` exits non-zero when the dataset does not pass the
profile's gate, so it works as a pipeline step and not only as something a
person reads. `aqrp validate report --json` emits the full record — every
finding, the configuration, the rule set and the identity — which is the
artefact an experiment stores.

---

## The finding

A finding is a typed record, never a sentence. Everything useful follows from
that.

```python
ValidationFinding(
    rule_id="LEAKAGE.INSUFFICIENT_PURGE",   # stable; never renamed
    severity=Severity.FATAL,
    category=FindingCategory.DATA_LEAKAGE,
    message="the split's purge is narrower than the dataset's label horizon",
    dataset_id="ds-…", dataset_version="1.0.0+…",
    instrument="EURUSD", column="fwd_5",
    expected="purge_bars >= 5", observed=2,
    occurrences=1, rows=(0,), start=…, end=…,
    confidence=1.0,
    metadata={"purge_bars": 2, "label_horizon": 5, "hint": "set purge_bars to at least 5"},
)
```

**Where.** Instrument, column, rows and instants. A finding that says "prices
are wrong" costs a person an afternoon; one that names `EURUSD_high` at rows
4,118–4,120 on 2024-03-11 costs a minute.

**What was expected, and what was seen.** `expected` is the condition in the
rule's own words. A reader can therefore disagree with the *rule* as well as
with the data, which matters because a threshold is a judgement.

**How many, capped separately from where.** `occurrences` is the total;
`rows` holds the first twenty. A corrupt file must not produce a report larger
than the data it describes, and truncating the count instead would understate
the problem.

**How certain.** `confidence` is below 1.0 on everything a threshold produced.
A rule that compared a high with a low is certain; a rule that thresholded a
return against the series' own standard deviation is not, and says so.

---

## Two axes, not one

Severity and category are independent, because "show me every leakage finding
whatever its severity" and "show me every fatal whatever its kind" are both
questions a report must answer.

**Severity** — `PASS` < `WARNING` < `ERROR` < `FATAL`.

* `FATAL` — wrong whatever the data is for. No profile permits consumption.
* `ERROR` — violates a condition *this* profile requires. Blocks under
  research, backtest and strict; reported under minimal and standard.
* `WARNING` — usable, and something a reader must be told.
* `PASS` — the rule ran and the condition held. Recorded rather than discarded:
  a report listing only failures cannot distinguish a clean dataset from a
  dataset nobody checked.

**Category** — eighteen of them, and two are broken out on the report itself
for opposite reasons:

* `DATA_LEAKAGE` — because a leakage finding buried among four thousand weekend
  gaps has not been reported, and it is the one class of defect no downstream
  measurement can detect.
* `ANOMALY` — because an anomaly counted among the errors has been
  *over*-reported. A twelve-sigma return is what an index does when a war
  starts, and a validator that refused it would refuse the days a study most
  wants.

---

## Profiles

A profile is *what the dataset is for*. There is deliberately no single global
policy: a chart wants a different answer from a walk-forward study, and a
validator with one answer is wrong for one of them.

| Profile | Checks | Blocks at |
|---|---|---|
| `MINIMAL` | Schema, timestamps, OHLC, price validity | fatal |
| `STANDARD` | …plus volume, missing data, panel, anomalies | fatal |
| `RESEARCH` | …plus features, indicators, warm-up, labels, leakage, splits, provenance | **error** |
| `BACKTEST` | `RESEARCH` minus labels, plus sessions and adjustment | **error** |
| `STRICT` | Everything, warnings promoted to errors | **error** |

A profile selects rules **by category**, not by name. A profile that listed
sixty identifiers would silently stop covering a category the day a rule was
added to it, and nobody would notice — the report would simply have fewer
findings.

A profile may promote severities and never demote them below fatal. `STRICT`
raises every warning to an error; nothing can declare a high below its low
acceptable.

---

## The rules

Seventy-seven rules in fourteen families. Each is a small class with a stable
identifier, a category, a scope and its own version; adding a check means adding
a class, not editing a dispatch table.

| Family | Answers | Examples |
|---|---|---|
| `schema` | Is the table the shape its specification says? | `SCHEMA.MISSING_BAR_COLUMN`, `SCHEMA.COLUMN_TYPE`, `SCHEMA.ROLE_CONSISTENCY` |
| `timestamps` | Are these instants a timeline at all? | `TIMESTAMP.UNSORTED`, `TIMESTAMP.DUPLICATE`, `TIMESTAMP.FREQUENCY` |
| `prices` | Can these four numbers all be true of one bar? | `OHLC.HIGH_BELOW_LOW`, `PRICE.NEGATIVE`, `PRICE.NON_FINITE` |
| `volume` | Impossible, as distinct from unusual | `VOLUME.NEGATIVE`, `VOLUME.EXCEEDS_DECLARED_LIMIT` |
| `missing` | Which holes are the market and which the pipeline? | `MISSING.TIMELINE_HOLE`, `MISSING.INVENTED_DATA` |
| `anomalies` | What is far outside the series' own distribution? | `ANOMALY.EXTREME_RETURN`, `ANOMALY.SUSPECTED_BAD_TICK`, `ANOMALY.PRICE_DISCONTINUITY` |
| `sessions` | Does the timeline agree with its calendar? | `SESSION.OUTSIDE_SESSION`, `SESSION.MISSING_TRADING_DAY` |
| `instruments` | Is this panel one panel? | `INSTRUMENT.NO_OVERLAP`, `INSTRUMENT.COVERAGE` |
| `adjustment` | Does the price series mean one thing? | `ADJUSTMENT.DUPLICATE_RECORD`, `ADJUSTMENT.POSSIBLY_UNADJUSTED` |
| `features` | Does the column mean what was declared? | `FEATURE.NOT_PRODUCED`, `FEATURE.CONSTANT`, `INDICATOR.VERSION_MISSING` |
| `warmup` | Where does the dataset actually begin? | `WARMUP.EXCEEDS_SAMPLE`, `WARMUP.SEGMENT_CONTAMINATED` |
| `labels` | Is the target still separated from the inputs? | `LABEL.TAIL_NOT_ABSENT`, `LEAKAGE.LABEL_IN_DECISION_SET` |
| `splits` | Do the segments partition time, in order, with a gap? | `SPLIT.OVERLAP`, `LEAKAGE.INSUFFICIENT_PURGE` |
| `provenance` | Would this rebuild identically? | `PROVENANCE.MANIFEST_MISMATCH`, `REPRODUCIBILITY.SCHEMA_DIGEST` |

`aqrp validate rules --json` prints the whole set with its metadata.

### A rule is skipped, not passed

A session rule on a dataset that declares no market has confirmed nothing. It
is recorded in `report.skipped_rules` with the reason, so the difference between
*checked and sound* and *nobody could check* survives into the record.

### A rule that raises becomes a finding

One rule meeting a shape it did not expect must not suppress the other
seventy-six — and the datasets where that happens are precisely the unusual
ones. Set `raise_on_rule_error=True` on the configuration to fail instead.

---

## Leakage

The category with its own bucket. Five structural checks, all of which pass
silently on any dataset that has not been built carefully:

* `LEAKAGE.LABEL_IN_DECISION_SET` — a forward-looking column is reachable at
  decision time. **Fatal.**
* `LEAKAGE.FEATURE_DEPENDS_ON_LABEL` — a decision-time column lists a label
  among its dependencies. **Fatal.**
* `LEAKAGE.INSUFFICIENT_PURGE` — the purge is narrower than the label horizon,
  so training rows carry targets computed from bars inside the next segment.
  **Fatal.**
* `LEAKAGE.INSUFFICIENT_EMBARGO` — observations just after a boundary are not
  independent of the ones just before it. **Warning**, because the purge already
  removed the leaking side and the embargo removes the correlated one.
* `LABEL.TAIL_NOT_ABSENT` — a label holds a value in rows its own horizon cannot
  reach, so the horizon is not what the column claims. **Fatal.**

Module 017 already refuses at build time the one leak it can see — a purge
narrower than the label horizon on a labelled dataset. These rules are the
fourth line of defence and the only one that runs *after* the dataset exists,
which is what catches a schema assembled by hand or a column added after the
build.

---

## Missing data

Every dataset has holes. Counting them is nearly useless — an FX series has one
every weekend — so every hole is **classified before it is counted**:

* `EXPECTED` — the declared calendar or session engine says the market was shut.
  Reported once, as a count, at `PASS`.
* `SUSPICIOUS` — the timeline has a hole no declared rule explains. This is what
  the rules exist for.
* `INVALID` — a column the specification or the caller declared required does
  not hold a value. A defect by declaration rather than by judgement.

**With no declared market, nothing is expected.** Inventing a calendar to make
the report quieter would invent the very fact the report exists to state. The
classification is Module 008's answer, never this package's guess.

---

## Determinism

The same dataset build and the same configuration produce the same report
identifier, the same findings in the same order, and the same fingerprint —
whoever ran it and whenever.

* **Findings are sorted** by category, rule, instrument, column and row.
  Discovery order is deliberately not part of it: rule execution order is an
  implementation detail of the registry.
* **The identity is derived from the inputs**: the dataset's identity *and
  version*, the profile, the whole configuration, and a digest over every rule's
  version. Not from the findings, and not from the clock.
* **Time is metadata.** `report.execution.created_at` and `duration_ms` are
  recorded, excluded from every fingerprint, and are the only fields that differ
  between two runs of the same thing.
* **A partial run says so.** `validate_range` puts the row window into the
  identity and stands down the rules that can only be answered over a whole
  dataset.

---

## The gate

```python
DatasetValidator("research").validate(dataset).require_valid()
```

Nothing continues past a blocking finding. `require_valid()` raises
`DatasetRejectedError` carrying the blocking findings on the exception as well
as in its context — the caller that catches it is usually the one that has to
explain the refusal to a person.

`report.is_valid` asks "may I proceed?"; `report.status` asks "is anything
wrong?". They are separate questions and a report answers both: under a
permissive profile a dataset can be `INVALID` and still pass the gate, and the
report says so rather than picking one answer.

---

## Configuration

```python
from aqrp.validation import ValidationConfig, Severity, Thresholds

config = ValidationConfig.of(
    "research",
    disabled_rules=("ANOMALY.EXTREME_VOLUME",),
    severity_overrides=(("SESSION.WEEKEND_BAR", Severity.ERROR),),
    thresholds=Thresholds(return_sigma=6.0, gap_fraction=0.4),
    require_sessions=True,
)
config.config_id  # deterministic, derived from content alone
config.lines()  # the profile, then every deviation from it
```

A configuration is a profile **plus explicit deviations from it**. There is no
"relaxed" flag that turns off an unspecified set of rules: disabling a check
means naming it, which means the report says which check was not run and a
reviewer can ask why.

Every threshold is configuration, reaches the identity, and is rendered in the
report. **None was chosen by measuring anything** — the defaults are picked to
be quiet rather than accurate, and fitting one to a P&L is forbidden by this
module's boundary.

---

## Cache

```python
from aqrp.validation import ValidationCache, DatasetValidator

validator = DatasetValidator("research", cache=ValidationCache())
```

The key covers the dataset's identity *and version*, the whole configuration,
the rule-set digest and the engine version. All four are necessary: a vendor's
restatement, a profile change, a rule whose definition moved, or a change to how
severities are promoted each invalidate every cached answer. There is no global
cache — one is constructed and handed to a validator, because a cache shared by
every caller in a process is a cache whose contents depend on execution order.

---

## What this module will not do

* **Correct anything.** Not sorted, not de-duplicated, not repaired, not cast,
  not filled. A validator that silently sorted a series would produce a dataset
  that passed and a manifest that no longer described the file it was built
  from. Correction is an explicit transformation with an audit trail and it
  lives in Module 007's [cleaning pipeline](QUALITY.md).
* **Recompute a feature, an indicator or an adjustment factor.** A second
  implementation of a rolling window is a second thing that can be wrong, and
  the day the two disagree nobody knows which. Modules 011, 012 and 010 compute;
  this checks the record against the frame.
* **Own a calendar.** Module 008 does. This asks it.
* **Decide whether an anomaly is a defect.** It reports and states its
  threshold.
* **Search, rank, optimise or tune against performance.** See
  [ADR-0026](adr/0026-data-validation-is-module-018.md).

---

## Known limitations

* **`MISSING.TIMELINE_HOLE` materialises an expected grid**, and declines to run
  when the declared timeframe implies more than twenty million instants between
  the first and last row. A second-resolution series over twenty years is beyond
  it, and the rule is recorded as skipped rather than silently narrowed.
* **Roll discontinuity is inferred, not detected.** The adjustment rules read
  what Module 010 recorded; they do not re-detect a roll. A continuous series
  stitched outside the platform will show its steps under
  `ADJUSTMENT.POSSIBLY_UNADJUSTED` and nothing will name the contract.
* **Instrument-metadata constraints must be supplied.** `VOLUME.EXCEEDS_DECLARED_LIMIT`
  only runs when the caller sets `Thresholds.max_volume`. Inferring a maximum
  from the data would be a threshold fitted to the data.
* **Session rules need a declared market.** A dataset with no exchange and no
  asset class skips five rules, and the report says so.
* **`validate_range` is a clean boundary rather than a streaming engine.** It
  narrows the row window and stands down the whole-dataset rules; it does not
  maintain incremental state across calls. `combine()` folds several range
  reports into one.
* **`WARMUP.SEGMENT_CONTAMINATED` fires on any split over a `MARK` warm-up.**
  That is the intended reading — the segment does contain rows that are not yet
  modellable — but a study that deliberately keeps warm-up rows for context will
  want to disable the rule by name, which the report will then record.

---

## See also

* [DATASETS.md](DATASETS.md) — Module 017, what is being validated
* [QUALITY.md](QUALITY.md) — Module 007, series-level cleaning and correction
* [SESSIONS.md](SESSIONS.md) — Module 008, the calendars these rules ask
* [INSTRUMENTS.md](INSTRUMENTS.md) — Module 010, the adjustment records these rules read
* [ADR-0026](adr/0026-data-validation-is-module-018.md) — why this is Module 018
  and why it judges data rather than profitability
