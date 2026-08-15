# ADR-0013 — Split the instrument-lifecycle module from the time-series store

* **Status:** accepted
* **Date:** 2026-08-07
* **Supersedes:** nothing
* **Amends:** [ADR-0010](0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md),
  [ADR-0012](0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)

---

## Context

[ADR-0012](0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)
created Module 010, *Instrument Lifecycle & Time-Series Store*, and gave it three
deliverables: contract rolls for futures, corporate-action adjustment, and the
columnar bar store that [ADR-0010](0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md)
§4 had already deferred once. It was scoped **M**.

Building it showed both parts of that scoping to be wrong.

**Rolls and corporate actions are an XL on their own.** A usable engine needs:
an expiration calendar computed from *rules* rather than a table, because a
question about the December 2031 contract has to be answerable; four families of
roll trigger (volume, open interest, calendar distance, trading-day distance)
plus an automatic mode that arbitrates between them; three adjustment algebras
(difference, ratio, and their forward-running duals) that must compose
associatively so that a series adjusted for a split and then for a dividend
equals the same series adjusted for both at once; twelve corporate-action kinds,
five of which change a price series, three of which change the *symbol*, and two
of which end it; a proof that adjustment is invertible, because a result that
cannot recover the traded price cannot be reconciled against a broker statement;
and an idempotence guard, because applying the same split twice produces a series
that is wrong by a factor of two and looks entirely ordinary.

**The store shares none of that.** It is an I/O concern — an indexed,
retention-managed home for bars — and it belongs in layer 7 next to `data`,
while roll policy and adjustment policy are judgements about markets and belong
in layer 6 next to `quality`, `sessions` and `resampling`. The argument is
exactly [ADR-0011](0011-the-columnar-chunk-is-a-domain-type.md)'s: an adjustment
policy must be applicable to a series an application assembled itself, and a
layer-6 package cannot import a layer-7 one. Keeping the two in one module would
have produced a module that spans two layers, which the contract forbids and
which no amount of intent inside the package can fix.

---

## Decision

Module 010 becomes **Contract Roll & Corporate Actions Engine**, owning a new
layer-6 package `instruments`, complexity **XL**.

A new **Module 033, Columnar Time-Series Store**, takes the deferred store,
owning a new layer-7 package `timeseries`, complexity **M**. It is *planned*,
not built.

Module 010 is not renumbered, no completed module is affected, and no existing
package changes owner. Under the standing rule established by
[ADR-0012](0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)
this needs only the ordinary record — splitting a module that turned out to hold
two subjects is growth, and Module 010 was *planned* when it was split. This ADR
exists anyway, because the split rejects a real alternative and because the
store has now been deferred three times and deserves a record saying so out loud
rather than a third quiet reference in someone else's document.

---

## Why the store is numbered 033 rather than 011

The ordinals are a topological order of the dependency graph
([ADR-0012](0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)),
so the only constraint on the store's number is that it exceeds every module it
depends on: 002, 005 and 006. Every number from 007 upward satisfies that.

What decides between them is the *other* direction. Nothing depends on the store
— the platform's storage format today is a converted Parquet or Feather file,
and every module through 032 is specified against `BarChunk` rather than against
a store. Inserting it at 011 would therefore renumber twenty-two planned modules
to express a dependency that does not exist, and would put a module nothing
needs ahead of eleven that everything needs.

Appending it is the placement that adds no backward edge and moves no other
number. It also states the truth plainly: the store is the platform's oldest
outstanding deferral and its lowest-priority one, and those two facts are not in
tension.

---

## What was rejected

**Building the store now, as scoped.** It would have shipped as the least
scrutinised third of a module whose other two thirds are the ones every future
result depends on. An adjustment engine that is wrong produces plausible numbers
in every study built on it; a missing store produces an inconvenience. Given a
fixed budget, the module spent it where being wrong is unrecoverable.

**Keeping one module spanning layers 6 and 7.** `architecture.yaml` permits a
module to own packages in two layers — Module 001 owns ten. What it does not
permit is an import from layer 6 to layer 7, and roll detection reading a stored
series is precisely that import. The contract would have refused the first
sensible line of code.

**Folding the store into `data` (layer 7, Module 006).** Tempting, because
`data.readers.columnar` already writes Parquet and the store's first
implementation should wrap it. Rejected because Module 006 is *complete*:
extending a completed module's public surface with an indexed store, a retention
policy and a range-query API is a redesign of delivered work, and the standing
rule exists to stop exactly that. `timeseries` may depend on `data` and should.

**Dropping the store.** It has been deferred three times, which is the pattern
that precedes a deliverable disappearing. It has a number, a package, a layer, a
declared dependency set and a paragraph in the roadmap, so its absence is now a
schedule rather than an omission.

---

## Consequences

* `architecture.yaml` declares **33 modules** and two new packages:
  `instruments` in layer 6 (application) and `timeseries` in layer 7
  (infrastructure).
* `src/aqrp/timeseries/` exists, is documented, and contains no implementation —
  the same state nineteen other packages are in, and the state the architecture
  checker requires of a declared package.
* Modules 001–009 are unchanged. No source file outside the new packages, the
  configuration models, the CLI and the documentation set was touched.
* ADR-0010 §4's deferral and ADR-0012's Module 010 both now point at Module 033
  for the store and at Module 010 for the rolls and actions.
* `tests/architecture/test_contract.py` asserts the completed prefix is 1–11.

### What a reader of the old numbering does

Nothing. Module 010's number and its position in the roadmap are unchanged; only
its name narrowed and its complexity rose. A document referring to "Module 010's
time-series store" should be read as referring to Module 033, and the three
documents that did — `ROADMAP.md`, `PROJECT_STATUS.md` and ADR-0010 §4 — have
been updated to say so.
