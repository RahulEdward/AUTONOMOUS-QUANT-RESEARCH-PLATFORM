# ADR-0031 — Module 022 records research, and does not perform it

* **Status.** Accepted
* **Date.** 2026-08-20
* **Supersedes.** Nothing.
* **Amends.** Module 022's planned surface as
  [ADR-0030](0030-experiment-tracking-is-module-022.md) established it. This record
  adds the tenth research boundary, replaces the planned `Reproducer` with an
  assessment that re-executes nothing (§4), and states why the module implements
  none of `aqrp.ports.experiments.ExperimentStore` (§6).

## Context

Every module from 013 to 021 carries a boundary whose shape is the same: *this
layer may do X and may not do Y*, where Y is something a layer with X's access
would naturally grow. Module 022 is different in kind, because it has no X. It
computes nothing about markets. It is a witness.

A witness has exactly one failure mode worth designing against, and it is not
inaccuracy. It is participation. An archive that can invoke the thing it records
can decide what gets recorded, and a study that the archive proposed, ran and then
wrote down is indistinguishable, in every artefact it produces, from a study a
person planned. Every mechanism in the nine boundaries below this one — the
declared search space, the recorded trial count, the perturbation specified in
advance, the held-out segment placed structurally out of reach — assumes something
outside the research loop is keeping the record. This is that something.

Four specific problems had to be resolved before a line was written.

**Recording a result and holding a reference to the thing that produced it are one
keystroke apart.** The natural implementation of "record an `OptimizationResult`"
is `def record(self, result: OptimizationResult)`, which requires
`from aqrp.optimization import OptimizationResult`, which puts an import edge from
the archive to the search engine. Nothing then prevents
`tracker.rerun(experiment_id)`, and the first person who wants a nightly job will
add it. The edge is what makes it possible; the docstring saying not to is what
makes it feel prevented.

**"Reproduce this run" is orchestration wearing a recording layer's clothes.** The
planned surface for this module named a `Reproducer` — "re-execution of a recorded
run, with verification". Re-executing a recorded run means loading its dataset,
building its strategy, running the engine under its cost model and portfolio,
measuring it with the statistics layer, and possibly repeating a search. That is
Module 024's job description, arrived at from the other direction.

**A comparison is one function away from a leaderboard.** Two records, a set of
differences, a metric on each side: adding "and here is which is better" is a
five-line change, and it is the change that turns retrieval into selection. An
archive that can be sorted by outcome is an archive whose reader sees the
survivors first, over a candidate set nobody counted and no correction was applied
to — which is precisely the failure Module 021 spends its entire result document
guarding against.

**A tag derived from a P&L is the same failure in miniature.** `profitable`,
`promising`, `best`: each is a verdict, each will be filtered on, and each is
produced by the layer whose neutrality is the reason anyone believes the rest.

## Decision

**1. Module 022 imports none of the modules whose work it records.**

Declared in `architecture.yaml` as the boundary
`recording-does-not-perform-research`, and machine-checked. The forbidden list is
every application package that computes anything — `quality`, `sessions`,
`resampling`, `instruments`, `features`, `indicators`, `engine`, `execution`,
`portfolio`, `strategies`, `datasets`, `validation`, `statistics`, `robustness`,
`optimization`, `ml`, `research`, `knowledge`, `memory`, `agents` — plus every
package owned by a later module. Twenty-nine in total, which leaves `core`,
`utils`, `architecture`, `domain`, `config`, `observability` and `ports` as the
whole of what this module may import.

This boundary points **downward as well as upward**, which no other research
boundary in the platform does. Modules 019, 020 and 021 are each permitted the
evaluation layers beneath them, because reading completed evidence is their job.
Module 022 is forbidden them because it never reads evidence at all.

What remains is the kernel, the utilities, the domain model, configuration,
observability and `ports` — enough to fingerprint a payload, validate it and store
it, and not enough to produce one.

**2. Every result arrives as a canonical payload.**

A caller runs the module that does the work, calls `describe()` on what comes back,
and hands the mapping over with a declared `ArtifactType`, a `producer_module`
name and a `producer_version` string. The archive fingerprints it, stores it and
never interprets it.

Three consequences, in ascending order of importance. The payloads are opaque here,
so this module cannot offer typed accessors into a `PerformanceResult` — a real
cost, paid deliberately. Records written today still read under a build where
those classes have changed shape, because a stored artefact is JSON and a schema
version, not a pickled object. And there is nothing in this package to call: the
absence of a research capability is structural rather than declared.

**3. Comparison describes; it does not rank.**

`compare_experiments`, `compare_runs` and `compare_records` return a list of typed
differences, each with a section, a path and the two values, ordered
deterministically. There is no score, no ranking, no winner, no "best" and no
`argmax`. Metric differences are reported as differences: that two runs produced
Sharpe ratios of 1.1 and 1.4 is stated, and which is preferable is not, because it
depends on the sample, the costs, the trial count and the question. Every
comparison carries `COMPARISON_NOTE` on the artefact rather than in the
documentation, because the artefact is what gets quoted.

**4. There is no `Reproducer`. There is a `RunManifest` and an assessment.**

The planned re-execution surface is replaced by a reproducibility *envelope* —
eleven required components and four recorded ones — and a three-valued assessment:
`EXACT`, `PARTIAL` or `UNKNOWN`. `EXACT` requires every required component
including a pinned code revision from a clean tree, and `PARTIAL` always names
what is missing.

`EXACT` is a claim about the record, not about the world. It says this archive
holds every input the module knows how to demand. It does not promise that the
vendor still serves identical bars or that the same floating-point sum comes out,
and `REPRODUCIBILITY_NOTE` says so on every assessment rather than letting the
word imply otherwise. Re-execution belongs to Module 024.

**5. No tag is ever derived from a result.**

`RESERVED_TAGS` — `best`, `worst`, `winner`, `loser`, `profitable`,
`unprofitable`, `promising`, `top`, `champion`, `successful-strategy` — are
refused at the point of tagging, by `check_tags`, which every recording path calls.
A caller with a judgement to record writes a `ResearchNote` with an author on it.
Nothing here reads a metric, and there is no function that could.

**6. `aqrp.ports.experiments.ExperimentStore` is not implemented, and is left
alone.**

That protocol was declared in Module 001. Its `begin_run` takes a record whose
`run_id` the *caller* assigned; accepting one would mean storing a run under an
identifier that is not a digest of its content, which breaks the property the whole
archive rests on. Its status vocabulary,
`aqrp.domain.enums.ExperimentStatus`, has no `INVALID` and no `PARTIAL`, so a run
refused for bad inputs and a run that crashed would arrive at one value.

Neither the protocol nor the enumeration is widened. Both belong to a completed
module, and widening a completed module's public vocabulary to suit a later one is
the change this platform's change control exists to slow down. Instead
`aqrp.experiments.bridge` provides a one-way **projection**: any recorded run can
be rendered *as* the port's envelope, with `INVALID` mapping to `FAILED` and
`PARTIAL` to `ABANDONED`. The property that matters is readable off `STATUS_MAP`:
`COMPLETED` appears on exactly one row, and its key is `RunState.COMPLETED`. No
state this module can record becomes "it worked" on the way through the narrower
type.

## Consequences

**The tenth research boundary is machine-checked.** `scripts/check_architecture.py`
and `tests/architecture/` report an import from `aqrp.experiments` into any
forbidden package as a violation, with this record cited in the message.

**Recording an optimisation result is a supported, first-class operation, and
asking for one is impossible.** `ArtifactType.OPTIMIZATION_RESULT` exists,
`DerivationReason.SEARCHED` exists, and a Module 021 result reaches the archive as
`result.describe()`. There is no code path from here into `aqrp.optimization`.

**Typed access to recorded content is the caller's problem.** Someone who wants a
`PerformanceResult` object back from an artefact reconstructs it with Module 019's
own `from_dict`. That is the cost of the boundary and it is worth paying.

**Module 024 inherits two obligations.** Re-execution, and any decision about which
recorded study to pursue. Both were deliberately left out of this module rather
than left undone.

## Alternatives considered

**Import the result types for typing only, under `TYPE_CHECKING`.** Rejected. The
architecture checker treats a type dependency as a design dependency, correctly: a
signature naming `OptimizationResult` is a signature that documents this module as
a consumer of the optimiser, and the runtime import follows the first time somebody
needs an `isinstance`.

**Allow reads of `statistics` so metric identifiers could be validated.**
Rejected. Validating a metric name means holding the catalogue of valid names,
which means the archive would refuse to record a measurement produced by a module
it had not been updated for — an archive that rejects unfamiliar evidence is worse
than one that stores it verbatim.

**Provide `compare(...)` with an optional `objective=` parameter to order results
by a named metric.** Rejected, and it is the alternative that was hardest to
refuse, because the parameter would be explicit and the direction would be the
caller's. It fails on the trial count: an ordering computed over every study the
archive happens to hold is a selection over a candidate set with no recorded size,
and the correction that would make it meaningful is exactly what nothing at this
layer can supply. Module 021 records how many candidates a search tried so that a
later layer can correct for having tried them; a leaderboard assembled here would
be a search nobody counted.
