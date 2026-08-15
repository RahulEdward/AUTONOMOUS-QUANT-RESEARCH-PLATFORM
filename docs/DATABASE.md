# Database layer

Persistence for everything the platform learns. This document is the guide to
using it; the reasoning behind its shape is in
[ADR-0008](adr/0008-hand-rolled-persistence-with-a-json-payload-column.md).

## The model in one page

Four collaborators, each with one job:

| Component | Owns |
|---|---|
| `Database` | Connections, pooling, retry, statement execution, statistics, health |
| `UnitOfWork` | Transaction boundaries — the *only* place a transaction begins or ends |
| `Repository` | Every persistence operation, implemented once |
| `Dialect` | The only knowledge that SQL differs between backends |

```python
from aqrp.database import Database, atomic, migrate
from aqrp.database.repositories import ExperimentRepository, TradeRepository

database = Database(config.database, root=config.paths.database_dir)
database.start()
migrate(database)

with atomic(database) as unit:
    unit.repository(ExperimentRepository).add(
        {"run_id": "run-1", "name": "momentum", "status": "running"}
    )
    unit.repository(TradeRepository).record_batch(trades)
```

The experiment and its trades commit together or not at all. That is the whole
point of the unit of work: a database claiming a completed experiment with two
thirds of its trades is worse than no record, because nothing downstream can
tell it apart from a real one.

In an application built by the composition root, resolve the factory rather than
constructing the engine:

```python
make_unit = app.container.resolve(UnitOfWorkFactory)
with make_unit() as unit:
    ...
```

## Backends

| | SQLite | PostgreSQL |
|---|---|---|
| Status | Default, fully exercised | Dialect complete, connection driver-gated |
| Use when | One host writes | Several hosts share the store |
| Backup | `aqrp db backup` (online snapshot) | `pg_dump` |
| `memory` | An alias for SQLite with no file; used by the testing profile | — |

**On PostgreSQL.** The dialect generates correct DDL, placeholders, upserts and
pagination, and its output is unit-tested by comparison. What is *not* exercised
is a live connection: no driver is installed in the environment this module was
built in. `PostgresDialect.connect` fails with a `DatabaseError` naming the
package to install rather than an obscure `ImportError`. Treat PostgreSQL as
implemented-but-unproven until a deployment runs against a real server.

## Schema

Nineteen tables: two for versioning, seventeen for entities.

| Group | Tables |
|---|---|
| Versioning | `schema_version`, `schema_migrations` |
| Research process | `research_sessions`, `experiments`, `knowledge_entries`, `memory_entries`, `failure_history` |
| Definitions | `strategies`, `indicators` |
| Execution | `trades`, `orders`, `signals` |
| Analysis | `optimization_jobs`, `validation_results`, `monte_carlo_results`, `walk_forward_results`, `metrics` |
| Output | `reports`, `charts` |

Every entity table has the same shape:

```
id              surrogate key, assigned by the backend
<identifier>    the domain identifier (run_id, trade_id, …), uniquely indexed
<columns>       what is filtered, sorted, joined or aggregated on
payload         JSON: everything else
created_at      indexed
updated_at
```

### The payload rule

> Anything filtered, sorted, joined or aggregated on gets a real column.
> Everything else lives in the payload.

A model gaining a field costs nothing. A field that must become *queryable*
costs a migration — which is where the cost belongs, because that is the change
that alters the schema's contract.

The limitation is real: **payload fields cannot be filtered on.** They are read
back whole. If you find yourself wanting to query one, that is the signal it
needs a column.

### Indexes

Composite indexes exist to serve a specific query shape from the index alone,
covering both the filter and the sort:

| Index | Serves |
|---|---|
| `ix_trades_run_entry` | a run's trades in time order — every report |
| `ix_experiments_name_created` | the most recent runs of one experiment |
| `ix_metrics_run_name_scope` | unique: recomputing a metric corrects it |
| `ix_walk_forward_run_fold` | unique: re-running a fold corrects it |

### No foreign keys

Tables refer to each other by domain identifier, indexed, but no `FOREIGN KEY`
constraints are declared. `Repository.verify` and `integrity_check` sweep for
orphans and report them instead. The reasoning is in ADR-0008 §3.

## Querying

Queries are values, not strings. Column names are validated against the table
declaration and every value becomes a bound parameter.

```python
from aqrp.database import Direction, Operator, Query

query = (
    Query.by("run_id", "run-1")
    .where("pnl", Operator.GT, value=0)
    .where("entry_time", Operator.BETWEEN, value=[start, end])
    .order_by("entry_time", Direction.DESC)
    .paginate(number=2, size=100)
)
```

Operators: `EQ NE LT LE GT GE IN NOT_IN LIKE IS_NULL IS_NOT_NULL BETWEEN`.
Filters combine with `AND`. `OR` is deliberately not expressible — every query
the platform issues is a conjunction, and supporting boolean trees would require
a query language.

### Reading

| Method | Use when |
|---|---|
| `get(id)` / `find(id)` | one record; `get` raises, `find` returns `None` |
| `select(query)` | the result fits comfortably in memory |
| `stream(query)` | it does not — the only correct way to read a large table |
| `paginate(query, …)` | a UI or report needs page counts |
| `count(query)` | you only need the number |
| `search(term)` | substring match across text columns |

`stream` opens its cursor on the unit's own connection, so it sees the
transaction's uncommitted writes. A repository method that could not see its own
transaction would be a trap.

### Writing

| Method | Use when |
|---|---|
| `add(record)` | one row |
| `add_all(records)` | many — batched, an order of magnitude faster per row |
| `upsert(record)` | insert or correct; `created_at` is preserved |
| `update(id, changes)` | partial change to one row |
| `update_all(records)` | many per-row updates, batched |
| `update_where(query, changes)` | the same change to every match |
| `remove(id)` / `remove_where(query)` | delete |
| `clear()` | empty the table, deliberately |

`update_where` and `remove_where` **refuse an unfiltered query**. Rewriting or
emptying a whole table is `clear()`'s job and should read as such at the call
site.

Records in a batch need not share their optional columns: the statement covers
their union, and a record silent about a nullable column writes `NULL`. A
*required* column missing is still refused, with the field named rather than the
constraint.

## Migrations

```bash
aqrp db migrate --dry-run   # what would be applied
aqrp db migrate             # apply it
aqrp db history             # what has been applied
```

Migrations are numbered from 1, applied in order, and the whole run is one
transaction — a failure halfway leaves the database at the version it started
from.

Each is recorded with a **checksum** of its statements. On every later start-up
the recorded checksum is compared against the code; a mismatch means a migration
was edited after being applied somewhere, which is the commonest way a team's
databases silently diverge. `aqrp doctor` reports it as a failure.

A database **newer** than the code understands is refused rather than opened.
Old code writing to a migrated schema is how silent corruption starts.

**Migrations do not run at start-up.** Bringing a schema forward is a deliberate
act with a report attached; running it during container wiring would mean a
`--help` invocation could migrate a production database.

### Adding one

Append to `MIGRATIONS` in `aqrp/database/migrations.py` and bump
`SCHEMA_VERSION` in `aqrp/database/schema.py`. **Never edit a released
migration** — the checksum exists to catch exactly that.

## Maintenance

```bash
aqrp db status     # health, schema version, row counts
aqrp db check      # integrity: driver-level, tables present, invariants
aqrp db backup <path>
aqrp db vacuum     # reclaim space; rewrites the whole file
```

**Backups use SQLite's online backup API**, not a file copy. Copying a SQLite
file while a connection is open produces a file that looks fine and is corrupt:
the WAL holds committed pages the main file has not received.

**Restore refuses a live database.** The engine must be stopped first, the
backup is verified before anything is touched, and the file being replaced is
moved aside with a `.superseded-<timestamp>` suffix rather than deleted — a
restore is performed under pressure and occasionally from the wrong snapshot.

`integrity_check` never raises for a *finding*. A corrupt database is exactly
when a diagnostic must still produce output, so an unreadable table is recorded
as a problem and the sweep continues.

## Concurrency

* **One connection per unit of work.** Every repository inside a unit shares it.
* **Pooled, not thread-affine.** Threads borrow and return; a connection
  returned mid-transaction is rolled back first.
* **WAL mode**, so readers never block the writer.
* **Retry at the transaction boundary**, never per statement: a deadlock aborts
  the whole transaction, so replaying one statement would apply it against a
  transaction that no longer exists. Use `transactional()` for work that should
  survive contention.
* **Nesting is thread-local.** An `atomic` inside another on the same thread
  becomes a savepoint. An independent transaction requires an independent
  thread.

`Database.statistics` counts checkouts, waits, statements, rows, retries and
errors. A rising `checkout_waits` means `pool_size` is below the concurrency the
workload actually has.

## Logging

The database logs to its own channel (`aqrp.database.*`), routed to
`database.jsonl`. Disabled by default: at `TRACE` — where each statement is
recorded — it out-volumes the rest of the platform combined, and it is only read
while diagnosing a database problem. Enable it with
`logging.database_file.enabled: true`, or per run with `database.echo_sql: true`.

## Extending

**A new repository** — declare the table in `schema.py`, add a `Repository`
subclass declaring `table` and `identifier`, implement `describe()`, register it
in `repositories/registry.py`, and add a migration. Roughly forty lines.

**A new backend** — subclass `Dialect`, implement `connect`,
`configure_connection` and `column_type`, and register it in `dialect_for`. One
file.

## Related

* [ADR-0008](adr/0008-hand-rolled-persistence-with-a-json-payload-column.md) —
  why no ORM, why the payload column, why no foreign keys.
* [ARCHITECTURE.md](ARCHITECTURE.md) — where `database` and `ports` sit.
* [LOGGING.md](LOGGING.md) — the database channel.
