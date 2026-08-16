# ADR-0024 — The research dataset engine is Module 017

**Status.** Accepted (Module 017).
**Supersedes.** Nothing. **Extends.**
[ADR-0013](0013-split-the-instrument-lifecycle-module.md).

---

## Context

The platform reached the end of Phase III with trading logic that is declared,
executed, costed and risk-bounded. What it did not have is a *dataset*: a named,
described, fingerprinted body of instrument × timestamp × column data that a
research experiment can be defined against and re-created from a record.

Every module from here up needs one, and each needs the same one:

* validation splits a dataset chronologically and must prove nothing crossed the
  boundary;
* the machine-learning layer needs a feature matrix with its labels separated
  from its predictors and its splits purged and embargoed by construction;
* experiment tracking records which data produced a result and refuses a re-run
  whose data no longer matches;
* research orchestration runs studies whose only shared substrate is the data.

Without a module that owns it, each of those four builds its own. Four
alignments, four missing-data policies, four warm-up accountings and four
feature/label conventions — all of them plausible, none of them comparable, and
the disagreements between them invisible in every artefact the platform produces.

That establishes the module. What it does not establish is its *number*, and the
number is the decision this record exists for.

The ordinals in `architecture.yaml` are a topological order of the dependency
graph, and `forbid_later_modules` derives every research boundary from them. A
dataset engine depends on Modules 006, 008, 009, 010, 011 and 012, and Modules
018 onwards depend on *it*. Both halves of that sentence have to be expressible
as "a smaller number, then a larger one".

## Options considered

**1. Append it as Module 034, after the time-series store.** The placement
ADR-0013 chose for the store, and the argument that justified it there does not
transfer. ADR-0013 could append because *nothing depends on* the store: every
module through 032 is specified against `BarChunk`. Here the reverse is true —
validation, ML, experiment tracking and research orchestration all consume
datasets, so `depends_on` for Modules 019–023 would have to name 034 and the
contract's own test, `test_module_dependencies_point_at_earlier_modules`, would
fail. Appending would not be a compromise; it would be a contradiction the
checker catches on the first commit. Rejected.

**2. Merge it into an existing module.** Module 011 owns feature computation and
Module 021 will own experiment records, and either could be stretched to hold a
dataset. Rejected on the same grounds ADR-0013 gives for the instrument
lifecycle: a dataset is a *research artefact with an identity*, a feature is a
*computation*, and an experiment record is a *result*. One package with two
public surfaces and a real dependency hidden inside it is precisely what the
layer contract exists to prevent. It would also make Module 011 — already
complete — grow a second subject, which the change-control rule treats as the
expensive kind of change.

**3. Insert it at 017 and shift the planned modules to 018–034.** Accepted.

## Decision

A new **Module 017 · Research Dataset Engine** owns the `datasets` package in
layer 6, depends on Modules 006, 008, 009, 010, 011 and 012, and is inserted at
ordinal 17. Every module previously numbered 017–033 moves up by one, to
018–034, and every `depends_on` edge naming one of them moves with it.

**No completed module is renumbered, renamed, merged or removed.** Modules 001
through 016 keep their ordinals, their names, their packages and their
dependencies exactly as delivered. This is the condition the standing rule in
[`ARCHITECTURE.md`](../ARCHITECTURE.md#the-roadmap-may-grow-freely-and-may-not-shrink-quietly)
places on a renumber, and it is why this change needs only the ordinary record —
a changelog entry and this ADR — rather than the four-part impact statement a
completed module's renumber would demand.

The seventeen modules that move are all `planned`: none has shipped a line of
code, a result, a report or a decision record pointing at its number. What
changes is a table, a document and seventeen package docstrings that say
"Module 0NN — planned".

The insertion is what the ordinals are *for*. This is the fifth renumbering, and
the reason is the same as the previous four: the roadmap's edges must point at
earlier modules, and this dependency runs from the research layers to the data
they are defined against.

## Consequences

**The dependency graph stays topological, and the boundaries stay self-
maintaining.** `datasets` at 17 is a later module than `strategies` at 16, so
Module 016's `forbid_later_modules` already forbids a strategy from importing a
dataset — which is the correct direction and required no new declaration.
Symmetrically, Module 017's own boundary
([ADR-0025](0025-a-dataset-is-constructed-not-searched.md)) forbids every module
above it, including ones that do not exist yet.

**Seventeen planned modules have new numbers.** Performance statistics is 018,
validation 019, optimisation 020, ML 021, experiment tracking 022, research
orchestration 023, and so on to the columnar time-series store at 034. Prose in
completed modules' *ledger entries* is not revised — the build ledger records
what was true when each module closed and is not rewritten — so a reader of
Module 013's entry will find it naming "Modules 016 and 018–025". The forward
references in `ARCHITECTURE.md`, `ROADMAP.md`, `PROJECT_STATUS.md` and the
boundary reasons in `architecture.yaml` are updated, because those describe the
present.

**The module count is 34 and that is not a fact anybody should rely on.**
Preserving a count is never an architectural reason; separation of concerns
decides and the ordinals follow. This record exists so that a reader who
remembers "statistics is 017" can find out, in one place, when and why it stopped
being.

**A dataset now has one definition.** Alignment, missing data, adjustment,
warm-up, feature/label separation, splits, identity and provenance are decided
once, in one module, and every research layer above inherits the same answers.
The four divergent implementations this module exists to prevent are the cost of
not having done it.
