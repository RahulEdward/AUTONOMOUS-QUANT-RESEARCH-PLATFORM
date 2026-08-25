# Autonomous research agents

**Module 027 proposes research, and cannot lower the bar it was given.**

`aqrp.agents` is the loop that makes the platform autonomous: propose a hypothesis
from a declared space, design a study that honours a charter, run it through Module
023, interpret the result against a criterion fixed before the run, record what
happened, and choose what to ask next.

It is the module the previous twenty-six were shaped to make safe. Those refusals are
the subject of
[ADR-0038](adr/0038-an-agent-proposes-and-cannot-lower-the-bar.md) and are enforced by
`aqrp.agents.guard` and by the `an-agent-proposes-and-cannot-lower-the-bar` boundary
in `architecture.yaml`.

---

## 1. Why this module is different

Every boundary from ADR-0020 onward says the same thing — *this layer does the thing
it is named for, and does not decide*. The engine evaluates and does not search. A
strategy is declared, not discovered. Statistics measure and do not rank.
Optimisation searches and records **every** candidate. Orchestration executes a plan
and does not discover one. Knowledge stores and does not conclude. Memory remembers
and does not decide.

Twenty-six modules of *not deciding* exist because something eventually has to
decide, and the platform's bet is that the deciding happens in exactly one place, in
the open, where it can be named and audited. **This is that place.**

The danger is not that this module imports too much. It is that an autonomous
research loop is, by construction, indistinguishable from a p-hacking machine unless
a specific set of things is made impossible.

---

## 2. The six doors

Each opens by itself. None requires bad intent; each is what you get if you write the
obvious implementation.

| # | Door | Nailed shut by | Refuses with |
|---|---|---|---|
| 1 | **Lowering the bar** | `AgentCharter` frozen with no weakening method; `check_plan_honours_charter` on every design | `BarLoweredError` |
| 2 | **Hidden search** | `ProposalLedger` append-only, discards counted; `check_trial_count_reported` before any write | `HiddenSearchError` |
| 3 | **Retrying until significant** | Charter's `max_attempts_per_hypothesis`, counted at *submission* | recorded as `TerminationReason` |
| 4 | **Post-hoc rewriting** | `ah-` fingerprint taken before the run, metric inside it; `check_hypothesis_unchanged` | `HypothesisError` |
| 5 | **Unattributable conclusions** | No path to `OBSERVED`; charter-gated `EvidenceStrength` | `ForbiddenCapabilityError` |
| 6 | **Abandoning a study after seeing it** | `abandon_cycle` permitted only before submission | `AgentStateError` |

> **Every check refuses; none repairs.** An agent that submitted a weak plan and had
> it silently strengthened produces a record showing it asked for the strong one. The
> weak request is *evidence*, and repairing it destroys the evidence while leaving an
> audit trail that says the opposite of what happened.

### Door 6 was not in the original five

It surfaced while wiring the loop. After the charter refuses a design, the cycle has
to get back to `PROPOSE`, which needs an escape from mid-cycle — and an unrestricted
escape is a wide door: **abandon after seeing the result and the loop reports only its
favourable studies.** Every run honest, every record real, and the unfavourable ones
simply missing.

So `abandon_cycle` is permitted only from `PROPOSE` or `DESIGN`, and refuses from
`RUN`, `INTERPRET` and `RECORD`.

---

## 3. The boundary is the design

`must_not_import` denies every application package except three.

**Permitted:** `research`, `knowledge`, `memory`.
**Denied:** `engine`, `execution`, `portfolio`, `strategies`, `indicators`,
`features`, `datasets`, `validation`, `statistics`, `robustness`, `optimization`,
`quality`, `sessions`, `resampling`, `instruments`, `ml`, `experiments`,
`benchmarking`, `reporting`, `charting`, and Module 028+.

This is the load-bearing decision of the whole module. The agent **cannot** run a
backtest, call the optimiser, fit a model or touch a dataset — because everything it
does must survive being written down as a `ResearchPlan` first.

An agent whose every action is a plan handed to Module 023's orchestrator inherits a
plan fingerprint, a seven-dimension budget, a seed policy, a stage DAG, checkpointing,
cancellation and a lineage record **for free**. The audit trail is not something this
module adds; it is something this module cannot avoid.

`ml` is denied for the same reason Module 023 denies it, and the reason is stronger
here: a fitted model choosing the next hypothesis is exactly the machinery the
platform must not have, and a hypothesis selected by a model nobody recorded is
indistinguishable in every artefact from one a researcher proposed.

---

## 4. Identity

Seven registers, every one a digest. **No clock, no random token, no process
identifier and no hostname** reaches any of them.

| Prefix | Register | Derived from |
|---|---|---|
| `ag-` | agent | name, charter, proposal strategy |
| `ac-` | charter | objective, requirements, criterion, limits, permissions |
| `ah-` | hypothesis | kind, statement, conditions, **metric**, space |
| `ap-` | proposal | hypothesis, session, ordinal |
| `aa-` | action | session, kind, ordinal, subject, charter, phase |
| `as-` | session | agent, charter, objective key |
| `ai-` | interpretation | proposal, result, **criterion**, outcome |

**The charter fingerprint is inside the agent identity, and the agent identity is
inside the session identity.** That chain is the mechanism behind door 1: a charter
cannot be edited, because editing it produces a different charter, therefore a
different agent, therefore a different session. **No session identifier can span two
different bars.**

Two other placements are deliberate:

* **The metric is inside `ah-`.** Changing which metric a hypothesis concerns
  produces a *different hypothesis*, so "we were always looking at Sharpe" cannot be
  said about a study designed around drawdown.
* **The criterion is inside `ai-`.** Re-reading the same result against an easier
  test produces a different interpretation rather than a revised one.

---

## 5. The charter

Written by a **person**, before the agent starts. Frozen, content-addressed.

```
AgentCharter
├─ objective, objective_key
├─ validation_requirements  (required, non-empty)
├─ success_criterion        (metric, comparison, threshold)
├─ max_proposals            (positive)
├─ max_attempts_per_hypothesis (positive)
├─ permitted_hypothesis_kinds
├─ evidence_strength        (default MEMORY_ONLY)
└─ permitted_stage_kinds
```

**A charter with no validation requirements is refused.** That is not an unusual
configuration; it is the configuration somebody reaches for when the gates are
inconvenient, and it would make every result count.

The only mutator is `strengthened()`, and it runs **one way**: it raises
`BarLoweredError` when asked to weaken a requirement or loosen a criterion. A person
may *replace* a charter; the thing operating under one may not edit it.

`evidence_strength` defaults to `MEMORY_ONLY` — the agent may write memory and **may
not write knowledge at all**. That is the right setting for any agent nobody has
watched yet, and moving off it takes a deliberate act by an author.

### Four comparisons, and none compares two studies

`SuccessCriterion` allows `>=`, `>`, `<=`, `<`. There is no "better than the last
run": a criterion that moves is not a criterion.

---

## 6. Hypotheses are enumerated, never invented

`HypothesisSpace` is a declared, finite cross product over condition axes a caller
wrote down. `enumerate()` walks it in **sorted axis order** and returns every member.

* No scoring. No ranking. No pruning. No sampling.
* `len(space)` is known **before** enumeration, so a charter's `max_proposals` can be
  compared against the space up front.
* Declaration order of the axes deliberately does not affect the result — an ordering
  that depends on how somebody typed a dict changes when somebody tidies it.

A space that returned "the promising ones" would be a search whose trial count is the
number it returned rather than the number it considered, and Module 021 exists
because that difference matters.

`HypothesisKind` has five members and **no `EXPLORATORY`**: an unfalsifiable proposal
that nonetheless consumes a trial is the cleanest possible way to under-report a
search.

---

## 7. The proposal ledger exists for one number

**How many hypotheses were tried.** That number is the denominator of every
multiple-testing correction the platform applies, and it is the number an autonomous
loop is structurally inclined to under-report.

`ProposalLedger` is append-only — no `remove`, no `prune`, no `compact` — and
`Proposal.counts_as_trial` returns `True` **unconditionally**, discards included. The
property exists so the answer is written down in one place and is visibly
unconditional: a version returning `False` for discards would be a one-line change,
would look like an optimisation, and would silently divide every subsequent
correction by the wrong number.

A `DISCARDED` or `BLOCKED` proposal **must record a reason**.

> **This module supplies the count and applies no correction.** The correction is
> Module 019's. An agent that both chose the trials and adjusted for them would be
> marking its own work.

---

## 8. The loop

`AgentPhase`: `PROPOSE` → `DESIGN` → `RUN` → `INTERPRET` → `RECORD` → `PROPOSE`.

The cycle has **no branch**. An agent that could skip from `INTERPRET` straight to
`RUN` would be re-running a study with the result already in hand.

`AgentRunState` mirrors Module 023's shape: `COMPLETED` is reachable only from
`RUNNING`, **no terminal state is ever left**, and every ending but a completed one
carries a recorded reason.

**Exhaustion is recorded, not raised.** Running out of proposals, attempts or space
moves the session to `EXHAUSTED` — which is *not a failure*. A session that stopped
because it had done what it was funded to do has not failed, and a stack trace would
say it had.

`TerminationReason` has seven members and **none of them is "found what it was
looking for"**.

### There is no `while True`

`run_cycle()` performs exactly one cycle and returns. `run(max_cycles=n)` is a `for`
over a number **the caller passed**. An agent that decided for itself when it had done
enough would be deciding a stopping threshold, and the charter is where a stopping
rule belongs.

Running out of cycles is not a termination: the session is still running and the
caller may call again. That is what makes a partially-run agent a first-class object
rather than a process somebody killed.

---

## 9. The planner — the only seam into Module 023

`design_plan(hypothesis, charter, template)` → `ResearchPlan`, with
`check_plan_honours_charter` run **on the built plan** before it is returned.

**The agent invents no research configuration.** Module 023 supplies no default for
any section and refuses a plan missing one; this module supplies no default either. A
`PlanTemplate` is written by a person and carries the steps, the dataset, the budget,
the seed policy and every configuration section. The agent fills in only the
*conditions* the hypothesis names, into slots the template declared.

That division is the point: an agent that could write its own `validation` section
could write a weaker one, and an agent that could write its own `strategy` section
would be generating strategies. **What the agent contributes is which question to
ask; what the template contributes is how this shop runs a study.**

Two refusals worth knowing:

* A template with **no validation requirements** is refused — it would satisfy any
  charter vacuously, which is the one way the central check passes without meaning
  anything.
* A hypothesis condition with **no declared slot** is refused, not dropped. A study
  run without a condition somebody thought they had set is worse than a study that
  did not run.

The requirements are **typed, not parsed**: a comparison that depends on parsing is a
comparison that silently passes when the parse fails.

---

## 10. Interpretation

`interpret_result()` compares one metric against the charter's criterion. Four
outcomes and no judgement beyond the comparison:

* `SUPPORTED` — the declared criterion was met.
* `NOT_SUPPORTED` — it was not. A first-class result, recorded as fully as a
  supported one.
* `INCONCLUSIVE` — the metric was absent. **Not a licence to widen anything**; an
  inconclusive study followed by a weaker one is door 1.
* `INVALIDATED` — the study failed its own gates, so it says nothing about the
  hypothesis. Kept apart from `NOT_SUPPORTED` because "we tested it and it failed" and
  "the test was broken" lead to opposite next steps.

> **`SUPPORTED` does not mean true and does not mean profitable.** It means one stated
> number cleared one stated threshold on one study under stated conditions. The
> warning travels in the record: `Interpretation.MEANS` is written into every
> serialised payload under a `means` key, so a reader who finds one in an export is
> told without having to come back here.

---

## 11. What gets recorded

Every action goes to an append-only `AgentActionLedger` carrying **the charter
fingerprint it was taken under** — so a reader who finds two actions with different
`ac-` identifiers knows the bar was replaced between them, and knows it was replaced
rather than edited, because editing is not something this package can do.

`ActionKind` has a **`REFUSED`** member. An agent that tried to lower the bar and was
stopped must be visible in the record; that is what the member is for.

Findings are written through a caller-supplied `FindingRecorder`.
`build_experience_content()` shapes them like Module 026's `ExperienceRecord`:

* grounded `inferred`, attributed to `agent:<name>`
* the trial count travels with the finding
* **no `conclusion` key**, and nothing writes one

`AgentSession.summary()` reports the trial count **and the refusal count**, because a
session that proposed forty and was refused nine times is a different object from one
that proposed three and sailed through — and a summary reporting only the findings
would make them look alike.

---

## 12. Determinism

Two runs of the same agent over the same stores under the same charter produce the
same proposals in the same order, the same session identifier, and the same ledger
fingerprints.

There is no LLM call, no embedding, no learned policy and no sampling without a
declared seed.

**This is not a limitation to be lifted later.** An agent whose proposals cannot be
reproduced is an agent whose research cannot be replicated, and the platform has spent
twenty-six modules making replication the default.

---

## 13. Limitations

**The agent is weaker than an agent could be, deliberately.** It cannot pursue a hunch
that is not expressible as a declared proposal space. That is the trade: an agent that
can surprise you is an agent that can surprise you in the direction of a false
positive, and there is no artefact that distinguishes the two.

**`SpaceStrategy` is the only strategy shipped.** It enumerates. A caller wanting a
different proposal order implements `ProposalStrategy` — and inherits the contract
that it must be deterministic.

**There is no persistence.** A session lives in memory. Sessions are content-addressed
and replayable, so a caller who wants durability records the summary and the ledgers
through Module 026; nothing here writes them for you.

**There is no `PlanRunner` implementation.** Wiring the orchestrator is the caller's,
deliberately: the agent should not be choosing an execution mode or a budget.

**The stopping rule is `max_cycles` plus the charter's limits.** A richer
plan-declared stopping condition exists in Module 023 and is passed through the
template, but this module does not evaluate one itself.

**No CLI.** Modules 024–026 shipped without one and so does this.

**Dedicated tests are deferred.** Module 027 shipped as a build-only phase, as
Modules 017–026 did. What was actually run is recorded in
[BUILD_LEDGER.md](BUILD_LEDGER.md). **Build verification is not equivalent to full
behavioural proof** — and for this module in particular, that sentence should be read
twice.

---

## 14. Related

* [ADR-0038 — An agent proposes, and cannot lower the bar](adr/0038-an-agent-proposes-and-cannot-lower-the-bar.md)
* [ADR-0033 — Orchestration executes a plan and does not discover one](adr/0033-orchestration-executes-a-plan-and-does-not-discover-one.md)
* [ADR-0036 — Memory remembers, and does not decide](adr/0036-memory-remembers-and-does-not-decide.md)
* [RESEARCH.md](RESEARCH.md) — Module 023, the layer that runs what this module writes
* [KNOWLEDGE.md](KNOWLEDGE.md) — Module 025
* [MEMORY.md](MEMORY.md) — Module 026
* [ROADMAP.md](ROADMAP.md) — Module 027's dependencies, deliverables and completion criteria
