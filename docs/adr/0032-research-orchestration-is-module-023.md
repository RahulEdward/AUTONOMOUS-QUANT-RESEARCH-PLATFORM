# ADR-0032 — Research orchestration is Module 023, ahead of the machine-learning layer

* **Status.** Accepted
* **Date.** 2026-08-20
* **Supersedes.** Nothing.
* **Amends.** The roadmap ordinals 023 and 024, as
  [ADR-0030](0030-experiment-tracking-is-module-022.md) left them, and the declared
  dependencies of Modules 023, 025, 027, 029 and 033. Both modules moved were
  `planned`.

## Context

Modules 013 to 022 now produce results and record them. There is a backtest engine, a
cost model, a portfolio, a strategy framework, a dataset engine, a data validator, a
statistics engine, a robustness engine, an optimiser, and — since Module 022 — an
archive that can say where any of them came from.

There is still no way to *run a study*.

Everything the platform can do, it can do one call at a time. A person who wants to
build a dataset, validate it, resolve a strategy, replay it, measure it, perturb it
and record the lot writes a script. The script is not reviewed, is not fingerprinted,
has no budget, has no checkpoint, records nothing about its own order of operations,
and is thrown away. Every property the ten modules beneath it were built to have —
deterministic identity, complete lineage, honest trial counts, refusal to search
without declaring it — stops at the boundary of that script.

The roadmap put research orchestration at 024, behind the machine-learning layer at
023. Three things made that ordering wrong.

**Orchestration does not depend on the machine-learning layer.** Module 024's declared
dependencies were `[20, 21, 22, 23]`, and the fourth of those was `ml`. Nothing in an
orchestrator needs a fitted model: an orchestrator runs the stages a plan declares, and
a plan that declares a modelling stage reaches the modelling layer through the same
registered-handler mechanism as every other stage. The edge was an artefact of the
ordinal, not a real dependency — and it is the one edge that would have made the
orchestrator able to fit a model, which
[ADR-0033](0033-orchestration-executes-a-plan-and-does-not-discover-one.md) argues it
must never be able to do.

**The ordinals are a topological order of the dependency graph**, which the
architecture test `test_module_dependencies_point_at_earlier_modules` enforces.
Orchestration depends on Modules 020, 021 and 022 and on nothing above them. The
machine-learning layer depends on Modules 011 and 020. Both are satisfiable at 023;
ordering the one with the *later* real dependencies first buys nothing.

**Every module already built is currently used by hand.** Modules 017 to 022 each end
by producing an artefact and a fingerprint, and every one of those currently lands in
whatever a caller's script does with a return value. The recording layer arrived in
Module 022 and has, so far, nothing systematically feeding it: a record is written when
somebody remembers to write one. The orchestrator is what makes recording a
consequence of running rather than a discipline.

## Decision

**1. Research orchestration is Module 023 and owns `aqrp.research`.**

Its dependencies are `[20, 21, 22]`, narrowed from `[20, 21, 22, 23]`. The dropped
edge is `ml`, for the reason above.

**2. The machine-learning layer becomes Module 024.** Its scope, its package and its
dependencies are unchanged. It is still `planned`.

**3. Four dependent ordinals are corrected.** Module 025 (Knowledge Base) depended on
`[22, 24]`, meaning experiment tracking and research orchestration; it now depends on
`[22, 23]`. Module 027 (Autonomous Research Agents) depended on `[24, 25, 26]`; it now
depends on `[23, 25, 26]`. Module 029 (REST API) depended on `[24, 28]`; it now depends
on `[23, 28]`. Module 033 (Public SDK) depended on `[24, 28]`; it now depends on `[23,
28]`. No module's scope changes.

**4. The surrogate-model deferral moves with the module it names.**
[ADR-0029](0029-optimisation-searches-and-records-every-candidate.md) §6 defers
Bayesian optimisation to the machine-learning layer, which
[ADR-0030](0030-experiment-tracking-is-module-022.md) had renumbered to 023. It is now
024. The argument is unaffected: a fitted surrogate belongs to the machine-learning
layer wherever that layer is numbered. The passages in `ROADMAP.md`,
`architecture.yaml` and the optimisation CLI that say "Module 023" in that sense are
updated to say 024.

**5. Nothing else moves.** Modules 025 to 035 keep their ordinals.

## Consequences

**The standing change-control rule is untouched.** Both modules renumbered were
`planned`. No completed module (001–022) was renumbered, merged or removed. This is
the seventh renumbering the roadmap has taken — after ADRs 0006, 0009, 0010, 0012,
0026 and 0030 — and the same test suite that enforced the rule then enforces it now.

**Module 023 ships `complete` and Module 024 stays `planned`**, so the completed prefix
`001…023` remains contiguous, which `test_completed_modules_are_a_contiguous_prefix`
requires.

**The machine-learning layer will be built against an orchestrator that exists.** When
Module 024 arrives, a training pipeline is a declared stage in a research plan with a
seed, a budget, a lineage and a record, rather than a second orchestration mechanism
grown inside `ml`. That is the same argument ADR-0030 made about recording, one layer
up: a platform with two orchestration mechanisms has none, because the interesting
question is always about a study that crossed between them.

**The orchestrator can be given a modelling stage later without an import edge.**
Stages dispatch through a name-to-handler registry, so a Module 024 handler is
registered by the caller or by that module's own adapter module. `aqrp.research` will
still not import `aqrp.ml`, and the boundary in ADR-0033 forbids it permanently.

## Alternatives considered

**Leave the ordinals alone and build the ML layer first.** Rejected. It defers the
layer that makes every other module's output auditable in order to build the layer
whose central completion criterion — "every fit records seed, feature fingerprint and
data window" — is a recording-and-orchestration requirement. The same reasoning
ADR-0030 applied to the archive applies here to the thing that fills it.

**Keep the `ml` dependency and build orchestration at 024 anyway.** Rejected on the
substance rather than the ordering. An orchestrator that imports the modelling layer
can fit a model, and a model inside an orchestrator is a mechanism for choosing what to
run next from what the last run returned. That is a search, and a search in the layer
that also writes the record is the one form of it that leaves no trace. ADR-0033 makes
the argument in full.

**Append research orchestration as Module 036.** Rejected: it would put a dependency
edge pointing backwards from Modules 025, 027, 029 and 033, which is the one thing the
ordinals are supposed to prevent.
