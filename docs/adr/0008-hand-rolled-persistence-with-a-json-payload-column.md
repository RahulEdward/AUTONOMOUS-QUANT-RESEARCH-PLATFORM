# ADR-0008 — Hand-rolled persistence with a JSON payload column

* **Status:** Accepted
* **Date:** 2026-08-04
* **Module:** 005

## Context

Module 005 introduces the platform's relational store: seventeen tables holding
experiments, trades, metrics, validation outcomes, and the knowledge and memory
that make an autonomous run able to build on its own history.

Two decisions had to be made before a line of it could be written.

**What maps rows to objects.** The obvious answer is SQLAlchemy. It is mature,
it is what most Python projects reach for, and it would supply the schema
description, the dialect abstraction and the query builder that this module now
implements by hand.

**How to accommodate a schema that changes constantly.** Research output is not
stable. A metrics bundle gains a field every few weeks; a strategy's parameter
set differs per strategy; an experiment carries diagnostics nobody anticipated.
A schema with a column per field would need a migration for each, and would be
mostly null.

## Decision

### 1. Hand-rolled persistence, not an ORM

Tables are declared as data in `aqrp.database.schema`; a `Dialect` turns those
declarations into DDL; a generic `Repository` implements every persistence
operation once; and seventeen subclasses declare a table and the few queries
specific to it.

The reasons, in order of weight:

**A second object model would shadow the domain.** The platform already has
frozen dataclasses with explicit serialisation, invariants and a versioning
story (ADR-0007). SQLAlchemy's declarative models would be a *second* set of
classes describing the same concepts, and the two would drift the first time
someone edited one and not the other. What the platform needs is a *mapping*
between the domain and the schema, not a rival modelling language.

**The identity map is not wanted.** An ORM session tracks objects and flushes
changes on commit. The platform's domain models are frozen, so there is nothing
to track: a write is always explicit. Paying for change tracking that can never
fire is a cost with no matching benefit.

**Weight.** SQLAlchemy is a large dependency for a research platform whose
database workload is "insert a lot of rows, then read them back in order."

**The cost is real and accepted.** Roughly two thousand lines exist here that
would not otherwise. What that buys is a persistence layer whose entire
behaviour can be read in an afternoon, and in which a change to how pagination
works is a one-line edit rather than a search through documentation.

Two safeguards make hand-rolled SQL defensible:

* Identifiers pass through `quote_identifier`, which *rejects* anything outside
  `[A-Za-z0-9_]` rather than escaping it. Every identifier in this codebase is
  a compile-time constant, so a strange one means a bug, and quoting it would
  hide the bug behind an injection surface.
* Every caller-supplied value is a bound parameter. `tests/architecture/
  test_database_contract.py` parses the package's source and fails on any
  f-string interpolation into SQL that is not a validated identifier or a
  dialect constant. This is what licenses the package-level `S608` suppression
  in `pyproject.toml`: the rule is silenced because a stronger check replaces
  it, not because it was inconvenient.

### 2. Indexed columns plus a JSON payload

Every entity table carries a nullable `payload` JSON column alongside its typed
columns. The rule that governs the split:

> Anything filtered, sorted, joined or aggregated on gets a real column.
> Everything else lives in the payload.

`aqrp.database.records` implements the split in one place: `model_to_record`
puts matching fields into columns and everything else into the payload;
`record_to_model` merges them back, with columns winning on a collision because
a column is what queries see.

**What this buys.** A domain model gaining a field costs nothing. A field that
must become *queryable* costs a migration - which is the right place for the
cost to fall, because that is the change that actually alters the schema's
contract.

**What it costs.** A payload field cannot be filtered on without either a
migration or a backend-specific JSON operator. PostgreSQL's `JSONB` would
support the latter; SQLite would not, and a query that works on one backend and
not the other is worse than a query that works nowhere. So the platform does
not offer it: payload fields are read back whole, and that limitation is
documented rather than worked around.

### 3. No cross-table foreign keys

Tables refer to each other by domain identifier (`run_id`, `strategy_id`) and
those columns are indexed, but no `FOREIGN KEY` constraints are declared.

This is deliberate and is the decision most likely to look like an oversight.

**Bulk load ordering.** A run writes experiments, trades, signals, orders and
metrics in one transaction. With foreign keys, the write order becomes part of
the contract, and a batched write that interleaves tables for throughput would
have to be serialised.

**Partial archives.** Pruning old trades while keeping their experiment, or
restoring one table from a backup, are both ordinary operations. Foreign keys
would make each one a multi-table exercise.

**The constraint is enforced where it is meaningful.** `Repository.verify` and
`integrity_check` sweep for orphans and report them, which is what an operator
actually wants: a *list* of problems, not a write that fails at 03:00 because a
row arrived a hundred milliseconds early.

SQLite's `foreign_keys` pragma is nevertheless turned **on**, so that if a
future module does declare a foreign key it is enforced rather than silently
ignored - which is SQLite's default and a trap.

### 4. Transactions belong to use cases, not to writes

`aqrp.database.session` is the only module that begins, commits or rolls back a
transaction. A repository never commits: it writes on the connection its unit of
work owns.

The property this preserves is that an *experiment and its trades* are atomic. A
database claiming a completed experiment with two thirds of its trades is worse
than no record at all, because nothing downstream can tell it apart from a real
one.

Nesting uses savepoints and is thread-local: an `atomic` inside another `atomic`
on the same thread joins it as a savepoint rather than opening an independent
transaction. That is the correct default - it is what makes a helper function
safe to call from inside a larger unit of work - and it means an independent
transaction requires an independent thread. `tests/unit/test_database.py`
asserts both halves of that so the behaviour is a decision rather than a
surprise.

## Consequences

**Good**

* The persistence layer has no dependency beyond the standard library's
  `sqlite3`.
* Adding a repository is about forty lines: a table declaration, a subclass, and
  the queries specific to it.
* Adding a backend is one file. The PostgreSQL dialect is complete and its
  generated SQL is unit-tested.
* Research output can evolve without a migration per field.

**Bad**

* Payload fields are not queryable.
* No referential integrity at the database level; orphans are detected by a
  sweep rather than prevented.
* Roughly two thousand lines the platform now maintains itself.
* The PostgreSQL *connection* path is unexercised: no driver is installed in
  the environment this module was built in. `PostgresDialect.connect` fails with
  a clear error naming the package to install, and this is recorded as a known
  limitation rather than presented as tested.

## Alternatives considered

**SQLAlchemy Core (not the ORM).** The closest alternative: it would supply the
dialect abstraction and query builder without the identity map. Rejected on
weight and on the same "second modelling language" argument, though less
strongly - if the platform ever needs a third backend or window functions in
repository queries, this is the decision to revisit first.

**One wide table per entity, no payload.** Rejected: it turns every research
iteration into a migration, and produces tables that are mostly null.

**Everything in JSON, no typed columns.** Rejected: it makes every query a full
scan, and "the most recent runs of this experiment" is the platform's commonest
question.

**Documents rather than a relational store.** The filesystem `DocumentStore`
from Module 001 already covers per-run artefacts. What it cannot do is answer
questions *across* runs - "which configurations produced a Sharpe above 1.5 and
passed validation?" - which is the query an autonomous platform needs most.

## Related

* [ADR-0001](0001-layered-architecture-with-an-executable-contract.md) — the
  layering that puts `database` in infrastructure and `ports` above it.
* [ADR-0007](0007-frozen-dataclasses-for-domain-models.md) — why the domain
  models this layer maps are dataclasses, and why that made an ORM a poor fit.
