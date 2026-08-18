# Research datasets

Module 017. The layer that turns market data into the thing an experiment is
actually run against, and turns the recipe into something that can be recorded,
re-run and held to.

Everything below the dataset engine answers a question about *one series*: is
this row a bar, is this series sound, when was the market open, what does this
bar look like at a coarser timeframe, what is this instrument's price history
after a split, what is a 14-period RSI of it, what would this rule have done.
Everything above it asks a question about *a body of evidence*: does this hold
out of sample, which parameterisation survives, what did the model learn, what
did the study conclude.

A dataset is the join between those two, and this module is where it is defined
once so that four later modules do not define it four times.

---

## 1. What a dataset is

`instrument × timestamp × column`, on one shared timeline, with a schema that
says what every column is and an identity that says which dataset this is and
which build of it you are holding.

```python
from aqrp.datasets import (
    DatasetBuilder,
    DatasetSpec,
    IndicatorRequest,
    InMemorySource,
    LabelSpec,
    MissingDataSpec,
    MissingPolicy,
    SplitRole,
    SplitSpec,
)
from aqrp.features import FeatureSpec

spec = DatasetSpec(
    name="eurusd-momentum",
    universe=("EURUSD",),
    timeframe="1h",
    start=start,
    end=end,
    source=source.identity,
    missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
    indicators=(IndicatorRequest.of("rsi", period=14),),
    features=(FeatureSpec.of("volatility.atr", window=14),),
    labels=(LabelSpec.of("labels.forward_return", horizon=5),),
    split=SplitSpec.fractional(train=0.6, validation=0.2, test=0.2, purge_bars=5),
)

dataset = DatasetBuilder(spec).build(source)

dataset.features()  # what a rule may read
dataset.labels()  # what it may not
dataset.usable()  # the rows a model may be fitted on
dataset.segment(SplitRole.TEST)  # purged and embargoed already
dataset.snapshot.to_json()  # and exactly what produced all of it
```

`aqrp dataset describe | build | manifest | split` do the same from a shell.

---

## 2. The pipeline, and where each stage's code lives

```
RAW MARKET DATA          DatasetSource            (this module: protocol only)
        ↓
CORPORATE ACTIONS        prepare_equity           (Module 010, unchanged)
        ↓
TIME / INSTRUMENT        align_series             (this module)
ALIGNMENT
        ↓
MISSING DATA             apply_missing_policy     (this module)
        ↓
FEATURES + INDICATORS    FeaturePipeline          (Modules 011 and 012, one graph)
+ LABELS
        ↓
WARM-UP ACCOUNT          WarmupAccount            (this module)
        ↓
IDENTITY + MANIFEST      derive_identity          (this module)
        ↓
SPLIT                    SplitSpec.resolve        (this module)
        ↓
Dataset
```

The order is the design. Each stage depends on the one before it and on nothing
after it: adjusting *after* aligning would apply a split's factor to a row the
instrument did not trade; computing *before* the missing-data policy would build
features over rows a drop policy was about to remove.

**Nothing here computes.** There is no rolling arithmetic, no calendar, no
adjustment factor and no indicator recurrence in the package. Features,
indicators and labels are all Module 011 specifications resolved against Module
012's registry, which means one dependency graph, one composed warm-up, one
byte-bounded cache, one set of execution modes and one leak check — not a second
copy of each.

---

## 3. Identity and version

Two questions, answered separately.

| | Derived from | Answers |
|---|---|---|
| `dataset_id` | specification + schema + source identity | *Which dataset is this?* |
| `dataset_version` | engine version + content digest | *Which build of it?* |

A specification's fingerprint covers the universe, the coverage, the timeframe,
the alignment policy, the missing-data policy, the adjustment, every feature,
every indicator — **including the version of every Module 012 convention it
reads** — every label, the warm-up policy and the split. Change any of them and
the identifier changes.

The version exists for the one change no configuration digest can detect. A
vendor who restates six months of history leaves the symbols, the timeframe, the
coverage and every recipe untouched. The identifier is unchanged; the version is
not.

```python
first.identity.is_same_dataset(second.identity)  # same recipe?
first.identity.is_same_build(second.identity)  # same numbers?
first.identity.differences(second.identity)  # and if not, which field
```

Neither reads a clock. `created_at` is on the manifest, where it belongs, and is
excluded from every fingerprint — an identity derived from a timestamp would
make every rebuild a different dataset.

---

## 4. Features and labels

The separation is structural, and it is enforced in three places rather than
one.

**At declaration.** `DatasetSpec` has two fields. A factory in Module 011's
`LABEL` family is refused under `features` and required under `labels`, checked
against the registry before a bar is read.

**In the schema.** Every column carries a `ColumnRole`, and
`is_forward_looking` is derived from the role rather than passed as a flag —
the same rule `FeatureKind` follows one layer down, for the same reason: a flag
can be forgotten.

**On the way out.** `dataset.features()` returns everything knowable at the
row's own instant. `dataset.matrix()` excludes labels by default.
`dataset.view()` *raises* if a label is named without `allow_labels=True`, and
`dataset.training_view()` is the one method whose name says it returns a frame
containing a target.

Labels themselves are Module 011's, unchanged: `labels.forward_return`,
`labels.forward_volatility`, `labels.forward_max` (maximum favourable
excursion), `labels.forward_min` (maximum adverse excursion) and
`labels.triple_barrier`. This module declares them, records their horizons and
keeps them apart from the predictors; it does not implement a single one and
does not search for a good one.

---

## 5. Multi-instrument alignment

Two instruments rarely share a calendar, so a row has to be defined.

| Policy | The rows are | Costs |
|---|---|---|
| `UNION` | every instant any instrument traded | rows where some instruments have no bar |
| `INTERSECTION` | instants every instrument traded | the days one venue was open and another was not |
| `REFERENCE` | one named instrument's instants | the sample is the subject's history, not the context's |

The grid is built by set operations over the instruments' own timestamps, never
by generating a calendar — a generated calendar invents an instant on every
holiday the platform's rules do not know about.

Every instrument carries a `present` provenance column: whether the source held
a bar for it at that instant. That is what makes a `nan` readable. An absent bar
and a bar whose price was genuinely `nan` are different facts, and nothing else
separates them.

Columns are namespaced by instrument (`EURUSD_close`, `GBPUSD_close`) when the
universe holds more than one, and left plain when it holds one.

---

## 6. Missing data

Four policies. There is no default: a study that has not decided what to do
about a gap has not decided what its dataset is.

| Policy | Does |
|---|---|
| `REJECT` | refuses to build |
| `PRESERVE` | keeps the `nan`, records where |
| `DROP_ROWS` | removes incomplete rows, counts them |
| `FORWARD_FILL` | carries the previous value forward — **named columns only** |

`FORWARD_FILL` is the only policy that can produce a value the market did not,
`MissingPolicy.invents_data` says so, and the constraints on it are hard: it
must name the columns it applies to, it may never name a price column, and every
value it produces is counted per column. Any rendering of a dataset that used it
carries `CONTAINS INVENTED DATA` — the same words Module 007's cleaning audit
uses, because it is the same claim.

`max_missing_fraction` refuses a build whose policy rewrote more of the sample
than the study permits. "The policy worked" and "the policy rewrote a third of
the sample" are the same outcome to every downstream consumer, and only a
declared threshold separates them.

---

## 7. Warm-up

A dataset has three starts and two ends. Conflating any of them produces a study
that measured a different period from the one it reported.

```
raw start ──── dependency start ──── effective research start
                                              │
                                     usable rows
                                              │
    effective research end ──── raw end
         (label horizon)
```

`WarmupAccount` records all five, per column and in aggregate, **whatever the
policy does to the frame**. `TRIM` removes the warm-up rows; `MARK` and `KEEP`
retain them. All three record how many there were, which column cost the most,
and where the effective span begins and ends.

```python
dataset.warmup.usable_rows  # what a model may be fitted on
dataset.warmup.widest_columns(3)  # which feature is eating the sample
dataset.is_usable  # False when the sample is too short
```

That last question matters more than it looks: the commonest
feature-engineering failure is a window longer than the sample, and it produces
a frame of `nan` rather than an error.

---

## 8. Splits, purge and embargo

Segments are contiguous, ordered and non-overlapping. There is no shuffle
option, and nothing here optimises a boundary.

```python
SplitSpec.fractional(train=0.6, validation=0.2, test=0.2, purge_bars=5, embargo_bars=2)
SplitSpec.dated(train=(a, b), validation=(b, c), test=(c, d), purge_bars=5)
```

Fractions are of **rows**, not of elapsed time: a calendar year of a thinly
traded instrument holds a fraction of the observations a liquid one does, and a
study splitting by elapsed time ends up with a test segment holding a tenth of
the sample it intended.

Two corrections act at opposite ends of a boundary:

* the **purge** removes rows from the *end* of the earlier segment — those whose
  label horizon reaches across it;
* the **embargo** removes rows from the *start* of the later one — those close
  enough to the boundary that serial correlation makes them near-duplicates of
  training rows.

Both are measured in **bars**, because a label's horizon is measured in bars and
a purge that did not cover the horizon would leave exactly the leakage it exists
to remove.

**A labelled dataset whose purge is narrower than its label horizon is
refused.** Not warned about: some training rows would carry labels computed from
bars inside the following segment, the model fitted on them has seen the
evaluation period, and nothing in the resulting equity curve, metric or report
shows it.

The methodology above this — combinatorial purged cross-validation, walk-forward
windows, nested schemes — is Module 020's. What this module owns is the
abstraction those are built from.

---

## 9. Sources

A `DatasetSource` has four members: what it is, which symbols it holds, what
range it holds them over, and a read of a half-open window. `AuxiliarySource` is
a second, optional protocol for vendor columns.

The guarantees are the protocol's, not any adapter's, and they are the same two
`aqrp.ports.market_data` states: half-open ranges, so consecutive reads tile a
period exactly once; and no look-ahead, so no bar whose interval has not closed
by `end`.

No vendor is named anywhere in the package. `InMemorySource` is the in-memory
double, and it is also the adapter a caller uses when it assembled its own
series — from Module 010's continuous futures preparation, from Module 009's
resampler, or from a fixture. It derives a content revision from the bars
themselves, so a fixture-backed dataset is pinned without the caller doing
anything.

A `SourceIdentity` carries a name, an optional version and an optional
**revision**. The last is the field that matters most and is most often absent:
`is_pinned` says whether the source can prove its contents did not change.

---

## 10. Adjustment

Declared here, performed by Module 010.

```python
AdjustmentSpec(preparations=(PreparationSpec("ACME", policy=AdjustmentPolicy()),))
...
DatasetBuilder(spec).build(source, actions={"ACME": schedule})
```

`AdjustmentSpec` records which `PreparationSpec` applies to which instrument;
`prepare_equity` does the arithmetic; the preparation's report and validation
land in the research snapshot. Not one line of adjustment mathematics is
reimplemented.

The corporate actions must be **supplied**. The platform ships no vendor feed —
that limitation is Module 010's and it is inherited here rather than papered
over. An adjustment declared for an instrument whose schedule was not supplied
is refused rather than skipped, because a declared adjustment that silently did
not happen leaves an uncorrected step in the series and a record claiming
otherwise.

By default `require_usable` refuses a build whose preparation reported an action
it could not correct.

---

## 11. Cache

Deterministic, configuration-sensitive, bounded, and not global.

```python
cache = DatasetCache(max_bytes=512 * 1024 * 1024)
DatasetBuilder(spec, BuildOptions(cache=cache)).build(source)
```

The key covers the specification's fingerprint, the **live source's** identity
including its revision, and the engine's version. Keying on the specification's
*declared* source would let a vendor's restatement be served from a cache built
before it — the one staleness no other field can detect.

There is no module-level cache. A cache shared by every caller in a process is a
cache whose contents depend on what else the process happened to do, which makes
a build's cost — and, when a key is imperfect, its result — depend on execution
order.

Bounded in bytes and in entries, least-recently-used eviction, and a dataset
larger than the whole cache is *not stored* rather than evicting everything else
for something that must itself be evicted next.

`invalidate_dataset(dataset_id)` removes every build of one dataset — the
operation needed after a source is known to have been restated, when the
configuration is unchanged and the identifier is the only handle on the stale
entries.

---

## 12. Access

Four styles, and only the first copies.

```python
dataset.matrix()  # full frame
window(dataset, start, end)  # bounded range
dataset.chunks(65_536)  # chunks
iter_windows(dataset, 65_536, overlap=60)  # iterator, with history
DatasetCursor(dataset)  # forward-only reader
```

Every one but `matrix` is a NumPy view, so a window over a dataset costs a
dictionary and some slice objects whatever the dataset's size.

The overlap exists because a rolling computation needs history: a consumer
computing a 60-bar statistic over 65,536-row chunks needs the previous 60 rows
or its first 60 answers are wrong — as values, not as an error.

---

## 13. Research snapshot

Two artefacts, at two levels of detail, both written by the builder.

**`DatasetManifest`** is the record of the *build*: identity, specification,
schema, source, what the alignment did, the warm-up account, the split, the
environment. Enough to rebuild the dataset.

**`ResearchSnapshot`** is the record of the *meaning*: the manifest, plus the
resolved definition behind every computed column — each feature's registered
description and each indicator's published metadata **including its version**.

The distinction matters because a specification names `rsi` at period 14 and
that name is not self-explaining. If the convention changes, a manifest alone
would describe a dataset that can no longer be reproduced; a snapshot records
what "RSI(14)" meant on the day the dataset was built.

```python
dataset.snapshot.convention_versions()  # {'rsi': '1.0.0'}
dataset.snapshot.to_json()
```

The interpreter and NumPy versions are recorded on both and excluded from both
fingerprints — the same rule `RunManifest` follows, because two artefacts
answering one question differently would leave a reader deciding which to
believe.

---

## 14. No look-ahead

Four properties, none of which is a convention:

1. **Labels are the only forward-looking columns**, they are declared as such,
   and the three checks in §4 keep them out of a decision-time frame.
2. **Higher timeframes are aligned right-open.** A coarser view's close instants
   are its opening stamps plus the timeframe's duration, and Module 011's
   `TimeframeView.align_to` uses `searchsorted(..., side="right") - 1`. A
   one-minute bar at 10:00 sees the previous *completed* daily bar, not the one
   closing at 22:00.
3. **Nothing is backward-filled.** `forward_fill` leaves leading `nan` as `nan`,
   because substituting the first later value is look-ahead wearing a fill's
   name.
4. **The effective research end stops before the label horizon.** A dataset with
   five-bar labels is not usable on its final five rows, and `usable()` is what
   knows that rather than a caller trimming by eye.

---

## 15. Determinism

Identical source and identical specification produce identical schema, ordering,
identity, warm-up and split boundaries.

* Column ordering is the *declaration's*, held in tuples, never a dictionary's
  iteration order.
* Instrument ordering is the universe's, as written.
* Every fingerprint goes through `hash_value`, which renders canonically.
* No local path, no clock and no random state reaches any identity.
* `BuildOptions` — worker count, caches, panel retention — changes what a build
  costs and never what it produces, which is why none of it reaches the
  fingerprint.

---

## 16. Boundary

**This module constructs a dataset; it does not search for one.** No feature
selection, no timeframe search, no indicator search, no label search, no split
search, no ranking of candidate datasets and no model selection. It is also
forbidden the four evaluation layers *below* it — the engine, the cost models,
the portfolio and the strategy framework — because a dataset that could read a
backtest result could be shaped to fit one.

Declared in `architecture.yaml` under `boundaries:`, enforced as a `boundary`
violation, and recorded in
[ADR-0025](adr/0025-a-dataset-is-constructed-not-searched.md).

The argument is the sharpest of the five. Modules 013–016 could distort how one
rule is expressed or measured. A dataset decides what the world *was* for every
rule measured on it — so a chosen sample contaminates not one result but every
result derived from it, including the validation that was supposed to catch a
chosen rule.

The module deliberately keeps every number a search would want.
`WarmupAccount.widest_columns` names the feature eating the sample,
`AlignmentReport.completeness` says how holed the panel is, and the split plan
says what the purge removed. Those are reported precisely so that the module
above can make the choice **with a record**.

---

## 17. Known limitations

**The build is not streaming.** A dataset is constructed by aligning every
instrument and computing the whole feature graph, so a build's peak memory is
the size of the dataset. Every *read* of a built dataset is bounded. A study
whose dataset does not fit builds it in bounded ranges —
`DatasetSpec.narrowed(start, end)` produces a specification over a shorter
coverage, and it is a *different* dataset with a different identity, which is the
correct answer rather than a limitation dressed up as one.

**Continuous futures must be prepared outside the builder.** A
`DatasetSource.read` returns one series, and `prepare_continuous` needs one
`ContractQuotes` per contract. The equity path — splits, dividends, the thirteen
corporate-action kinds — runs inside the builder from a supplied
`ActionSchedule`; a caller with per-contract history calls
`prepare_continuous` first and hands the result in through `InMemorySource`. The
adjustment is recorded either way.

**Corporate actions are supplied, never fetched.** Inherited from Module 010,
which ships no vendor feed. An unsupplied action is a series with an uncorrected
step in it, and nothing can detect it.

**A higher timeframe's bar duration is nominal.** `TimeframeView` close instants
are the opening stamp plus `Timeframe.seconds`, so a session-anchored daily bar
that was nine hours on a half day is treated as twenty-four. The alignment stays
right-open and therefore never leaks; it is *conservative* on a short day, in
that a coarse bar becomes visible later than it strictly could.

**One timeframe per dataset for the bar columns.** The base timeframe is one
value; coarser views are available to the feature families through
`higher_timeframes` but do not become bar columns. A study wanting two base
resolutions builds two datasets, which is also the only shape in which their
identities stay meaningful.

**`restrict_to_open` filters rows and does not resample.** It removes the
instants Module 008 reports the market closed for. It does not merge them, and
the resulting series has gaps a continuity check will find — correctly, because
they are real.

**A forward fill is per instrument and per column.** It never spreads across
instruments, which is right, and it also never consults a session calendar to
decide whether a gap was a closure or an outage. Both are `nan` to it, and only
the `present` column distinguishes them.

**Symbols are sanitised into column names.** `BRK.B` namespaces its columns as
`BRK_B_close`. Two symbols differing only in a punctuation character would
collide, and the collision is refused by the schema rather than silently
resolved — but the message names the column rather than the symbols.

---

## 18. Where this fits

| | |
|---|---|
| **Depends on** | 006 (loader), 008 (sessions), 009 (resampling), 010 (instruments), 011 (features), 012 (indicators) |
| **Owns** | `aqrp.datasets`, layer 6 |
| **Consumed by** | 019 (validation), 021 (ML), 022 (experiment tracking), 023 (research orchestration) |
| **Records** | [ADR-0024](adr/0024-the-research-dataset-engine-is-module-017.md), [ADR-0025](adr/0025-a-dataset-is-constructed-not-searched.md) |

See [`FEATURES.md`](FEATURES.md) for the computation this module orders,
[`INDICATORS.md`](INDICATORS.md) for the conventions it names,
[`INSTRUMENTS.md`](INSTRUMENTS.md) for the adjustment it declares, and
[`ARCHITECTURE.md`](ARCHITECTURE.md) for the layer contract it sits in.
