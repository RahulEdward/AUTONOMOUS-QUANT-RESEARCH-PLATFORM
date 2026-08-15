# ADR-0011 — The columnar chunk is a domain type

* **Status:** Accepted
* **Date:** 2026-08-05
* **Modules:** 006, 007

## Context

Module 006 introduced `BarChunk`: a block of bars held as six parallel NumPy
arrays — `timestamps`, `open`, `high`, `low`, `close`, `volume` — rather than as
a list of `Bar` objects.

It was written where it was first needed, in `aqrp/data/chunks.py`. Module 007's
quality engine then had to consume it, and `scripts/check_architecture.py`
refused the build:

```
aqrp.quality.analysis (layer 6, application) imports aqrp.data.chunks (layer 7, infrastructure)
```

Layer 6 may not import layer 7. The checker was right, and the violation was not
a technicality: it said that the platform's central data structure had been
placed in the module that happened to create it rather than in the layer that
defines what it *is*.

Three ways out were available.

1. **Move the quality engine into the data layer.** Rejected: analysis is not
   infrastructure, and the layering would then say that judging a series is an
   I/O concern.
2. **Define a `ChunkSource` port and have the quality engine consume that.** A
   port abstracts a *capability* whose implementation might vary — a store, a
   transport, a clock. `BarChunk` is not a capability. It is a value, and
   inverting a dependency on a value produces a protocol with no behaviour to
   describe.
3. **Move the type into the domain layer.** Chosen.

## Decision

`BarChunk`, `ChunkBuilder`, `concatenate`, `empty_chunk` and `iter_slices` live
in `aqrp/domain/chunks.py`.

A chunk is a **domain concept expressed columnarly**, not an infrastructure
detail. `aqrp.domain.market_data.Bar` already says what a bar is; `BarChunk`
says the same thing for a million of them at once, and the representation is
chosen for size rather than for storage:

| Representation | 100M bars |
|---|---|
| `list[Bar]` — frozen dataclass, `slots=True` | ≈ 25 GB |
| `BarChunk` — six `float64`-shaped columns | ≈ 4.5 GB |

That factor is why the columnar form exists, and it is asserted directly in
`tests/performance/test_data_benchmarks.py` so that the capacity claim cannot
drift away from the type.

`Bar` and `BarChunk` are two views of one concept and both belong to the domain:
`BarChunk.to_bars()` and `BarChunk.from_bars()` convert between them, and a
caller that wants one bar at a time still gets `Bar`.

### Consequences of the arrays being real NumPy arrays

Two follow directly and are worth recording, because both were bugs first.

**The arrays are read-only.** A chunk handed to two consumers is one object; a
consumer that wrote into `chunk.close` would silently change what the other one
sees. `BarChunk` sets `writeable = False` on construction, so the mutation
raises instead.

**Equality is explicit.** A frozen dataclass generates `__eq__` as a tuple
comparison, and comparing two NumPy arrays yields an array, so
`chunk_a == chunk_b` raised `ValueError: the truth value of an array with more
than one element is ambiguous`. `BarChunk` therefore declares `eq=False` and
defines `__eq__` in terms of `np.array_equal` per column, with a `__hash__` over
the length and the endpoints — cheap, and consistent with that equality.

## Consequences

**Good**

* The architecture checker passes with the dependency pointing the right way:
  0 violations across 170 modules and 619 internal imports.
* Every layer from the domain upward can hold, slice and pass bars in bulk
  without depending on how they were read.
* Module 008's time-series store and module 010's backtest engine inherit the
  type rather than each inventing a bar block of their own.

**Bad**

* The domain layer now imports NumPy. It is a dependency the domain did not
  previously have, and it is a real one — but the alternative is a domain that
  cannot express a hundred million bars, which is the size the platform exists
  to work at.
* `aqrp.data` re-exports the chunk types for convenience, so two import paths
  reach the same objects. The domain path is the canonical one; the re-export
  exists so that a caller working with the loader does not have to know where
  the type is defined.

## Related

* [ADR-0001](0001-layered-architecture-with-an-executable-contract.md) — the
  contract that caught this, and why it is executable rather than documentary.
* [ADR-0007](0007-frozen-dataclasses-for-domain-models.md) — why `Bar` is a
  frozen slotted dataclass, which is what makes the 25 GB figure above what it
  is.
* [ADR-0010](0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md)
  — the two modules that share this type.
