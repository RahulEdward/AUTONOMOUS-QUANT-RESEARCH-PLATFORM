# ADR-0009 — Renumber the roadmap for the logging framework and database layer

* **Status:** Accepted
* **Date:** 2026-08-04
* **Modules:** 004, 005

## Context

Module 001 published a roadmap in which module 004 was *Data Layer — Ingestion,
Storage & Time-Series Access* and module 005 was *Market Model & Trading
Calendars*. Modules 002 and 003 already caused one renumbering
([ADR-0006](0006-renumber-the-roadmap-for-domain-models-and-configuration.md)),
which left a 27-module roadmap.

The build order then specified module 004 as the **Enterprise Logging
Framework** and module 005 as the **Database Layer** - both of which are
foundational infrastructure that everything above them depends on.

The same conflict as before, with the same two ways out.

## Decision

**Renumber**, as in ADR-0006, rather than appending the new modules at the end.

The roadmap is now **29 modules**. Logging becomes 004 and the database becomes
005; every module from the former 004 onward shifts up by two.

The reason is unchanged and is worth restating, because a renumbering looks like
churn until the alternative is written down:

Appending would have made module 028 (database) a dependency of module 006
(data layer), 010 (backtest engine), 015 (validation) and 018 (experiment
tracking). The roadmap's `depends_on` edges must point at *earlier* modules -
`tests/architecture/test_contract.py` asserts it - so appending would have
required either breaking that invariant or declaring that the data layer does
not persist anything, which is false.

A module number is an ordinal in a build sequence, not an identifier anything
external refers to. Renumbering costs one edit to `architecture.yaml`,
`docs/ROADMAP.md` and this record. Getting the dependency direction wrong would
cost a redesign later, when there is code depending on the wrong order.

## What changed

| Was | Is | Module |
|---|---|---|
| — | 004 | Enterprise Logging Framework *(new)* |
| — | 005 | Database Layer *(new)* |
| 004 | 006 | Data Layer — Ingestion, Storage & Time-Series Access |
| 005 | 007 | Market Model & Trading Calendars |
| 006 | 008 | Indicator Engine |
| … | … | *(every subsequent module shifts by two)* |
| 027 | 029 | Continuous Autonomous Research Loop |

Package ownership moved with the numbers: `database` is now owned by module 005
rather than by the former module 002. Module 004 owns no package - it extends
`observability`, which module 001 created.

## Consequences

**Good**

* Every module still depends only on earlier ones.
* Logging and persistence are available from module 006 onward, which is where
  the data layer starts needing both.
* The completed set stays a contiguous prefix (1–5), which the architecture
  tests assert.

**Bad**

* Any external reference to "module 006" written before this date now means
  module 008. This document is the mapping.
* The second renumbering in three build steps. If a third is needed, the
  roadmap's *numbering* should be reconsidered rather than renumbered again -
  named modules with an explicit dependency graph and no ordinals would be
  immune to this.

## Related

* [ADR-0006](0006-renumber-the-roadmap-for-domain-models-and-configuration.md) —
  the first renumbering, and the reasoning this one follows.
* [ADR-0005](0005-split-configuration-and-observability-layers.md) — why
  observability sits above configuration, which is what lets module 004 extend
  it without a layering change.
