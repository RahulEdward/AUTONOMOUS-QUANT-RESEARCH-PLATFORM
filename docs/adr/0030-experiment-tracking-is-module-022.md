# ADR-0030 — Experiment tracking is Module 022, ahead of the machine-learning layer

* **Status.** Accepted
* **Date.** 2026-08-20
* **Supersedes.** Nothing.
* **Amends.** The roadmap ordinals 022 and 023, as
  [ADR-0026](0026-data-validation-is-module-018.md) left them, and the declared
  dependencies of Modules 022, 025 and 028. Both modules moved were `planned`.

## Context

Modules 013 to 021 now produce results: a backtest, a cost model, a portfolio, a
strategy, a dataset, a validation report, a performance table, a robustness
report, and — since Module 021 — a search over hundreds of candidates. Every one
of those is a number somebody will eventually quote.

Nothing yet records where any of them came from.

That is not an inconvenience; it is the platform's stated purpose left unbuilt.
The `aqrp.ports.experiments` docstring has said since Module 001 that *a result
that is not recorded with enough information to reproduce it does not count*, and
every module since has ended its own scope with some version of "this is recorded
for the layer above". Module 021 in particular records every candidate it tried
precisely so that a later layer can correct for the number of trials — and there
is no later layer holding the trial counts.

The roadmap put experiment tracking at 023, behind the machine-learning layer at
022. Three things made that ordering wrong.

**The dependency edge runs the other way.** Module 022 as it stood — the ML layer
— was specified as "modelling under the platform's reproducibility rules: every
fit records seed, feature fingerprint and data window; a stored model reproduces
its recorded predictions exactly". Those are recording requirements. Building the
module that must satisfy them before the module that defines them means either
building a second, private recording mechanism inside `ml` and reconciling it
later, or shipping an ML layer whose central completion criterion is deferred.

**The ordinals are a topological order of the dependency graph**, which the
architecture test `test_module_dependencies_point_at_earlier_modules` enforces.
Experiment tracking depends on the kernel, the domain model, configuration and
logging, and on nothing above them (see §3). The machine-learning layer depends on
Modules 011 and 020. Ordering the shallower module after the deeper one is
permitted by the contract but is not what the ordinals are for.

**The archive is what the seven modules already built are worth.** Modules 017 to
021 each end by producing an artefact and a fingerprint; those artefacts currently
land in whatever the caller does with a return value. Every day the recording
layer is deferred is a day of results with no lineage, and lineage cannot be
reconstructed afterwards — that is the whole point of it.

## Decision

**1. Experiment tracking is Module 022 and owns `aqrp.experiments`.**

Its name changes from *Experiment Tracking & Reproducibility* to **Experiment
Tracking & Research Records**. The second half of the old name promised
re-execution; §4 says why that promise moved.

**2. The machine-learning layer becomes Module 023.** Its scope, its package and
its dependencies are unchanged. It is still `planned`.

**3. The declared dependencies of Module 022 are `[1, 2, 3, 4]`**, narrowed from
the `[2, 3, 5, 19]` the roadmap had recorded for it.

Module 005, the database layer, is *not* a dependency: the reference storage is a
dictionary and the durable storage is a directory of canonical JSON files, both
standard library, behind a `RecordStore` protocol that a SQLite or relational
implementation can satisfy later. A recording layer that required a database
server to be running would stop recording whenever the server was down, and the
run that broke because the archive was unavailable is exactly the run that most
needed recording.

Module 019, performance statistics, is *not* a dependency either, and that is the
substantive half of this decision — it is argued in
[ADR-0031](0031-module-022-records-research-and-does-not-perform-it.md). In short:
metrics arrive as canonical payloads, so the recording layer never imports the
measuring layer.

**4. Two dependent ordinals are corrected.** Module 025 (Knowledge Base) depended
on `[23, 24]`, meaning experiment tracking and research orchestration; it now
depends on `[22, 24]`. Module 028 (Reporting & Charting) depended on `[19, 23]`
for the same reason; it now depends on `[19, 22]`. Neither module's scope changes.

**5. Nothing else moves.** Modules 024 to 035 keep their ordinals. Module 024
depended on `[20, 21, 22, 23]` before this record and depends on `[20, 21, 22,
23]` after it — it needs both the recording layer and the modelling layer, and the
pair is unchanged as a set.

## Consequences

**The standing change-control rule is untouched.** Both modules renumbered were
`planned`. No completed module (001–021) was renumbered, merged or removed. This
is the sixth renumbering the roadmap has taken — after ADRs 0006, 0009, 0010, 0012
and 0026 — and the same test suite that enforced the rule then enforces it now.

**Module 022 ships `complete` and Module 023 stays `planned`**, so the completed
prefix `001…022` remains contiguous, which
`test_completed_modules_are_a_contiguous_prefix` requires.

**Bayesian optimisation is still deferred, and its home moved with the module.**
[ADR-0029](0029-optimisation-searches-and-records-every-candidate.md) §6 defers
surrogate-model search to "Module 022" on the grounds that a surrogate is a fitted
model. It is now Module 023. The argument is unaffected: a fitted model belongs to
the machine-learning layer, wherever that layer is numbered. Four passages in
`ROADMAP.md`, `architecture.yaml` and the optimisation CLI say "Module 022" in
that sense; they are updated to say 023.

**The reproducibility layer arrives before the layer that consumes it.** Module
024 (Research Orchestration) can now be built against a recording layer that
exists, rather than against a promise.

## Alternatives considered

**Append experiment tracking as Module 036.** Rejected: it would put a dependency
edge pointing backwards from Modules 024, 025 and 028, which is the one thing the
ordinals are supposed to prevent.

**Build the ML layer first, as planned, with its own recording.** Rejected. It
produces two archives — one inside `ml`, one built later — and a platform with two
provenance mechanisms has none, because the interesting question is always about a
result that crossed between them.

**Leave the ordinals alone and mark Module 023 complete out of order.** Rejected:
it breaks the contiguous-prefix invariant, which exists so that "complete" means
"and everything it rests on is complete too". Suppressing that test to avoid
writing this record would be the change worth objecting to.
