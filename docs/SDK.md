# The public SDK

Module 031. Owns `aqrp.sdk`. Layer 10, interfaces.

> **Module 031 exposes the platform; it does not become one.**

Everything below follows from that sentence. If you read one other section, read
[§14, Known limitations](#14-known-limitations) — it is the honest list of what
this layer does not cover and what has not been verified.

---

## 1. Installation and use

The SDK ships inside the platform distribution; there is nothing extra to
install.

```bash
python -m pip install -e ".[dev]"        # development
python -m pip install -e ".[dev,mt5]"    # …plus a MetaTrader 5 terminal (Windows)
```

```python
from aqrp.sdk import AQRPClient, Capability

client = AQRPClient.for_profile("development", actor="research-notebook")
client.versions.api  # '1.0' — the number you pin against
client.has(Capability.OPTIMIZATION)  # True
```

**Pin the API version, not the SDK version.** See [§12](#12-versioning).

---

## 2. What this is, and what it is not

**It is** a curated, typed, documented surface over Modules 001–030: one client,
sessions, sixteen services, one error hierarchy, deterministic serialisation,
capability discovery and an API version to pin against.

**It is not** a second implementation. Every service method does four things —
check a capability, derive a request identity, **call into exactly one module
from 001–030**, wrap the answer with provenance. The third step is the product.

**It is not** a mirror of the platform's API. Modules 001–030 export roughly
1,400 public names; re-exporting them would make the SDK a second copy of the
platform's surface with none of the stability a curated surface is for, and every
internal rename would become an SDK release. See
[§14.2](#142-the-sdk-curates-it-does-not-mirror).

**It computes nothing.** No statistic, no ranking, no selection, no sizing, no
stop, no profitability verdict, no ML, no embedding, no semantic search. See
[§13](#13-security-and-architecture-boundaries).

---

## 3. Client lifecycle

Three objects, three lifetimes.

```
AQRPClient          built once, holds no connection, hands out sessions
    └── Session     opened, used, closed — one wired platform instance
            └── Service ×16   stateless facades over Modules 001–030
```

```python
from aqrp.sdk import AQRPClient, ClientConfig, AQRPConfig, SessionConfig

client = AQRPClient(ClientConfig(platform=AQRPConfig(profile="development")))

with client.session() as session:
    metrics = session.statistics.available_metrics()
    print(metrics.value, metrics.provenance.source_module)
```

**The client is a factory, not a connection.** Constructing one opens nothing and
starts nothing. An object that connected in its constructor could not be built in
a module scope, in a test, or on a machine where the thing it connects to is
absent.

**There is no default session and no global client.** `client.session()` returns
a *new, unopened* session every time. A platform instance owns a configuration, a
seed scope, a database pool and a plugin set; two parts of an application sharing
one without saying so would find their runs sharing a seed and their artefacts
sharing a run identity.

**Closed is terminal.** A closed session is not reopened — reopening would let a
run identity outlive the run it identified. Construct a new one.

**Reaching past the SDK is legitimate and visible.** `session.application` returns
the wired `aqrp.bootstrap.Application`. An integrator who needs something the SDK
does not curate should reach the platform directly rather than have the SDK grow
a method for every internal — and reaching it through a named property makes that
dependency visible in their code.

---

## 4. Configuration

Four records, answering four questions at four moments.

| Record | Question | Notes |
|---|---|---|
| `AQRPConfig` | Which platform? | Profile, root, overrides, `setup_logging`. A pass-through to Module 003; holds no settings of its own. |
| `ClientConfig` | What may this client do? | API version, capability grant, actor. |
| `SessionConfig` | How should one session behave? | `start_components`, default `RequestContext`. |
| `ConnectionConfig` | How is an external system reached? | MetaTrader today. **Credential-free.** |

```python
from aqrp.sdk import Capability, ClientConfig

# A deployment that must never reach a broker says so structurally.
read_only = ClientConfig(capabilities=(Capability.STATISTICS, Capability.REPORTING))
read_only.resolve_capabilities().names  # ('reporting', 'statistics')
```

Requesting a capability the deployment lacks is a **configuration error at
construction**, not a surprise at the first call. Omitting one the deployment has
is a deliberate restriction the SDK honours.

**Credentials are never held on a configuration object.** `ConnectionConfig` has
no password field. A credential is supplied at the moment of connecting, as
Module 030's `Secret`, which does not render in `repr`, does not appear in
`to_dict`, and is not an input to any digest.

---

## 5. Service discovery

```python
described = client.describe_services()
described["statistics"]["delegates_to"]  # ['aqrp.statistics']
described["reporting"]["delegates_to"]  # ['aqrp.reporting', 'aqrp.charting']
described["mt5"]["available"]  # True
```

Every service declares `DELEGATES_TO` — the `aqrp.*` modules it fronts. That
declaration is checked at construction, published here, and verified by
`aqrp.sdk.guard`. **The delegation map is inspectable at runtime** rather than
inferred from source.

| Service | Fronts | Module |
|---|---|---|
| `DatasetService` | `aqrp.datasets` | 017 |
| `ValidationService` | `aqrp.validation` | 018 |
| `BacktestService` | `aqrp.engine` | 013 |
| `ExecutionService` | `aqrp.execution` | 014 |
| `PortfolioService` | `aqrp.portfolio` | 015 |
| `StrategyService` | `aqrp.strategies` | 016 |
| `StatisticsService` | `aqrp.statistics` | 019 |
| `RobustnessService` | `aqrp.robustness` | 020 |
| `OptimizationService` | `aqrp.optimization` | 021 |
| `ResearchService` | `aqrp.research` | 023 |
| `KnowledgeService` | `aqrp.knowledge` | 025 |
| `MemoryService` | `aqrp.memory` | 026 |
| `AgentService` | `aqrp.agents` | 027 |
| `ReportingService` | `aqrp.reporting`, `aqrp.charting` | 028 |
| `MonitoringService` | `aqrp.monitoring`, `aqrp.benchmarking` | 029 |
| `MT5Service` | `aqrp.mt5` | 030 |

**Capability discovery is by import, not by probing.** Asking whether work is
possible by doing some of it would be slow at best and, for the trading services,
unsafe.

```python
caps = client.capabilities
caps.has(Capability.MT5)  # True — Module 030's records always work
caps.has(Capability.MT5_TERMINAL)  # only with the vendor wheel installed
caps.unavailable  # why each absence is absent — always stated
```

---

## 6. Datasets and validation

```python
report = session.datasets.build(spec, source)
dataset = report.value

verdict = session.validation.validate(dataset, config="strict")
verdict.value.status  # Module 018's own status
```

Neither service chooses anything. `DatasetService` builds exactly the
`DatasetSpec` it is handed — no feature selection, no timeframe search, no split
search, because Module 017's boundary forbids all three and an SDK that did them
would be routing around it. `ValidationService` reports findings; it does not
decide whether a finding matters and never repairs.

**A report of failures is a successful call.** The platform ran and answered.
Only a validator that could not run raises.

---

## 7. Backtesting, costs, portfolio and strategies

```python
result = session.backtest.run(request).value

stream = session.execution.order_stream(result, specs=trading_specs).value
recosted = session.execution.recost(stream, my_cost_model).value

decision = session.portfolio.evaluate(engine, proposed_order).value
```

**There is no `run_many`.** A method taking a list of requests would be a search
surface: it would make "try these forty and see" a single call with a single
record, which is exactly the shape Module 013's boundary exists to prevent. N
backtests are N calls, and the caller records what they tried.

**The cost model is the caller's.** `ExecutionService` never selects, defaults or
tunes one. A cost assumption chosen to flatter a result is the one form of
overfitting that leaves no trace in the equity curve. `order_stream` requires
`specs` for the same reason — a re-cost against terms the run did not use is a
re-cost of a different run, and the SDK will not substitute a plausible default.

**The portfolio engine is supplied, not constructed.** It owns a position ledger
and an audit trail; an SDK that built one per call would answer every question
against an empty book.

```python
session.strategies.list_strategies().value  # registered identifiers
session.strategies.create("ma_cross", universe=["EURUSD"], fast=10, slow=20)
```

`period = 20` means exactly twenty. The service does not vary, sweep or default a
parameter, and has no method that generates, mutates, ranks or selects a strategy.

---

## 8. Statistics, robustness and optimisation

```python
perf = session.statistics.analyze(source).value
checks = session.robustness.analyze(request, experiments).value
search = session.optimization.optimize(opt_request).value
```

**Statistics measures and does not rank.** No comparison, no ranking, no verdict.
Undefined and unavailable metrics stay distinguishable on the result.

**Robustness validates and does not search.** It applies the perturbations it was
asked for. There is no method that perturbs "until something breaks" — a stopping
rule of that shape is a search.

**Optimisation searches — and Module 021 records every candidate.** That is why
exposing it is delegation rather than a rule violation. What would violate rule 3
is a convenience that *looped*: three searches and the best of them is a search,
an unrecorded one, sitting above the layer built to record.

**There is deliberately no `best()` accessor.** The result carries Module 021's
own selection under its own policy. A second selection applied afterwards by a
layer with no trial count is exactly what the trial count exists to prevent.

---

## 9. Research, knowledge, memory and agents

```python
graph = session.research.validate(plan).value  # check before running
outcome = session.research.run(plan).value

session.knowledge.put(item)
session.memory.recall(query, reason="checking prior work on this symbol")

agent_session = session.agents.new_session(agent).value
cycle = session.agents.run_cycle(agent, agent_session).value  # exactly one
```

**Orchestration executes a plan and does not discover one.** No plan builder, no
stage generator, no retry — `attempt` is the caller's number, and this service
never increments one itself.

**Knowledge is stored and not concluded.** No method summarises what the base
holds, infers a claim across records, or reports a consensus.

**Memory remembers and does not decide.** `recall` returns Module 026's order.
There is no relevance ranking, no re-sorting, no summarisation — a
silently-ordered view of memory produces downstream reasoning that looks sound and
rests on a selection nobody recorded. `reason` is **required** here even though
Module 026 accepts an empty one: a retrieval with no stated purpose is one nobody
can audit.

**There is no loop.** `run_cycle` advances an agent once. There is no
`run_until`, no `run_to_completion`, no scheduler and no background driver — an
SDK that offered one would *be* the autonomous research runner, and Module 027's
charter exists precisely so the loop's bounds are somebody's stated decision.
Nothing here accepts a charter override, a budget extension or a validation
waiver.

---

## 10. Reporting and monitoring

```python
session.reporting.report_formats()  # ('json', 'markdown')
artifact = session.reporting.render_report(report, fmt="markdown").value
chart = session.reporting.render_chart(spec, fmt="svg").value

session.monitoring.record(metric)
snapshot = session.monitoring.snapshot(label="nightly").value
run = session.monitoring.run_benchmark(bench_spec).value
```

**An unknown format is refused, never silently defaulted.** A caller who asked for
HTML and received Markdown would not find out until somebody read it.

**A report presents and does not judge.** No metric computed at render time, no
interpolation, no summary written on an author's behalf. A chart with a gap in it
draws a gap.

**Monitoring observes and does not act.** No restart, no throttle, no page, no
ranking, no fastest, no workload generation, no threshold tuning. And nothing
polls — values are handed in, because a poller runs inside the process it measures
and perturbs exactly the timings somebody is reading.

The collector is held **on the service instance**. There is no module-level
collector, so two clients never share one.

---

## 11. MetaTrader 5

Twelve operations, all transport.

```python
from aqrp.mt5 import Secret
from aqrp.sdk import ConnectionConfig

status = session.mt5.connect(
    ConnectionConfig(
        label="live-eu", login=123456, server="Example-Demo", symbol_aliases={"EURUSD": "EURUSD.r"}
    ),
    password=Secret("…"),
    capabilities=broker_capabilities,  # your declaration; nothing is probed
    time_base=eet,  # how the broker's raw integers read
)

session.mt5.symbols("EURUSD")
session.mt5.historical_data(request)
session.mt5.account()
session.mt5.positions()
session.mt5.orders()
session.mt5.deals()
session.mt5.submit_trade(trade_request)  # exactly what you built
session.mt5.disconnect()
```

### What the SDK will never decide

> buy or sell · lot size · entry price · stop-loss · take-profit · which strategy
> · how much risk · what leverage · a martingale · a grid · when to trade

None is a parameter this service computes, defaults, adjusts or infers. Nothing
sizes, rounds to a volume step, clamps a stop to the broker's stops level, or
supplies a deviation you omitted. **A request whose action does not match the
method called is refused, not corrected** — silently rewriting a `close_trade`
into an open would create a position nobody asked for.

### Two capabilities

`MT5` means Module 030's record types work — always true. `MT5_TERMINAL` means
the vendor wheel is installed and a terminal can be reached. Only `connect()`
needs the second. Reporting one number for both would tell somebody their
integration works when it cannot connect.

### The connection

Held on the service instance, never on the process. No reconnection: a service
that has not connected refuses, and one whose connection closed refuses. That
mirrors Module 030's lifecycle exactly — weakening it here would defeat the
guarantee underneath.

For everything about broker behaviour, timestamps, partial fills and the honest
limits of idempotency, see [MT5.md](MT5.md).

---

## 12. Versioning

Three numbers. **Pin the second.**

| Number | Moves when | Pin? |
|---|---|---|
| `PLATFORM_VERSION` | Modules 001–030 change | no |
| `SDK_VERSION` | this adapter's code changes | rarely |
| `API_VERSION` | the **contract** changes | **yes** |

```python
from aqrp.sdk import check_compatibility

check_compatibility("1.0", minimum_sdk="1.0.0")  # raises SDKVersionError if not served
```

Within one major API version: no public name in `aqrp.sdk.__all__` is removed or
renamed; no public method loses a parameter or narrows an accepted type; no
declared exception type is replaced by an unrelated one; no documented guarantee
is withdrawn. Adding a name, adding an optional parameter, or widening an
accepted type are minor changes.

**Deprecation, not removal.** `@deprecated` records *when* and *what to use
instead*, attaches the note to the callable, and changes nothing else — no
warning, no behaviour change. Removal is only ever permitted in a later **major**
version, and `deprecated()` refuses a `removed_in` that is not one. There is no
mechanism in this package that removes a public name at all.

**Compatibility conflicts are documented, not resolved by breaking.** Two names
in the requested API already existed in the platform and are **re-exported rather
than redefined**: `Result` (with `Ok`/`Err`) comes from `aqrp.core.result`, which
half the platform already returns. Defining a second type of the same name is how
a caller ends up holding two incompatible `Result`s and finding out at a type
check months later.

---

## 13. Security and architecture boundaries

### The boundary is a different shape from every other one

Every other boundary in AQRP restricts *reach*. The SDK is in layer 10 and is
permitted everything beneath it — fronting those modules is its job. So the
boundary restricts two things and then checks a third.

**`sdk` may not import `interfaces`.** Both are layer 10 with `allow_intra_layer`,
so the import is permitted by layering and must never happen. The CLI is a
*consumer* of the same services, not a dependency of the SDK; an SDK that reached
into it would make every command-line change a breaking change for every external
integration.

**`sdk` may not import `extensions`, or any package owned by a module after 031.**

**And the SDK must not grow an implementation.** `aqrp.sdk.guard` checks this:

```python
from aqrp.sdk import verify_sdk_boundary

report = verify_sdk_boundary()  # raises SDKConfigurationError on any breach
```

| Check | Refuses |
|---|---|
| `verify_delegation` | a service that fronts nothing, an unimportable target, or a package outside Modules 001–030 — **including one named only as a string** |
| `verify_no_computation_surface` | importing `numpy`, `pandas`, `scipy`, `sklearn`, `torch`, `statistics`, `random`, `threading`, `asyncio`, `multiprocessing`, `concurrent.futures` |
| …the same scan | `while True`, `time.sleep`, `lru_cache`, `atexit`, any retry construct |
| `verify_no_global_state` | a module-level client, session, or mutable container |

The source scan reads **code lines only**. This package's docstrings discuss
retries and caches at length in order to explain why it has none, and a checker
that matched prose would make the documentation unwritable.

### Credentials

No credential is stored on any SDK object. `ConnectionConfig` has no password
field; a `Secret` is passed at connect time and never rendered, serialised or
hashed. Nothing in this package reads an environment variable for a credential.

### Identity and provenance

The SDK's `sk-` digest names the **request**. Artefact identities are read from
the producing module — `ds-`, `bt-`, `mb-`, `mr-`, `qn-` and the rest — and
carried forward verbatim. An artefact carrying no identity gets an **empty** one,
not a freshly minted digest: inventing one would create a second answer to "is
this the same artefact?", and the two would disagree.

No digest reads a clock, a process id, a hostname or a random token. Two
processes issuing the same call derive the same `sk-`.

### Errors

```python
try:
    session.datasets.build(spec, source)
except SDKError as exc:
    exc.code  # SDKErrorCode — the stable part; branch on this
    exc.origin["type"]  # the original platform exception type
    exc.cause  # the original exception itself, also chained
```

Eleven codes: `CONFIGURATION`, `CONNECTION`, `REQUEST`, `VALIDATION`,
`CAPABILITY`, `NOT_FOUND`, `EXECUTION`, `SERIALIZATION`, `TIMEOUT`, `VERSION`,
`UNKNOWN`. **Branch on the code, never on the message** — messages are written for
humans and are not part of the contract.

Translation loses nothing: every `SDKError` carries the original's type, module,
message and platform `context`, and the exception is chained so a traceback shows
both. **Failures never become successful responses**: a `Response` can only be
constructed from work that completed.

---

## 14. Known limitations

Recorded honestly.

### 14.1 Not verified end-to-end

**Module 031 shipped as a build-only phase**, as its contract instructs. It has no
dedicated unit, integration, adversarial, performance or coverage suites. What was
run is 186 smoke assertions across eleven groups, 39 doctests, `ruff`,
`mypy --strict` and the architecture contract — recorded in
[BUILD_LEDGER.md](BUILD_LEDGER.md).

**No service method has been exercised against a live platform run in this
build.** Delegation was verified structurally (every target declared, importable
and inside Modules 001–030) and one real delegated call was made end-to-end
(`StatisticsService.available_metrics`). The heavier paths — building a dataset,
running a backtest, driving an optimisation — were verified by signature
agreement with the modules they front, not by execution.

**Build verification is not equivalent to behavioural proof.**

### 14.2 The SDK curates; it does not mirror

Modules 001–030 export roughly 1,400 public names. The SDK exposes sixteen
services with two to six operations each — the **entry points**, not the whole
surface. Several things a caller may want are reachable only through the
underlying module or through `session.application`:

* Registering a custom strategy (use `StrategyService.registry` directly).
* Constructing specs, requests and configurations — those are the platform's own
  types and the SDK takes them as arguments rather than re-declaring them.
* Anything in `aqrp.experiments`, `aqrp.ml`, `aqrp.quality`, `aqrp.sessions`,
  `aqrp.resampling`, `aqrp.instruments`, `aqrp.features`, `aqrp.indicators`,
  `aqrp.data` and `aqrp.database`, which have **no service** in API 1.0.

That last one is a real gap, and it is deliberate rather than accidental: the
contract named sixteen services and those packages were not among them. They are
reachable directly, and adding a service later is a *minor* API change.

### 14.3 Pagination is in-memory

`Pagination` slices a sequence the platform has already produced. It holds no
cursor, opens no query and fetches nothing. For a store large enough that
materialising a listing is a problem, use the module's own query object — Module
025's `KnowledgeQuery` and Module 026's `MemoryQuery` both filter at the source.

### 14.4 Deadlines are carried, not enforced

`RequestContext.deadline_seconds` is passed to platform modules that accept a
deadline and recorded on the provenance either way. **There is no watchdog thread
and no cancellation.** A module that does not accept a deadline will not be
interrupted by one, and this is stated rather than hidden — a timer here would be
a background worker, which rule "no hidden background workers" forbids.

### 14.5 No async surface

Every service is synchronous, because every module beneath it is. An `async`
wrapper over synchronous work would either block an event loop or hide a thread
pool, and both are worse than a caller running the sync call in their own
executor. If a future module is genuinely asynchronous, an async interface for it
is a *minor* API change.

### 14.6 Provenance depends on the module publishing an identity

`Provenance.from_source` reads ten attribute names the completed modules use. A
module that publishes its identity under some other name will produce an **empty**
`source_identity`. That is the correct failure — an absent identity is recorded
as absent — but it means provenance completeness is a property of the module, not
a guarantee of the SDK.

### 14.7 Capability discovery does not prove a service will work

It establishes that a module **imports**. A module that imports but is
misconfigured — no database, no data directory — reports as available and fails at
the call. Proving otherwise would mean doing work in order to answer whether work
is possible.

### 14.8 Deliberately absent

No authentication, no authorisation, no rate limiting, no audit sink of its own,
no telemetry, no connection pooling, no caching, no retries, no background
workers, no persistence. Several belong to Module 032 (REST API) and Module 033
(Telemetry Export); the rest are things a public adapter should not have.

---

## 15. See also

* [ADR-0043](adr/0043-the-sdk-exposes-and-does-not-implement.md) — the boundary,
  the renumbering, and why the old Module 034 was split.
* [ARCHITECTURE.md](ARCHITECTURE.md) — layer 10 and the boundary table.
* [MT5.md](MT5.md) — Module 030 in full, including broker-specific behaviour.
* [BUILD_LEDGER.md](BUILD_LEDGER.md) — what was built and how it was verified.
* [ROADMAP.md](ROADMAP.md) — what Modules 032–037 will add.
