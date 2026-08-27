# ADR-0043 — The SDK exposes, and does not implement

* **Status.** Accepted
* **Date.** 2026-08-26
* **Supersedes.** Nothing.
* **Amends.** The planned roadmap tail, for the fifth time. **Module 031 — SDK &
  Public Platform Interface** is inserted; REST API & Dashboard Backend moves from
  031 to 032; Telemetry Export & Alerting from 032 to 033; MetaTrader 5 Expert
  Advisor Export from 033 to 034; Deployment from 035 to 036; the Columnar
  Time-Series Store from 036 to 037. The old Module 034, *Public SDK & Plugin
  Ecosystem*, is **split**: the SDK half becomes this module and takes `sdk`; the
  plugin half stays in the tail as **Module 035 — Plugin & Extension Ecosystem**
  and keeps `extensions`. No completed module moved, and nothing planned was
  dropped.

## Context

A Module 031 contract was supplied on 2026-08-26, headed "SDK & Public Platform
Interface". In this platform 031 was *REST API & Dashboard Backend*, and the SDK
was half of Module 034.

This is the fifth mismatch between a supplied contract and the platform's
numbering, and the third to be resolved by renumbering the planned tail —
[ADR-0041](0041-measurement-observes-and-does-not-steer.md) and
[ADR-0042](0042-the-connector-transports-and-does-not-decide.md) did the same
last month and yesterday. The reason is unchanged and mechanical:
`tests/architecture/test_contract.py` requires completed modules to form a
contiguous prefix, so work delivered now either **is** the next ordinal or it does
not ship.

### Splitting the old Module 034

*Public SDK & Plugin Ecosystem* owned `sdk` and `extensions`, and its completion
criteria named two unrelated things: "the SDK surface is versioned independently
and has a deprecation policy" and "an example third-party plugin is built and
loaded from outside the repository".

Those are two modules wearing one number. The SDK is a **contract**: a curated
surface, an API version, a deprecation policy, a compatibility check. The plugin
ecosystem is a **mechanism**: discovery, loading, isolation, an example living
outside the repository. Delivering the first says nothing about the second.

So the pair is separated, the SDK takes the ordinal the contract asked for, and
the ecosystem stays in the tail with a new dependency on 031 — because an
extension consumes the same public API a third-party plugin does, and now there
is one to consume.

## Decision

**Module 031 is the public interface to Modules 001–030, and nothing else.** It
owns `aqrp.sdk`, sits in the interfaces layer, and is governed by the
`the-sdk-exposes-and-does-not-implement` boundary in `architecture.yaml`.

The sentence the module is built around:

> **Module 031 exposes the platform; it does not become one.**

### The boundary is a different shape from every other one

Every prior boundary in this platform restricts *reach*: the engine may not
import the optimiser, the connector may not import the strategy framework. That
instrument does not work here. The SDK is in layer 10 and is *permitted*
everything beneath it, and it should be — fronting those modules is its entire
job.

So the boundary restricts two things instead.

**`sdk` may not import `interfaces`.** Both are layer 10, and the layer table
declares `allow_intra_layer`, so the import is permitted by layering and must
never happen. The CLI is a *consumer* of the same application services the SDK
fronts, not a dependency of it. An SDK that reached into the CLI would make every
command-line change a breaking change for every external integration — precisely
the failure a stable public surface exists to prevent.

**`sdk` may not import `extensions`.** `forbid_later_modules` denies it anyway
now that the ecosystem is Module 035, and it is named explicitly because the
direction matters: an extension consumes the public API, and a dependency
pointing the other way would give firm-specific code privileged standing inside
the contract.

### And the prohibition no checker can express

It is not "do not reach upward". It is **do not grow an implementation**.

An SDK is the most natural place in a platform for logic to accumulate, because
every convenience anybody asks for is one method away: *run these forty
configurations and give me the best*, *fetch the data and size the trade*, *retry
if the broker was busy*. Each is reasonable in isolation and each moves a decision
out of the layer built to record it.

So every service in this package does exactly four things — check a capability,
derive an `sk-` request identity, call into **one** module from 001–030, wrap the
answer with provenance — and the third is the product. There is one funnel,
`Service._delegate`, and a method that did arithmetic would not fit through it.

The package therefore computes nothing: no statistic, no ranking, no selection,
no sizing, no stop, no profitability verdict, no ML, no embedding, no semantic
search. It runs no search of its own. It drives no agent to completion, reruns no
plan, re-ranks no recall. It rewrites no request.

**On calling Module 021.** Rule 3 says the SDK must not perform parameter
searches. It does not forbid *exposing* the module whose job that is: Module 021
is the platform's only sanctioned search, sanctioned because it records every
candidate it evaluated including the discarded ones. `OptimizationService.optimize`
calls it once, with the caller's own specification. What would violate the rule is
a convenience that looped — three searches and the best of them is a search, an
unrecorded one, sitting above the layer built to record. There is deliberately no
`best()` accessor on the service either: the result carries Module 021's own
selection under its own policy, and a second selection applied afterwards by a
layer with no trial count is exactly the thing the trial count exists to prevent.

### Four checks, because promises are not enough

`aqrp.sdk.guard` verifies what the architecture checker cannot see.

1. **Delegation is declared and real.** Every service names `DELEGATES_TO`. The
   guard refuses one that names nothing, one whose target cannot be imported, and
   one naming a package outside Modules 001–030 — which catches a future module's
   package even when it appears only as a string and is never imported.
2. **Nothing computes.** The package's own source is read and refused if it
   imports `numpy`, `pandas`, `scipy`, `sklearn`, `torch`, `statistics`,
   `random`, `threading`, `asyncio`, `multiprocessing` or `concurrent.futures`.
   An adapter needs none of them. Needing one is the signal, long before anybody
   notices the numbers are the SDK's own.
3. **Nothing loops, waits, retries or caches.** The same scan refuses
   `while True`, `time.sleep`, `lru_cache`, `atexit` and any retry construct. The
   scan reads *code lines only* — this package's docstrings discuss retries and
   caches at length in order to explain why it has none, and a checker that
   matched prose would make the documentation unwritable.
4. **Nothing global.** Module scope is walked for a client, a session or a
   mutable container. A global client is the single worst thing this package
   could grow: two parts of one application would share a seed scope and a run
   identity without either having said so.

### Three design decisions worth recording

**The SDK does not mint identities for artefacts.** Modules 001–030 already
derive them — `ds-`, `bt-`, `mb-`, `mr-`, `qn-` and a dozen more.
`Provenance.from_source` *reads* the identity the producing module computed and
carries it forward verbatim; the SDK's own `sk-` digest names the **request** and
never the artefact. A second identity system would create two answers to "is this
the same artefact?", and the two would disagree.

**`Result` is re-exported, not redefined.** The requested API names `Result`, and
`aqrp.core.result` has had `Ok`/`Err` since the first commit with half the
platform returning them. Defining a second type of the same name is how a caller
ends up holding two incompatible `Result`s and finding out at a type check months
later. The same reasoning applies to `SDKError`, which is genuinely new because no
platform-wide stable error contract existed — and which carries the original
exception on `cause`, chained, so translation loses nothing.

**Three version numbers, not one.** The platform version moves when Modules
001–030 change; the SDK version moves when this adapter's code changes; the **API
version** moves only when the contract changes, and is the only one an
integration pins. An SDK release fixing a typo must not tell every consumer their
integration might break, and an API release removing a method must not be able to
hide inside a patch bump. `deprecated()` annotates and removes nothing — there is
no mechanism in this package that removes a public name at all.

## Consequences

**Module 031 is complete** and Modules 032–037 are planned. `sdk` is owned by 031;
`extensions` by 035.

**Module 035's job got clearer.** It is now the plugin and extension ecosystem
alone, depending on 031, with one criterion instead of two.

**The CLI is unchanged.** `aqrp.interfaces` was not touched and does not import
the SDK. The two are siblings that front the same services, which is the
arrangement the boundary makes permanent.

**The SDK curates; it does not mirror.** Modules 001–030 export roughly 1,400
public names. Re-exporting them would make the SDK a second copy of the platform's
surface with none of the stability a curated surface is for, and every internal
rename would become an SDK release. Sixteen services expose the entry points; a
caller who needs something uncurated reaches `Session.application`, which is a
named property precisely so that the dependency is visible in their code.

**This module shipped build-only**, as its contract instructs: no dedicated unit,
integration, adversarial, performance or coverage suites. What was run instead is
recorded in [BUILD_LEDGER.md](../BUILD_LEDGER.md), and
[SDK.md](../SDK.md) §"Known limitations" lists honestly what the SDK does not
cover — including that pagination slices in memory, that most services front an
entry point rather than a module's whole surface, and that no service method has
been exercised end-to-end against a live platform run in this build.
**Build verification is not equivalent to behavioural proof.**
