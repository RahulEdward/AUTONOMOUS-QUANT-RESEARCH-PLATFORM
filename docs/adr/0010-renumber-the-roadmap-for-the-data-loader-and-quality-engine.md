# ADR-0010 — Renumber the roadmap for the data loader and quality engine

* **Status:** Accepted
* **Date:** 2026-08-05
* **Modules:** 006, 007

## Context

[ADR-0009](0009-renumber-the-roadmap-for-logging-and-database.md) left a
29-module roadmap in which module 006 was a single *Data Layer — Ingestion,
Storage & Time-Series Access* and module 007 was *Market Model & Trading
Calendars*.

The build order then specified two modules where the roadmap had one:

* **006 — Enterprise Market Data Loader.** Ten source formats, dialect and
  column sniffing, streaming, chunking, caching, checkpoints, profiling.
* **007 — Data Cleaning & Data Quality Engine.** Series-level detection,
  classification, cleaning, scoring and audit.

This is the third numbering conflict in five build steps, and
[ADR-0009](0009-renumber-the-roadmap-for-logging-and-database.md) explicitly
said that a third one should be met by **reconsidering the numbering** rather
than by renumbering again:

> If a third is needed, the roadmap's *numbering* should be reconsidered rather
> than renumbered again — named modules with an explicit dependency graph and
> no ordinals would be immune to this.

That instruction is addressed below rather than quietly ignored.

## Decision

**Renumber once more, and reject the proposal to drop ordinals.**

The roadmap is now **30 modules**. The former module 006 is split in two: 006
becomes the loader and 007 becomes the quality engine. Every module from the
former 007 onward shifts up by one.

### Why ordinals are kept after all

ADR-0009 was reasoning from the premise that a module number is internal — "an
ordinal in a build sequence, not an identifier anything external refers to".
Three build steps have since shown that premise to be false. The build order
that drives this project is stated in numbered terms: work arrives as "Module
006 and Module 007", and it ends with "do not start Module 008". The ordinal
*is* the external identifier. Removing it would not eliminate the mismatch; it
would leave the same mismatch with nothing to record it against.

What the three conflicts actually share is not the numbering. It is that the
roadmap's granularity was decided before the work was understood. Module 006
was one line — "ingestion, storage and time-series access" — describing what
turned out to be two subsystems with different jobs, different failure modes
and different tests. A named-module scheme would have had exactly the same
problem, and would have hidden it: a *renumbering* is visible in a diff and
forces this record to be written, whereas splitting a named node is a rename
nobody reviews.

So the ordinals stay, and the lesson is recorded where it belongs — in
[`ROADMAP.md`](../ROADMAP.md), whose later phases are now written at a
granularity that reflects how much is actually known about them.

### Why 006 and 007 are two modules and not one

The split is not administrative. The two modules answer different questions,
and merging them would have blurred both:

| | Module 006 asks | Module 007 asks |
|---|---|---|
| Scope | one row | the whole series |
| Question | *can this row become a bar?* | *is this series sound?* |
| Evidence | the row itself | the distribution around it |
| Verdict | accept or reject | fatal, warning or informational |
| Output | bars plus a rejection log | findings plus a score |

A row with `high < low` is impossible on its own, so the loader rejects it. A
bar that is eight standard deviations from its neighbours is only suspicious
*given* its neighbours, so the loader accepts it and the quality engine
questions it. Putting both in one module would have meant one component that
sometimes judges a row against itself and sometimes against a distribution it
has not finished computing.

## What changed

| Was | Is | Module |
|---|---|---|
| 006 | 006 | **Enterprise Market Data Loader** *(narrowed from "Data Layer")* |
| — | 007 | **Data Cleaning & Data Quality Engine** *(new)* |
| 007 | 008 | Market Model & Trading Calendars |
| 008 | 009 | Indicator Engine |
| … | … | *(every subsequent module shifts by one)* |
| 029 | 030 | Continuous Autonomous Research Loop |

Package ownership: module 006 owns `data`, module 007 owns `quality`. Storage
and time-series *access* — the part of the former module 006 that is not
loading — moves to module 008, where the trading calendar it needs also lives.

## Consequences

**Good**

* Every module still depends only on earlier ones, which
  `tests/architecture/test_contract.py` asserts.
* The completed set stays a contiguous prefix (1–7).
* Loading and quality are separately testable, and separately replaceable: a
  deployment that trusts its vendor can skip the quality engine without
  touching the loader.

**Bad**

* Any external reference to "module 007" or later written before this date now
  means one module higher. This document and ADR-0006 and ADR-0009 together are
  the mapping, which is now three documents deep.
* Time-series *storage* is deferred to module 008 rather than delivered here.
  Until then a converted Parquet or Feather file is the storage format, which
  is adequate — it is what the `data convert` command writes — but it is not a
  time-series store with an index and a retention policy.

## Related

* [ADR-0006](0006-renumber-the-roadmap-for-domain-models-and-configuration.md) —
  the first renumbering.
* [ADR-0009](0009-renumber-the-roadmap-for-logging-and-database.md) — the
  second, and the instruction this record answers.
* [ADR-0011](0011-the-columnar-chunk-is-a-domain-type.md) — where the type both
  modules pass between them lives, and why.
