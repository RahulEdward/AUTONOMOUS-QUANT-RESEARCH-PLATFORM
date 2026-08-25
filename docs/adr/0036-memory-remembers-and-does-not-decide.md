# ADR-0036 — Memory remembers and does not decide

* **Status.** Accepted
* **Date.** 2026-08-22
* **Supersedes.** Nothing.
* **Amends.** Module 026's planned roadmap criteria, which said retrieval would be
  *relevance-ranked*. It is not, and §15 of the module's own contract forbids it; the
  replacement criteria and the reasoning are below and in `docs/ROADMAP.md`. It adds the
  boundary `memory-remembers-and-does-not-decide` to `architecture.yaml`, and it records
  that Module 026's declared dependency on Module 025 **is** a real import edge — the
  first application-to-application import edge in the platform — confined to one module.

## Context

Module 026 is the first module in the platform that is *supposed* to sit between the
research layers and whatever comes next. Module 027 is autonomous agents. An agent asks
"what do we already know, what have we already tried, what did we decide?" and acts on
the answer, and the layer that answers is this one.

That makes it the most dangerous storage module in the platform, and for a reason that
has nothing to do with what it can import.

### The difference between knowledge and memory, and why both exist

ADR-0035 gave Module 025 one sentence: it stores knowledge and does not conclude
anything. This module needs a different one, because it is not a second knowledge base.

A **knowledge item** is a claim somebody is prepared to stand behind. It is timeless by
intent, scoped to a subject, and it earns its place by being asserted.

A **memory** is a record that something happened. It was tried, it failed, it was
decided, it was left open, the system was in this state at that moment. Most memories
never become knowledge and should not: the value of "we tried ridge on 40 raw features
in run 118 and it went nowhere" is not that it is *true about the world*, it is that
somebody does not have to spend a week finding out again.

Four properties follow from that difference, and they are why the two cannot be one
package:

* **Memory is scoped.** A memory belongs to a run, a session, an experiment or a
  project. A knowledge item is stated within a subject, not inside a lifecycle.
* **Memory is bounded.** Working memory has a capacity and things leave it. A knowledge
  base that dropped its oldest claims would be broken.
* **Memory expires.** A session memory ends with the session. Knowledge does not have a
  time to live.
* **Memory is episodic.** Its natural unit is a bounded sequence of events — a run — and
  ordering inside that sequence is part of the record. Knowledge has versions, not
  episodes.

Module 025 has none of those four, and adding them would have made it two things.

### The dangerous thing a memory engine does needs no import

The eleven research boundaries below Module 025 all argue one thing: *a layer that can
reach upward into research can choose what it evaluates, and a choice nobody recorded is
invisible in the artefact.* That applies here unchanged, and the architecture contract
handles it.

ADR-0035 then identified a second risk that needs no import at all — a knowledge base
*concluding* something from the records it already holds. That applies here too, and
worse, because a memory engine is the natural home for exactly the machinery a research
platform must not have. There are five doors, and every one of them opens by itself if
nobody nails it shut.

1. **Relevance.** This is the big one, and it is the one the roadmap's own planned
   criterion asked for. The obvious design for a memory engine feeding an agent is
   "return the most relevant memories" — semantic search, embeddings, a learned scorer.
   Every version of it means the engine decides what the agent sees. Two agents asking
   the same question get different sets; the answer changes when the model is retrained;
   and nothing in any artefact records that a selection was made. The agent's reasoning
   looks identical either way.

2. **Deciding what to remember.** A bounded working set has to drop things. The moment
   the rule for *which* thing is anything other than a declared priority and a declared
   ordinal, the engine is choosing what a research programme is allowed to recall — and
   the memories it drops are, by construction, the ones nobody will notice are missing.

3. **Inference laundering.** An inference and an observation can have identical content.
   "The split leaked labels" is a different record depending on whether somebody read
   the fold report or guessed. A store that let the grounding be edited — or that
   defaulted it, or upgraded it when a source was later attached — would quietly convert
   guesses into observations, and every downstream reader would treat them as first-hand.

4. **Automatic conclusions.** An episode is a sequence of events with an obvious
   temptation attached: read the events, write the lesson. A lesson the machine wrote is
   indistinguishable in an archive from one a researcher wrote, and it will be cited as
   though a person stood behind it.

5. **Reading a success as a result.** A `SUCCESS` memory says a stated thing worked under
   stated conditions. It is one short step from there to "these are the things that
   work", and one more to a ranking, and one more to a strategy. §11 of the module
   contract forbids all three by name.

## Decision

**1. Module 026 stores and recalls. It does not decide.**

There is no ranking, no scoring, no relevance, no similarity, no embedding, no vector
search, no automatic classification, no automatic summarisation, no automatic lesson and
no conflict resolution anywhere in `aqrp.memory`. `MemorySortField` has thirteen members
and every one is a field a stored record carries;
`check_ordering_is_declared` refuses an ordering that arrives as a free-form string,
which is the only way a computed one could get in.

**2. Grounding is in the identity, and an inference never becomes an observation.**

`MemoryGrounding` — `OBSERVED`, `INFERRED`, `REPORTED`, `USER_SUPPLIED`, `SYSTEM_STATE`
— is part of the version identifier, so changing it cannot be an edit: it is a new
version naming its parent, produced by a method called `reground` that requires a reason.
`check_grounding`, called by the store on every write, refuses `OBSERVED` unless the
record names an author **and** a source. §2's "never silently turn an inference into an
observation" is therefore structural rather than a convention.

**3. Classification is declared, never derived.**

`memory_type` is a required field with no default, and there is no function in the
package that reads content and returns a type. On the import path — where a document
arrives from outside and an absent field would otherwise be filled in —
`check_classification_is_declared` refuses it.

**4. Scope is a path, and it is never widened on a caller's behalf.**

`MemoryScope` is an ordered sequence of `(kind, identifier)` segments running broad to
narrow, checked at construction to be non-descending. Containment is prefix containment,
which is decidable without judgement. Global memory is the **empty path** — not a
keyword, not a flag — so "is this memory global?" has one answer. A retrieval matches the
exact scope unless the caller passes `include_ancestors` or `include_descendants`, both
of which appear in the query fingerprint and in an assembled context's recorded
selection policy. §5's rule that a memory belonging to one experiment must not silently
become global memory holds in the one place it could otherwise be violated by accident.

**5. Eviction and expiry are deterministic from declared inputs.**

Eviction is `(priority.rank, sequence, version_id)` — the caller's declared handling
priority, the caller's declared recency ordinal, and an identity tie-break that makes the
ordering total. One rule, used by both working memory and the bounded retention kinds,
because two rules would eventually disagree.

Expiry never reads a clock. `RetentionState` carries the moment, the ended sessions, the
ended runs and the bounded-group plan, all supplied by the caller, so a sweep replayed
against the same state expires exactly the same memories on any machine in any year.

**6. An expired memory becomes `EXPIRED`. Nothing disappears.**

`MemoryStatus` has seven members and `preserves_history` answers `True` for every one of
them. Working memory returns what it evicts, as an expired version carrying the reason,
so a caller has the record in hand. The only removal in the module is `remove_draft`,
which accepts a `DRAFT` and refuses one anything references.

**7. Consolidation moves records between layers and invents nothing.**

Five operations and no others. `merge` refuses anything whose members do not share a
`duplicate_key` — content **plus** provenance, so "explicitly identical" means what §10
says it means. `promote_episode` and `derive` take their content from the caller; there
is no parameter they could take instead. Every derived record carries
`MemoryProvenance.consolidated_from`, which refuses to be built without naming its
sources.

**8. The ledger is append-only, and a recall is an event.**

Ten event kinds, each with a content-derived identifier that includes its position in the
sequence — so recalling the same memory twice records two events, which is the honest
count. There is no `remove`, no `update` and no `compact`.

`RECALLED` is the unusual member and the important one. §16 exists so that nothing
influences a later decision invisibly, so reading a memory into an assembled context
leaves a trace. It is the only kind that does not produce a new version, and
`MemoryEventKind.changes_version` states that so it can be asserted rather than
remembered.

**9. A context records what it excluded, and why.**

`MemoryContext` carries the included memories, the excluded ones with a reason from a
closed vocabulary, the selection policy, the query fingerprint and the store's snapshot
fingerprint. Every exclusion reason is a structural fact — status, type, scope, expiry,
retraction, an explicit exclusion, or the caller's own limit. **None of them is "not
relevant enough"**, because nothing measures relevance.

The limit exclusion is recorded as a count rather than as a list of identifiers: the
query never returned those memories, and asking for them again would be a second,
different question. But the count is recorded, because a context of ten drawn from forty
matches is a different object from one drawn from ten, and a reader must be able to tell.

**10. A conflict is stored as a conflict.**

`MemoryConflict` carries both memories, both provenances and both contexts, symmetrically
— the identity sorts the pair, so one disagreement recorded from both sides is one
conflict. `ConflictState` has `OPEN` and `DORMANT`, both structural, plus
`RESOLVED_ELSEWHERE`, which is refused unless the record names **who** resolved it and
**what** they decided against. §19 asks for a resolution status and forbids this module
reaching one; a record of somebody else's judgement satisfies both.

Detection is enumeration: `collect_conflicts` materialises the `CONTRADICTS` references
somebody recorded. It does not read two memories and decide they disagree.

**11. Stated confidence is text, not a number.**

§3 requires confidence or quality metadata *where explicitly supplied*, so
`MemoryVersion.stated_confidence` exists. It is stored as **text** — "high, but one run
only" — and never parsed, never compared and never ordered by. A float would invite an
average, then a comparison, then a threshold, and the threshold is a decision. This is
the one name in the package permitted past the guard's fragment list, and it is named in
`PERMITTED_NAMES` so the list can stay blunt everywhere else.

**12. The boundary is machine-enforced, and it forbids everything but Module 025.**

`architecture.yaml` gains `memory-remembers-and-does-not-decide`, with
`forbid_later_modules: true` and a `must_not_import` list naming every application
package except `knowledge`.

## Consequences

### Module 026's dependency on Module 025 is a real import edge, and it is confined

This is the first application-to-application import edge in the platform, and it is
deliberate. §20 of the module contract says memory should use Module 025 for durable
knowledge references, provenance and serialisation primitives, and §9 says not to create
a second knowledge storage system. Both are satisfied by calling the knowledge base
rather than reproducing it.

The edge is confined to `aqrp.memory.knowledge_link` — the only module in the package
that names `aqrp.knowledge` — so the answer to "can memory reach into knowledge, and
where?" is one file rather than a survey. Everything else in the package treats a `kv-`
identifier exactly as it treats a `ds-` identifier: an opaque string.

The direction is one-way and machine-checked from both ends. Module 025's boundary
forbids it `memory`; this one permits `knowledge` and forbids everything else. A memory
can be promoted into knowledge; a knowledge item can never reach back into memory.

### The planned criterion "retrieval is relevance-ranked" is withdrawn

The roadmap's planned entry for Module 026 read: *memory is bounded and summarised;
retrieval is relevance-ranked and reproducible; durable memories are consolidated into
knowledge.* Two of those stand. Two do not, and both were flagged as gaps in Module 025's
build ledger before this module started.

**"Relevance-ranked" is withdrawn**, and §15 of the module contract withdraws it in as
many words: *do not implement semantic ranking, embeddings, vector databases, LLM
retrieval, learned relevance, automatic "most useful memory" scoring. Do not invent a
relevance score.* The reason is set out under **Decision 1** and it is the same one
ADR-0035 gives for the knowledge base, with one turn of the screw: the consumer here is
Module 027, an autonomous agent, and an agent acting on a silently-ordered view of memory
produces reasoning that looks sound and rests on a selection nobody recorded.

What replaces it is stronger, not weaker: retrieval is **exact, structural and
explicitly ordered**, and a context records what it excluded and why. A caller who wants
a relevance function can still have one — it belongs in the layer that can name it,
version it and record which version was used, which is Module 027 or above, and it will
be visible in the artefact because the memories it was applied to are named in the
context.

**"Summarised" is withdrawn as an automatic capability.** §26 forbids automatic
summarisation, and `MemoryVersion.summary` is a field an author writes. Memory is
*bounded* — that half stands, and `WorkingMemory` is where it is enforced — but bounding
is achieved by declared capacity and deterministic eviction rather than by the engine
condensing what it holds. A summary the machine wrote is indistinguishable afterwards
from one a person wrote, and it is the thing a later reader actually reads.

**"Durable memories are consolidated into knowledge" stands**, and
`promote_to_knowledge` is it.

### `MemoryEngineError`, not `MemoryError`

The base exception is `MemoryEngineError`. `MemoryError` is a Python builtin raised when
the interpreter runs out of RAM, and a package that shadowed it would let one `except`
clause catch both an exhausted heap and a memory record with a blank label. It also trips
the builtin-shadowing lint rule the platform runs. One extra word, and the ambiguity is
gone permanently.

### An episode's identity excludes its events

This is the one identity decision in the module that needed thinking about, and it
departs from Module 025's `KnowledgeCollection`, whose membership *is* in its identity.

There, membership-in-identity is what lets a report cite "the collection as it stood".
Here it would be fatal: an episode accumulates events while a run is in progress, and
memories recorded at the start carry the `episode_id`. If appending an event changed the
identifier, those memories would point at an episode that no longer existed by the end of
the run.

So `episode_identity` covers the label, the scope and the caller's origin key — all fixed
when the episode opens — and membership is fingerprinted separately by `event_digest`,
which is what a snapshot captures and what a reader compares. The cost is that an episode
value is *replaced* in the store rather than versioned; the events themselves are
immutable and content-identified, and the ledger records every memory written during the
episode, so nothing about what happened is lost.

### References live on the version, not in a separate graph

Module 025 holds a relation graph as its own register, with dangling endpoints, cycles
and contradictory edge pairs refused at write time. Module 026 holds references **on the
record that asserts them**, with a role: derived from, corrects, contradicts, supports,
answers, about, recorded in.

One mechanism rather than two registers, and it buys a property the graph cannot have: a
captured version can never be separated from what it says about other memories, because
the statement travels inside the document.

The cost is stated plainly. A memory-kind reference to a version the store does not hold
is **reported** by `dangling_references()` rather than refused at write time, because a
recorder streaming an episode writes memories that reference each other in whatever order
the run produced them, and refusing the first would make the store unusable for the thing
it exists for.

### There is no CLI surface

Modules 024 and 025 shipped without one and so does this. Memory is written to by the
layers above it, not by hand at a prompt, and a command surface invented before Module
027 exists would be a guess at what it needs.

### Dedicated tests are deferred

Module 026 ships as a build-only phase, as Modules 017 to 025 did. Its test tiers are
deferred to the platform-wide validation pass. What was actually run is recorded in
`docs/BUILD_LEDGER.md`; the architecture suite's completed-module assertion is updated to
`001–026` and passes. **Build verification is not equivalent to behavioural proof**, and
the ledger says so in those words.

## Alternatives considered

**Fold memory into Module 025 as a second record type.** Rejected. Scoping, bounding,
expiry and episodes are four properties a knowledge base must not have, and adding them
would have made `aqrp.knowledge` two things wearing one name — with the specific risk
that a retention policy on a knowledge item would eventually delete a finding because a
session ended.

**Let retrieval rank by recency.** Rejected, for the reason ADR-0035 gives about the
knowledge base and one more besides. Recency is a research judgement dressed as a
default: the most recent memory of a failure is frequently the least informative one,
because the informative one is the first, where somebody wrote down what they had
actually checked. A caller who wants recency asks for `MemorySortField.CREATED_AT` or
`SEQUENCE`, and then the ordering is in the query and visible in the context.

**Let the engine summarise an episode when it closes.** Rejected. It is the single most
attractive feature a memory engine could offer and the one with the worst failure mode: a
generated summary is what the next reader reads, it is indistinguishable from a written
one, and by the time anybody checks it against the events the run is gone. `conclude()`
takes identifiers of memories somebody recorded.

**Let the store infer conflicts from content.** Rejected, for ADR-0035's reason: deciding
that two memories disagree means deciding what they mean.

**Let `SUCCESS` carry a numeric confidence or an outcome metric.** Rejected. §11 says a
success record does not mean "profitable strategy", and a number on it would be
aggregated within a month. `SuccessRecord` requires `conditions` and `limitations` and
carries the contract's own warning in its stored content, so a reader who finds the
record in an export — with no docstring anywhere near it — is told what it does not mean.

**Give working memory an adaptive capacity, or evict by "usefulness".** Rejected, and it
is what §8 forbids by name: *do not allow an implicit "AI decides what to remember"
policy.* The capacity is declared, the ordering is declared, and everything evicted is
returned to the caller rather than dropped.

**Permit `aqrp.memory` to import `aqrp.experiments` so that references could be
validated.** Rejected, as ADR-0035 rejected the same thing. The validation it would buy
is worth less than the boundary it would cost, and the same check can be performed at a
higher layer that is allowed to hold both.
