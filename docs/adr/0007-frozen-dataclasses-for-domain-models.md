# ADR-0007 — Frozen dataclasses, not pydantic, for the domain model

* **Status:** Accepted
* **Date:** 2026-08-04
* **Module:** 002

## Context

Module 002 introduces roughly forty domain models, and every one of them needs
the same six things: validation at construction, dictionary and JSON
serialisation, deserialisation that restores real types, a published schema,
structural equality and hashing, and a versioning story for records that outlive
the code that wrote them.

Pydantic already provides five of those, and the platform already depends on it
for configuration. Using it again for the domain would have been the path of
least resistance.

Two facts argued against it.

**Volume.** A bar series holds hundreds of thousands of
`aqrp.domain.market_data.Bar` instances, and Module 008's engine will construct
them in the inner loop of every backtest. Per-instance model machinery at that
scale is a throughput problem, not a style preference.

**Error taxonomy.** The platform's boundaries catch `PlatformError` and rely on
its structured `context`. A domain model raising `pydantic.ValidationError`
would either leak a third-party exception through every layer or require
translation at every construction site.

## Decision

Domain models are **frozen dataclasses with `slots=True`**, deriving from a
`DomainModel` mixin that supplies the six capabilities above.

Pydantic remains the right tool for `aqrp.config`, and stays there. The division
is by *shape of the problem*, not by preference:

| | Configuration | Domain |
|---|---|---|
| Instances per run | tens | hundreds of thousands |
| Input | untrusted text from files and environment | already-typed values from platform code |
| Needs coercion | yes, extensively | no - types are known |
| Cost per instance | irrelevant | dominates |

`DomainModel` provides `to_dict`/`from_dict`, `to_json`/`from_json`,
`to_envelope`/`from_envelope` with schema versioning and a migration hook,
`json_schema` generated from the same annotations deserialisation reads, and
`fingerprint`. Deserialisation is type-directed via `typing.get_type_hints`, so
a field annotated `datetime` comes back aware and a field annotated `Decimal`
comes back exact rather than as a lossy float.

## Alternatives considered

**Pydantic `BaseModel` for the domain too.** Rejected on the volume argument,
and because the error taxonomy would have needed translating at every
construction site. Measured on this machine, a validated frozen-slots `Bar`
constructs in about 1.6 µs; the equivalent pydantic model is several times that,
and the difference is multiplied by every bar of every backtest.

**`attrs`.** Rejected. It would give roughly what `dataclasses` plus the mixin
gives, at the cost of a new runtime dependency for a platform whose dependency
policy treats each one as a permanent liability.

**`NamedTuple`.** Rejected. No `__post_init__`, so validation would have to move
to factory functions, which callers can bypass - and the whole point is that an
invalid instance cannot exist.

**Plain dataclasses with no shared base.** Rejected. Forty models would grow
forty slightly different `to_dict` implementations, and the versioning question
would be answered forty times or not at all.

**Making `SCHEMA_VERSION` implicit, derived from a hash of the fields.**
Rejected. A version must change when the *meaning* changes, not only when the
shape does; deriving it from the shape would miss a semantic change and fire
spuriously on a cosmetic one.

## Consequences

**Positive.** Construction stays cheap enough for the engine's inner loop.
Errors are the platform's own, with structured context. Serialisation,
versioning and schema generation are written once. Every model is hashable and
usable as a cache key.

**Negative — and worth stating plainly.** Two sharp edges come with this choice,
both documented at the point where they bite:

* `@dataclass(slots=True)` returns a *new* class object, so zero-argument
  `super()` inside a subclassed model raises `TypeError` at construction.
  Subclasses call the parent hook by name (`Signal._validate(self)`). Caught by
  `EntrySignal`'s tests, and documented on `DomainModel`.
* A field type imported only under `if TYPE_CHECKING` makes `from_dict` fail
  with a `NameError` on the first stored record read back, because
  `get_type_hints` resolves annotations at runtime. Domain modules therefore
  import their field types at runtime, and `pyproject.toml` disables the `TC`
  lint rules for `src/aqrp/domain/**` with that reason recorded.

**Neutral.** A mapping field must be excluded from comparison (`compare=False`)
and carry a content digest beside it, or be held as a sorted tuple of pairs -
otherwise the model is unhashable. `tests/unit/test_domain_models.py` sweeps
every exported model for hashability, so a model that forgets fails on the day
it is written rather than the day something tries to cache it.

## Validation

The sweep in `tests/unit/test_domain_models.py::TestEveryModel` walks the
package's public surface and asserts, for every model, that it round-trips
through a dictionary, through JSON and through a versioned envelope; that it is
hashable, frozen and publishes a schema; and that its fingerprint survives a
round trip. A model added by a later module is covered automatically.

That last property found a real defect during Module 002:
`Instrument(contract_size=100_000)` left an `int` in a `float`-declared field,
so the model and the same model rebuilt from its own payload fingerprinted
differently. Widening is now done in `to_dict` - deliberately not in the
constructor, where measurement showed a 50% regression on `Bar` construction.
