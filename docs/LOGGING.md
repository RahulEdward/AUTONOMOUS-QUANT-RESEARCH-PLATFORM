# Logging

A research platform that cannot explain what it did is a platform whose results
cannot be trusted. Logging is therefore a designed subsystem, not `print`
statements that survived review.

---

## 1. Design in one paragraph

Logging is configured exactly once, by `configure_logging`, from validated
configuration. Loggers are obtained exactly one way, through `get_logger`.
Identifiers describing *where in a run* a record was produced ride on context
variables rather than on function signatures. Records with different readers are
separated into channels at the source rather than by grepping afterwards.

---

## 2. Channels

Six, because their contents have different readers, retention and formats.

| Channel | Logger prefix | Sink | What belongs there |
|---|---|---|---|
| application | `aqrp.<package>` | `aqrp.jsonl` | Ordinary operation: what the software is doing |
| research | `aqrp.research.*` | `research.jsonl` | The *narrative* of a study: hypotheses, decisions, rejections |
| experiment | `aqrp.experiment.*` | `experiments.jsonl` | Lifecycle records joined to results by run id |
| performance | `aqrp.performance.*` | `performance.jsonl` | Timing and throughput samples |
| audit | `aqrp.audit.*` | `audit.jsonl` | Consequential actions: config applied, plugin loaded, artefact published |
| database | `aqrp.database.*` | `database.jsonl` | Statements, transactions, migrations, pool events |

Plus an **error sink** (`errors.jsonl`) receiving `ERROR` and above from every
channel, so an incident review starts from one short file.

```python
from aqrp.observability import get_logger, get_research_logger

logger = get_logger(__name__)  # application
research = get_research_logger("momentum")  # research channel
```

Routing uses a filter on the sink rather than `propagate = False` on the logger,
because turning off propagation would also rob the record of the error sink,
which must see everything.

The console excludes the performance and database channels: one line per
measured block or per statement would bury the research narrative the console
exists to show.

The **database channel is disabled by default**. At `TRACE`, where each
statement is recorded, it out-volumes the rest of the platform combined, and it
is only read while diagnosing a database problem. Mixed into the application log
it would push everything else out of every rotation window. Production enables
it at `INFO`: when a shared store misbehaves at 03:00, the statements are the
evidence, and they cannot be collected after the fact.

### What belongs on the research channel

The research log is written to be read back after the run, so its records should
be statements about the research, not about the software:

```python
research.info(
    "candidate rejected by walk-forward gate",
    extra={"strategy": "momentum_v3", "folds_passed": 2, "folds_required": 4},
)
```

Not `"entering _evaluate_candidate"`. That is a `DEBUG` record on the
application channel.

---

## 3. Formats

**JSON Lines** is the default for every file sink. Its reader is a query — `jq`,
a log shipper, or the platform's own analysis of a completed run. The value of a
research log is realised weeks later when someone asks "which candidates were
rejected and why?", and that is answered by filtering fields, not by reading
prose.

```json
{"timestamp":"2026-08-03T14:15:30.482Z","level":"INFO","logger":"aqrp.research.momentum",
 "message":"candidate rejected","context":{"run_id":"run-20260803t141530z-9f2c41ab"},
 "data":{"strategy":"momentum_v3","folds_passed":2}}
```

Field order is fixed and most-filtered fields come first, so a truncated line is
still useful and files diff cleanly. A record is always one line — a multi-line
record breaks every line-oriented consumer, so tracebacks are carried as a
single escaped field.

**Human** format is for a person watching a terminal. It is deliberately lossy,
because a line that wraps is a line that does not get read.

```
14:15:30.482 INFO     research.momentum   candidate rejected  strategy='momentum_v3'
```

Production sets the console to JSON as well: in a container, stdout is collected
by a log shipper, and a human-formatted line has to be re-parsed to be queryable.

---

## 4. Context

A record saying "fold complete" is worthless unless it also says *which run*,
*which experiment*, *which fold*. Threading those through every signature is
intolerable; passing them at every call site guarantees they are forgotten.

```python
from aqrp.observability import bind_context

with bind_context(experiment_id=exp_id, fold=3):
    logger.info("fold complete")  # carries run_id, experiment_id and fold
```

`contextvars` is used rather than thread-local storage because it also
propagates into `asyncio` tasks and is *copied* rather than shared when a task
is spawned — so a nested scope cannot leak its bindings back into its parent.

The composition root binds `run_id`, `profile` and `instance` once at start-up,
so every record a process emits identifies the run it belongs to.

**`bind_context`** for values that follow the call stack. **`BoundLogger`** for
values belonging to the object doing the logging:

```python
logger = BoundLogger(get_logger(__name__), {"strategy": "momentum"})
logger.bind(symbol="EURUSD").info("signal generated")
```

---

## 5. Levels

| Level | Means | Example |
|---|---|---|
| `TRACE` | Per-bar, per-trial, per-statement detail | "evaluated candidate", "SELECT … FROM trades" |
| `DEBUG` | For a developer diagnosing this code | "cache miss for feature set X" |
| `INFO` | A fact an operator wants in the record | "configuration resolved", "plugin loaded" |
| `WARNING` | Degraded but continuing | "falling back to serial execution" |
| `ERROR` | An operation failed | "dataset partition failed its checksum" |
| `CRITICAL` | The platform cannot continue | "workspace is not writable" |

`INFO` is the default because `DEBUG` volume in production costs disk and buries
what an incident review needs.

### TRACE

The standard library stops at `DEBUG`. `TRACE` (numeric **5**) exists because
there is a real category of output that is too voluminous for `DEBUG` and still
worth capturing occasionally: per-bar decisions, per-trial parameter sets,
per-statement SQL. Emitting those at `DEBUG` makes `DEBUG` unusable for
everything else; omitting them makes a subtle bug undiagnosable.

It is a free function rather than a method patched onto `logging.Logger`.
Monkey-patching the standard library's class would affect every logger in the
process, including those belonging to packages that never asked for the level.

```python
from aqrp.observability.logging import trace

trace(logger, "evaluated candidate", extra={"trial": 412, "objective": 1.83})
```

`BoundLogger` has a `.trace()` method, since an adapter cannot be reached by a
free function.

### Per-logger levels

One noisy component can be quietened, or one raised to `TRACE` while a bug is
reproduced, without changing the level for everything else:

```yaml
logging:
  logger_levels:
    aqrp.optimization.engine: TRACE
    aqrp.data.vendor: WARNING
```

`LoggerManager` applies these and **remembers what they were**, so
`shutdown_logging` puts them back. `logging` itself has no undo; without one, a
test that raises a level leaks it into every test that follows.

---

## 6. Rules

1. **Structured data goes in `extra=`**, never interpolated into the message.
   The message says what happened; `extra` says with what.
   ```python
   logger.info("bars loaded", extra={"symbol": "EURUSD", "count": 5000})
   ```
2. **Never log a secret.** Secrets are `SecretStr` and mask themselves, which
   covers the two paths by which they actually leak: an error context and a
   debug dump.
3. **Obtain loggers through `get_logger`.** A logger created with a bare
   `logging.getLogger` outside the namespace silently bypasses the channel
   model, the level policy and the propagation rule.
4. **Log an exception with `exc_info`**, not by formatting it into the message.
   A `PlatformError` then reaches the sink with its structured context intact.
5. **Do not log in a hot loop.** Use `SamplingFilter`, or aggregate into a
   metric and log the summary.
6. **Configure once.** Only `configure_logging` touches handlers or levels.
   Logging is global mutable state, and distributed ownership of global mutable
   state produces duplicated records, missing records, and records that vanish
   when import order changes.
7. **Instrument a unit of work with middleware**, not with four hand-written
   log calls. Copies of the same boilerplate drift apart in field names, and
   nothing catches it.

---

## 7. Rotation, compression and retention

Every file sink shares one rotation policy.

| Setting | Default | Production |
|---|---|---|
| `when` | `size` | `daily` |
| `max_bytes` | 64 MiB | 256 MiB |
| `backup_count` | 10 | 30 |
| `compress` | off | on |
| `retention_days` | 0 (disabled) | 90 |

**Size or daily.** Size suits a workstation, where a sweep can produce a week of
volume in an hour. Daily suits a deployment whose logs are shipped and queried
by date — a size boundary makes "everything from Tuesday" unanswerable.

Daily rotation rolls at **midnight UTC**, deliberately. Local-time boundaries
move twice a year and cannot be merged across hosts in different zones. Every
timestamp in the platform is UTC; the file boundaries follow.

**Compression** runs on a short-lived background thread, so the rotating write
does not pay for it — a 256 MiB production log takes seconds to gzip, and doing
that inline would stall whichever thread happened to trigger the roll. JSON
Lines compresses roughly ten to one, so it is close to free retention at the
cost of one decompression before `grep`. Off by default so the obvious tool
still works.

**Retention** deletes rolled files past `retention_days`. `0` disables it,
leaving `backup_count` as the only bound — correct for size rotation,
insufficient for daily rotation on a long-running host.

Handlers are created with `delay=True`, so a file is not created until something
is actually logged.

---

## 7a. Asynchronous delivery

`logging.asynchronous: true` puts the file sinks behind one background drain
thread. The producing thread pays a bounded-queue put and returns; all
formatting and I/O — including the multi-millisecond stall of a rollover —
happens on the drain thread.

Only the *file* sinks are queued. The console is what an operator watches to
decide whether to interrupt a run, and buffering it would make it lag the thing
it describes.

The queue is **bounded** (`queue_size`, default 8192). When it fills, records
are dropped and counted rather than blocking the producer: a research run must
not stall because a disk is slow. An unbounded queue would convert a logging
backlog into unbounded memory growth, turning a noisy run into an
out-of-memory kill.

Drops are visible:

```bash
aqrp doctor    # the logging check reports the queue and any drops
```

A non-zero drop count means output was lost. Raise `queue_size`, or lower the
level of whatever is producing the volume.

Off by default: a queued record can be lost on a hard kill, and a lost record
during development costs more than a microsecond of latency saves. Production
turns it on.

---

## 7b. Crash reports

`logging.crash_reports` (on by default) installs two hooks:

* `sys.excepthook` — uncaught exceptions on the main thread;
* `threading.excepthook` — worker threads, which the first never sees. A sweep's
  workers dying silently while the main thread waits forever is a real failure
  mode that otherwise leaves no trace at all.

Each writes a JSON file to `var/logs/crashes/` containing the ambient log
context (run id, experiment, profile), the exception and its cause, a bounded
traceback, and resource state at the moment of failure. That is what an operator
needs and what the terminal no longer has once the process is gone.

Both hooks **chain** to whatever was installed before them, so a host
application's own reporter still runs. `KeyboardInterrupt` is passed through
untouched — an operator pressing Ctrl-C has not experienced a crash, and
reporting it would train everyone to ignore the reports.

Reports are capped at 50; a crash-looping process cannot fill the disk.

---

## 7c. Middleware

A wrapper that makes a unit of work observable without the work containing any
logging code:

```python
from aqrp.observability.logging import LoggingMiddleware

middleware = LoggingMiddleware(logger, slow_threshold_ms=5000)

with middleware.operation("load_bars", symbol="EURUSD"):
    bars = loader.load(...)
```

Four records, with one spelling of every field:

* **started**, at `DEBUG` — noise most of the time, and the only evidence of
  *where* when a run hangs with no matching "finished";
* **completed**, at `INFO`, carrying `duration_ms`;
* **failed**, at `ERROR`, with the exception attached and the duration up to the
  failure — a failure's timing is as diagnostic as a success's;
* the exception **re-raised unchanged**. Middleware that swallows what it
  observed is a bug generator.

A successful operation exceeding `slow_threshold_ms` is promoted to `WARNING`. A
slow success is the failure mode nobody has an alert for; it is how a nightly
sweep quietly becomes a weekly one.

`@middleware.wrap()` is the decorator form and preserves the signature.
`log_calls()` is the cheap version for hot paths: one record, no context
binding, `TRACE` by default, and a single comparison when disabled.

---

## 7d. Resource sampling

With `logging.capture_resources: true`, middleware records attach CPU time, CPU
utilisation, thread count and — where the platform can measure it — memory.

"Why did this run take nine hours?" is usually answered by resource pressure
rather than by any single slow function.

| Measurement | Availability |
|---|---|
| CPU time, thread and process id | Everywhere |
| Peak resident memory | Unix only (`resource.getrusage`) |
| Traced Python memory | Everywhere, but only while `tracemalloc` is on |

Fields the platform cannot measure are **omitted**, not sent as zero. A
fabricated zero reads as "this run used no memory", which is worse than an
honest absence. `aqrp doctor` reports which are available, so a missing field is
explained rather than assumed broken.

No new dependency: cross-platform resident-set measurement needs `psutil`, and a
research platform that pulls in a native extension to decorate a log line has
made a bad trade.

---

## 8. Metrics and timing

Logging answers "what happened"; metrics answer "how much, how often, how long".

```python
from aqrp.observability import measure

with measure("data.load_bars", metrics=metrics, symbol="EURUSD") as watch:
    bars = repository.load(...)
    watch.lap("read")
    watch.lap("validate")
```

Each measurement records a histogram observation *and* emits a record on the
performance channel, so the same measurement serves live monitoring and
after-the-fact analysis. Operations exceeding `telemetry.slow_operation_seconds`
are promoted to `WARNING` — that promotion is what makes a slow path announce
itself instead of waiting to be found.

Timing uses `time.perf_counter`, which is monotonic; the wall clock can step
backwards during an NTP adjustment and produce negative durations.

---

## 9. Configuration

See [`CONFIGURATION.md`](CONFIGURATION.md) for the full model. Common changes:

```bash
aqrp --set logging.level=DEBUG doctor
```

```bash
AQRP_LOGGING__CONSOLE__FORMAT=json aqrp doctor
```

```yaml
logging:
  level: INFO
  console:
    level: WARNING
    format: json
  research_file:
    enabled: true
    filename: research.jsonl
  database_file:
    enabled: true          # only while diagnosing the store
  rotation:
    when: daily
    compress: true
    retention_days: 90
  asynchronous: true       # file sinks behind a background thread
  queue_size: 32768
  capture_resources: true  # CPU and memory on middleware records
  crash_reports: true
  logger_levels:
    aqrp.optimization.engine: TRACE
```

To see what is actually configured:

```bash
aqrp doctor          # includes a "logging" check listing every active sink
```
