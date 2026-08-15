# ADR-0012 — Renumber the roadmap for the session and resampling engines

* **Status:** accepted
* **Date:** 2026-08-07
* **Supersedes:** nothing
* **Amends:** [ADR-0010](0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md)

---

## Context

Module 008 was scoped as *Market Model & Trading Calendars* and given complexity
**M**: exchange calendars, session definitions, contract rolls, corporate-action
adjustment, and — per ADR-0010 §4 — the time-series store deferred from the
former Module 006.

Building it revealed that the estimate was wrong in a way that matters, and that
the scope contained two things that do not belong together.

**The session engine alone is an XL.** "Session definitions" understates it by
an order of magnitude. A usable engine needs: four reference frames and the
conversions between them; daylight-saving transition discovery, because the IANA
database does not expose its transition table through the standard library; the
two ill-defined local times, resolved by policy rather than by whatever the
standard library does; holiday *rules* rather than tables, so a question about
2031 can be answered; half days; per-asset-class catalogues for seven asset
classes; and — the part that actually forced the split — a **vectorised**
labelling path, because labelling seven million bars against eleven sessions one
at a time takes minutes and is therefore never done.

**Resampling was homeless and is not small either.** The roadmap assumed it
would appear inside whatever module needed it. It cannot: a daily bar reckoned in
UTC and one reckoned in New York disagree about which day a 22:00 print belongs
to, every day of the year, and the module that decides has to be named in the
record. It needs the session engine (for timezone conversion and for
session-anchored buckets) and every module above it needs *it*, which is the
definition of a module rather than a helper.

**Contract rolls and corporate actions are a different subject.** They are about
an instrument's *identity over time* — which contract a continuous series is
made of, what a split does to a price history — and they share no code with
"when is the market open". Keeping them in the same module was an accident of
both being "market model" work.

---

## Decision

Module 008 becomes **Market Session Engine** (owns `sessions`, complexity XL).

Module 009 becomes **Resampling Engine** (owns `resampling`, complexity L).

A new Module 010, **Instrument Lifecycle & Time-Series Store**, takes what the
old Module 008 was also carrying: contract rolls, corporate-action adjustment,
and the bar store ADR-0010 deferred. It is *planned*, not built.

Every module from the former 009 onward shifts up by two: the Indicator Engine
becomes 011, Deployment becomes 032. The roadmap is now **thirty-two modules**.

---

## Why the ordinals survive a fourth renumbering

[ADR-0009](0009-renumber-the-roadmap-for-logging-and-database.md) suggested that
a third renumbering should end the ordinals.
[ADR-0010](0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md)
§3 answered it and the answer holds here, so it is restated rather than
re-argued:

The ordinals are not identifiers. They are a **topological order of the
dependency graph**, and the graph's edges are the real content. Every
renumbering so far has been the graph asserting itself: something turned out to
be a dependency of something numbered below it, and the number moved because the
edge could not. Removing the ordinals would not remove the constraint; it would
only stop the constraint being visible in the table of contents.

What makes this safe is that the contract is executable.
`tests/architecture/test_contract.py` asserts that module dependencies point at
lower numbers and that the completed set is a contiguous prefix, so a renumbering
that broke the ordering would fail the build rather than being discovered in a
document review.

Three cheap properties keep the churn bounded, and all three held here:

* **Package ownership is stable.** `indicators` is owned by the Indicator Engine
  whatever its number is. No source file changed because of this renumbering.
* **The ledger is written by name, not by number.** `BUILD_LEDGER.md` sections
  carry both, and the name is the one that means something.
* **Renumbering is mechanical.** `architecture.yaml` is the source, and
  `aqrp architecture modules` prints the current state, so no reader has to
  trust a document that might be stale.

---

## What was rejected

**Keeping Module 008 as one XL module.** The session engine and the resampling
engine would have shipped as one 12,000-line package with two unrelated public
surfaces. More importantly, the *dependency* is one-directional and real —
resampling needs sessions, sessions needs nothing from resampling — and merging
them would have hidden that behind a package boundary, which is exactly the
thing the architecture contract exists to make visible.

**Putting resampling in `data` (layer 7).** It was tempting: the loader already
produces chunks, and a caller who wants hourly bars from minute data is usually
loading a file. It is wrong for the same reason the quality engine is wrong
there ([ADR-0011](0011-the-columnar-chunk-is-a-domain-type.md)): deciding where
a daily bar begins is a *judgement about markets*, not an I/O concern, and it
must be usable against a series an application assembled itself. It is also
wrong mechanically — `data` is layer 7 and `sessions` is layer 6, so a
resampler in `data` could use the session engine but nothing in the application
layer could use the resampler.

**Appending the two modules at 031 and 032.** This is what "never renumber"
would require, and it produces a roadmap whose reader has to hold the real
dependency order in their head because the printed order contradicts it. The
Indicator Engine depends on both; numbering it 011 and its dependencies 031 makes
the table of contents actively misleading.

**Dropping the contract-roll and corporate-action work silently.** It was in the
old Module 008's deliverables and is not in the new one's. Losing it in a
renumbering would be the worst outcome available, so it has a numbered home
(010) and a line in the roadmap, and this record says where it went.

---

## Consequences

* `architecture.yaml` declares 32 modules; `sessions` and `resampling` are new
  packages in layer 6 (application).
* `tests/architecture/test_contract.py` asserts the completed prefix is 1–9.
* Modules 001–007 are unchanged. No source file outside the two new packages,
  the configuration models and the CLI was touched.
* ADR-0010's deferral of the time-series store now points at Module 010 rather
  than Module 008.

### The standing rule this establishes

The roadmap's shape is allowed to change, and the four renumberings show that it
must be. What this record fixes is the *asymmetry* between growing it and
shrinking it, which from here is binding:

**Creating a module, or splitting one that turned out to hold two subjects,
needs only the ordinary record** — `architecture.yaml`, `ROADMAP.md`,
`PROJECT_STATUS.md` and a `CHANGELOG.md` entry. The architecture decides the
shape and the roadmap follows it.

**Merging, removing or renumbering a module that is already *complete* requires
an ADR**, stating four things:

1. the reason, as a failure the current shape causes rather than a preference;
2. the impact — every module, package, document and public name affected;
3. the migration plan — what a reader of the old numbering does;
4. what remains backward compatible.

A changelog entry does not satisfy this. A delivered module has results, records
and documents pointing at it, and its number appears in the build ledger and in
every ADR written since; adding to the roadmap costs a reader nothing, while
rewriting what a delivered module *was* costs them the ability to read anything
written before the change.

**A module count is never an architectural reason.** Merging to preserve a round
number produces one package with two unrelated public surfaces and a real
dependency hidden inside it — the failure the layer contract exists to prevent.
Separation of concerns decides; the ordinals follow the dependency graph.

Recorded in [`docs/ARCHITECTURE.md` §6](../ARCHITECTURE.md),
[`docs/DEVELOPMENT_WORKFLOW.md` §7](../DEVELOPMENT_WORKFLOW.md) and
[`CONTRIBUTING.md`](../../CONTRIBUTING.md) rule 6.
