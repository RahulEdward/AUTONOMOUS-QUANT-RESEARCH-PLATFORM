# Market data loader

Getting a vendor's file into the platform as bars. This document is the guide to
using it; the reasoning behind the columnar type it produces is in
[ADR-0011](adr/0011-the-columnar-chunk-is-a-domain-type.md).

## The two rules

Everything in this module follows from two rules, and both exist because the
obvious alternative fails quietly rather than loudly.

**Guess, but never guess silently.** A vendor's file does not say what its
delimiter is, whether `03/08/2026` is August or March, or what timezone its
timestamps are in. The loader infers all of it — and records *what* it decided,
*why*, and how confident it is. An unconfident source is refused by default
rather than read on an assumption nobody sees.

**Reject rows, do not raise.** One malformed line in a hundred million must not
abort a load. Bad rows are counted, classified into eleven kinds, and sampled;
the loader thresholds on the *rate*. An exception per bad row makes a file with
a 0.001% error rate unloadable; dropping them silently makes a file with a 40%
error rate look fine.

---

## In one page

```python
from aqrp.data import DataLoader, LoadOptions

loader = DataLoader(LoadOptions(rows_per_chunk=65_536))
bars, report = loader.load("EURUSD_H1.csv")

print(len(bars), report.summary())
```

`bars` is a `BarChunk`: six NumPy arrays, ~48 bytes per bar. `report` says what
was read, what was rejected and every assumption that was made.

**Prefer `stream` to `load`.** `load` materialises the whole series, which is a
deliberate choice a caller makes; `stream` is the primitive and holds one chunk
at a time.

```python
for chunk in loader.stream("EURUSD_M1.parquet"):
    process(chunk)  # one chunk in memory, whatever the file's size
```

A forty-gigabyte file streams in bounded memory. The same file passed to `load`
does not, which is why there is no "load it all" mode on the readers themselves.

---

## Supported sources

| Source | Detected by | Notes |
|---|---|---|
| CSV / TSV / any delimited text | magic bytes, then content | delimiter, quote, decimal and thousands marks all sniffed |
| MetaTrader 5 export | `<DATE>`-style headers | tab-separated, split date and time, `<TICKVOL>` |
| TradingView export | a lone `time` column | epoch seconds, promoted to the timestamp role |
| Headerless positional | first row is numeric | roles assigned by position, and reported as such |
| gzip | magic bytes | transparent; the inner format is sniffed separately |
| zip | magic bytes | largest member is chosen, not the first |
| Parquet | magic bytes | row count is exact, from the footer |
| Arrow IPC (Feather v2) | magic bytes | streams on read *and* write |
| SQLite | magic bytes | opened read-only; table named or discovered |
| PostgreSQL | a DSN | requires `psycopg`; the table must be named |

Timeframes are **measured**, not trusted: `EURUSD_H1.csv` contributes a
*declared* timeframe that the quality engine compares against the modal interval
actually observed. A file named `H1` holding four-hour bars produces an
informational finding rather than a wrong series.

Tick, M1, M5, M15, M30, H1, H4, D1, W1 and MN all load. Tick data has no regular
cadence, and the rules that need one say so rather than reporting every tick as
a gap.

---

## What is sniffed, and how it is reported

```bash
aqrp data inspect EURUSD_H1.csv
```

Every decision carries its evidence:

```
delimiter    ',' splits 100% of rows into 6 fields
decimal      a dot is the decimal mark in 200 conclusive cell(s)
header       row 0 is non-numeric and row 1 is numeric
format       '%Y-%m-%d %H:%M:%S' parsed every sample
day_order    unambiguous: year-first pattern
```

Two lists come out of resolution and they are deliberately different:

* **`assumptions`** — everything that was inferred. The full audit.
* **`concerns`** — the subset worth acting on. "UTC was assumed" is on every
  load of every undated source and belongs in the audit; putting it in the
  actionable list would make a signal that always fires, which is not a signal.

An unconfident spec — an unsettled day/month order, a delimiter that splits
inconsistently — is refused:

```
refusing to load a source that could not be read confidently
  concerns: day and month order could not be determined from the sample
  remedy:   supply the source timezone, date order or column mapping explicitly
```

Override it, or turn the requirement off with
`LoadOptions(require_confident_spec=False)` once a human has looked at the file.

---

## Rejections

| Kind | Means |
|---|---|
| `short_row` | fewer fields than the mapping expects — usually a delimiter mistake |
| `unparseable_number` | a cell that is not a number in the source's convention |
| `unparseable_timestamp` | a cell that does not match the inferred pattern |
| `missing_value` | a required cell was empty |
| `invalid_ohlc` | `high < low`, or open/close outside the range |
| `negative_price` | impossible for any instrument the platform handles |
| `negative_volume` | impossible |
| `non_finite` | NaN or infinity, which some exports write for a missing print |
| `future_timestamp` | a bar after the load's clock — always a format or zone error |
| `implausible_timestamp` | a bar before any electronic market |
| `structural` | a blank line or a repeated header, counted apart because it is usually benign |

The *distribution* is the diagnosis. Ten thousand `unparseable_number` means the
decimal separator was misdetected; ten thousand `short_row` means the delimiter
was. A single "bad rows" count leaves both looking identical.

```python
report.rejections.summary()
# 'rejected 12 of 1,000,012 rows (0.001%), mostly short_row'
```

The default ceiling is 1% of rows. Past it, the load fails and names the
dominant kind — because past some rate the right answer is "this is not the file
you think it is", not a series with most of its bars missing.

---

## Long loads

**Progress and cancellation.**

```python
from aqrp.data import CancellationToken, RecordingProgress

token = CancellationToken()
loader = DataLoader(options, progress=RecordingProgress())
for chunk in loader.stream(path, token=token):
    if user_pressed_stop():
        token.cancel("operator request")
```

Cancellation is cooperative and checked at chunk boundaries. A load killed
mid-chunk would leave a partial chunk that nothing downstream could distinguish
from a complete one.

**Checkpoints and resume.**

```python
options = LoadOptions(resume=True, checkpoint_every_rows=1_000_000)
bars, report = DataLoader(options, checkpoints=store).load(path)
report.resumed_rows  # rows skipped because a checkpoint said they were done
```

A checkpoint is bound to the spec fingerprint *and* the source's size and
modification time. A re-published file invalidates it rather than splicing two
datasets together. A completed load clears its own checkpoint.

**Caching.**

```python
loader = DataLoader(LoadOptions(use_cache=True), cache=ChunkCache(512 * 1024 * 1024))
```

Sized in bytes, not entries, so a capacity of zero disables it rather than
holding one enormous entry. Invalidated on the source's modification time *and*
size — exactly, with no tolerance, because a second of slack is wide enough to
serve a rewritten file from the previous version.

**Parallel loading.**

```python
chunks, report = DataLoader(LoadOptions(parallel_workers=4)).load_many(paths)
```

Across sources, never within one — a delimited file cannot be split without
first knowing where its rows begin. Threads rather than processes, because the
work that dominates a columnar or database read is in NumPy, Arrow and I/O, all
of which release the GIL. On delimited text the decode is pure Python and holds
the GIL, so parallelism is roughly a wash there; the measured figures are in
`tests/performance/test_data_benchmarks.py`.

---

## Profiling

```python
from aqrp.data import DatasetProfiler

profiler = DatasetProfiler()
for chunk in loader.stream(path):
    profiler.observe(chunk)
profile = profiler.finish()
```

One pass, bounded memory: Welford's parallel-form variance for the moments, a
histogram for the intervals, and reservoir sampling for the percentiles — which
are labelled as estimates, because they are.

A profile is **identical across runs and independent of the chunk size**. It has
to be: two reports of the same dataset that disagree are two reports nobody can
compare. The reservoir uses a fixed seed for that reason, not the run seed.

---

## Command line

```bash
aqrp data inspect vendor.csv
```

```bash
aqrp data load vendor.csv --limit 1000
```

```bash
aqrp data check vendor.csv --minimum-score 90
```

```bash
aqrp data convert vendor.csv bars.parquet --clean
```

`check` exits non-zero below the threshold, which is what makes it usable as a
step in a scheduled ingestion. `convert` streams, so a forty-gigabyte CSV
converts in bounded memory; with `--clean` the mechanical repairs are applied on
the way through and every one is reported.

Every command accepts `--json`.

---

## Configuration

```yaml
data:
  rows_per_chunk: 65536
  max_rejection_rate: 0.01
  require_confident_spec: true
  parallel_workers: 4
  cache_capacity_mib: 512
  checkpoint_every_rows: 1000000
  source_timezone: ""          # e.g. "UTC+2" for a broker export
```

Resolving these into `LoadOptions` is the composition root's job, so a
deployment states its house policy once rather than at four hundred call sites.

---

## Known limits

* **The loader accepts only fixed timezone offsets.** `UTC+2` and `-0500` work;
  `Europe/London` does not. A named region implies daylight-saving transitions,
  and applying those inside a reader would shift bars by an hour twice a year and
  look like a vendor fault. [`aqrp.sessions.zones`](SESSIONS.md) resolves named
  regions correctly as of Module 008 — declare the zone there and convert, rather
  than asking the reader to guess. The quality engine detects a DST discontinuity
  and reports it; it does not repair it.
* **PostgreSQL needs a named table.** There is no discovery across schemas.
* **A bid/ask-only tick file does not load.** OHLC columns are required; a tick
  export shaped as `O=H=L=C=price` does.
* **No time-series store yet.** A converted Parquet or Feather file is the
  storage format until Module 033 adds an indexed store with a retention policy.
  It moved from Module 006 to the former Module 008 in
  [ADR-0010](adr/0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md),
  to the former Module 010 in
  [ADR-0012](adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md),
  and into a module of its own in
  [ADR-0013](adr/0013-split-the-instrument-lifecycle-module.md), which also
  records why its ordinal is high.

## Related

* [Data quality](QUALITY.md) — what happens to the series once it is loaded.
* [ADR-0011](adr/0011-the-columnar-chunk-is-a-domain-type.md) — why `BarChunk`
  is a domain type and what that costs.
* [ADR-0010](adr/0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md)
  — why loading and quality are two modules.
