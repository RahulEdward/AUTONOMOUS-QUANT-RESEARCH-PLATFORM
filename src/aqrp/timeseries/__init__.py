"""Module 035 - Columnar time-series store.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 035. The scope and the boundary
rules below are already binding: they are what the architecture checker
enforces, and what any implementation must satisfy.

The platform's oldest outstanding deferral. It was Module 006's, moved to the
former Module 008 by
[ADR-0010](../../../docs/adr/0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md)
§4, moved again to the former Module 010 by
[ADR-0012](../../../docs/adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md),
and split out into a module of its own by
[ADR-0013](../../../docs/adr/0013-split-the-instrument-lifecycle-module.md). Its
number is high because nothing depends on it, not because it does not matter:
until it exists, a converted Parquet or Arrow file is the platform's storage
format, which is adequate and is not an indexed store with a retention policy.

Scope
    An indexed, retention-managed home for bars. Range queries answered without
    materialising a whole series; partitioning by instrument and period;
    compaction; a manifest recording what each partition holds and which
    adjustment state produced it.

Planned surface
    * ``BarStore`` - write chunks, read a half-open time range, delete a range.
    * ``StoreIndex`` - which partitions cover which instrument and span.
    * ``RetentionPolicy`` - what is kept, for how long, at what resolution.
    * ``compact`` - merge small partitions written by incremental loads.

Boundary
    Layer: **infrastructure**. Implements the storage ports declared in
    ``aqrp.ports``; wraps ``aqrp.data.readers.columnar`` and its ``write_chunks``
    rather than replacing them. May not import the application layer: a store
    knows the port it satisfies and the domain types crossing it, never which
    use case is calling.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
