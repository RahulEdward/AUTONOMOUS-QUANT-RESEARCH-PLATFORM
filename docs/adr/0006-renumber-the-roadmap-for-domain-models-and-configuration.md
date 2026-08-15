# ADR-0006 — Renumber the roadmap; add the research and benchmark profiles

* **Status:** Accepted
* **Date:** 2026-08-04
* **Module:** 002, 003
* **Amends:** [ADR-0003](0003-layered-configuration-with-a-typed-frozen-model.md)

## Context

Two decisions are recorded together because they arose from the same directive
and one follows from the other.

**The roadmap numbering changed.** Module 001 published a 25-module roadmap in
which Module 002 was the Data Layer and Module 003 was the Market Model. The
platform owner subsequently specified Module 002 as *Core Types & Domain Models*
and Module 003 as *Configuration Engine*. Those are different modules, and both
sit *earlier* in the dependency order than the data layer: the data layer
produces `BarSeries` and consumes `Dataset`, so the domain model must exist
first, and every module reads configuration.

The published roadmap was therefore wrong about ordering, not merely about
labels. Leaving it and appending the new modules at 026 and 027 would have left
Module 004 depending on modules numbered above it.

**The profile set was specified as five.** ADR-0003 fixed the set at three -
`development`, `testing`, `production` - and argued explicitly that "staging"
and "demo" differ only in values, which layered YAML already handles. The
directive added `research` and `benchmark`.

## Decision

**Renumber the roadmap.** Modules 002 and 003 are now Core Types & Domain Models
and Configuration Engine. Every previously declared module shifts by two: the
old 002 (Data Layer) becomes 004, and the roadmap runs to 027. Dependencies were
remapped, and `tests/architecture/` verifies that the completed set is a
contiguous prefix and that no completed module depends on unfinished work.

**Extend the profile set to five**, and revise ADR-0003's reasoning rather than
quietly contradicting it. The earlier argument stands for `staging` and `demo`
and does not stand for these two, because each carries a *behavioural* guarantee
that the platform enforces in code, not merely a different set of values:

| Profile | Guarantee enforced |
|---|---|
| `research` | Output is durable and the seed is fixed, so a session's results can be re-derived. Distinct from `development`, whose output is disposable. |
| `benchmark` | `is_deterministic` is true: `ConfigValidator` refuses caching and refuses more than one worker, whatever the YAML or the environment says. |

`Profile.is_deterministic` and `Profile.keeps_output` are the concrete
expression of that. A profile that is only a bundle of values does not need
those predicates; these two do, and code branches on them.

## Alternatives considered

**Append the new modules at 026 and 027 and leave the numbering alone.**
Rejected. Module 004 (Data Layer) would then depend on Module 026 (Domain
Models), and the roadmap's dependency ordering - which the contract checker
enforces - would be violated. The checker would have had to be weakened to
accommodate a roadmap that was wrong.

**Keep three profiles and express research and benchmark as override files.**
Rejected for `benchmark` specifically. A benchmark run with caching left on
measures the cache; with parallelism left on it measures the scheduler. Those
are easy mistakes to make one flag at a time and impossible to make by selecting
a profile, and the validator can only enforce them if the *intent* is nameable.
`research` alone would have been a marginal call; it was accepted for symmetry
once `benchmark` was, and because "is this output disposable?" is a question
several later modules need to ask.

**Treat the directive as a rename of the existing 002/003.** Rejected as
dishonest. The Data Layer and the Market Model are still to be built; recording
them as renamed would lose two modules of planned work.

## Consequences

**Positive.** The dependency order is correct: the domain model and the
configuration engine precede everything that reads them. `benchmark` cannot be
misconfigured into measuring the wrong thing. `research` gives durable-output
semantics a name that later modules can branch on.

**Negative.** Published module numbers moved, which invalidates any external
reference to "Module 002" written between the two prompts. This ADR and the
changelog entry are the record of that. Two more profiles is two more
configurations to keep working; both are covered by the profile sweep in
`tests/unit/test_config_engine.py`.

**Neutral.** The three original profile values are unchanged and still resolve,
so nothing that selected `development`, `testing` or `production` is affected.
`tests/unit/test_config_engine.py::TestProfiles::test_the_module_001_profiles_are_unchanged`
pins that.

## Backward compatibility

No Module 001 public API changed. `Profile` gained members, which is additive;
`PlatformConfig` gained `schema_version` and `modules`, both with defaults; the
loader, the models and the CLI behave identically for any input that worked
before. The compatibility rule in `CHANGELOG.md` is intact.
