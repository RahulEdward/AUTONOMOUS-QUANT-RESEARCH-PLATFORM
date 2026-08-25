# Reporting & charting

**Module 028 presents results; it does not judge them.**

`aqrp.reporting` composes deterministic, provenance-preserving documents out of work
that has already happened. `aqrp.charting` turns numbers a caller already holds into
declarative chart specifications. Between them they are the last layer before a person.

They do not rank, sort by outcome, select a winner, declare anything profitable,
compute a metric, fit a model, search a space, fill a gap or write a conclusion. Those
refusals are the subject of
[ADR-0040](adr/0040-a-report-presents-and-does-not-judge.md) and are enforced by
`aqrp.reporting.guard` and by the `a-report-presents-and-does-not-judge` and
`charting-draws-and-does-not-decide` boundaries in `architecture.yaml`.

---

## 1. Why this module's boundary is different

Every other layer in the platform has a backstop. An over-fitted strategy has a
suspicious equity curve; a search that ran undeclared shows up as a trial count that
does not match the ledger; a knowledge base that resolved a contradiction still holds
both claims. There is an artefact, and somebody auditing it can find the problem.

Reporting has no backstop, because **the artefact is the report**. Consider three
one-line changes, each of which looks like a tidy-up:

```python
rows = sorted(rows, key=lambda r: r.sharpe, reverse=True)  # selecting a winner
value = metric.value or 0.0  # inventing a measurement
summary = f"{name} outperformed on {n} of {m} windows."  # writing a conclusion
```

None leaves a trace. The reader gets a page where one row is at the top, a metric looks
measured, and a sentence is available to quote — and cannot tell any of it apart from
work somebody did deliberately. There is no downstream layer to catch it; there is a
person.

So the module is built so that all three are hard to write by accident and impossible to
write silently.

---

## 2. The two packages and the edge between them

| Package | Holds | May import |
|---|---|---|
| `aqrp.charting` | Chart specifications and renderers | `aqrp.core`, `aqrp.utils` |
| `aqrp.reporting` | Documents, values, tables, renderers | `aqrp.core`, `aqrp.utils`, `aqrp.charting` |

The edge runs one way and is declared in `architecture.yaml` rather than left to be
inferred: `reporting` imports `charting` because a report embeds charts, and `charting`
is forbidden `reporting`.

**Neither imports any other application package.** Not `statistics`, not `experiments`,
not `research`, not `knowledge`. Every number arrives as a value the caller passed in
and every reference to another module's work is an opaque identifier. The declared
roadmap dependency on Modules 019 and 022 is therefore *conceptual*, exactly as
Module 022's and Module 025's are.

The reason is one import away from being a real problem. A reporting layer that can read
a `PerformanceReport` can also *call* the statistics engine — and a metric computed at
render time has no configuration recorded against it, no run identifier, and nothing
distinguishing it from one produced against a specification somebody wrote down.

**The cost, stated plainly:** nothing here can confirm that a cited run, dataset,
experiment or model exists. A report citing `xp-nonexistent` composes and renders
without complaint. That check belongs to a caller holding both the report and the
experiment store.

---

## 3. The value model

`ReportValue` is the universal cell — a metric in a panel, a cell in a table, a fact in
a key-value block. Everything a report displays as a value is one of these, so the rule
only has to hold in one place.

**The rule.** A value is `DEFINED` and carries exactly one of a number or a text, or it
is `UNDEFINED` or `NOT_APPLICABLE` and carries **neither, plus a required reason**.

```python
ReportValue(label="Sharpe ratio", number=1.42, unit="ratio")
ReportValue.undefined("Sortino", reason="no downside deviations", sample_size=4)
ReportValue.not_applicable("Long exposure", reason="book is flat")

ReportValue(label="x", status=ValueStatus.UNDEFINED, reason="r", number=0.0)
# InventedValueError: a reported value carries a number its status says it has not
```

There is no default, no `or 0.0`, no empty-string fallback and no path by which an
absence acquires a value — including on the way back in from a stored document, because
`from_dict` runs the same constructor. The check lives in
`aqrp.reporting.guard.check_value_is_not_invented`, and `ReportValue` delegates to it, so
the guard is load-bearing rather than decorative.

### Two absences, kept apart

`UNDEFINED` means the arithmetic could not answer — a zero denominator, four
observations where thirty were needed. `NOT_APPLICABLE` means the question does not
arise — a long-only metric on a market-neutral book. Module 019 distinguishes them on
every metric it computes, and only one of them is worth chasing.

### Absences render as words

| Status | Rendered |
|---|---|
| `DEFINED` | `1.420` |
| `UNDEFINED` | `undefined (no downside deviations)` |
| `NOT_APPLICABLE` | `n/a (book is flat)` |

Never a blank cell. A blank in a column of numbers reads as an oversight; the word reads
as a statement, which is what it is. This is the last place the distinction could be
lost, so it is the place it matters most.

---

## 4. Ordering

Nothing in either package sorts anything by outcome. Sections, blocks, rows, columns,
series and sources all render in the order the caller supplied.

**Every sequence is inside its record's identity.** A re-ordered report has a different
`rd-`, which is what makes "this layer never re-orders results" a checkable claim rather
than a promise.

That leaves one gap: a reader cannot tell an order somebody chose from an order that
fell out of whichever dictionary happened to be iterated. `TableSpec.row_order` closes
it:

```python
TableSpec(
    columns=(TableColumn(key="name"), TableColumn(key="sharpe", align=ColumnAlign.RIGHT)),
    rows=rows,
    row_order="as recorded by the optimiser ledger",
)
check_order_is_declared(table)  # raises if a multi-row table states no order
```

`check_order_is_declared` is **opt-in**. A two-row configuration table needs no such
statement, and a layer that demanded one everywhere would be answered with
`row_order="whatever"` by the second week.

---

## 5. Identity

Six registers in `reporting`, five in `charting`, all content-derived and all clock-free.

| Prefix | Names | Covers |
|---|---|---|
| `rd-` | Report | The declaration plus the rendering context |
| `sp-` | ReportSpec | Title, sections in order, sources, warning and limitation digests |
| `sn-` | ReportSection | Title, kind, block ids in order, subsection ids in order |
| `bk-` | ReportBlock | Kind, title, a digest of the one payload |
| `sr-` | ReportSource | Kind, reference, version, locator |
| `at-` | ReportArtifact | Report, format, digest of the emitted bytes |
| `ch-` | ChartSpec | Type, title, series/axis/annotation ids in order, layout |
| `cy-` | ChartSeries | Name, role, shape, axis, data fingerprint |
| `ax-` | ChartAxis | Side, scale, label, stated bounds, categories |
| `an-` | ChartAnnotation | Kind, text, coordinates, series |
| `ly-` | ChartLayout | Dimensions, margins, legend, grid |

**`generated_at` and `producer` reach no digest.** A report regenerated tomorrow from
yesterday's inputs keeps yesterday's `rd-`, which is what makes reproduction checkable
rather than merely claimed.

**The context is inside the report identity.** A report at three decimal places and the
same report at one are different documents, because somebody will quote a number out of
one of them.

**The artefact identity is separate from the report identity**, deliberately. The report
identity says *what was composed* and survives a renderer improvement; the artefact
identity says *what came out* and does not. "The renderer changed" and "the report
changed" never look alike.

---

## 6. Warnings and limitations

A `ReportWarning` says something happened while the report was produced — a partial
period, an uncited source, an assumed convention. A `ReportLimitation` says what the
report cannot support — one regime, modelled costs, a four-month out-of-sample window.

The remedies differ, which is why they are two records. A warning is usually fixable; a
limitation usually is not, and filing a structural caveat as a warning turns it into a
to-do item nobody does.

**Both are inside the report identity.** A caveat that could be dropped without the
identifier moving could be dropped by anyone, and the version people quote would look
exactly like the version people wrote.

`ReportContext.include_warnings=False` omits them from a *Markdown rendering* — they
remain in the document, in its JSON, and in its `rd-`, so the omission is visible to
anyone comparing two renderings.

**Neither is ever generated.** Nothing inspects the numbers and decides a sample is
short or a result is fragile. Those are research judgements, and Modules 018-020 record
them where somebody is answerable.

---

## 7. Charts

A `ChartSpec` is data with a `ch-` identity derived from itself. Rendering is separate,
so a report can cite a chart by identifier and a reader can check years later that the
picture in front of them is the one cited — and a renderer improvement that moves a
gridline by a pixel invalidates no citation.

### The gap is the design

A y value is a number *or* one of two absences, and a joined series **breaks** at an
absence:

```python
spec = equity_curve_chart(x=(0.0, 1.0, 2.0), equity=(1.0, None, 1.2))
SvgChartRenderer().render(spec).content.count("M ")  # 2 — two paths, not one
```

A bridged gap is a line the data does not support, and once drawn nobody can tell it was
drawn rather than measured.

### The catalogue computes nothing

| Builder | Shape | What it does **not** do |
|---|---|---|
| `equity_curve_chart` | line | No cumulative sum from returns |
| `drawdown_chart` | area, explicit baseline | No running maximum |
| `trade_chart` | scatter | No split or colouring by sign |
| `distribution_chart` | histogram | **No binning** — buckets are supplied |
| `exposure_chart` | step | No stacking, no netting, no total |
| `cost_chart` | bar | No total; an unmodelled component stays absent |
| `benchmark_chart` | line | No excess return, no tracking error, no winner |

Each omission has a choice inside it — a bin width changes the visible shape of a return
distribution — and the choices belong to Modules 019-021 where they are recorded against
a configuration somebody wrote down. What the builders add is naming and shape, so two
equity curves from two studies can be compared by eye without a reader first checking
whether the axes mean the same thing.

### Colour carries no meaning

`SERIES_PALETTE` is positional: the *n*-th series gets the *n*-th colour, whether it
gained or lost, whether it is the subject or a benchmark. Colouring gains green would be
the renderer asserting which outcomes are good.

---

## 8. Rendering

| Renderer | Format | Property |
|---|---|---|
| `JsonReportRenderer` | canonical JSON | Lossless — rebuilds to the same `rd-` |
| `MarkdownReportRenderer` | Markdown | Byte-identical for the same report |
| `JsonChartRenderer` | canonical JSON | Lossless — rebuilds to the same `ch-` |
| `SvgChartRenderer` | SVG | Byte-identical; coordinates rounded to 3 places |

Both `ReportRenderer` and `ChartRenderer` are `Protocol`s, so a caller can add an HTML,
LaTeX or house-style back end without inheriting from this package.

Two rules bind any implementation and neither is mechanically checkable from outside, so
they are stated as the contract:

1. **Render is a pure function of its input.** No clock, no locale, no environment, no
   randomness, no filesystem.
2. **Render changes nothing and omits nothing.** A renderer may choose typography; it may
   not drop a block, reorder a section, compute a number or fill an absence.

### No locale, anywhere

No language, no thousands separator, no date format, no currency symbol. Locale-dependent
formatting is the classic way a deterministic pipeline stops being deterministic:
`1,234.5` on one machine, `1.234,5` on another, different bytes, different digest, and no
way to tell whether the numbers changed. Numbers go through
`ReportContext.format_number` with an explicit precision; dates are ISO-8601 UTC.

---

## 9. Composing a report

```python
panel = MetricPanel(
    title="Headline",
    values=(
        ReportValue(label="Sharpe ratio", number=1.42, unit="ratio", source_id="sr-1"),
        ReportValue.undefined("Sortino", reason="no downside deviations"),
    ),
    source_ids=("sr-1",),
)

spec = ReportSpec(
    title="Study 118",
    sections=(
        ReportSection(
            title="Performance",
            kind=SectionKind.PERFORMANCE,
            blocks=(
                ReportBlock.metric_panel(panel),
                ReportBlock.chart_block(equity_curve_chart(x=xs, equity=ys)),
            ),
        ),
    ),
    sources=(ReportSource(kind=SourceKind.STATISTICS, reference_id="xp-118"),),
    limitations=(ReportLimitation(statement="Costs are modelled, not measured."),),
)

report = Report(spec=spec, context=ReportContext(precision=3)).require_provenance()
artifact = MarkdownReportRenderer().render(report)
```

`require_provenance()` is **opt-in**: a draft under composition legitimately has uncited
blocks, and a layer that refused them would make the natural way of building a report
impossible. A caller publishing one calls it and finds out before a reader does.

---

## 10. The guard

`aqrp.reporting.guard` enforces what the import checker cannot express, across **both**
packages — one function for one module, because a prohibition enforced in two places
drifts.

| Function | Checked | When |
|---|---|---|
| `check_value_is_not_invented` | a value agrees with its own status | every `ReportValue` |
| `check_order_is_declared` | a multi-row results table explains its ordering | on demand |
| `check_status_vocabulary_is_complete` | both three-state absence vocabularies intact | on demand |
| `verify_no_judgement_surface` | no public name claims a forbidden capability | on demand |

`verify_no_judgement_surface` walks 1,158 names — every export and every public member of
every exported class, in both packages — against 36 forbidden fragments, and it fails on
`rank_by_sharpe`, `best_strategy`, `select_best_candidate`, `profitable_runs`,
`recommend_allocation`, `interpolate_gaps`, `verdict_for`, `winner`, `leaderboard` and
`summarise_section`. A guard that has never been observed to fail is not known to be a
guard, so it accepts an explicit list of names precisely so it can be shown to fail.

`check_status_vocabulary_is_complete` exists because `ValueStatus` and `PointStatus` both
*mirror* Module 019's three metric states rather than importing them — the boundary
forbids the import. A mirror is a promise that decays silently; this turns it into one
that fails loudly.

### The twelve forbidden capabilities

ranking or scoring results · sorting results by outcome · selecting a best, winning or
recommended candidate · declaring a strategy profitable or unprofitable · recommending or
approving a strategy, parameter set or allocation · computing a performance metric at
render time · generating a trading strategy or parameter set · optimising or searching a
parameter space · training or fitting a model · running a backtest, an experiment or an
autonomous research loop · interpolating, defaulting or forward-filling a missing value ·
summarising or concluding on an author's behalf

---

## 11. Limitations

Recorded plainly, because a limitation nobody wrote down is one somebody discovers under
pressure.

**Cited identifiers cannot be validated.** Nothing here can confirm that a run, dataset,
experiment or model identifier names something that exists — the boundary forbids the
imports that would let it. A deliberate trade ([ADR-0040](adr/0040-a-report-presents-and-does-not-judge.md));
the check belongs in a higher layer holding both the report and the store.

**No HTML and no PDF.** Both are wanted. Neither is half-built: `ReportFormat` offers the
two forms a deterministic layer can promise byte-for-byte, and adding a format that could
not be promised would quietly weaken every guarantee above it.

**No raster chart output.** A rasteriser needs fonts, font rendering differs between
machines, so a PNG could not be promised byte-identical — and a chart whose bytes differ
between runs cannot be cited by digest. A caller who needs one converts the SVG
downstream, where the non-determinism is visible and owned.

**The SVG renderer places text without measuring it.** A very long axis label can overflow
its margin. Measuring a string needs font metrics, and a chart whose geometry depended on
installed fonts would not be reproducible. The overflow is visible; the non-determinism
would not have been.

**`CANDLESTICK` is declared and not rendered.** `ChartData` carries one value per x and a
candle needs four. `SvgChartRenderer` refuses rather than approximating.

**Composing a report is verbose.** A metric panel means one `ReportValue` per metric
rather than a dict of floats. That is the price of the constructor being where absences
are caught; a convenience layer taking a mapping and inferring statuses would undo the
guarantee in one function.

**No `TearSheet` and no `ChartTheme`.** A tear sheet is a `ReportSpec` a caller composes;
a canned one would be this layer deciding which eight metrics matter. A theme system is
presentation polish, and this was a build-only phase.

**No MT5 or SDK integration.** Those are Modules 032 and 033. Pulling them backward would
give Module 028 an export surface before the layers that define it exist.

**No storage adapter.** Reports and artefacts are values; persisting one is the caller's,
through `aqrp.ports.storage`. Deferred rather than guessed at, because what a report store
needs depends on Module 029, which does not exist.

**Dedicated tests are deferred.** Module 028 shipped as a build-only phase. What was
actually run is recorded in [BUILD_LEDGER.md](BUILD_LEDGER.md) — the doctest suite, a
114-assertion manual smoke check, the architecture gate, `mypy --strict`, both guards and
the full existing suite. **Build verification is not equivalent to full behavioural
proof.**

---

## 12. Related

* [ADR-0040 — A report presents, and does not judge](adr/0040-a-report-presents-and-does-not-judge.md)
* [ADR-0027 — Performance statistics measure and do not rank](adr/0027-performance-statistics-measure-and-do-not-rank.md) — where the three-state metric vocabulary comes from
* [ADR-0031 — Module 022 records research and does not perform it](adr/0031-module-022-records-research-and-does-not-perform-it.md) — the precedent for a conceptual dependency
* [ADR-0035 — Knowledge is stored and not concluded](adr/0035-knowledge-is-stored-and-not-concluded.md)
* [STATISTICS.md](STATISTICS.md) — the layer whose numbers this one displays
* [EXPERIMENTS.md](EXPERIMENTS.md) — the records this one cites
* [ROADMAP.md](ROADMAP.md) — Module 028's dependencies, deliverables and completion criteria
