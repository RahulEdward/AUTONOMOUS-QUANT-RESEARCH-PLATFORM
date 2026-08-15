# ADR-0001 — Layered architecture with an executable contract

* **Status:** Accepted
* **Date:** 2026-08-03
* **Module:** 001
* **Supersedes:** —

## Context

The platform is expected to grow past half a million lines over several years,
across subsystems with very different rates of change: the domain model will
barely move, vendor adapters will churn constantly, and research methods will be
rewritten as the literature moves.

Without an enforced structure, three things happen reliably in a codebase of
that shape. Business logic acquires dependencies on infrastructure, so nothing
can be tested without a database. Import cycles appear, so initialisation order
becomes significant and modules cannot be understood in isolation. And the
architecture document diverges from the code, at which point it is worse than
useless — it is confidently wrong.

## Decision

Adopt a layered architecture (Clean Architecture / ports and adapters) with
dependencies pointing strictly inward, and **declare the layering in a
machine-readable contract that is checked on every commit.**

`architecture.yaml` declares the layers, the packages in each, what each may
import, and which roadmap module owns each package. `aqrp.architecture` parses
the source with `ast` and reports layer violations, import cycles, undeclared
packages and missing packages. It runs in four places: pre-commit, CI, the test
suite, and `aqrp architecture check`.

Two consequences are deliberate:

* Adding a package requires editing the contract, so it is a decision visible in
  review rather than a side effect of creating a directory.
* Imports guarded by `TYPE_CHECKING` still count for layering — a type
  dependency is a design dependency — but are excluded from cycle detection,
  where they impose no real ordering constraint.

## Alternatives considered

**Convention and code review.** Rejected. Conventions decay under deadline
pressure precisely when the architecture matters most, and a reviewer cannot
hold an eleven-layer dependency table in their head across a large diff.

**`import-linter` as a third-party dependency.** Rejected, narrowly. It would
have covered layering, but not package registration or module ownership, and it
would have meant a second place where structure is declared. Writing ~400 lines
against `ast` gave one contract file that serves the checker, the CLI and the
generated documentation — and made the checker itself testable platform code.

**Enforcing at runtime with import hooks.** Rejected. Runtime enforcement fails
at the worst moment, imposes a permanent cost on every import, and cannot see a
violation on a code path that has not run.

**A flat package with naming conventions.** Rejected. Nothing prevents the
dependency that matters, and there is no artefact to point at in review.

## Consequences

**Positive.** The architecture cannot silently decay. New contributors learn the
structure from a file rather than from a reviewer. The layer table is the source
for the CLI, the tests and the documentation, so those cannot disagree.

**Negative.** Adding a package takes a few extra minutes. Occasionally the
checker is right and inconvenient — a legitimate import must be restructured or
the contract deliberately changed.

**Neutral.** The checker is itself platform code, with its own tests.

## Validation

The contract proved its value during Module 001. `aqrp.observability.logging.setup`
imported `aqrp.config.models`, which the original single `platform` layer had
forbidden between siblings. The checker caught it, and the resolution was to
split the layer rather than to weaken the rule — see
[ADR-0005](0005-split-configuration-and-observability-layers.md).
