# ADR-0041 — Measurement observes, and does not steer

* **Status.** Accepted
* **Date.** 2026-08-25
* **Supersedes.** Nothing.
* **Amends.** The planned roadmap tail. What were Modules 030 (Monitoring &
  Telemetry) and 031 (Benchmarking Suite) are delivered together as **Module 029
  — Monitoring & Benchmarking**; REST API & Dashboard Backend moves from 029 to
  030; a new Module 031, Telemetry Export & Alerting, carries the deferred export
  half; and Modules 032–034 keep their numbers with one dependency correction. No
  completed module moved, and nothing planned was dropped.

## Context

A Module 029 contract was supplied on 2026-08-25, headed "Monitoring &
Benchmarking". In this platform Module 029 was *REST API & Dashboard Backend*,
monitoring was 030 and benchmarking was 031.

This is the third time a supplied contract has not matched the platform's
numbering, and it is the first time the resolution is different. The previous two
— [ADR-0037](0037-the-memory-engine-vocabulary-is-extended-not-replaced.md) and
[ADR-0039](0039-the-knowledge-base-gains-a-claim-model.md) — described work
already **complete** under another number, and were resolved by extending the
completed module in place. This one describes work that is **planned**, under two
numbers, neither of which is 029.

### The contract test decides it

`tests/architecture/test_contract.py` asserts that completed modules form a
contiguous prefix from 1:

```python
complete = sorted(m.number for m in contract.modules if m.status == "complete")
assert complete == list(range(1, len(complete) + 1))
```

The comment on it says why: *a gap means a module was declared complete while
something it depends on is not.*

So delivering monitoring and benchmarking as 030 and 031, leaving 029 planned, is
not available — the suite would fail, correctly. The work either **is** Module
029 or it does not ship. Given the contract asked for it as Module 029, it is
Module 029.

### What that costs, and what it does not

Renumbering the *planned* tail is established practice here:
[ADR-0026](0026-data-validation-is-module-018.md) renumbered 019–035 when data
validation was inserted at 018. No completed module has ever been renumbered and
none is renumbered now. The three planned modules that move — REST API, MT5, SDK
— have no code, no packages beyond reservations, and no documents that cite them
by number outside the roadmap.

### The half of the old Module 030 that is not being built

The planned Monitoring & Telemetry entry named four things: `MetricsExporter`
(Prometheus, OpenTelemetry), `HealthEndpoint`, `AlertRule` and `ProgressReporter`.
The supplied contract asks for something narrower and different: *monitoring must
observe supplied system state*, with snapshots, series, events and health
records.

Those are two jobs. The record-and-aggregate half needs nothing but the kernel;
the export half needs an HTTP surface, a collector protocol, and a deployment to
ship to — all of which is why the old entry declared a dependency on the REST API
module.

Folding the export half into this module would have meant claiming exporters that
do not exist. Dropping it would have lost a planned capability silently. So it
survives as **Module 031 — Telemetry Export & Alerting**, `depends_on: [29, 30]`,
which is where it always belonged.

## Decision

**Module 029 is Monitoring & Benchmarking, owning `monitoring` and
`benchmarking`. It observes and measures; it does not act, and it does not
choose.**

### 1. Two packages, two layers, and they cannot see each other

`monitoring` is in the **infrastructure** layer; `benchmarking` is in the
**application** layer. That was the platform's existing placement and it turns
out to be exactly right for this module, so it is kept.

The consequence is strong and worth stating: the two halves of Module 029 cannot
import each other, in either direction, and the layer rules enforce it without a
boundary having to say so. So each half carries its **own guard**. A shared guard
would have to reach across the layer boundary at runtime through `importlib` —
invisible to the static checker — which is exactly the quiet edge the contract
exists to prevent.

It also means the parallel vocabularies are not an oversight. `monitoring` has
`ObservationStatus` and `benchmarking` has `MeasurementStatus`; both are
three-or-four-state absence vocabularies in the lineage of Module 019's
`MetricStatus`, and neither can import the other. The honest cost of the boundary
is written twice.

### 2. Monitoring is forbidden to *act*, which is narrower than the platform's usual prohibition

Every boundary from ADR-0017 onward says *this layer does not decide*. This one
says something else: this layer does not **do anything**.

It never restarts, throttles, scales, drains, kills, alerts or pages. An observer
that intervenes has stopped observing — and worse, the intervention is attributed
to nobody. Something does have to restart a stalled worker; the point is that it
cannot be the thing whose only job is to report accurately on what happened.

It also **never polls**. A collector is handed values; it does not read a clock,
walk `/proc`, sample the GC or inspect the process table. This is deliberately
inconvenient. The reason is the contract's twelfth guarantee — *monitoring cannot
influence the behaviour being monitored* — and a poller running on a timer inside
the process it measures takes the GIL, allocates, and perturbs exactly the
timings somebody is trying to read. A collector that can only be handed values
cannot do that, and the perturbation moves to the caller, where it is visible.

And it never infers a health state from a metric. Turning "latency was 4 seconds"
into "degraded" needs a threshold; a threshold this package chose would be
applied to every component in every deployment forever with nobody's name on it.
`HealthState` members are things a component can **say about itself**, and
`check_health_is_reported_not_computed` fails if a member is added that only a
threshold could produce.

### 3. The one declared ordering in the module, and why it is allowed

`HealthState.attention_rank` orders `HEALTHY < UNKNOWN < DEGRADED < FAILING`, and
`worst_reported` uses it to pick which component an operator should look at first.

The platform forbids hidden orderings and orderings over research outputs. This
is neither: it is published on the enumeration where anybody can read it, it is
used by one function, no query sorts by it, and it orders *operational states*
rather than results, strategies or configurations. `worst_reported` returns one
of the reports it was handed, unchanged — there is no computed "overall health"
that could say `DEGRADED` when every component said `HEALTHY`.

`UNKNOWN` ranks **above** `HEALTHY` deliberately. A component that has not
reported is more interesting than one that reported success, because silence is
the shape most outages take in their first minute.

### 4. Benchmarking separates what was declared from what happened

This is the design that reconciles the contract's two identity requirements —
*identities are content-derived* and *the same workload and configuration produce
the same benchmark identity* — with the fact that a run's numbers differ on every
machine.

`BenchmarkSpecId` (`bs-`) covers the workload, the configuration, the metrics and
the declared size. Nothing measured. Two people benchmarking the same thing the
same way anywhere derive the same `bs-`, which is what makes a baseline store
keyable.

`BenchmarkRunId` (`br-`) covers the specification, the **measurements produced**,
and a **caller-declared** environment label. So two runs on two machines are two
runs — distinguished by their measured content, not by anything this package went
and read. Nothing calls `socket.gethostname`, reads `platform.machine()` or
touches an environment variable, and `started_at` reaches no digest. Re-running an
unchanged benchmark that produces identical measurements produces an identical
`br-`.

### 5. There is no single number anywhere

`BenchmarkMeasurement` has `samples` and a `summary`, and deliberately **no
`value` property**. A benchmark reporting "1.42 seconds" asserts something no
timer supports.

The distribution is Module 019's `summarise` — the only application import in the
package, confined to one file. It already handles the edges correctly: standard
deviation is `None` at one sample rather than zero, and everything is `None` at
none. Reimplementing that would have meant reimplementing the judgement in it, and
the contract says not to duplicate statistics primitives.

### 6. Tolerances are declared, and the guard says so out loud

`check_tolerance_is_declared` refuses a tolerance whose stated source contains
"tuned", "learned", "adaptive", "derived", "observed" or "auto".

It is a crude check guarding a large temptation. A suite that keeps failing on a
noisy machine is "fixed" in thirty seconds by computing the threshold from the
observed spread — and from that moment the suite can never fail, because every
slowdown widens the tolerance that would have caught the next one. The seventh
guarantee is *no automatic threshold tuning*, and this is it with teeth.

### 7. Four things stop a comparison, and each is reported rather than resolved

A missing measurement on either side is `INDETERMINATE`, **never**
`WITHIN_TOLERANCE`: "we could not tell" and "it was fine" are the two answers a
comparison must never confuse. Two different specifications are `INCOMPARABLE`. An
environment-dependent metric measured in two different declared environments is
`INCOMPARABLE` unless the caller explicitly allows it — comparing a laptop figure
against a CI figure and calling the difference a regression is the commonest way
benchmark numbers mislead. And a metric whose `RegressionDirection` is `NEITHER`
is `CHANGED`, because a larger workload is not a worse one.

`BenchmarkComparison.inconclusive_count` sits beside `regression_count` so that a
suite reporting zero regressions out of twenty comparisons, fifteen of which were
indeterminate, does not read as clean.

### 8. Baselines are recorded deliberately and never invented

`BaselineStore.get` returns `None`; `require` raises. There is no `get_or_create`,
no `ensure`, and no flag that turns one on — because a regression check against a
baseline taken from the run being checked passes every time, forever, silently.

`BenchmarkBaseline.from_run` requires a **reason**. Six months later, "why is the
baseline for this benchmark from a machine that was also running a build?" is a
question the record can answer.

Baselines are keyed on `(spec_id, environment, revision)`, and lookup does no
fallback: not to a different revision, not to an unlabelled environment, not to
the most recent.

### 9. Buffers refuse rather than evict

`InMemoryMonitorCollector` and `BenchmarkCache` both raise at capacity instead of
dropping the oldest entry. An eviction policy is a decision about which
measurements matter least, and the readings from the start of an incident are the
ones somebody will want.

## Consequences

**Good.** Both halves are pure data plus one execution path, so both round-trip
through canonical JSON and both are reproducible in the only sense that is
honest: the identities, the record shape and the explained absences reproduce,
and the numbers do not pretend to. Module 029 is also the first module to own
packages in two layers, and the layer split turned out to enforce the design
rather than complicate it.

**Bad, and accepted.** The monitoring collector is push-only, which means every
caller has to instrument its own code rather than switching on a profiler. That
is the cost of the no-perturbation guarantee and it is a real cost.

**Also accepted.** A workload's callable is not in its identity and cannot be —
hashing bytecode produces an identifier that moves with the Python version rather
than the work. So `BenchmarkWorkload.version` is a string a caller bumps, and a
workload whose body changed without its version moving keeps its identifier. This
is the module's most significant limitation and it is recorded in
`docs/MONITORING.md` rather than papered over.

**And accepted.** Parallel absence vocabularies in the two packages, for the layer
reason above.

## Limitations

* **Dedicated tests are deferred.** The module contract instructs a build-only
  phase. Build verification is not equivalent to behavioural proof.
* **Benchmark numbers are not reproducible and the module never claims they
  are.** Timer resolution, OS scheduling, CPU frequency scaling, other load,
  cache warmth, GC timing, ASLR and allocator state all move them.
  `docs/MONITORING.md` §9 lists them.
* **`tracemalloc` measures Python allocations, not resident set size**, and
  slows the workload it measures — which is why the tracing flag is inside the
  configuration identity.
* **No exporters, no HTTP health endpoint, no alert delivery.** Module 031.
* **Nothing verifies that benchmarking did not mutate the system it measured.**
  The runner does not, and cannot check that an arbitrary callable did not.
