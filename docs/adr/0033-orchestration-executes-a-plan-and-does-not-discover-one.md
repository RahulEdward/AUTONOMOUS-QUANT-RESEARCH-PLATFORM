# ADR-0033 — Orchestration executes a plan and does not discover one

* **Status.** Accepted
* **Date.** 2026-08-20
* **Supersedes.** Nothing.
* **Amends.** Nothing. It adds the research boundary
  `orchestration-executes-a-plan-and-does-not-discover-one` to `architecture.yaml`
  and states the design rules of Module 023.

## Context

Module 023 is the first module in the platform that can call every other one. It
builds a dataset, validates it, resolves a strategy, replays it, measures it, perturbs
it, searches a space and records the lot — in one operation, from one document.

That is exactly the position from which an autonomous research loop grows, and it
grows without anyone deciding to build one. The path is short and every step on it
looks reasonable in isolation:

1. The orchestrator runs three declared branches.
2. Somebody notices that branch B was better and asks for the run to report which.
3. Reporting "which was better" needs a ranking, so a ranking appears.
4. A ranking makes it obvious that a fourth branch, near B, is worth trying.
5. Generating that fourth branch needs a parameter rule, so one appears.
6. Now the orchestrator proposes candidates from results, which is a search.

At step 6 the platform has a searcher that records no trial count, because the layer
that produced the candidates is the layer that also writes the record, and it has no
reason to write down the ones it decided against. Every multiple-testing correction
above it is then meaningless — not wrong, meaningless, because the number they correct
for is unknowable.

The eight boundaries below this one (ADRs 0017, 0023, 0025, 0026, 0027, 0028, 0029,
0031) each forbid a layer from reaching upward into research. None of them constrains
this module, because this module is the layer they were pointing at. The layer table
cannot express the rule either: layer 6 declares `allow_intra_layer`, so `research`
importing `ml` would be reported by nothing.

There is one further complication that makes this boundary different in shape from all
eight below it. Module 023 *is* allowed to call research modules — orchestrating them
is its entire job, and it is permitted the optimiser and the recording layer that
Modules 019, 020 and 021 are forbidden. What it must not do is *originate* the
research. The boundary is therefore about capability, not about import edges alone,
and it has to be enforced by more than the import checker.

## Decision

**1. Module 023 executes a plan. Every stage it runs, and every alternative it
explores, was written down by the caller.**

A `ResearchPlan` declares its objective, its dataset and version, its validation
requirements, its strategy source, its parameter source, its execution, portfolio,
statistics and robustness configuration, its optimisation configuration where Module
021 is explicitly invoked, its stages, its dependencies, its budget, its seeds, its
stopping conditions and its artefact requirements. There is no implicit research
configuration: `REQUIRED_SECTIONS` maps every stage kind to the sections it needs, and
a plan missing one is refused before anything runs. The orchestrator supplies no
default for any of them, because a default it supplied would be a research decision
nobody recorded.

**2. Thirteen capabilities are forbidden, by name, and the list is machine-readable.**

Generating a strategy. Mutating a strategy. Generating or widening a parameter set.
Building a parameter grid. Ranking results. Scoring results. Selecting a best, maximum
or minimum. Fitting a model. Bayesian or surrogate-model search. Evolutionary search.
Reinforcement learning. Deciding a profitability threshold. Altering a plan to improve
a result.

`aqrp.research.guard.FORBIDDEN_CAPABILITIES` holds the list and the error message
quotes it back. This is deliberately a list of *capabilities* rather than of imports:
several of them need no import at all to implement.

**3. The prohibition is enforced at three moments, not asserted once.**

*At plan time.* `check_plan` refuses a stage whose operation name claims a forbidden
capability, a `parameters` or `strategy` section that describes a space rather than
values, an optimisation stage with no optimisation configuration, and an optimisation
configuration with no stage to consume it.

*At dispatch time.* `check_optimization_stage` refuses to build a Module 021 request
unless the step is an explicitly declared `OPTIMIZATION` stage and the plan declares
an optimisation section. It is called by the adapter rather than only by the plan
checker, because a plan can be validated and then edited, and the call into the
optimiser is the last place the question can still be asked.

*On the package itself.* `verify_no_search_surface` walks `aqrp.research.__all__` and
every public method of every exported class, and refuses any name matching a forbidden
fragment. It is exposed as `aqrp research verify`, and it fails if somebody adds
`select_best_stage` to this package in two years. A guard that has never been observed
to fail is not known to be a guard, so it is written to be run.

**4. `research` may not import `ml`, `knowledge`, `memory` or `agents`, nor any
package owned by a module numbered after 023.**

The prohibition on `ml` is the substantive one and it is doing real work rather than
restating the ordinal. A fitted model is the obvious mechanism for choosing what to run
next from what the last run returned, and an orchestrator that could import one could
grow one inside itself. The prohibition on `knowledge`, `memory` and `agents` is the
ordinary upward one: Modules 025–027 call into this package, and an edge pointing back
would let the layer that decides what research to do be reached by the layer that runs
it.

Modules 024–027 will legitimately want to *drive* this orchestrator. They do so by
calling it and by registering handlers with `StageRegistry`, which is a name-to-callable
map. A Module 024 training stage is registered by Module 024 or by the caller; nothing
in `aqrp.research` imports it.

**5. A selection from Module 021 is preserved exactly and attributed.**

Module 021 is allowed to rank and to select, because it records every candidate it
proposed — the duplicates, the infeasible ones and the failures — and that count is the
input to every correction applied above it. When an orchestrated optimisation stage
returns a selection, it travels in `ResearchResult.external_selections` unchanged, with
`aqrp.optimization` named as its source, and `check_selection_is_external` refuses a
selection claiming any other origin. Aggregation itself ranks nothing: stage results
appear in the graph's canonical order and metrics are recorded exactly as reported.

**6. Stopping conditions come from the plan, and none of them is about profit.**

The structural stops — the graph finished, a required stage failed, a budget ran out,
somebody cancelled, an iteration ceiling was reached — are observed by the scheduler. A
stop that reads a *number* is a `PlanCondition`, in which the stage, the metric key, the
comparison and the threshold are all supplied by the caller. The orchestrator looks the
number up and applies the operator. It does not know what a Sharpe ratio is, does not
know which direction is better, and has no default threshold for anything. The
`Comparison` vocabulary has six members and none of them compares one stage with
another, because that would be a ranking.

**7. Budgets count work, never profitability.**

Stages, backtests, candidates, wall-clock seconds, artefacts, retries and caller-defined
compute units. A budget that could read a result would be a stopping rule fitted to an
outcome, and a run that stopped because it had found something is indistinguishable in
the record from one that stopped because it had spent its allowance. A child module's
own budget stays authoritative; this layer owns the total across a plan, which is the
number no single child can see.

## Consequences

**Determinism is a property of the design rather than of the scheduler.** The execution
order is Kahn's algorithm with an ascending step-name tie-break; the plan author's
declaration order is deliberately not the tie-break, so reordering two independent lines
of a document does not change the recorded order of a study. Parallel execution runs a
whole wave at once and reassembles into the same canonical order, so identities,
artefact identifiers, stage ordering and results are the same at any width. The
execution mode and the worker width are excluded from every identity for the same
reason: a study run four-wide is the same study.

**Time never reaches an identity.** Timestamps and durations are recorded on results
because a reader wants them; no digest in the package covers one. Every identifier can
therefore be computed before the work exists, which is when a caller needs it.

**Randomness must be declared.** A stage that says it draws random numbers, in a plan
with no seed, is refused unless the plan explicitly permits unseeded work — and a run
that used it is marked non-deterministic and can never be assessed `EXACT`. A stage's
seed is derived from the root seed and the step's identity, so it does not depend on
scheduling order and a retry repeats rather than re-samples.

**Failure semantics are total and nothing is ever converted.** `COMPLETED` is reachable
only from `RUNNING`, for both the run and the stage state machines. A required
dependency that did not complete makes its dependent `SKIPPED` rather than failed — a
distinction that separates "the study chose not to do this" from "the study could not".
The three failure policies decide reach, never outcome: no policy can make a run with a
non-optional failed stage report `COMPLETED`.

**Lineage is complete by construction.** A stage may read only the outputs of steps it
declared a dependency on; a stage may return only the outputs its step declared; there
is no shared scratch space and no return channel besides the artefact set. `orphans()`
and `undeclared_influences()` are checked at the end of every run, and a non-empty
answer is a bug in this package rather than in the plan.

**Resume is a consequence of identity rather than a policy on top of it.** A stage
identity covers the upstream outputs it consumed, so a completed stage whose inputs are
unchanged is the same work and a stage whose inputs changed is not. A checkpoint refuses
to resume onto a changed plan, a moved build or a document whose digest does not match
its content, and a refused resume changes nothing.

**This is the layer a future ADR will have to argue with.** Module 027 is specified as
autonomous research agents, and an agent proposing a study is exactly the capability
this record forbids Module 023. That is the point: the proposing lives in 027, where it
is visible, and 027 will still hand this module a plan that says what it is going to
run before it runs it.

## Alternatives considered

**Let the orchestrator rank, but only for reporting.** Rejected, and it is the
alternative worth naming because it is the one that sounds harmless. A ranking that
exists is a ranking that will be used to decide, and the decision will be made by the
layer that writes the record. The cost of not having it is that a person reads the
stage results in plan order; the cost of having it is that no trial count in the archive
can be trusted.

**Enforce the boundary by import checking alone.** Rejected: at least six of the
thirteen forbidden capabilities need no import. Building a parameter grid is a nested
loop, and ranking is `sorted(..., key=...)`.

**Let the plan carry parameter ranges and have the orchestrator expand them.**
Rejected. It is the single most convenient thing this module could do and it is
precisely a search: the expansion decides how many trials there are, and the layer doing
it is not the layer that records them. Ranges belong in an `optimization` section, read
by Module 021, which records every candidate it reaches.

**Allow `research` to import `ml` for a "modelling stage" convenience.** Rejected. The
registry already solves the problem without an edge: a modelling handler is registered
by the module that owns modelling. The import would buy one line of caller convenience
and cost the guarantee this record exists to make.
