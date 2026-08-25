# Monitoring & benchmarking

**Module 029 observes and measures; it does not act, and it does not choose.**

`aqrp.monitoring` records what a running system reported about itself.
`aqrp.benchmarking` measures workloads a caller declared. They are the two halves of
one module and they sit in two different layers, which is the first thing to
understand about them.

Neither restarts anything, alerts anybody, generates a workload, tunes a threshold,
ranks a run or picks a winner. Those refusals are the subject of
[ADR-0041](adr/0041-measurement-observes-and-does-not-steer.md) and are enforced by
`aqrp.monitoring.guard`, `aqrp.benchmarking.guard`, and the
`monitoring-observes-and-does-not-act` and `benchmarking-measures-and-does-not-choose`
boundaries in `architecture.yaml`.

---

## 1. The two halves cannot see each other

| Package | Layer | May import |
|---|---|---|
| `aqrp.monitoring` | **infrastructure** | `core`, `utils`, `observability`, `ports` |
| `aqrp.benchmarking` | **application** | `core`, `utils`, `observability`, `ports`, and `statistics` |

The layer rules already deny an application package to infrastructure and an
infrastructure package to application, so `monitoring` and `benchmarking` cannot
import each other **in either direction**. That was the platform's existing placement
for both packages and it turns out to be exactly right for this module.

Three consequences follow, and all three are deliberate:

* **Each half carries its own guard.** A shared one would have to reach across the
  layer boundary at runtime through `importlib` — invisible to the static checker,
  which is precisely the quiet edge the contract exists to prevent.
* **The absence vocabularies are parallel, not shared.** `ObservationStatus` in one,
  `MeasurementStatus` in the other, both descended from Module 019's `MetricStatus`.
  The honest cost of the boundary is written twice.
* **`benchmarking` imports exactly one application package**, `aqrp.statistics`, for
  `summarise`, confined to `aqrp/benchmarking/measurement.py` so the whole dependency
  is auditable by reading one file. That is the roadmap's own declared dependency on
  Module 019.

---

## 2. Monitoring: the prohibition is on *acting*, not on deciding

Every boundary from ADR-0017 onward says *this layer does not decide*. This one says
something else: this layer does not **do anything**.

It never restarts, throttles, scales, drains, kills, alerts or pages. An observer that
intervenes has stopped observing — and worse, the intervention is attributed to
nobody. Something does have to restart a stalled worker. The point is that it cannot
be the thing whose only job is to report accurately on what happened.

### It never polls

A collector is **handed** values:

```python
collector = InMemoryMonitorCollector(scope="worker-3")
collector.record(MonitorMetric(name="queue_depth", value=12.0, unit=MetricUnit.COUNT))
snapshot = collector.snapshot(label="post-run")
```

There is no timer, no background thread, no reading of `/proc`, no `psutil`, no GC
sampling, no process-table inspection. This is deliberately less convenient than
switching on a profiler, and the reason is the contract's twelfth guarantee —
*monitoring cannot influence the behaviour being monitored*. A poller running inside
the process it measures takes the GIL, allocates, and perturbs exactly the timings
somebody is trying to read. A collector that can only be handed values cannot do
that, and the perturbation moves to the caller, where it is visible.

### An unread counter stays unread

| Status | Means | Renders as |
|---|---|---|
| `OBSERVED` | a collector read a value | the number |
| `UNAVAILABLE` | it tried and could not — no such counter, no permission, a probe that failed | `unavailable (reason)` |
| `SKIPPED` | nobody asked for it | `skipped (reason)` |

The two absences stay apart because an operator chases one and ignores the other.
Both require a reason, and neither can carry a number:

```python
MonitorMetric(name="rss", status=ObservationStatus.UNAVAILABLE, reason="r", value=0.0)
# UnobservedValueError: a monitor metric carries a reading its status says it has not
```

This matters more here than anywhere else in the platform. A dashboard is read at
speed by somebody already worried, and a memory probe that failed and rendered as
`0 bytes` does not merely lose information — it actively reassures.

### Health is reported, never computed

`HealthState` has four members and every one is something a component can **say about
itself**: `UNKNOWN`, `HEALTHY`, `DEGRADED`, `FAILING`. Nothing reads a latency metric
and concludes "degraded", because that needs a threshold, and a threshold this package
chose would apply to every component in every deployment forever with nobody's name on
it.

`check_health_is_reported_not_computed()` fails if a member is added that only a
threshold could produce — `SLOW`, `ANOMALOUS`, `OVERLOADED`.

**`UNKNOWN` is not `HEALTHY`.** It ranks *above* healthy in `attention_rank`, because
silence is the shape most outages take in their first minute.

### The one ordering in the module

`worst_reported(reports)` returns the component an operator should look at first,
using `HealthState.attention_rank`.

The platform forbids hidden orderings and orderings over research outputs. This is
neither: it is published on the enumeration where anybody can read it, used by one
function, no query sorts by it, and it orders *operational states* rather than results
or configurations. It returns **one of the reports it was handed, unchanged** — there
is no computed "overall health" that could say `DEGRADED` when every component said
`HEALTHY`.

### Aggregation counts; it does not conclude

`MonitorAggregator` merges snapshots, counts by status and groups by name. It does not
average two gauges, resample a series, or compute a system score. Averaging two ratios
is not the ratio of the combined populations, and the layer holding the numerators is
the one that can do it correctly.

---

## 3. Benchmarking: declared before it runs

Everything about a benchmark is fixed in a `BenchmarkSpec` and fingerprinted before
anything executes — the workload, the repeat and warm-up counts, the metrics, the
size:

```python
spec = BenchmarkSpec(
    workload=BenchmarkWorkload(name="replay", run=work, size=100_000, size_unit="bars"),
    config=BenchmarkConfig(repeats=5, warmups=1, collect_memory=True),
    metrics=(BenchmarkMetric.ELAPSED_SECONDS, BenchmarkMetric.THROUGHPUT),
)
run = BenchmarkRunner().run(spec, context=BenchmarkContext(environment="ci-linux-x64"))
```

The runner executes **exactly** what the specification declares. It does not raise the
repeat count because the numbers looked noisy, add a warm-up because the first
repetition was slow, or drop a metric because collecting it was expensive. The failure
that prevents is the ordinary one: a run that came out badly, re-run with different
settings, reported without saying so. Those are two specifications with two
identifiers, and a baseline recorded under one refuses to compare against the other.

The warm-up count is **inside** the configuration identity, because a benchmark run
cold and one run warm are different benchmarks, and conflating them is how a cache
effect gets read as a speed-up.

### A failed workload produces a run

```python
failed = runner.run(broken_spec, context=context)
failed.failed  # True
failed.measurements[0]  # elapsed_seconds: failed (ValueError: deliberate)
```

Every requested metric is marked `FAILED` and the run is returned. A suite that
discarded its failures would show a green board for a broken system. `strict=True`
raises instead, for a caller who wants that.

---

## 4. Uncertainty is never presented as certainty

`BenchmarkMeasurement` holds the samples and a distribution over them, and has
deliberately **no `value` property**:

```python
measurement.samples  # (1.42, 1.51, 1.44)
measurement.summary.median  # 1.44
measurement.summary.standard_deviation
measurement.sample_count  # 3
```

A benchmark reporting "1.42 seconds" asserts something no timer can support. A caller
who wants one number takes `summary.median` and has written down which one they took.

The distribution is Module 019's `summarise`, not a reimplementation. It already does
the careful thing at the edges — standard deviation is `None` at one sample rather
than zero, and everything is `None` at none — and reimplementing that would have meant
reimplementing the judgement in it.

---

## 5. Identity: what was declared versus what happened

This is the design that reconciles *identities are content-derived* with *the same
workload and configuration produce the same identity*, given that a run's numbers
differ on every machine.

| Prefix | Names | Covers |
|---|---|---|
| `bs-` | BenchmarkSpec | workload, config, metrics, declared size — **nothing measured** |
| `bw-` | BenchmarkWorkload | name, declared version, declared parameters |
| `bg-` | BenchmarkConfig | repeats, warm-ups, collection flags |
| `bm-` | BenchmarkMeasurement | metric, status, sample fingerprint **in order**, unit |
| `br-` | BenchmarkRun | spec, **measurements**, declared environment, reproducibility |
| `bo-` | BenchmarkResult | label, runs in execution order |
| `bl-` | BenchmarkBaseline | spec, environment, revision, measurements |
| `bc-` | BenchmarkComparison | baseline, run, **declared tolerances** |
| `bp-` | BenchmarkReport | title, runs and comparisons in order |
| `qm-` | MonitorMetric | name, kind, unit, scope, status, reading |
| `qs-` | MonitorSeries | name, scope, points **in observation order** |
| `qe-` | MonitorEvent | name, severity, scope, message, detail |
| `qh-` | MonitorHealth | component, state, scope, detail |
| `qn-` | MonitoringSnapshot | scope, label, every record identifier in order |
| `qr-` | MonitorReport | title, snapshots in order |

**The environment is declared, never detected.** `"ci-linux-x64"`, `"bench-rig-2"` —
a string a caller picks and can reproduce. Nothing calls `socket.gethostname`, reads
`platform.machine()` or touches an environment variable. So two runs on two machines
are two runs, distinguished by their **measured content** plus a label the caller
chose.

**No clock reaches any digest.** `started_at`, `observed_at`, `taken_at` and
`recorded_at` are all metadata. Re-running an unchanged benchmark that produces
identical measurements produces an identical `br-`; two snapshots of identical
observed state produce an identical `qn-`, so a quiet night collapses to one
identifier repeated.

---

## 6. Baselines are recorded, never invented

```python
store.get(spec_id=spec.spec_id, environment="ci")  # None
store.require(spec_id=spec.spec_id, environment="ci")  # BaselineError
```

There is no `get_or_create`, no `ensure`, and no flag that turns one on. When a
baseline is missing the convenient thing is to adopt the current run — and a
regression check against a baseline taken from the run being checked passes every
time, forever, silently.

Recording one is an explicit act with a stated reason:

```python
store.record(BenchmarkBaseline.from_run(run, reason="first clean run after the rewrite"))
```

Six months later, "why is the baseline for this benchmark from a machine that was also
running a build?" is a question the record can answer.

Baselines are keyed on **`(spec_id, environment, revision)`**, and lookup does no
fallback — not to a different revision, not to an unlabelled environment, not to the
most recent.

---

## 7. Comparison: tolerances are declared, obstacles are reported

```python
comparison = BenchmarkComparator().compare(
    run=run,
    baseline=baseline,
    tolerances=ToleranceSet(default=0.05),
)
comparison.has_regression
comparison.inconclusive_count
```

**Nothing derives a tolerance.** `check_tolerance_is_declared` refuses a source
describing itself as tuned, learned, adaptive, derived, observed or auto. It guards a
large temptation: a suite that keeps failing on a noisy machine is "fixed" in thirty
seconds by computing the threshold from the observed spread, and from that moment the
suite can never fail, because every slowdown widens the tolerance that would have
caught the next one.

| Outcome | When |
|---|---|
| `WITHIN_TOLERANCE` | moved less than the declared tolerance |
| `REGRESSED` | moved in the metric's regression direction beyond it |
| `IMPROVED` | moved the other way beyond it |
| `CHANGED` | moved, on a metric whose direction is `NEITHER` |
| `INDETERMINATE` | a measurement is missing on one side, or the baseline is zero |
| `INCOMPARABLE` | different specifications, or different environments on an environment-dependent metric |

`INDETERMINATE` is **never** `WITHIN_TOLERANCE`: "we could not tell" and "it was fine"
are the two answers a comparison must never confuse. `inconclusive_count` sits beside
`regression_count` so a suite reporting zero regressions out of twenty comparisons,
fifteen of them indeterminate, does not read as clean.

Comparison is on the **median**, recorded on every record. No significance test is
run: doing it properly needs assumptions about the distribution of timings this layer
cannot make, and doing it improperly produces a p-value that looks authoritative.

`scaling_ratio` divides the cost ratio by the size ratio for **two** runs. It fits no
curve, names no complexity class and extrapolates to nothing — two points support a
ratio and nothing more.

---

## 8. What is measured

| Metric | Source | Environment-dependent |
|---|---|---|
| `ELAPSED_SECONDS` | `time.perf_counter` | yes |
| `CPU_SECONDS` | `time.process_time` | yes |
| `THROUGHPUT` | size ÷ elapsed, **declared** size only | yes |
| `LATENCY` | elapsed ÷ size | yes |
| `PEAK_MEMORY_BYTES` | `tracemalloc` high-water mark | yes |
| `ALLOCATED_BYTES` | `tracemalloc` retained | yes |
| `ALLOCATION_COUNT` | `tracemalloc` block count | yes |
| `CACHE_HITS` / `CACHE_MISSES` | the workload reports them | no |
| `CACHE_HIT_RATIO` | hits ÷ (hits + misses) | no |
| `WORKLOAD_SIZE` | declared | no |
| `RECORDS_PROCESSED` | the workload reports it | no |
| `SCALING_RATIO` | two runs the caller nominated | — |

Counters come from the workload because the only thing that can count a cache hit is
the thing with the cache. `RECORDS_PROCESSED` is kept separate from `WORKLOAD_SIZE`
deliberately: a run that processed fewer than it declared is the single most useful
thing a benchmark can tell you, and merging them would hide it.

---

## 9. Why benchmark numbers move — an honest list

Nothing in this module makes a timing reproducible, and it never claims to. What *is*
reproducible is the specification identity, the record shape, and the fact that every
absence is explained.

* **Timer resolution.** `perf_counter` is the best Python offers and is still
  platform-dependent. A workload finishing inside one tick measures zero, and
  throughput is then reported `UNAVAILABLE` rather than as infinity.
* **OS scheduling.** Other processes, interrupts, and the scheduler moving the thread
  between cores.
* **CPU frequency scaling and thermal throttling.** The same code is measurably slower
  on a warm laptop than a cold one, and turbo states make the first repetition of a
  burst the fastest.
* **Cache warmth.** CPU caches, the page cache, and any cache inside the workload.
  This is what `warmups` exists for, and why the warm-up count is in the identity.
* **Garbage collection.** A collection landing inside one repetition inflates it.
  Nothing here disables the GC, because a benchmark with the GC off is not measuring
  the program that will run.
* **`tracemalloc` overhead.** Tracing allocations **slows the workload it measures**.
  That is why memory collection is off by default and why the flag is inside the
  configuration identity: timings from a traced run and an untraced one are not
  comparable.
* **Address-space layout randomisation and allocator state.** Small, real, and outside
  anybody's control.
* **`tracemalloc` measures Python allocations, not resident set size.** It counts what
  Python allocated, not what the OS gave the process; the two differ by allocator
  arenas and by anything a C extension took.
* **Other load on the machine.** `BenchmarkContext.notes` exists for exactly this —
  "the CI box was also building the docs" is the sort of thing that explains an outlier
  six months later.

This is why the module reports distributions, marks environment-dependence on every
metric, and refuses to compare across environments unless told to.

---

## 10. The guards

Two, one per package, for the layer reason in §1.

| Function | Package | Checks |
|---|---|---|
| `check_observation_is_not_invented` | monitoring | every reading agrees with its status |
| `check_health_is_reported_not_computed` | monitoring | the health vocabulary has four reportable states |
| `verify_no_action_surface` | monitoring | no public name claims to act |
| `check_measurement_is_not_invented` | benchmarking | every measurement agrees with its status |
| `check_tolerance_is_declared` | benchmarking | no tolerance describes itself as derived |
| `check_metrics_declare_their_environment_sensitivity` | benchmarking | every metric declares unit, direction and sensitivity |
| `verify_no_selection_surface` | benchmarking | no public name claims to choose |

The first and fourth are wired into the constructors, so they are load-bearing rather
than decorative: every observation and every measurement in either package passes
through one.

### The twenty forbidden capabilities

**Monitoring (10):** restarting, throttling, scaling, draining or killing · alerting,
paging or notifying on a threshold this layer chose · inferring a health state from a
metric · averaging, smoothing, resampling or interpolating · forecasting or predicting
· ranking or scoring components · selecting a best or healthiest anything · reading the
hostname, pid or environment into an identity · polling the system under observation ·
substituting zero for a reading that could not be taken.

**Benchmarking (10):** generating, discovering or sweeping workloads · searching a
parameter space · tuning, adapting or learning a tolerance · ranking runs or
configurations · selecting a fastest, best or winning anything · fitting a complexity
class or extrapolating · substituting a missing baseline with the run being checked ·
presenting a single number as an exact measurement · generating a strategy or
parameter set · optimising anything.

---

## 11. Limitations

Recorded plainly, because a limitation nobody wrote down is one somebody discovers
under pressure.

**A workload's callable is not in its identity, and cannot be.** Hashing bytecode
produces an identifier that moves with the Python version rather than with the work,
so `BenchmarkWorkload.version` is a string a caller bumps. **A workload whose body
changed without its version moving keeps its identifier**, and a baseline recorded
against the old body will compare cleanly against the new one. This is the module's
most significant limitation.

**Benchmark numbers are not reproducible.** §9 lists why. The module reports
distributions rather than numbers precisely because of this.

**Nothing verifies that benchmarking did not mutate the system it measured.** The
runner does not, and it cannot check that an arbitrary callable did not. The guarantee
is that the *harness* does not; the workload is the caller's code.

**Monitoring is push-only**, so every caller instruments its own code. That is the
cost of the no-perturbation guarantee and it is a real one.

**A serialised workload has no callable.** `BenchmarkSpec.from_dict` attaches a
placeholder that raises if called; a caller re-attaches one through the `run=`
argument or a `BenchmarkRegistry`. A specification read from a document is
*describable*, not runnable.

**No exporters, no HTTP health endpoint, no alert delivery.** Those are Module 031
(Telemetry Export & Alerting), which is downstream of the REST API module. Module 029
deliberately built the record-and-aggregate half only.

**No persistence.** Snapshots, runs and baselines are values; storing one is the
caller's, through `aqrp.ports.storage`. `InMemoryBaselineStore` is a reference
implementation, and `BaselineStore` is a Protocol so a real store can be added without
a caller changing.

**Buffers refuse rather than evict.** `InMemoryMonitorCollector` and `BenchmarkCache`
both raise at capacity. An eviction policy is a decision about which measurements
matter least, and the readings from the start of an incident are the ones somebody will
want. A caller must snapshot and reset.

**`ALLOCATION_COUNT` is heavily affected by the tracing that produces it**, and counts
traced blocks rather than allocator calls.

**Parallel absence vocabularies** in the two packages, for the layer reason in §1.

**Dedicated tests are deferred.** Module 029 shipped as a build-only phase. What was
run instead is recorded in [BUILD_LEDGER.md](BUILD_LEDGER.md) — the doctest suite, a
156-assertion manual smoke check, the architecture gate, `mypy --strict`, both guards
and the full existing suite. **Build verification is not equivalent to full behavioural
proof.**

---

## 12. Related

* [ADR-0041 — Measurement observes, and does not steer](adr/0041-measurement-observes-and-does-not-steer.md)
* [ADR-0026 — Data validation is Module 018](adr/0026-data-validation-is-module-018.md) — the precedent for renumbering the planned tail
* [ADR-0027 — Performance statistics measure and do not rank](adr/0027-performance-statistics-measure-and-do-not-rank.md) — where the absence vocabulary comes from
* [ADR-0040 — A report presents, and does not judge](adr/0040-a-report-presents-and-does-not-judge.md)
* [STATISTICS.md](STATISTICS.md) — the `summarise` this module reuses
* [REPORTING.md](REPORTING.md) — the layer that renders, and the same absence discipline
* [ROADMAP.md](ROADMAP.md) — Module 029's dependencies, deliverables and completion criteria
