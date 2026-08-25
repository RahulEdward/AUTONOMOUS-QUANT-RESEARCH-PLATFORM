# ADR-0040 — A report presents, and does not judge

* **Status.** Accepted
* **Date.** 2026-08-25
* **Supersedes.** Nothing.
* **Amends.** Module 028's planned roadmap surface, which named four types
  (`Report`, `ReportSection`, `Renderer`, `TearSheet`) for `reporting` and four
  (`Chart`, `ChartRenderer`, `ChartTheme`, and a chart catalogue) for `charting`.
  Most survive under those or near names; the mapping is below. What this record
  adds is the sixteenth and seventeenth boundaries in `architecture.yaml`, and
  the refusals that make a presentation layer safe to put in front of a person.

## Context

Module 028 is the last layer before a human being. Everything above it in the
dependency graph is machinery; everything the platform has computed since Module
001 arrives here and turns into a document somebody reads, quotes in a meeting,
and acts on.

That position changes what the module's prohibition has to be, and why.

### The failure mode here is different from every other module's

In every other layer, a judgement made in the wrong place still leaves a trace.
An over-fitted strategy has a suspicious equity curve. A search that ran without
being declared shows up as a trial count that does not match the ledger. A
knowledge base that quietly resolved a contradiction still holds both claims.
There is an artefact, and somebody auditing it can find the problem.

Reporting has no such backstop, because **the artefact is the report**. A report
that sorted its candidate table by Sharpe ratio produces a page where one row is
at the top and a reader assumes somebody put it there for a reason. A report that
printed an undefined Sortino ratio as `0.00` produces a page where a metric looks
measured. A report that wrote a one-line summary of what a study "showed"
produces a sentence that will be quoted in a meeting with nobody's name on it.

None of those leaves a trace. There is no downstream layer to catch them, because
there is no downstream layer — there is a person, and the person cannot tell the
difference between a number the statistics engine computed and a number the
renderer filled in.

So the rule is stated as strongly as the platform states any rule:
**Module 028 presents results; it does not judge them.**

### Three specific ways a presentation layer judges

*By ordering.* Sorting is the most innocuous-looking judgement in software and
the most consequential one here. `sorted(candidates, key=sharpe, reverse=True)`
is one line, reads as a tidy-up, and is the entire content of "which strategy
should we use?". Module 028's contract forbids it by name: *never sort candidates,
strategies, parameters, experiments, or results to select a winner.*

*By filling.* An undefined metric rendered as zero, a gap in an equity curve
bridged by a straight line, an unmodelled cost component drawn as an empty bar at
the axis. Each converts an absence into a measurement, and the conversion is
invisible in the output.

*By summarising.* A section summary, a headline figure, a "key finding" callout.
Each is an argument about what matters, made in the layer nobody audits.

### The dependency question

The roadmap declares `depends_on: [19, 22]` — statistics and experiment records.
The natural reading is that `reporting` imports `aqrp.statistics` and reads a
`PerformanceReport` directly.

Rejected. A reporting layer that can import the statistics engine can *call* it,
and a metric computed at render time has no configuration recorded against it,
no run identifier, and nothing distinguishing it from one the statistics layer
produced against a specification somebody wrote down. The distance between "we
can read a `PerformanceReport`" and "we can compute the one that was missing" is
one import and no code review would catch it, because the call would look
entirely reasonable.

## Decision

**`reporting` and `charting` import no application package except each other, in
one direction. Every number arrives as a value the caller passed in.**

### 1. Two boundaries, one module, and the edge between them is declared

`a-report-presents-and-does-not-judge` constrains `reporting` and forbids every
application package except `charting`. `charting-draws-and-does-not-decide`
constrains `charting` and forbids every application package including
`reporting`. Both set `forbid_later_modules: true`.

Two boundaries rather than one because the two packages have genuinely different
permissions, and writing it as two makes the direction of the internal edge
readable off the contract instead of inferable from the imports. `reporting`
imports `charting` because a report embeds charts; nothing goes the other way.

The declared dependency on Modules 019 and 022 stands and is **conceptual**,
realised through identifiers and caller-supplied values. The precedent is
Module 022's own boundary ([ADR-0031](0031-module-022-records-research-and-does-not-perform-it.md))
and Module 025's ([ADR-0035](0035-knowledge-is-stored-and-not-concluded.md)),
both of which are forbidden the layers whose work they hold.

**The cost is real and is stated rather than worked around:** nothing in Module
028 can confirm that a cited run, dataset, experiment or model exists. A report
citing `xp-nonexistent` composes and renders without complaint. That check
belongs to a caller holding both the report and the experiment store.

### 2. Every displayable value is one record, and it cannot be invented

`ReportValue` is the universal cell — a metric in a panel, a cell in a table, a
fact in a key-value block. It is `DEFINED` and carries exactly one of a number or
a text, or it is `UNDEFINED` or `NOT_APPLICABLE` and carries **neither, plus a
required reason**. Anything else raises `InventedValueError` at construction.

One record for every cell means the rule holds in one place. There is no default,
no `or 0.0`, no empty-string fallback, and no code path by which an absence
acquires a value — including on the way back in from a stored document, because
`from_dict` runs the same constructor.

The two absences stay apart. `UNDEFINED` means the arithmetic could not answer;
`NOT_APPLICABLE` means the question does not arise. Module 019 distinguishes them
on every metric it computes, and collapsing them here would undo that work at the
last possible moment.

**And they render as words.** `undefined (return variance was zero)`, not a blank
cell. A blank cell in a column of numbers reads as an oversight; the word reads
as a statement, which is what it is.

### 3. Nothing sorts, and a results table says why it is in the order it is in

No function in either package orders anything by outcome. Sections, blocks, rows,
columns, series and sources all render in the order the caller supplied, and
**every sequence is inside its record's identity**, so a re-ordered report has a
different `rd-`. That is what makes "this layer never re-orders results" a
checkable claim rather than a promise.

That leaves one gap: a reader cannot tell an order somebody chose from an order
that fell out of whichever dictionary was iterated. `TableSpec.row_order` closes
it — a free-text sentence saying *why* the rows are in this order — and
`check_order_is_declared` lets a caller require one before publishing.

It is opt-in deliberately. A two-row configuration table needs no such statement,
and a layer that demanded one everywhere would be answered with
`row_order="whatever"` by the second week.

### 4. A chart is a specification, and a gap breaks the line

`ChartSpec` is data with a `ch-` identity derived from itself. Rendering is
separate, so a report can cite a chart by identifier and a reader can check years
later that the picture in front of them is the one cited — and a renderer
improvement that moves a gridline by a pixel does not invalidate a single
citation.

The catalogue's seven builders — equity curve, drawdown, trade, distribution,
exposure, cost, benchmark — **compute nothing**. `drawdown_chart` is handed a
drawdown. `distribution_chart` is handed counts and bucket labels.
`benchmark_chart` computes no excess return and marks no winner. What they add is
naming and shape, so that two equity curves from two studies can be put side by
side without a reader first checking whether the axes mean the same thing.

The single most consequential line in the renderer emits **one path per unbroken
run of defined points**. A joined series breaks at a gap rather than bridging it,
because a bridged gap is a line the data does not support and nobody can tell
afterwards that it was drawn rather than measured.

### 5. Warnings and limitations are inside the identity

A `ReportWarning` says something happened during production; a `ReportLimitation`
says what the report cannot support. Both are carried, both are the caller's
words, and **both are inside the `sp-` and therefore the `rd-`**.

A caveat that could be dropped without the identifier moving could be dropped by
anyone, at any point, and the version people quote would look exactly like the
version people wrote. `ReportContext.include_warnings` can omit them from a
*rendering* — and they stay in the document, in its JSON, and in its identity, so
the omission is visible.

### 6. No clock, no locale, no raster

Identities cover content only. `generated_at` and `producer` are recorded and
reach no digest, so a report regenerated tomorrow from yesterday's inputs keeps
yesterday's `rd-` — which is what makes reproduction checkable rather than
merely claimed.

There is no locale anywhere: no language, no thousands separator, no date format,
no currency symbol. Locale-dependent formatting is the classic way a deterministic
pipeline stops being deterministic — `1,234.5` on one machine, `1.234,5` on
another, different bytes, different digest, and no way to tell whether the numbers
changed. Numbers are formatted by an explicit precision on `ReportContext`; dates
are ISO-8601 UTC.

And there is no PNG. A rasteriser needs fonts, font rendering differs between
machines, so raster output could not be promised byte-identical — and a chart
whose bytes differ between runs cannot be cited by digest. SVG and canonical JSON
are what the layer can promise; a caller needing a PNG converts downstream, where
the non-determinism is visible and owned.

### 7. Planned names, and what shipped

| Planned | Delivered | Why |
|---|---|---|
| `Report` | `Report` **plus** `ReportSpec` | The declaration and the rendering of it are different things: two reports over one spec at different precisions are two documents, and one record could not say so |
| `ReportSection` | `ReportSection` | Unchanged; recursive, so an appendix can nest |
| `Renderer` | `ReportRenderer` Protocol, `JsonReportRenderer`, `MarkdownReportRenderer` | A Protocol so a caller can add a back end without inheriting from this package |
| `TearSheet` | *not built* | A tear sheet is a `ReportSpec` a caller composes. A canned one would be this layer deciding which eight metrics matter |
| `Chart` | `ChartSpec` | Named for what it is - a specification, not an image |
| `ChartRenderer` | `ChartRenderer` Protocol, `JsonChartRenderer`, `SvgChartRenderer` | As above |
| `ChartTheme` | *not built* | Deferred. `SERIES_PALETTE` is positional and carries no meaning; a theme system is presentation polish and this was a build-only phase |
| chart catalogue | seven builder functions | Functions rather than classes: they hold no state and compute nothing |

## Consequences

**Good.** A report is data before it is a document: it round-trips through
canonical JSON losslessly, so the JSON renderer's output rebuilds the report it
came from. A chart is citable by identity. An absence survives all the way to the
rendered page. And the whole module is checkable by one guard walking both
packages' public surfaces — 1,158 names against 36 forbidden fragments.

**Bad, and accepted.** Composing a report is verbose. Building a metric panel
means constructing a `ReportValue` per metric rather than passing a dict of
floats, and that is the price of the constructor being the place absences are
caught. A convenience layer that took a mapping and inferred statuses would undo
the guarantee in one function.

**Also accepted.** There is no HTML and no PDF. Both are wanted and neither is
half-built; `docs/REPORTING.md` records them as deferred with the reason.

**And accepted.** Nothing validates that a cited source exists, as above.

## Limitations

* **Dedicated tests are deferred.** The module contract instructs a build-only
  phase. Build verification is not equivalent to behavioural proof.
* **The SVG renderer places text without measuring it.** A very long axis label
  can overflow its margin, because measuring a string needs font metrics and a
  chart whose geometry depended on installed fonts would not be reproducible.
  The overflow is visible; the non-determinism would not have been.
* **`CANDLESTICK` is declared and not rendered.** `ChartData` carries one value
  per x and a candle needs four. The renderer refuses rather than approximating.
* **No MT5 or SDK integration**, deliberately: those are Modules 032 and 033, and
  pulling them backward into 028 would give this module the export surface before
  the layers that define it exist.
