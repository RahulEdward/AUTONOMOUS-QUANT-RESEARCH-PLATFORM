# ADR-0037 — The memory engine vocabulary is extended, not replaced

* **Status.** Accepted
* **Date.** 2026-08-24
* **Supersedes.** Nothing.
* **Amends.** Module 026's delivered vocabulary and public surface. It adds five memory
  types, five relationship roles and one role alias, a rejection vocabulary, two identity
  registers, three contract value objects, one structured record extension and two new
  records. It changes no existing identifier, removes no existing name and relaxes no
  existing refusal. It also records why a revised memory-engine contract that arrived
  numbered "Module 027" was implemented **as an extension of Module 026** rather than as a
  new module.

## Context

A revised memory-engine contract was supplied on 2026-08-24. It is recognisably the same
contract Module 026 was built against — the same prohibitions, the same insistence on
provenance, immutability, deterministic recall and explicit retention — renumbered, and
with a handful of clauses that the delivered module did not fully satisfy.

Two things about it needed deciding before anything could be written.

### It arrived numbered 027, and 027 is taken

The revision is headed "Module 027 — Memory Engine". In this platform the memory engine
**is Module 026**, complete since 2026-08-22, and Module 027 is *Autonomous Research
Agents* — the consumer this module exists to serve, and a module whose defining
capability (an agent loop) the revised contract forbids the memory engine in as many
words (rev. §3, rev. §25).

Three options were available.

1. **Renumber Module 026 to 027.** Rejected. Module 026 is complete, and no completed
   module in this platform has ever been renumbered; the roadmap's own record of every
   renumbering (`docs/PROJECT_STATUS.md`) exists because that rule is load-bearing. It
   would also vacate 027 and then immediately re-occupy it with a different module,
   leaving every existing reference to "Module 027 · Autonomous Research Agents"
   pointing at a memory engine.
2. **Build a second memory package at 027.** Rejected, and rejected on the revised
   contract's own terms: rev. §1 says *do not duplicate identity, provenance,
   serialization, artifact or knowledge primitives*, and rev. §21 says do not grow a
   second store. A second memory package would be all three at once. It would also
   double every refusal the guard enforces, and a prohibition enforced in two places
   drifts.
3. **Extend Module 026 against the revised contract.** Chosen.

The third is the only one that satisfies the revised contract's own §1 while leaving the
completed-module record intact. The gap it had to close was real and is listed below; the
work was not a no-op, and reporting it as one would have been wrong.

### What the delivered module did not have

Audited clause by clause against the revision:

| Revised clause | State before | Gap |
|---|---|---|
| rev. §4 — contract names | 13 of 17 present | `MemoryIdentity`, `MemoryLink`, `MemoryRecall`, `MemoryAnnotation` absent |
| rev. §4 — memory types | 6 of 11 present | `EXPERIENCE`, `OBSERVATION`, `HYPOTHESIS`, `REJECTION`, `LIMITATION` absent |
| rev. §6 — experience model | absent | no record for "what was tried, and how it came out" |
| rev. §7 — failure memory | 7 of 15 fields | failure kind, triggering conditions, affected component, source artifact, severity, resolved, resolution reference, recurrence count absent |
| rev. §9 — rejection memory | absent | no record, no kind vocabulary |
| rev. §13 — relationships | 3 of 10 roles | `caused_by`, `reproduces`, `resolved_by`, `references`, `recurs_with` absent; no acyclicity check; no duplicate-conflict check |
| rev. §15 — retention states | 4 of 4 present | none |
| rev. §29 — forbidden names | 49 fragments | `optimal`, `profitab`, `recommend`, `winner` not among them |

Everything else the revision requires — deterministic clock-free identity, immutable
versioning, provenance, deterministic recall with explicit ordering, retention states,
snapshots, canonical JSON, the backend-independent store, knowledge and research
integration through opaque identifiers, and the machine-enforced boundary — was already
delivered and was left alone.

## Decision

**Module 026 is extended in place. Nothing is renumbered, merged or removed.**

### 1. Five memory types are added, and the enum now answers two questions openly

`MemoryType` goes from eleven members to sixteen: `EXPERIENCE`, `OBSERVATION`,
`HYPOTHESIS`, `REJECTION`, `LIMITATION` join the existing eleven.

The docstring now states what was previously implicit — four members (`WORKING`,
`EPISODIC`, `SEMANTIC`, `PROCEDURAL`) name a *layer* and twelve name what the memory *is*.
They stay in one enum because a record carries exactly one kind, and a caller made to
supply two would supply the second one wrongly.

There is still no `OTHER` and no `GENERIC`, and still nothing that assigns a type by
reading content.

### 2. `CONFIRMS` is an alias, not a sixteenth role

`ReferenceRole` gains `CAUSED_BY`, `REPRODUCES`, `RESOLVED_BY`, `REFERENCES` and
`RECURS_WITH` as real members, and `CONFIRMS` as an **alias of the existing `SUPPORTS`**
(`ReferenceRole.CONFIRMS is ReferenceRole.SUPPORTS`).

The revision names `confirms`; this vocabulary already had `SUPPORTS`, meaning the same
thing. Adding both as distinct members would put two names on one relation, and a store
holding both would answer "what confirms this?" differently depending on which name the
author happened to pick. The alias gives the revision's vocabulary without the ambiguity.

`related_to` maps to the existing `RELATES_TO`; `REFERENCES` is added as a *directional*
role distinct from it, because a citation runs one way and a general association runs
both, and collapsing the two loses the direction in every case where it mattered.

### 3. Relationships become first-class, and refuse four things without repairing any

`aqrp.memory.relations` is new. `MemoryLink` carries a source, a target, a role, a target
kind and an `mn-` identity derived from all four — with **endpoints sorted for symmetric
roles**, so one disagreement recorded by both parties is one edge, and left in order for
directional roles, because reversing one reverses the claim.

`ReferenceRole.is_acyclic` names the six roles a cycle contradicts: `DERIVED_FROM`,
`SUPERSEDES`, `CORRECTS`, `CAUSED_BY`, `REPRODUCES`, `RESOLVED_BY`. Under symmetric roles
every recorded pair is trivially a cycle, so refusing those would refuse the vocabulary.

Four refusals, and **none of them repairs anything** (rev. §13): blank endpoints and
forbidden self-relations at construction; incompatible duplicate edges via
`check_no_conflicting_links`; cycles via `check_links_acyclic`. Every one raises
`MemoryRelationError` naming the edges and leaves the choice with whoever recorded them.
`_find_cycle` walks in sorted order so the same graph always reports the same cycle.

`INCOMPATIBLE_ROLE_PAIRS` has two entries and is meant to stay short. A longer list would
start encoding which combinations are *unlikely* rather than which are *impossible*, and
an unlikely combination is exactly the kind of thing a research record exists to preserve.

**Nothing infers an edge.** `collect_link_conflicts` enumerates conflicts among links
somebody recorded; there is no function that reads two memories and decides they
disagree, because deciding that is deciding what they mean.

### 4. Failure memory carries the eight fields rev. §7 asks for, and counts nothing itself

`FailureRecord` gains `failure_kind`, `triggering_conditions`, `affected_component`,
`source_artifact_id`, `stated_severity`, `resolved`, `resolution_reference` and
`recurrence_count`. Every one defaults, so every existing construction still builds.

Three choices inside that:

* **`failure_kind` and `stated_severity` are free text, not enumerations.** Research
  failures are open-ended and a closed list would need an `OTHER` member that swallowed
  the interesting ones. A numeric severity invites a sort, a sort invites a threshold, and
  a threshold is a decision this layer must not make.
* **`resolved` without `resolution_reference` is refused.** A failure recorded as fixed
  with nothing naming the fix is the record that stops a later reader checking.
* **`recurrence_count` is supplied and never maintained.** Nothing increments it and
  nothing scans the store for repeats. rev. §7 forbids repeated failures becoming rules,
  and an engine that maintained this number would be performing the counting half of
  exactly that.

### 5. Rejection memory exists, and returns no survivors

`RejectionRecord` carries what was rejected, a `RejectionKind`, context, evidence, a
**required** reason, the source result and a caller-supplied timestamp. `RejectionKind` is
the closed five-member list rev. §9 names.

The reason is required for the same argument that makes a lesson's limitations required:
the field easiest to omit is the one a later reader most needs, and by then the author has
moved on.

**There is no method that reads the rejections and returns what remains.** Elimination is
selection performed backwards, and rev. §9 and rev. §11 forbid this layer performing it in
either direction.

### 6. Experience is a record whose defining feature is a missing field

`ExperienceRecord` carries what happened, a required outcome, the conditions, and opaque
identifiers for experiment, run, dataset, dataset version, model configuration, strategy
and artifacts.

It has **no `conclusion` key and no method that would fill one**. rev. §6's example is the
whole argument: "experiment X produced instability under condition Y" is an experience;
"therefore remove feature X" is a `LessonRecord` somebody wrote. They are separate classes
so the step between them has to be taken deliberately by an author rather than happening
inside a constructor.

### 7. Three contract value objects, and two new identity registers

* **`MemoryIdentity`** — the item/version/revision trio, validating *shape, not existence*.
  Whether the store holds them is the store's question; this never goes and looks.
* **`MemoryAnnotation`** — the three authored fields (`summary`, `tags`,
  `stated_confidence`) as one value, with the fingerprint that was already folded into
  every version identity. It holds **exactly** those three: a fourth field would change
  every version identifier in every store.
* **`MemoryRecall`** — the citable record that a recall happened, with the returned order
  **inside** its `mr-` identity and no clock in it, so a recall is replayable.

Two registers are added: `mn-` for links and `mr-` for recalls. Thirteen becomes fifteen.

**`MEMORY_ENGINE_VERSION` and `MEMORY_SCHEMA_VERSION` are deliberately not bumped.** They
are bumped when a change could alter the identifier an unchanged input derives. Adding
enum members, adding registers and adding defaulted record fields does none of that, and
the full suite passing unchanged is the evidence. Bumping them would have invalidated every
existing snapshot for no reason.

### 8. Four more forbidden name fragments

`optimal`, `profitab`, `recommend` and `winner` join `FORBIDDEN_NAME_FRAGMENTS`, which
rev. §29 names explicitly. Fifty-three fragments now, checked against 1,981 public names.

### 9. Documentation cites two contract revisions, and says which

`docs/MEMORY.md` used bare `§n` throughout for the original contract. Passages written
against the revision use **`rev. §n`**, and the document says so at the top. The two
revisions number their clauses differently — the original's §15 is retrieval, the
revision's §15 is retention — so an unmarked reference would be actively misleading.

## Consequences

**The boundary is unchanged.** `memory-remembers-and-does-not-decide` in
`architecture.yaml` already forbids every package rev. §25 names, `forbid_later_modules`
already covers Module 028+, and `aqrp.memory` still imports exactly one application
package (`aqrp.knowledge`) from exactly one module (`knowledge_link`). Nothing added here
imports anything new.

**No existing identifier changed.** The full suite passes at 4,953 tests with no
modification to any test.

**The refusals got wider, never narrower.** Five new memory types are five new things a
caller can *record*, not five new things the engine can conclude. The relationship module
adds four ways to be refused and no way to be repaired. The guard gained four fragments
and lost none.

**Dedicated tests remain deferred.** The revision's own §27 says explicitly not to create
a Module 027 test suite, and Module 026 shipped build-only. What was actually run is in
`docs/BUILD_LEDGER.md`. **Build verification is not equivalent to full behavioural
proof**, and the extension does not change that.

**Two clauses of the revision were satisfied by declining to add something.** rev. §12
permits a caller-supplied relevance field; none was added, because `relevance` is a
forbidden name fragment in this package and ADR-0036 withdrew relevance ranking on the
argument that an agent acting on a silently-ordered view of memory produces reasoning that
looks sound and rests on a selection nobody recorded. rev. §12's other four sentences
forbid embeddings, vector search, learned relevance and LLM calls; all four were already
enforced and remain so.

## Alternatives considered

**Renumber Module 026 to 027.** Rejected — see Context. The platform's rule that a
completed module is never renumbered exists precisely so that a document written in 2026
still refers to the same thing in 2029.

**Create `aqrp.memory027` alongside `aqrp.memory`.** Rejected. It violates the revision's
own §1 and §21, doubles every refusal, and guarantees the two copies drift.

**Add `CONFIRMS` as a distinct role.** Rejected. It is `SUPPORTS` under another name, and
two names for one relation is a store that answers the same question two ways.

**Make `stated_severity` an ordered enum.** Rejected. An ordered severity is sortable, a
sortable severity gets sorted, and a sorted list of failures is a ranking this module must
not produce.

**Auto-maintain `recurrence_count` by matching failures on a duplicate key.** Rejected,
and this was the closest call, because the mechanism already exists (`duplicate_key`) and
it would be genuinely useful. It is the counting half of "repeated failures become rules",
and rev. §7 forbids the whole. A caller that wants the count can compute it from an
explicit query and record the number it saw.

## Related

* [ADR-0036 — Memory remembers and does not decide](0036-memory-remembers-and-does-not-decide.md)
* [ADR-0035 — Knowledge is stored and not concluded](0035-knowledge-is-stored-and-not-concluded.md)
* [MEMORY.md](../MEMORY.md)
* [ROADMAP.md](../ROADMAP.md)
