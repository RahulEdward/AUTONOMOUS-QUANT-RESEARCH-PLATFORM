# Research orchestration — Module 023

**Module 023 orchestrates research; it does not discover research.**

Everything below is a consequence of that sentence.

`aqrp.research` takes a formally declared **research plan** and executes it by calling
the modules beneath it — the dataset engine, the data validator, the strategy
framework, the backtest engine, the cost models, the portfolio, the statistics engine,
the robustness engine, the optimiser and the recording layer — in a deterministic
order, under a declared budget, with a complete record of what happened.

It is the layer that turns "run this study" into a single auditable operation instead
of a script somebody wrote once and threw away.

---

## Contents

1. [What it does and does not do](#1-what-it-does-and-does-not-do)
2. [The research plan](#2-the-research-plan)
3. [Deterministic DAG execution](#3-deterministic-dag-execution)
4. [The state machines](#4-the-state-machines)
5. [Budgets](#5-budgets)
6. [Failure isolation](#6-failure-isolation)
7. [Concurrency](#7-concurrency)
8. [Checkpoint and resume](#8-checkpoint-and-resume)
9. [Cancellation](#9-cancellation)
10. [Stopping conditions](#10-stopping-conditions)
11. [Branches](#11-branches)
12. [Artefacts and lineage](#12-artefacts-and-lineage)
13. [Time and randomness](#13-time-and-randomness)
14. [Reproducibility](#14-reproducibility)
15. [Module 021 — the one place a search may happen](#15-module-021--the-one-place-a-search-may-happen)
16. [Module 022 — the record](#16-module-022--the-record)
17. [The guard](#17-the-guard)
18. [Stage handlers and the built-in adapters](#18-stage-handlers-and-the-built-in-adapters)
19. [The command line](#19-the-command-line)
20. [Worked example](#20-worked-example)
21. [Known limitations](#21-known-limitations)

---

## 1. What it does and does not do

**It does.** Validate a plan and refuse one that is not runnable. Order the plan's
steps into one canonical sequence and run them, sequentially or up to a declared
parallel width, with identical results either way. Enforce orchestration-level
budgets. Isolate failures under a declared policy. Write checkpoints and resume from
them without rerunning work whose inputs are unchanged. Record every artefact, every
edge of lineage and every state transition. Assess whether the study could be run
again, and say so honestly when it could not.

**It does not.** Generate a strategy. Generate, widen, expand or sample a parameter
set. Mutate a candidate. Rank, score or select a result. Fit a model. Run Bayesian
optimisation, evolutionary search or reinforcement learning. Decide a profitability
threshold. Alter a plan to improve a result. Loop beyond the graph the plan declared —
there is no autonomous research cycle here, only the stages somebody wrote down.

Those refusals are enforced by [`aqrp.research.guard`](#17-the-guard) at three
separate moments, not asserted in a docstring. The argument for each is in
[ADR-0033](adr/0033-orchestration-executes-a-plan-and-does-not-discover-one.md).

---

## 2. The research plan

A `ResearchPlan` is a **document**. It can be written by hand, built in Python,
serialised to canonical JSON, read back in another process a year later, and compared
with another plan by comparing two identifiers.

```python
from aqrp.research import (
    DependencySpec,
    ResearchBudget,
    ResearchObjective,
    ResearchPlan,
    ResearchStep,
    SeedPolicy,
    StageKind,
    StageSpec,
)

plan = ResearchPlan(
    objective=ResearchObjective(
        question="does the 20/50 cross survive costs on EURUSD?",
        hypothesis="it does not, once spread is modelled",
        success_criteria=("Sharpe net of costs exceeds the benchmark on both folds",),
    ),
    dataset_id="ds-eurusd-h1",
    dataset_version="3",
    configuration={
        "dataset": {"universe": ["EURUSD"], "timeframe": "H1"},
        "validation": {"profile": "research"},
        "strategy": {"id": "sma_cross", "version": "1.2.0"},
        "parameters": {"fast": 20, "slow": 50},
        "execution": {"commission": 0.00002, "slippage": "fixed"},
        "statistics": {},
        "robustness": {"scenarios": ["cost_doubling", "start_date_shift"]},
    },
    steps=(
        ResearchStep(
            name="build",
            stage=StageSpec(
                kind=StageKind.DATASET, operation="dataset.build", outputs=("dataset",)
            ),
        ),
        ResearchStep(
            name="check",
            stage=StageSpec(
                kind=StageKind.VALIDATION,
                operation="validation.check",
                inputs=("dataset",),
                outputs=("validation",),
            ),
            depends_on=(DependencySpec(step="build"),),
        ),
        # ... strategy, backtest, statistics, robustness, record
    ),
    budget=ResearchBudget(max_stages=32, max_backtests=8),
    seeds=SeedPolicy(root_seed=4242),
    artifact_requirements=("performance", "record"),
)
```

### No implicit research configuration

`REQUIRED_SECTIONS` maps every stage kind to the configuration sections it needs:

| Stage kind     | Requires                  |
| -------------- | ------------------------- |
| `DATASET`      | `dataset`                 |
| `VALIDATION`   | `validation`              |
| `STRATEGY`     | `strategy`, `parameters`  |
| `BACKTEST`     | `execution`               |
| `EXECUTION`    | `execution`               |
| `PORTFOLIO`    | `portfolio`               |
| `STATISTICS`   | `statistics`              |
| `ROBUSTNESS`   | `robustness`              |
| `OPTIMIZATION` | `optimization`            |
| `RECORD`       | —                         |
| `CUSTOM`       | —                         |

A plan with a `BACKTEST` stage and no `execution` section is refused **before anything
runs**. Module 023 supplies no default for any section, because a default it supplied
would be a research decision nobody recorded.

A `STRATEGY` stage requires *two* sections. A strategy without its parameters is half a
declaration, and the missing half is the half a search would be invited to fill in.

### Identity

| Register             | Prefix | Covers                                                                                   |
| -------------------- | ------ | ---------------------------------------------------------------------------------------- |
| `ResearchPlanId`     | `rp-`  | The question and the hypothesis, alone                                                    |
| `ResearchPlanVersion`| `pv-`  | Everything the plan declares, plus the revision and what it supersedes                    |
| `ResearchStepId`     | `rs-`  | The step's declaration — not its position in the list                                     |
| `ResearchRunId`      | `rr-`  | The plan version, the attempt, the input artefacts, the module versions                   |
| `StageId`            | `sg-`  | The run, the step, the attempt, and the **upstream outputs consumed**                     |

Two exclusions matter. **The clock reaches no identity**, so an identifier can be
computed before the work exists — which is exactly when a caller wants it, to ask
whether the work is already done. **Parallelism reaches no identity**: the execution
mode and the worker width are recorded on the result and excluded from every digest,
because a study run four-wide is the same study. The *failure policy* is inside the
plan version, because it changes which stages run.

A plan is immutable. `revise()` produces a new version naming the one it supersedes;
`tagged()` demonstrates that labelling changes no identifier.

---

## 3. Deterministic DAG execution

`StageGraph` is built from the plan's steps before anything executes, and it refuses
rather than repairs.

**Five refusals**, each a way a study could silently become a different study:

| Refused                                              | Because                                                                     |
| ---------------------------------------------------- | --------------------------------------------------------------------------- |
| Duplicate step names                                 | Every dependency on the name is ambiguous                                    |
| A dependency naming an unknown step                  | It would be dropped or block forever                                        |
| A cycle                                              | Ordering never terminates; the offending path is in the error                |
| Two steps producing one output key                   | A reader of that key cannot say which producer it meant                     |
| An input nothing produces, **or one from a step this stage does not depend on** | A value would influence a stage with no edge recording it |

The last refusal is the least obvious and the most important. A stage may read only the
outputs of steps it declared a dependency on. Without that rule a hidden temporary
result could reach a later stage while the lineage — which is assembled from the
edges — looked complete. This is §15 of the module contract, enforced rather than
asked for.

### The order

Kahn's algorithm over the dependency edges. When several stages become ready at once,
they are emitted in **ascending step name** order. Names are unique within a plan, so
the tie-break is total: there is never a coin to flip.

The plan author's declaration order is deliberately *not* the tie-break, because that
would make reordering two independent lines of a document change the recorded order of
a study.

`graph.waves()` groups the same canonical order into sets that may run concurrently.
Flattening the waves reproduces `graph.order` exactly — which is the property that makes
the two execution modes equivalent.

---

## 4. The state machines

Two total transition tables in `aqrp.research.state`. Every move is checked and
recorded.

**Run states.** `CREATED → VALIDATING → RUNNING → {PAUSED, COMPLETED, FAILED, PARTIAL,
CANCELLED}`. `PAUSED` is the one stopped state with a way out (`PAUSED → RUNNING`).

**Stage states.** `PENDING → READY → RUNNING → {COMPLETED, FAILED, CANCELLED}`, with
`SKIPPED` reachable from `PENDING` and `READY`.

Three rules hold in both tables:

- **`COMPLETED` is reachable only from `RUNNING`.** This is the whole defence against
  work that broke, was re-recorded, and now reads as though it worked. Every other
  invariant in the package is recoverable by reading the record more carefully; this
  one is not, because the corrupted artefact is byte-identical to a sound one.
- **Nothing is reachable *from* a terminal state.** A retry is not a transition — it is a
  new attempt with its own stage identity, so a retried stage never overwrites the
  record of the attempt that failed.
- **Every ending but `COMPLETED` carries a reason**, enforced at the transition.

`SKIPPED` and `FAILED` are kept apart on purpose: the first means the study chose not to
do something, the second means it could not.

---

## 5. Budgets

`ResearchBudget` declares up to seven ceilings; `ResearchBudgetLedger` counts against
them.

| Dimension    | Counts                                                      |
| ------------ | ----------------------------------------------------------- |
| `STAGES`     | Stages launched, retries included                           |
| `BACKTESTS`  | Backtests the handlers reported consuming                   |
| `CANDIDATES` | Optimisation candidates consumed, across every Module 021 stage |
| `WALL_CLOCK` | Elapsed seconds — metadata, never fingerprinted             |
| `ARTIFACTS`  | Artefacts recorded                                          |
| `RETRIES`    | Stage retries across the run                                |
| `COMPUTE`    | Caller-defined compute units reported by handlers            |

**A child module's budget stays authoritative.** Module 021 enforces its own candidate
and wall-clock limits inside a search and this layer does not reach into them. What this
layer owns is the *total* across a plan: four optimisation stages each correctly limited
to two hundred candidates can still consume eight hundred, and Module 021 cannot see
that. Where the two disagree the tighter wins — both are ceilings, neither is a target.

**There is no profitability budget.** Every dimension counts work. A budget that could
read a result would be a stopping rule fitted to an outcome, and a run that stopped
because it had found something would be indistinguishable in the record from one that
stopped because it had spent its allowance.

**Exhaustion is recorded, not raised.** The run stops launching new work, finishes or
abandons what is running per `BudgetExhaustionPolicy` (`DRAIN` or `ABANDON`), records the
exact dimension as the termination reason, and returns a full result carrying every
completed stage. Raising on the last stage of a nine-hour study would throw away the
eight hours in front of it.

---

## 6. Failure isolation

| Policy                  | A stage failure…                                                                 |
| ----------------------- | -------------------------------------------------------------------------------- |
| `FAIL_FAST`             | stops the run; unlaunched stages are `SKIPPED`                                    |
| `CONTINUE_INDEPENDENT`  | blocks its dependents and nothing else                                            |
| `CONTINUE_OPTIONAL`     | additionally does not block dependents that declared the dependency **optional**  |

Whichever is in force:

- **No failure is ever converted into a success.**
- A completed stage is never invalidated by a later failure elsewhere.
- A stage whose *required* dependency did not complete is `SKIPPED` with that as its
  reason — never attempted, and never failed for a reason of its own.
- A stage whose *optional* dependency was unavailable **runs**, and is handed the
  absence explicitly in `StageContext.unavailable`.

A step the plan marked `optional=True` is the one thing that does not block a
`COMPLETED` run. It is still recorded exactly as it ended: a failed optional stage
appears as `FAILED` in the result and in the archive. The plan said the study could
finish without it; nothing says it succeeded.

---

## 7. Concurrency

Two modes. `SEQUENTIAL` runs one stage at a time in canonical order and is the reference
implementation. `BOUNDED_PARALLEL` runs a whole wave at once, up to a declared width
between 2 and `MAX_WORKER_WIDTH` (64).

**Four properties hold whatever the width.** The stages are the same, because the graph
comes from the plan and never from a result. Their identities are the same, because a
stage identity covers the run, the step, the attempt and the upstream outputs — not the
thread, the order or the clock. The recorded order is the same, because results are
reassembled in canonical order rather than completion order. And the outcome is the
same, because nothing in the package compares two stages with each other.

The executor is Module 021's `EvaluationExecutor`, reused rather than reimplemented:
duplicating "in-order, bounded, exceptions travel with their item" would create two
implementations of a property that drifts silently.

There is no unbounded mode and no "one per core". The width is finite and written down
in the plan.

---

## 8. Checkpoint and resume

A `Checkpoint` records the plan fingerprint, the run identity and fingerprint, every
stage result with its artefacts, the dependency state, the budget consumed, the stage
identities, the seeds, the execution policy and the module versions — plus a digest over
all of it.

**Resume does not rerun completed deterministic stages**, and that is safe for one
specific reason: a stage identity covers the upstream outputs it consumed. A completed
stage whose inputs are unchanged has the same identity and is the same work; a stage
whose inputs changed has a different identity and is rerun. The reuse is a consequence of
identity rather than a policy applied on top of it. A caller who wants everything rerun
sets `reuse_completed_stages=False`.

**Four things make a resume refuse**, each a way two studies could get stitched together:

- the digest does not match the content — the document was edited;
- the plan fingerprint differs — the plan was revised between pause and resume;
- the module versions differ — half the study would run against a different build;
- the schema version is unknown to this build.

A refused resume changes nothing. Nothing here repairs, migrates or best-effort-merges:
this is the one place where being unhelpful is correct.

`FilesystemCheckpointStore` writes to a temporary file and renames into place, so a
process that dies mid-write leaves the previous checkpoint intact.

---

## 9. Cancellation

A `CancellationToken` is thread-safe, one-way and idempotent; the first reason recorded
is the one kept. Cancellation:

- stops launching new stages;
- propagates according to `CancellationScope` (`PENDING_ONLY` or `RUNNING_TOO`);
- **preserves every completed output** — nothing is deleted;
- records the reason;
- produces a valid, complete partial `ResearchResult`.

It is cooperative and honest about being cooperative: a handler that checks the token
stops, a handler that does not runs to completion and its output is kept. Nothing kills
a thread, because a killed thread leaves a half-written artefact and no way to tell.

A cancellation caused by budget exhaustion under `ABANDON` is recorded as
`BUDGET_EXHAUSTED`, not as `CANCELLED` — the two call for entirely different responses
from whoever reads the record next.

---

## 10. Stopping conditions

Structural stops are observed by the scheduler: the graph finished, a required stage
failed, a budget ran out, somebody cancelled or paused, an iteration ceiling was reached.

A stop that reads a **number** is a `PlanCondition`, and every part of it comes from the
plan:

```python
PlanCondition(
    name="enough-folds",
    step="walk-forward",  # which stage's reported metrics
    metric="folds_completed",  # which key within them
    comparison=Comparison.GREATER_OR_EQUAL,
    value=8,
    rationale="the review asked for eight folds before we look at anything",
)
```

The orchestrator looks the number up and applies the operator. It does not know what a
Sharpe ratio is, does not know which direction is better, has no default threshold for
anything, and never reaches into a result to find a value that was not offered.

`Comparison` has six members and **none of them compares one stage with another**, because
that would be a ranking. There is no `IS_BEST`, no `EXCEEDS_OTHERS`, no `IMPROVES_ON`.

When a condition fires, the termination reason is `PLAN_CONDITION_MET` and the condition
is named. Nothing is marked successful, promising or best.

---

## 11. Branches

```python
branches = (
    BranchSpec(branch_id="strategy-a", inputs={"strategy": "sma_cross"}),
    BranchSpec(branch_id="strategy-b", inputs={"strategy": "donchian"}),
    BranchSpec(branch_id="strategy-c", inputs={"strategy": "rsi_revert"}),
)
```

**The orchestrator cannot invent a branch.** Every alternative was supplied by the
caller, as a named branch with its own inputs, and the executor's entire contribution is
to run them. It cannot enumerate a fourth, perturb the three it was given, recombine
them, or decide which to run based on how the others turned out.

A branch is not a search, and the difference is that a branch is *written down*. Three
declared branches produce three recorded stage results and a trial count of three that
the layers above can correct for. Three alternatives the orchestrator generated would
produce the same three results and no honest trial count anywhere.

---

## 12. Artefacts and lineage

A `StageArtifact` is the only currency that crosses a stage boundary. It carries the
declared output `key`, a `kind`, a canonical `payload`, the producing step and stage, and
the `parents` it was derived from.

- An output the step did not declare is **refused**.
- A declared output that is missing makes the stage **incomplete**.
- There is no shared scratch space, no context dictionary a handler can write into, and
  no return channel besides the artefact set.

`ResearchLineage` records `parent artefact → stage → child artefact` for every stage
that ran, assembled from the stages' own declarations rather than inferred from the
graph. That distinction matters: the graph says which steps *may* influence which; the
lineage says which artefacts *did*.

Two checks run at the end of every run and a non-empty answer to either is a bug in this
package rather than in the plan:

- `orphans()` — an artefact consumed with no recorded origin;
- `undeclared_influences()` — a stage that consumed an input its step did not declare.

### Live objects

A dataset is hundreds of megabytes of arrays and a strategy is a Python object; neither
can be a canonical JSON payload. `ResearchObjectStore` keeps them, **keyed by the identity
of the artefact that records them**, and the artefact carries the manifest the producing
module already computes. The object is reachable only through an identity that is
recorded, fingerprinted and in the lineage graph — there is no key a stage can invent.

### Clock-derived payloads

Several modules' `describe()` includes a timestamp or a duration. Left in an artefact
payload, those reach the artefact digest and two identical runs produce different
identities. `stable_payload()` splits the top-level keys named in
`VOLATILE_PAYLOAD_KEYS` out of the content and into the artefact's *metadata*, which is
outside every identity. Nothing is discarded — both halves are recorded on the same
artefact.

---

## 13. Time and randomness

**Wall-clock timestamps exist as metadata and affect nothing.** Not identifiers, not
fingerprints, not execution order, not any conclusion. Every digest in the package
excludes them, which is what makes two runs of one plan on two machines on two days
produce equal fingerprints.

**Randomness requires an explicit seed.** A stage that declares `uses_randomness=True` in
a plan with no seed is refused, unless the plan explicitly permits unseeded work — and
then the run is marked non-deterministic, on the result and in the reproducibility
assessment, and can never be assessed `EXACT`.

A stage's seed is `derive_seed(root, step_id)`, which delegates to the kernel's
`aqrp.core.determinism.derive_seed` under the `research/stage` namespace. Three
consequences:

- **Order does not reach a seed.** A stage is not handed "the third draw from the run's
  generator", so reordering the plan or running four-wide hands every stage exactly the
  seed it would have had.
- **A retry gets the same seed as the attempt it replaces.** A retry repeats work that
  failed for a reason outside the study; a retry that changed the draw would be a second
  sample dressed as a repetition.
- The derivation is the kernel's, not a second implementation of it.

---

## 14. Reproducibility

`assess_reproducibility()` returns `EXACT`, `PARTIAL` or `UNKNOWN` — reusing Module 022's
vocabulary rather than inventing a second three-member enumeration.

`EXACT` requires **all** of: the plan, the plan version, the module versions, the seeds,
the configuration, the execution policy, a fingerprint for every live resource the caller
supplied, and resolvable input artefacts. Anything missing gives `PARTIAL`; a plan that
cannot be resolved at all gives `UNKNOWN`. There is no path to `EXACT` that involves
assuming a missing component was probably fine.

Two independent questions are kept apart. A run that ended `PARTIAL` because a required
stage failed can still be exactly reproducible — rerunning it would fail the same way,
which is useful. A run that completed every stage against an *unfingerprinted* data
source is **not** exactly reproducible, because nobody can prove the source has not
changed.

Unfingerprinted resources are the usual reason for `PARTIAL`. Only the caller can say
what a live object was; when they say nothing, that is recorded rather than papered over
with a digest of a `repr`.

---

## 15. Module 021 — the one place a search may happen

A plan reaches the optimiser by declaring **both** an `optimization` configuration
section **and** an `OPTIMIZATION` stage. Either without the other is refused, in both
directions:

- a stage with no section is a search whose space this layer would have to invent;
- a section with no stage is a search somebody switched off without removing its
  evidence.

`check_optimization_stage()` is called by the adapter immediately before the request is
built — not only by the plan checker — because a plan can be validated and then edited,
and the call into the optimiser is the last place the question can still be asked.

**The adapter builds no part of the request.** Not the search space, not the searcher,
not the objective, not the constraints, not the budget, not the selection policy. The
caller supplies a fully-formed `OptimizationRequest`; this layer runs it.

Module 021 is allowed to rank and select because it records every candidate it proposed —
the duplicates, the infeasible ones and the failures — and that count is the input to
every multiple-testing correction applied above it. When it returns a selection, it
travels in `ResearchResult.external_selections` **unchanged**, attributed to
`aqrp.optimization`, and `check_selection_is_external()` refuses one claiming any other
origin.

Aggregation itself ranks nothing. `ResearchResult` has no `best`, no `top_stage`, no
`sort_by_metric` and no `winner`; stages appear in canonical order and metrics are
recorded exactly as reported, never flattened into one namespace and never compared
across steps.

---

## 16. Module 022 — the record

Every research run produces a complete experiment record:

- the plan identity and version, with all ten configuration sections;
- the run identity, attempt and full lifecycle history;
- every stage as an artefact, and every artefact each stage produced;
- the lineage between them;
- configuration fingerprints, module versions, dataset identity, seeds;
- the execution policy and the termination state;
- the stated hypothesis and success criteria, as notes, recorded verbatim;
- a limitation note whenever reproducibility is not `EXACT`;
- a decision note naming Module 021 wherever a selection appears.

The projection is mechanical. `RUN_STATES` is a dictionary rather than a chain of
conditions, so no ending can quietly fall through to `COMPLETED`.

```python
from aqrp.experiments import ExperimentTracker
from aqrp.research import record_research_run

record_id = record_research_run(ExperimentTracker(), plan, result)
```

Module 022 is a witness and is never asked to do anything: this layer hands it payloads
and never asks it to compute, evaluate or judge — the boundary
[ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md) draws, seen
from the other side.

---

## 17. The guard

`aqrp.research.guard` enforces the boundary at three moments.

**At plan time** — `check_plan()` refuses a stage whose operation names a forbidden
capability, a `parameters` or `strategy` section describing a *space* rather than
*values*, and optimisation declared in one half only.

**At dispatch time** — `check_optimization_stage()` refuses a Module 021 call the plan
did not explicitly ask for.

**On the package itself** — `verify_no_search_surface()` walks `aqrp.research.__all__`
and every public method of every exported class (1,249 names at the time of writing) and
refuses any name matching a forbidden fragment. It fails if somebody adds
`select_best_stage` to this package in two years. A guard that has never been observed to
fail is not known to be a guard, so it is written to be run:

```bash
aqrp research verify --plan plan.json
```

The thirteen forbidden capabilities are in `FORBIDDEN_CAPABILITIES`, and the error quotes
them back.

The name-fragment list is deliberately blunt: it produces false positives, and that is
the right trade. The cost of a false positive is renaming a function; the cost of a false
negative is a search nobody recorded.

---

## 18. Stage handlers and the built-in adapters

A plan names an **operation** — a string. A `StageRegistry` maps that string to a
callable. The indirection is the point: a plan is a document, and a function object does
not survive being written to disk.

A handler is `Callable[[StageContext], StageOutcome]` — a plain function suffices.

```python
def measure(context):
    result = context.research.require("objects").get(context.input("backtest").artifact_id)
    return StageOutcome(
        artifacts=(context.artifact("performance", kind="performance_result", payload={...}),),
        metrics={"sharpe": 1.2},
    )
```

`default_registry()` returns the ten adapters onto the modules below:

| Operation                | Module | Requires from the context               |
| ------------------------ | ------ | --------------------------------------- |
| `dataset.build`          | 017    | `dataset_spec`, `dataset_source`        |
| `validation.check`       | 018    | the dataset, by declared input          |
| `strategy.resolve`       | 016    | `strategy_factory`                      |
| `backtest.run`           | 013    | `backtest_request_factory`              |
| `execution.summarise`    | 014    | the backtest result                     |
| `portfolio.summarise`    | 015    | the backtest result                     |
| `statistics.measure`     | 019    | the backtest result                     |
| `robustness.assess`      | 020    | `robustness_request_factory`            |
| `optimization.search`    | 021    | `optimization_request`                  |
| `record.write`           | 022    | a tracker on the research context       |

Registration is explicit and a name is claimed once: a silent overwrite would mean a run
executed something other than what its plan says, with nothing recording the
substitution. `check_plan()` resolves every operation at validation time, so a typo in
the ninth stage fails in the first second.

The registry is **not** a plugin system. There is no namespace scan, no entry-point
lookup and no import-by-convention.

---

## 19. The command line

```bash
aqrp research create --objective "..." --step build:dataset:dataset.build:out=dataset --out plan.json
aqrp research validate --plan plan.json
aqrp research run --plan plan.json
aqrp research status <rr-id>
aqrp research pause --plan plan.json --after check
aqrp research resume <rr-id> --plan plan.json
aqrp research cancel --plan plan.json --reason "..."
aqrp research show --plan plan.json
aqrp research lineage <rr-id>
aqrp research verify --plan plan.json
aqrp research operations
```

Every command honours `--json` and exits non-zero when it could not do what was asked, so
a scheduler branches on the outcome instead of scraping stdout. `research run` exits
non-zero for any ending but `COMPLETED`, and still prints the complete result: what
completed is real and is recorded.

There is no `--rank`, no `--best` and no `--sort-by-metric` in the group, and no flag that
would make the orchestrator choose what to run.

---

## 20. Worked example

The reference pipeline — dataset → validation → strategy → backtest → statistics →
robustness → record — executed end to end:

```python
from aqrp.experiments import ExperimentTracker
from aqrp.research import (
    FilesystemCheckpointStore,
    ResearchContext,
    ResearchObjectStore,
    ResearchOrchestrator,
    default_registry,
)

context = ResearchContext(
    resources={
        "objects": ResearchObjectStore(),
        "dataset_spec": spec,
        "dataset_source": source,
        "strategy_factory": lambda parameters: SmaCross(**parameters),
        "backtest_request_factory": build_request,
    },
    tracker=ExperimentTracker(),
    fingerprints={"dataset_source": "sha-of-the-vendor-extract"},
)

orchestrator = ResearchOrchestrator(
    registry=default_registry(),
    checkpoints=FilesystemCheckpointStore("var/research"),
)
result = orchestrator.run(plan, context)

print(result.state)  # ResearchRunState.COMPLETED
print(result.order)  # canonical, identical at any width
print(result.fingerprint())  # equal across reruns
print(result.reproducibility.level)  # ReproducibilityLevel.EXACT
print(result.lineage.orphans())  # ()
```

---

## 21. Known limitations

**Live objects do not survive a restart.** `ResearchObjectStore` is in-process. A resume
in a new process can reuse a completed stage's *artefact* — its identity, digest,
payload and lineage — but a downstream stage needing the live object behind it will find
it absent and say so. Persisting large objects is a storage concern that belongs below
this layer.

**Cancellation is cooperative.** A handler that never checks the token runs to
completion. This is deliberate; the alternative leaves half-written artefacts with no way
to tell.

**Concurrency is threads within one process.** A process pool would require every
handler, factory and configuration to be picklable, which a caller's factory frequently
is not. A caller who wants process-level parallelism implements the executor protocol
over their own pool; nothing else changes. Distributed execution is not in scope and no
infrastructure for it is introduced here.

**`stable_payload()` splits top-level keys only.** A clock-derived value nested inside a
foreign module's structure is that module's own shape, and reaching into it would mean
rewriting a payload rather than splitting one. A handler nesting a foreign `describe()`
splits it first, as `backtest.run` does.

**The name-fragment guard has false positives**, by design — see §17.

**A `RECORD` stage cannot close its own archive run.** The ending does not exist while a
stage of the run is executing, so the stage records the specification and its declared
inputs, and `record_research_run()` writes the ending afterwards.

**No Module 023 test suite exists yet.** Verification to date is the doctests in the
package, the architecture contract, and a manual end-to-end smoke check covering DAG
execution, ordering, determinism, parallel equivalence, optional and required failure,
budget exhaustion, checkpoint/resume, cancellation, lineage, the Module 021 guard and the
Module 022 record. A test suite is deferred by instruction, not by oversight.

---

## See also

- [ADR-0032](adr/0032-research-orchestration-is-module-023.md) — why orchestration is
  Module 023, ahead of the machine-learning layer
- [ADR-0033](adr/0033-orchestration-executes-a-plan-and-does-not-discover-one.md) — why
  orchestration is separate from optimisation, and what that costs
- [ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md) — Module 021's
  boundary, seen from below
- [ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md) — Module
  022's boundary, seen from below
- [`docs/OPTIMIZATION.md`](OPTIMIZATION.md), [`docs/EXPERIMENTS.md`](EXPERIMENTS.md)
