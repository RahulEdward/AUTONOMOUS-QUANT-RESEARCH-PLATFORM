# ADR-0039 — The knowledge base gains a claim model, and still concludes nothing

* **Status.** Accepted
* **Date.** 2026-08-24
* **Supersedes.** Nothing.
* **Amends.** Module 025's delivered vocabulary and public surface. It adds three
  enumerations, three relation kinds, two identity registers, seven records and
  eleven named lookups. It changes no existing identifier, removes no existing
  name and relaxes no existing refusal. It also records why a revised
  knowledge-engine contract that arrived numbered "Module 028" was implemented
  **as an extension of Module 025** rather than as a new module.

## Context

A revised knowledge-engine contract was supplied on 2026-08-24. It is recognisably
the contract Module 025 was built against — the same insistence on deterministic
identity, mandatory provenance, immutable versioning, preserved contradictions and
exact retrieval, and the same long list of things a knowledge layer must never do
— renumbered, and with a set of clauses the delivered module did not fully satisfy.

Two things about it needed deciding before anything could be written.

### It arrived numbered 028, and 028 is taken

The revision is headed "Module 028 — Knowledge Engine". In this platform the
knowledge base **is Module 025**, complete since 2026-08-23, and Module 028 is
*Reporting & Charting* — a planned module with an entirely different job.

This is the second time a revised contract has arrived under an ordinal this
platform had already spent; the first was the memory-engine revision headed
"Module 027", resolved by [ADR-0037](0037-the-memory-engine-vocabulary-is-extended-not-replaced.md).
The same three options were available and they resolve the same way.

1. **Renumber Module 025 to 028.** Rejected. Module 025 is complete, no completed
   module in this platform has ever been renumbered, and Module 028 is occupied by
   a module that has nothing to do with knowledge. Renumbering would also strand
   Module 026, whose only real import edge points at `aqrp.knowledge` and whose
   boundary names it, and Module 027, which cites Module 025 in three places.
2. **Build a second knowledge package at 028.** Rejected, and rejected on the
   revised contract's own terms: rev. §4 says *do not duplicate Module 026 Memory
   primitives*, rev. §18 says integrate with existing storage rather than
   introducing a parallel one, and rev. §26 says do not overengineer. A second
   knowledge package would duplicate identity, provenance, serialisation,
   versioning, the relation graph and both stores, and would give the platform two
   answers to "what do we know?" with no rule for which wins.
3. **Extend Module 025 against the revised contract.** Chosen.

The gap the third option had to close was real, is listed below, and was not a
no-op. Reporting it as one would have been wrong; so would reporting the result as
a new module.

### What the delivered module did not have

Audited clause by clause against the revision.

| Revised clause | State before | Gap |
|---|---|---|
| rev. §5 — contract names | 8 of 15 present | `KnowledgeClaim`, `KnowledgeObservation`, `KnowledgeDefinition`, `KnowledgeFinding`, `KnowledgeMethod`, `KnowledgeLimitation`, `KnowledgeCounterEvidence` absent |
| rev. §6 — claim model | absent | no subject/predicate/object; content was a free mapping |
| rev. §6 — claim states | 0 of 6 | `KnowledgeStatus` is a *version* lifecycle; no claim lifecycle existed |
| rev. §7 — evidence stance | absent | evidence carried no relation to a claim, no methodology, no source version, no observation range |
| rev. §13 — temporal validity | absent | only `created_at`; no validity, observation or publication window |
| rev. §15 — relation kinds | 10 of 13 | `qualifies`, `replicates`, `defines` absent |
| rev. §16 — confidence | absent, and forbidden by name | no caller-supplied backing label of any kind |
| rev. §17 — quality validation | partial | the guard *raises*; nothing produced a report of the eleven named defects |
| rev. §14 — named retrieval | 2 of 9 | `KnowledgeQuery` answers all nine questions; seven had no name |

Everything else the revision requires — deterministic clock-free identity,
immutable versioning, mandatory provenance that is never invented, contradictions
preserved rather than resolved, exact structural retrieval with a total order,
reproducible snapshots, canonical JSON, the backend-independent store, the bounded
non-global cache, research integration through opaque identifiers, and the
machine-enforced boundary — was already delivered and was left alone.

## Decision

**Module 025 is extended in place. Nothing is renumbered, merged or removed.**

### 1. A claim is a content shape, not a second versioned entity

`KnowledgeClaim` carries the subject, predicate, object, statement, kind, scope,
state, assurance, validity, provenance, evidence, counter-evidence and
limitations rev. §6 asks for. It renders through `to_content()` into a
`KnowledgeVersion`'s `content` and reads back through `from_content()`.

It is deliberately **not** a separately versioned, separately stored entity. Had
it been, the package would hold two version chains, two immutability rules and two
answers to "what did we believe in March?", and rev. §11's requirement that a
historical version is never edited would have to be true twice. Instead a claim
has two identifiers answering two questions: `kq-` says *which assertion this is*
and is stable across every restatement; `kv-` says *which statement of it this is*
and changes whenever anything about it moves.

### 2. `ClaimState` may say `REFUTED` where `ConflictState` may not say `RESOLVED`

This is the substantive judgement in this record, because Module 025's own
`enums` docstring said no `REFUTED` member existed anywhere in the package.

The line is **computed versus supplied.** `ConflictState` has no `RESOLVED`
because `detect_conflicts` derives it from the graph — a `RESOLVED` member would
be a verdict the archive reached by itself, unattributable to anyone.
`KnowledgeStatus` is derived from the version chain and `KnowledgeQuality` is
checked on every write, so the same argument covers both.

`ClaimState` is never computed. `transition_to` is the only way it moves, it
requires a reason and an author and refuses blank ones, and **nothing in the
package calls it.** There is no code path from evidence to state: attaching nine
supporting attestations to a `PROPOSED` claim leaves it `PROPOSED`. Recording that
a named person refuted a claim on a stated date is holding a fact about the
research record, which is what an archive is for; concluding it is not.

The transition table permits every move between live states — research goes in
every direction, and a refutation can itself be refuted — and refuses two things:
leaving `RETRACTED`, and re-entering `PROPOSED`. A claim that has been argued about
cannot become un-argued-about.

### 3. Evidence stance gets its own register rather than a wider evidence digest

Rev. §7 wants evidence to carry its relation to a claim. Module 025's
`KnowledgeEvidence` cannot: its `ke-` identifier is a digest over its own fields,
so adding a stance to that digest would change every evidence identifier the module
has ever minted, which rev. §25 forbids outright. Adding the stance *outside* the
digest would be worse — the same table cited for and against one claim would
collide on one identifier and the archive would silently keep whichever was
written last.

So the binding is a new record, `KnowledgeAttestation`, on a new register `kx-`,
with the stance inside the identity. `KnowledgeEvidence` is untouched. The
attestation also carries the source version, methodology and observation range
rev. §7 names, the last of these by reusing `TemporalValidity` rather than
declaring two more datetime fields.

`KnowledgeCounterEvidence` is a typed wrapper that refuses a non-opposing stance.
Rev. §7 says *do not silently merge contradictory evidence*; a claim holding its
supporting and opposing attestations in two separately-typed tuples cannot merge
them by accident, whereas one holding a single list sorted on a stance field can
and eventually will.

### 4. Four kinds of time are kept apart, and only three are stored here

`TemporalValidity` holds validity time (`valid_from`/`valid_until`), observation
time (`observed_from`/`observed_until`) and source time (`source_published_at`).
Creation time is deliberately **not** in it: it already lives on
`KnowledgeVersion.created_at`, and copying it here would give the archive two
answers to one question.

Intervals are half-open, a backwards interval is refused rather than swapped, and
an unstated bound is unbounded rather than substituted with the clock. The gap
between a claim's observation window and its validity window is exactly the
extrapolation its author is making, and an archive storing only one of them cannot
show a reader that gap.

### 5. Confidence is categorical, because this architecture forbids the ordered kind

Rev. §16 asks for caller-supplied confidence and then provides the exit this
architecture needs: *if the existing architecture prohibits ordered confidence
because it creates hidden ranking, use a categorical/non-ordered representation
instead, and record the decision in an ADR.* This is that record.

The prohibition is not hypothetical. `confidence` has been a forbidden name
fragment in `FORBIDDEN_NAME_FRAGMENTS` since Module 025 shipped, and "computing a
truth, confidence or credibility score" is one of the fifteen forbidden
capabilities. An ordered scalar would also be a ranking by the back door: any
query able to sort on it would return knowledge in an order nobody declared, which
is the precise failure rev. §14 exists to prevent.

`KnowledgeAssurance` is the categorical form. Its members name **where** an
author's backing comes from — asserted, observed, derived, attested, replicated,
disputed, unspecified — rather than **how much** of it there is. Four things keep
the non-ordering structural rather than promised: no member carries a numeric
value, there is no ordering method, there is no `SortField` member for it, and no
code path in the package sets it. `check_assurance_is_not_ordered()` enforces the
first and third mechanically.

### 6. Three relation kinds are added, two of them acyclic

`QUALIFIES`, `REPLICATES` and `DEFINES` join the ten already there, taking
`RelationKind` to thirteen. `REPLICATES` and `DEFINES` are acyclic: a replication
chain that loops says two results each came second, and a definition cycle says a
term is defined in terms of itself. `QUALIFIES` may cycle — two claims can each
narrow the other honestly.

`QUALIFIES` is not a weaker `CONTRADICTS`. A qualification says *where* a claim
applies, and collapsing the two would lose the distinction between "this is wrong"
and "this is right on daily bars and untested intraday", which is most of what
careful research actually produces.

### 7. Quality validation reports and never repairs

`inspect_knowledge()` returns a `KnowledgeInspection` naming which of rev. §17's
eleven defects it found and where. There is no `repair`, no `fix`, no `prune` and
no argument that turns one on, because a repair is a decision about which of two
disagreeing records is right.

There is also **no severity and no score**. Ranking eleven kinds of defect against
one another is a judgement about what matters to a particular reader, and this
layer does not have that reader; a caller filters by `InspectionCode`. Findings
are de-duplicated and sorted on `(code, subject, detail)`, so two processes given
the same archive produce the same report in the same order.

### 8. The nine named lookups are free functions, not store methods

Rev. §14 names nine retrieval entry points. Adding nine methods to the
`KnowledgeStore` protocol would break every implementation of it, including the
two Module 025 shipped — completed-module damage, which rev. §25 forbids. Free
functions taking a store compose with any implementation and change none.

Every one takes `order_by` and `direction` and defaults them to the same
`DEFAULT_ORDER`. A default that varied per function would be a ranking chosen by
whoever wrote the function, invisible at the call site.

Two of them read structured content because the filter layer cannot express them:
`find_by_subject` is an exact string comparison, optionally case-folded, and
`find_by_validity` is interval containment against a caller-supplied instant. No
clock is read in either, and neither is a similarity test.

### 9. Four contract names map onto records that already exist

Rather than duplicating them, and following the precedent
[ADR-0035](0035-knowledge-is-stored-and-not-concluded.md) set for the planned-name
mapping:

| Revised contract name | This platform |
|---|---|
| `KnowledgeCitation` | `KnowledgeReference` (`kf-`), whose principal field is `citation` |
| `KnowledgeItem`, `KnowledgeVersion`, `KnowledgeSnapshot`, `KnowledgeRelation`, `KnowledgeProvenance`, `KnowledgeSource`, `KnowledgeEvidence` | unchanged from Module 025 |
| rev. §12's "contradiction set" | `KnowledgeConflict`, with `ConflictState` and no `RESOLVED` |
| rev. §6's "version" on a claim | the `kv-` version chain the claim is stored in |

### 10. Neither version constant is bumped

`KNOWLEDGE_ENGINE_VERSION` and `KNOWLEDGE_SCHEMA_VERSION` both stay at `1.0.0`,
for the reason ADR-0037 gives: adding enum members, identity registers, records
and defaulted fields cannot alter the identifier an unchanged input derives. This
was verified rather than assumed — `item_identity`, `evidence_identity` and the
rest produce byte-identical output before and after, because `_digest` and every
existing identity function are untouched.

## Consequences

**Good.** The nine gaps close against records that compose with everything Module
025 shipped: a claim is a version, so it snapshots, restores, round-trips through
JSON, joins the relation graph and answers queries with no new machinery. The
eleven-defect report gives an operator a way to audit an imported archive that
previously existed only as constructor exceptions fired one at a time. The
`kq-` register makes "has anybody claimed this before?" a lookup.

**The guard surface grew by a third and still passes.** 1,565 public names walked
against 45 forbidden fragments — four added here (`auto_promote`,
`count_evidence`, `infer_state`, `verdict`), each naming a way this specific
extension could have gone wrong.

**Bad, and accepted.** There are now two vocabularies a reader must keep apart:
`KnowledgeStatus` is the version lifecycle and `ClaimState` is the claim's, and a
version can be `ACTIVE` while the claim it carries is `CONTESTED`. This is a real
distinction rather than an accident — the second is an author's position and the
first is the record's — but it is one more thing to explain, and `find_by_status`
and `find_by_state` are two functions whose names differ by four characters.

**Also accepted.** `find_by_subject` and `find_by_validity` read every version
rather than using the index, because the index covers filter fields and these read
content. On a large archive they are linear. Making them indexed would mean
promoting subject and validity to indexed filter fields, which is a change to
Module 025's query layer, and this extension does not need it enough to justify
touching completed behaviour.

## Limitations

* **Dedicated tests remain deferred.** Rev. §24 instructs a build-only phase, and
  this extension follows it. Build verification is not equivalent to behavioural
  proof.
* **A claim's subject is a string this layer never resolves.** Two authors writing
  `ema-cross` and `EMA crossover` have written two claims, and nothing here will
  notice — noticing would be semantic comparison, which rev. §21 forbids.
* **Contradiction detection is still enumeration of recorded edges**, not
  inference from content, exactly as ADR-0035 recorded.
* **Nothing validates that a cited source, artefact or run exists**, unless a
  caller passes `source_ids` to `inspect_knowledge`. The boundary forbids this
  package the application layer, so it cannot go and look.
