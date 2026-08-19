# ADR-0029 — Optimisation searches, and records every candidate

* **Status.** Accepted
* **Date.** 2026-08-19
* **Supersedes.** Nothing.
* **Amends.** Module 021's scope and dependencies, as
  [ADR-0026](0026-data-validation-is-module-018.md) left them. The ordinal and the
  package are unchanged. This record adds the ninth research boundary, widens the
  declared dependencies from `[16, 19, 20]` to `[13, 14, 15, 16, 17, 18, 19, 20]`,
  and moves Bayesian, evolutionary and multi-fidelity search out of the module —
  see §6.

## Context

Modules 013–020 each carry a boundary whose first clause is "this layer does not
search". Module 021 is the layer those clauses were pointing at. It is the first
module in the platform that is *allowed* to search, and the first whose ordinary
operation is the mechanism by which a research programme deceives itself.

Four problems had to be resolved before a line was written.

**A search's own record is the only evidence that the search was honest.** Every
correction the platform will ever apply — a deflated Sharpe ratio, a family-wise
adjustment, a probability of backtest overfitting — takes a trial count as its
input, and a trial count is trustworthy only if the trials were not themselves
selected. Module 020 established the pattern: record the count, honestly, and
adjust nothing. This module produces the count that matters most, because it is
the one that is genuinely large.

**Everything about a search can be chosen after the fact, and the artefact looks
identical.** A domain narrowed once the good region was known, an objective picked
after seeing which metric flattered the winner, a constraint relaxed until
something passed, a budget stopped at the candidate that happened to look best, a
"best" chosen against the test set: each of those produces a table byte-identical
to one produced by a study somebody planned. Module 020 met the same problem for
perturbations and solved it by making the dishonest half inexpressible. The same
technique does not transfer wholesale here — a search *must* be able to enumerate
and sample, which is exactly the capability Module 020 forbade — so the defence
has to be different in kind: everything the search may do is a value the caller
declared, and everything the search actually did is in the result.

**The test set is one keystroke away at all times.** Every anti-overfitting
control in the literature reduces to "do not choose against the held-out sample",
and every violation of it in practice is somebody passing the wrong segment
identifier. Advice in a docstring does not prevent that.

**Bayesian optimisation is the obvious next feature and it is a model.** A
surrogate over the objective is a fitted statistical model with its own
hyper-parameters, its own seed and its own failure modes. Building one here would
put a model inside the layer whose job is to record what was tried, and would make
the module's boundary against `ml` a boundary against a package it imported.

## Decision

### 1. Module 021 carries the ninth research boundary, and it runs only upward

`aqrp.optimization` may not import `ml`, `experiments`, `research`, `knowledge`,
`memory` or `agents`, nor any package owned by a roadmap module numbered after 021.
Declared in `architecture.yaml` under `boundaries:` and machine-checked as a fourth
class of violation.

Like Modules 019 and 020, it *is* permitted the evaluation layers below it — the
engine, the cost models, the portfolio, the strategy framework, the dataset engine,
the data validator, the statistics engine and the robustness engine — because
orchestrating them is precisely its job. The dependency list is therefore widened
to all eight.

The prohibition on `ml` is doing real work rather than restating the ordinal: see
§6.

### 2. What may vary is a value, and it never widens

A `SearchSpace` holds one `ParameterSpec` per varying quantity, each with a stable
identifier, an explicit domain, an optional published default, its activation
conditions and its declared provenance — the same `Provenance` vocabulary Module
020 records on a perturbation, reused rather than re-invented.

A grid enumerates exactly those domains. There is no refinement pass, no "zoom into
the promising region", no bisection between the two best points, and no method
anywhere in the package that returns a *different* domain from the one it was
given. A real interval with no declared step cannot be enumerated at all, and the
refusal is explicit rather than a silent discretisation: a module that invented
sixteen points would be choosing the resolution of somebody else's study.

A stochastic searcher draws only from the declared domains, requires an explicit
seed, and requires an explicit candidate budget — a random search with no bound
does not terminate, and choosing a sample size for the caller would be choosing how
many trials their correction has to account for.

### 3. The direction of an objective is declared, never inferred

Module 019 records a `direction` on every metric specification and states in its
own docstring that the field is renderer metadata and that nothing branches on it.
Nothing branches on it here either.

Turnover is minimised in one study and maximised in another; drawdown is minimised
until somebody is sizing a hedge. A module that decided from the identifier would
be choosing the research question, and the caller would have no way to say
otherwise. `ObjectiveSpec` therefore has no default direction and no constructor
that omits one.

### 4. Constraints are evaluated apart from objectives, and never as a penalty

A candidate is `FEASIBLE` or `INFEASIBLE`; every violation carries its reason; an
infeasible candidate is never selected however good its objective value is; and the
objective values of infeasible candidates are recorded, because the shape of a
study's infeasible region is frequently its most useful output.

There is no penalty coefficient anywhere in the package. A penalty is a second
objective whose weight nobody wrote down, and under one it would be possible for
"Sharpe 1.9 with four trades" and "Sharpe 1.1 with four hundred" to change places
because of a number that appears in no artefact.

A constraint on a metric the run could not measure is **not satisfied**, with that
as its reason. The convenient alternative makes the least measurable candidates the
feasible ones — the same failure Module 020 refuses when it marks a threshold on an
unmeasurable metric `UNDEFINED` rather than met.

### 5. The held-out segment is structurally out of reach

An `EvaluationSegment` carries Module 017's own `SplitRole`, and
`SplitRole.is_selection_surface` — which that module wrote for exactly this
purpose — decides what may be done with it.

An objective, a constraint or an early-stopping threshold naming a `TEST` segment
raises `HeldOutAccessError` **when the specification is built**, before a single
candidate exists, unless the caller has written down `HeldOutAccess.ALLOWED` —
which every result then carries as a warning saying the reported figure is
in-sample. Under the default `FORBIDDEN` policy the held-out segment is not
measured at all: a number that was never computed cannot leak into a decision.
Under `REPORT_ONLY` it is measured, marked held out on every record and in every
serialisation, and excluded from every decision by construction.

The refusal is at specification time and not at run time because a refusal that
arrived after the search had already read the test segment would come too late to
restore what the segment was for.

### 6. Bayesian, evolutionary and multi-fidelity search are not in this module

The roadmap entry for 021 named five families. Two are here: grid and random. The
other three are deferred, and the searcher protocol is **ask/tell** precisely so
that they can be added without the engine changing — `ask` proposes, `tell` reports
what the proposals produced, and grid and random ignore `tell` entirely.

Bayesian optimisation is deferred to Module 022 rather than merely postponed: a
surrogate model is a model, models belong to the ML layer, and a search layer that
could import one could grow one inside itself. Evolutionary and multi-fidelity
methods are deferred for a plainer reason — each changes how budget is *allocated*
between candidates, and the budget model here deliberately spends equally, so
adding them means extending the budget model as well as the searcher.

### 7. Nothing is discarded, and the counts are the deliverable

Every proposal produces a `CandidateResult`: `SUCCESS`, `INFEASIBLE`, `INVALID`,
`ERROR`, `TIMEOUT` or `SKIPPED`, each with its stage, its classification and its
reason. A duplicate is recorded as skipped rather than dropped. One failed
candidate never ends a run unless the caller configured fail-fast.

`SearchStatistics` carries what a correction needs and what nothing downstream
could reconstruct: candidates generated, evaluated and distinct; objective and
constraint evaluation counts; segments measured and how many were held out; the
space's cardinality and the coverage that implies; the seed; the searcher; and all
three gate policies. `MULTIPLE_TESTING_NOTE` and `DATA_SNOOPING_NOTE` are on every
result document, because the document is what gets quoted.

### 8. Parallelism may change when work happens and nothing else

Candidate identities come from configurations, results are reassembled in proposal
order rather than completion order, `tell` receives them in that order, and ties in
a ranking are broken by candidate identifier. A run at width eight therefore
produces a byte-identical record to the same run at width one. The executor
protocol returns exceptions alongside results rather than raising, so one failed
candidate cannot cancel a batch.

Threads rather than processes: a process pool would require every caller's strategy
factory to be picklable, which is a constraint on other people's code that this
module has no standing to impose.

## Consequences

**A search's record is now the artefact.** Every later module joins on
`OptimizationIdentity`, `candidate_id` and `evaluation_id`, all derived from inputs
alone and all computable before the run starts.

**Module 022 inherits an honest trial count and an ask/tell seam.** A surrogate
searcher implements the protocol, reads `tell`, and gets budget enforcement,
identity derivation, caching, failure handling and recording unchanged.

**Module 023 inherits the identities.** "This search was run, over this space,
under this protocol, with these gates" becomes a join rather than a claim.

**Module 024 inherits nested validation.** The evaluation protocol represents outer
test, inner optimisation and validation selection as *segments with roles*, so a
nested scheme is a specification rather than a mode, and the held-out refusal
applies at every level of it.

**The cost is verbosity.** A caller must declare a domain, a direction, a threshold,
a budget and a policy, and the CLI's `run` command has a long argument list because
none of them defaults. That is the intended trade: everything a study chose is
typed once and recorded twice.
