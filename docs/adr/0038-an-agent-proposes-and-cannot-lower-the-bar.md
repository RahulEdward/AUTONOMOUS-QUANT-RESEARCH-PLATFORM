# ADR-0038 — An agent proposes, and cannot lower the bar

* **Status.** Accepted
* **Date.** 2026-08-24
* **Supersedes.** Nothing.
* **Amends.** Module 027's planned roadmap surface, which named four types
  (`Agent`, `HypothesisGenerator`, `ExperimentPlanner`, `AgentPolicy`). All four
  survive under those or near names; what this record adds is the boundary, the
  fifteenth in `architecture.yaml`, and the five refusals that make an autonomous
  loop auditable rather than merely automated.

## Context

Module 027 is the module the previous twenty-six were shaped to make safe.

Every boundary from ADR-0020 onward has the same form: *this layer does the thing
it is named for, and does not decide*. The engine evaluates and does not search. A
strategy is declared, not discovered. Statistics measure and do not rank.
Optimisation searches and records **every** candidate. Orchestration executes a plan
and does not discover one. Knowledge stores and does not conclude. Memory remembers
and does not decide.

Twenty-six modules of *not deciding* exist because something eventually has to
decide, and the platform's bet is that the deciding should happen in exactly one
place, in the open, where it can be named and audited. **This is that place.**

That makes Module 027 the most dangerous module in the platform, and the danger is
not that it imports too much. It is that an autonomous research loop is, by
construction, indistinguishable from a p-hacking machine unless five specific things
are made impossible.

### The doors

Five were visible from the start and a sixth surfaced during the build (§6a).
Each of these opens by itself. None requires bad intent; each is what you get if you
write the obvious implementation.

**1. Lowering the bar.** An agent that runs a study, fails validation, and then runs
a slightly weaker study has optimised its way past the gate. No individual step looks
wrong. The obvious implementation — an agent that builds a `ResearchPlan` each
iteration — has full authority to write a weaker `validation` section on iteration
four than it wrote on iteration one, and nothing downstream can tell.

**2. Hidden search.** An agent proposing one hypothesis, testing it, and proposing
another *is a search over hypothesis space*. The trial count is the input to every
multiple-testing correction the platform applies, and an agent that proposes
forty hypotheses over a week and reports each result on its own has reported forty
studies of one trial rather than one study of forty. Module 021 was made to record
**every** candidate for exactly this reason; an agent that searches outside it
defeats that.

**3. Retrying until significant.** Re-running the same study on resampled data,
extended windows or a fresh seed until one passes. Each run is honest and the
sequence is not.

**4. Post-hoc rewriting.** Adjusting the hypothesis, the success criterion or the
metric after seeing the outcome. The recorded artefacts are identical to those of an
agent that had it right first time.

**5. Unattributable conclusions.** An agent writing knowledge that reads as though a
person concluded it. ADR-0035 and ADR-0036 already refuse this from the storage side
— `ActorKind.AGENT` exists, and `check_grounding` refuses `OBSERVED` without a
witness — but the agent has to actually use them.

### What the platform already provides

The agent does not need to be trusted with much, because Modules 021–026 already
did the hard part:

* **Module 023** owns budgets (seven dimensions), the DAG, the state machines,
  cancellation, checkpoints, lineage, seeding and reproducibility assessment. It
  already refuses `HiddenSearchError`. An agent that acts *only* by submitting a
  `ResearchPlan` inherits every one of those guarantees for free.
* **Module 021** owns search, and records every candidate.
* **Module 022** owns the experiment record.
* **Modules 025 and 026** own what is known and what has been been through, and both
  refuse to conclude.

So the agent needs no new execution machinery, no new budget machinery and no new
recording machinery. **It needs a charter it cannot edit, and a ledger of what it
did.**

## Decision

**Module 027 proposes research and cannot lower the bar it was given.**

Boundary name: `an-agent-proposes-and-cannot-lower-the-bar`. Declared in
`architecture.yaml` as the platform's fifteenth.

### 1. The agent acts only through a research plan

`must_not_import` denies `engine`, `execution`, `portfolio`, `strategies`,
`indicators`, `features`, `datasets`, `validation`, `statistics`, `robustness`,
`optimization`, `quality`, `sessions`, `resampling`, `instruments`, `ml`,
`experiments`, `benchmarking`, `reporting` and `charting`.

What is left is **`research`, `knowledge` and `memory`** — three packages, which is
exactly enough to read what is known, read what has been tried, write a plan, hand
it to the orchestrator and record what came back.

This is the load-bearing decision of the whole module. The agent cannot run a
backtest, cannot call the optimiser, cannot fit a model and cannot touch a dataset,
**because everything it does must survive being written down as a plan first**. An
agent whose every action is a `ResearchPlan` submitted to `ResearchOrchestrator` is
an agent whose every action already carries a plan fingerprint, a budget, a seed
policy, a stage DAG and a lineage record. The audit trail is not something Module
027 adds; it is something Module 027 cannot avoid.

It is denied `ml` for the same reason Module 023 is, and the reason is stronger
here: a fitted model choosing the next hypothesis is precisely the machinery this
module must not have, and a hypothesis selected by a model nobody recorded is
indistinguishable in every artefact from one a researcher proposed.

### 2. The charter is immutable and is fingerprinted into every plan

`AgentCharter` is a frozen, content-addressed document declaring, before the loop
starts: the objective, the validation requirements, the success criterion, the
budget, the stopping rule, the maximum proposals, and the permitted stage kinds.

**The agent has no method that edits it.** `AgentCharter` has no setters, no
`with_` methods that relax a requirement, and its fingerprint is folded into every
`AgentAction` and every plan the agent emits. `check_plan_honours_charter` compares
the plan's validation section against the charter's and **refuses a plan that asks
for less**, raising `BarLoweredError`. Refuses — it does not repair, does not warn
and does not clamp. Door 1 is nailed shut.

A charter can be *replaced*, by a person, producing a new agent session with a new
identity. It cannot be edited by the thing operating under it.

### 3. Every proposal is counted, and the count is reported

`ProposalLedger` is append-only and counts every hypothesis the agent proposed —
including the ones it discarded before running them, which is the count that would
otherwise vanish. `AgentSession.trial_count` reports it, and the session refuses to
record a conclusion without it.

This does not correct anything: correcting for multiple testing is Module 019's, and
this module supplies the number rather than the adjustment. But an agent that
proposed forty hypotheses cannot report a result as though it proposed one. Door 2.

### 4. Repetition is bounded by the charter, and recorded as repetition

The charter declares `max_proposals` and `max_attempts_per_hypothesis`. Exhaustion
**stops the loop and is recorded as a termination reason**, exactly as Module 023
records budget exhaustion rather than raising it. Re-running a hypothesis increments
its attempt count, and the attempt count is part of what gets recorded. Door 3.

### 5. The hypothesis is fingerprinted before the run, and the fingerprint is in the run's identity

`Hypothesis` is frozen and content-addressed under `ah-`. `AgentAction` records the
hypothesis fingerprint **at proposal time**, before any result exists.
`check_hypothesis_unchanged` refuses to record an interpretation against a hypothesis
whose fingerprint has moved. Door 4.

### 6. Every conclusion is attributable, and every conclusion is inferred

The agent writes memories with `ActorKind.AGENT` and `MemoryGrounding.INFERRED`, and
knowledge with the agent named as author and a status no stronger than the charter
permits. It has **no path** to `MemoryGrounding.OBSERVED` — `check_grounding`
already refuses one without a witness, and this module does not supply itself as
one. Door 5.

### 6a. A submitted study cannot be abandoned

This one was not in the original five. It surfaced while wiring the loop: after the
charter refuses a design, the cycle has to get back to `PROPOSE`, which needs an
escape from mid-cycle. An unrestricted escape is a sixth door, and a wide one -
**abandon a cycle after seeing the result and the loop reports only its favourable
studies**. Every run is honest, every record is real, and the ones that went the
wrong way are simply missing.

So `AgentSession.abandon_cycle` is permitted **only from `PROPOSE` or `DESIGN`** -
before a plan has been submitted - and refuses from `RUN`, `INTERPRET` and `RECORD`
with `AgentStateError`. Its ordinary use is a refused design, which produced no
result, so nothing is hidden by returning to `PROPOSE`; and the refusal is already
in the action ledger by the time it is called.

### 7. The loop is a state machine, and it is not open-ended

`AgentPhase`: `PROPOSE` → `DESIGN` → `RUN` → `INTERPRET` → `RECORD` → back to
`PROPOSE` or to a terminal phase. `AgentRunState` mirrors Module 023's shape: no
terminal state is ever left, and every ending but `COMPLETED` carries a recorded
reason. `AgentStep` executes exactly one phase transition and returns; there is no
`while True` anywhere in the package. **The caller drives the loop**, one step at a
time, which is what makes a partially-run agent a first-class object rather than a
process someone killed.

### 8. Nothing here is an LLM, and nothing here is random

Proposals come from `ProposalStrategy` implementations that read recorded knowledge
and memory and enumerate candidates **deterministically and exhaustively** from a
declared space. Two runs of the same agent over the same stores with the same
charter produce the same proposals in the same order.

There is no LLM call, no embedding, no sampling without a declared seed and no
learned policy. This is not a limitation to be lifted later: an agent whose
proposals cannot be reproduced is an agent whose research cannot be replicated, and
the platform has spent twenty-six modules making replication the default.

## Consequences

**The agent is weaker than an agent could be, deliberately.** It cannot pursue a
hunch that is not expressible as a declared proposal space. That is the trade: an
agent that can surprise you is an agent that can surprise you in the direction of a
false positive, and there is no artefact that distinguishes the two.

**Module 023's guarantees become the agent's guarantees.** Budget, lineage,
determinism, checkpointing and cancellation are not re-implemented and cannot be
bypassed, because there is no other way for the agent to run anything.

**The `agents` package docstring is wrong today** and is corrected by this module: it
says "Module 026 - Autonomous research agents" and "created by Module 026", both of
which predate the 025/026 renumbering.

**Dedicated tests are deferred**, consistent with Modules 017–026. What is run is
recorded in `docs/BUILD_LEDGER.md`. **Build verification is not equivalent to full
behavioural proof** — and for this module in particular, that sentence should be read
twice.

## Alternatives considered

**Let the agent call `optimization` and `engine` directly.** Rejected. It is faster
and it removes the plan document from the loop, which is the only thing making the
loop auditable. The plan is not overhead; it is the artefact.

**Let the agent adjust its validation requirements when a study is inconclusive.**
Rejected, and this is door 1 wearing a reasonable face. "Inconclusive, so widen the
window" is indistinguishable in the record from "failed, so weaken the test".

**Give the agent a `best_hypothesis()` method.** Rejected. It is ranking, the
platform forbids it in nine other modules by name, and the guard fails the build on
the fragment.

**Run the loop internally with `while not done:`.** Rejected. A loop that owns its
own control flow cannot be stepped, inspected between steps, checkpointed or
cancelled at a known point, and every one of those is something Module 023 already
gives per stage.

**Use an LLM for hypothesis generation.** Rejected. See §8. It is the obvious
implementation of "propose a hypothesis", it would work, and it would make every
result the platform produces unreplicable.

## Related

* [ADR-0033 — Orchestration executes a plan and does not discover one](0033-orchestration-executes-a-plan-and-does-not-discover-one.md)
* [ADR-0035 — Knowledge is stored and not concluded](0035-knowledge-is-stored-and-not-concluded.md)
* [ADR-0036 — Memory remembers and does not decide](0036-memory-remembers-and-does-not-decide.md)
* [ADR-0037 — The memory engine vocabulary is extended, not replaced](0037-the-memory-engine-vocabulary-is-extended-not-replaced.md)
* [ROADMAP.md](../ROADMAP.md) — Module 027's dependencies, deliverables and completion criteria
