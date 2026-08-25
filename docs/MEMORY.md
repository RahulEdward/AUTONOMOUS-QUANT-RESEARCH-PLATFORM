# Memory engine

**Module 026 remembers and recalls; it does not decide anything.**

`aqrp.memory` is a persistent, provenance-aware layer for what an autonomous research
programme needs to carry across runs: what is being worked on now, what happened during a
run, what was learned, what was decided, what failed, what worked, what is still
unresolved, and what the system's own state was.

It does not rank, score, embed, classify, summarise, resolve, conclude, optimise or
choose what to keep. Those refusals are the subject of
[ADR-0036](adr/0036-memory-remembers-and-does-not-decide.md) and are enforced by
`aqrp.memory.guard` and by the `memory-remembers-and-does-not-decide` boundary in
`architecture.yaml`.

> **Two contract revisions are cited in this document.** A bare `§n` refers to the
> original Module 026 contract, which the module was built against. A **`rev. §n`** refers
> to the revised memory-engine contract of 2026-08-24, which the module was extended
> against; the extension is recorded in
> [ADR-0037](adr/0037-the-memory-engine-vocabulary-is-extended-not-replaced.md). The two
> revisions number their clauses differently, so the prefix is the only way to tell which
> clause a sentence means.

---

## 1. Memory is not knowledge

Module 025 stores what the programme **knows**. Module 026 stores what it **has been
through**.

| | Knowledge (025) | Memory (026) |
|---|---|---|
| Unit | a claim somebody stands behind | a record that something happened |
| Lifetime | timeless by intent | scoped, bounded, expiring |
| Structure | versions of a claim | episodes of a run |
| Typical content | "feature X carries no signal after costs" | "tried ridge on 40 raw features in run 118; went nowhere" |
| Value if never promoted | low | **high** — it is the week somebody does not spend again |

Four properties make them different packages rather than two record types in one:
memory is **scoped** to a lifecycle, **bounded** by capacity, **expiring** by policy, and
**episodic**. A knowledge base with any of the four would be broken — a retention policy
on a knowledge item would eventually delete a finding because a session ended.

Memory consolidates *into* knowledge through `aqrp.memory.knowledge_link`, and the edge
runs one way only. See §12.

---

## 2. The data model

Two records carry the substance, and the split between them is the same one Module 025
makes for the same reason.

| Record | Answers | Identity |
|---|---|---|
| `MemoryItem` | *What is remembered?* | `mi-`, from the type, the normalised label, the scope path and the episode |
| `MemoryVersion` | *What was recorded about it, when, by whom, on what grounding?* | `mv-`, from the item, content, provenance, retention, grounding, revision, sequence, parent, status, priority, author and annotations |

Everything else hangs off those two:

```text
MemoryItem  ──┐
              ├─ MemoryVersion ──┬─ MemoryProvenance ──┬─ MemorySource     (ms-)
              │      (mv-)       │       (mp-)         └─ derived_from
              │                  ├─ MemoryReference (mf-)  ── role: derived_from,
              │                  │                            corrects, contradicts,
              │                  │                            supports, answers, about…
              │                  ├─ MemoryRetentionPolicy (mt-)
              │                  └─ grounding, status, priority, tags, stated_confidence
              │
              └─ MemoryEpisode (me-) ── EpisodeEvent (mo-)

MemoryLedger ── MemoryEvent (ml-)     MemoryContext (mx-)    MemoryConflict (mc-)
MemorySnapshot (mk-)   MemoryPolicy (mg-)   MemoryIndex   MemoryQueryCache
```

### The sixteen memory types

`MemoryType` keeps sixteen kinds apart. Four say which **layer** a memory belongs to:

`WORKING` · `EPISODIC` · `SEMANTIC` · `PROCEDURAL`

Twelve say what the memory **is**:

`EXPERIENCE` · `OBSERVATION` · `LESSON` · `DECISION` · `QUESTION` · `HYPOTHESIS` ·
`REJECTION` · `LIMITATION` · `FAILURE` · `SUCCESS` · `CONTEXT` · `STATE`

Both halves are needed and neither is derivable from the other. They are members of one
enum rather than two because a record carries exactly one kind, and a caller made to
supply two would supply the second one wrongly.

The distinctions that are easiest to lose:

| Kept apart | Because |
|---|---|
| `EXPERIENCE` vs `LESSON` | An experience is what happened. A lesson is what somebody concluded from it. **The step between them is taken by a person** — see §10. |
| `EXPERIENCE` vs `OBSERVATION` | An experience has an outcome. An observation need not. |
| `HYPOTHESIS` vs `QUESTION` | A hypothesis asserts an answer. A question does not. |
| `REJECTION` vs `FAILURE` | A failure is something that did not work. A rejection is something somebody ruled out — which may never have been tried. |
| `LIMITATION` vs a field on the thing it limits | A limitation is usually discovered later, and separately, by somebody else. |
| `PROCEDURAL` vs `DECISION` | A procedure is followed repeatedly. A decision is made once. |

There is no `OTHER` and no `GENERIC`. **Nothing assigns one**: `memory_type` is a
required field with no default, there is no function anywhere that reads content and
returns a type, and `check_classification_is_declared` refuses a stored document that
does not carry one.

### The five groundings, which are a different question

`MemoryGrounding` answers *how did the platform come to hold this?*

`OBSERVED` · `INFERRED` · `REPORTED` · `USER_SUPPLIED` · `SYSTEM_STATE`

§2 of the contract lists eleven names that must stay apart. They are not eleven values of
one thing — six say what the memory *is* and five say how it came to be believed:

| §2 name | Where it lives |
|---|---|
| `OBSERVED`, `INFERRED`, `REPORTED`, `USER_SUPPLIED`, `SYSTEM_STATE` | `MemoryGrounding` |
| `LESSON`, `DECISION`, `QUESTION`, `FAILURE`, `SUCCESS`, `CONTEXT` | `MemoryType` |
| `EXPERIENCE`, `OBSERVATION`, `HYPOTHESIS`, `REJECTION`, `LIMITATION` | `MemoryType` |

`SYSTEM_STATE` appears in both lists on purpose: it is a grounding, and `MemoryType.STATE`
is the kind of memory it usually grounds. A state the platform read from itself is
`STATE`/`SYSTEM_STATE`; a state a person described from memory is `STATE`/`REPORTED`.

**This is the field a later reader cannot reconstruct from anything else.** The content of
an observed failure and an inferred failure can be word for word identical. See §5.

### Content is structured, never a blob

`MemoryVersion.content` is a canonically serialisable mapping. A failure carries
`{"what_failed": "ridge on 40 raw features", "run_id": "rr-118", "observed_reason": ""}`,
not a sentence.

---

## 3. Identity

Fifteen registers, every one a digest of the thing it names. **No clock, no random token,
no process identifier and no hostname reaches any of them** — §6 names all four.

| Prefix | Register | Derived from |
|---|---|---|
| `mi-` | memory | type, normalised label, scope path, episode |
| `mv-` | version | item, content fp, provenance fp, retention fp, grounding, revision, sequence, parent, status, priority, author, annotation fp |
| `me-` | episode | normalised label, scope, origin key |
| `mo-` | episode event | episode, kind, ordinal, reference, detail fp |
| `ms-` | source | kind, reference id, reference version, locator |
| `mf-` | reference | kind, role, target, locator, detail |
| `mp-` | provenance | origin and everything it names |
| `mt-` | retention policy | kind, bound, lifecycle reference |
| `mg-` | memory policy | capacities, default retention, label |
| `mx-` | context | inclusions, exclusions, selection policy, snapshot fp |
| `ml-` | ledger event | kind, memory, both versions, reason, provenance, position |
| `mk-` | snapshot | schema version, logical fingerprint |
| `mc-` | conflict | role and the **sorted** version pair |
| `mn-` | link | endpoints, role, target kind — endpoints **sorted** for a symmetric role |
| `mr-` | recall | query fingerprint, returned versions **in order**, match count, actor |

The **schema version is inside every identifier**, which §6 asks for: a record written
under a schema this build reads differently never shares an identifier with one written
under this schema.

Two identical memories resolve to the same logical identity — that is the `mi-` register,
and it is what makes "how did this memory change?" a lookup rather than a search.

**Three things are in a version identity that a reader might not expect**, each for a
stated reason:

* **Grounding**, so that turning an inference into an observation cannot be an edit.
* **Retention**, because a memory kept forever and the same memory kept until the session
  ends are two records of two different intentions.
* **Sequence** — the caller's declared recency ordinal — because two recordings of the
  same content at two points in a session are two recordings, and a store that collapsed
  them would lose the fact that the same observation was made twice. A caller who keeps no
  counter leaves it at zero and gets identical identifiers.

`MemoryIdentity` is the value object for the three identifiers that locate one recording —
item, version, revision — for the places that pass them across a boundary. It **validates
shape, not existence**: prefixes and a non-negative revision are checked, and whether the
store holds them is the store's question. It never goes and looks.

Timestamps are metadata everywhere and identity nowhere. **Expiry does not read a clock
either**; see §7.

---

## 4. Scope

`MemoryScope` is an ordered **path**, not a label:

```text
project:aqrp / research:fx-mean-reversion / dataset:eurusd-m5 / run:rr-118
```

Nine kinds, each carrying a `rung`: `GLOBAL` (0) · `PROJECT` (1) · `RESEARCH` (2) ·
`DATASET`/`MODEL`/`STRATEGY` (3, siblings) · `EXPERIMENT` (4) · `SESSION` (5) · `RUN` (6).
A path whose rungs descend is refused at construction — it describes a project inside a
run, which is not a thing that exists.

**Global is the empty path.** Not a keyword, not a flag: a `GLOBAL` segment is refused
because there is nothing for it to name, and `MemoryScope.global_scope()` is the only way
to say it. So "is this memory global?" has exactly one answer.

**Containment is prefix containment**, which is decidable without anybody's judgement —
that is what §5 means by a deterministic hierarchy.

### Inheritance is asked for by name

A retrieval matches the **exact** scope. `include_ancestors` widens it to the enclosing
scopes; `include_descendants` narrows it to the scopes inside. Both are the caller's word,
both appear in the query fingerprint, and both are recorded in an assembled context's
selection policy.

This is the one place §5's rule — *a memory belonging to one experiment must not silently
become global memory* — could be violated by accident, and a lookup that walked upward on
its own would violate it on every query, invisibly, forever.

---

## 5. Grounding, and the rule that gets its own method

`reground()` is the only transition with a method of its own rather than riding on
`revise()`, because §2 singles it out. It requires a reason, produces revision *n+1* with
an **identical content fingerprint**, and the store then applies `check_grounding`, which
refuses `OBSERVED` unless the record names an author **and** a source.

```python
guessed = MemoryVersion(item=item, grounding=MemoryGrounding.INFERRED)
checked = guessed.reground(
    grounding=MemoryGrounding.OBSERVED,
    reason="found the fold report",
    author="rk",
    provenance=with_the_fold_report,
)
```

The content did not change. What changed is what the platform says it knows about where
the content came from — and both facts are on the record, separately, with the author of
each.

---

## 6. Versioning

**An update is a new version, never an overwrite.** Eleven methods produce a successor and
none edits anything:

| Method | Produces | Content |
|---|---|---|
| `revise(content=…, reason=…)` | revision *n+1* | new |
| `reground(grounding=…, reason=…)` | revision *n+1* | **unchanged** |
| `relabel(tags=…)` | revision *n+1* | **unchanged** |
| `activate()` | revision *n+1*, `ACTIVE` | **unchanged** |
| `promote(priority=…)` | revision *n+1* | **unchanged** |
| `demote(priority=…)` | revision *n+1* | **unchanged** |
| `supersede(successor_id=…)` | revision *n+1*, `SUPERSEDED` | **unchanged** |
| `retract(reason=…)` | revision *n+1*, `RETRACTED` | **unchanged** |
| `expire(decision=…)` | revision *n+1*, `EXPIRED` | **unchanged** |
| `consolidate(derived_version_id=…)` | revision *n+1*, `CONSOLIDATED` | **unchanged** |
| `archive()` | revision *n+1*, `ARCHIVED` | **unchanged** |

`revise`, `reground` and `retract` require a reason. An unexplained change is
indistinguishable later from a mistake somebody made twice.

`promote` and `demote` are separate methods and refuse to do each other's job, so the
ledger's `PROMOTED` and `DEMOTED` events say what actually happened.

### Annotation is authored, and it is inside the identity

`MemoryAnnotation` holds the three fields somebody wrote *about* a memory rather than in
it: `summary`, `tags` and `stated_confidence`. All three are authored. A summary is
written, not generated — there is no code path here that produces one. Tags are applied,
not derived — there is no auto-tagger. Confidence is prose, not a number, because a float
invites an average, an average invites a threshold, and a threshold is a decision this
layer must not make.

`MemoryAnnotation.fingerprint` is folded into the version identity, so **re-summarising or
re-tagging a memory is a new revision naming its parent, never an edit**: the filing
somebody did in 2019 is still readable after somebody re-files it in 2026. Adding a fourth
field to that class would change every version identifier in every store, which is why it
holds exactly the three the version already carried.

### Status

`DRAFT` · `ACTIVE` · `SUPERSEDED` · `RETRACTED` · `EXPIRED` · `CONSOLIDATED` · `ARCHIVED`

`MemoryStatus.preserves_history` answers `True` for every one. There is no `DELETED` and
no `FORGOTTEN`.

### Priority is a handling instruction, not an importance score

`CRITICAL` · `HIGH` · `NORMAL` · `LOW` · `BACKGROUND`, with an integer `rank`. Nothing
computes it, nothing adjusts it, and nothing reads it to decide what a caller sees. It has
exactly one mechanical use: it is the first key of the eviction ordering. Retrieval orders
by it only when the caller names `MemorySortField.PRIORITY`.

---

## 7. Retention and expiry

Six kinds: `PERMANENT` · `SESSION` · `RUN` · `TTL` · `BOUNDED_COUNT` · `BOUNDED_SIZE`.

A policy that could never do what it says is refused at construction: a `TTL` with no
lifetime, a `SESSION` naming no session, a `BOUNDED_COUNT` with no bound. Refused rather
than defaulted — a policy that silently became permanent is indistinguishable afterwards
from one somebody chose.

### Nothing here reads a clock

`RetentionState` carries the moment, the ended sessions, the ended runs and the
bounded-group plan — **all supplied by the caller**:

```python
state = RetentionState(at=moment, ended_runs=("rr-118",))
expired = store.expire(state)
```

A sweep replayed against the same state expires exactly the same memories on any machine
in any year. A sweep that called `datetime.now()` for itself would give a different answer
on every replay, and the difference would be invisible: the expired set would simply be
larger.

### The expired memory stays

§14 says an expired memory becomes `EXPIRED` rather than disappearing, and it does. The
original version is untouched and still readable; the expiry is a successor carrying the
same content and the policy's reason.

### The bounded kinds evict by the same rule working memory does

`eviction_key = (priority.rank, sequence, version_id)` — declared priority, declared
recency, identity tie-break. **One rule**, used by both, because two rules would eventually
disagree about one memory and the disagreement would show up as a memory that expired in
one place and not the other.

---

## 8. Working memory

`WorkingMemory` is bounded, and the bound is declared. §8 forbids an implicit "the model
decides what to remember" policy, so it decides nothing: the ordering is
`eviction_key`, and that is the whole of the rule.

Eight operations, as §8 asks: `insert` · `update` · `retrieve` · `expire` · `promote` ·
`demote` · `clear` · `snapshot`.

**Nothing is dropped silently.** Every operation that removes a memory *returns it*, as an
`EXPIRED` version carrying the reason:

```python
stored, evicted = working.insert(version)  # evicted: tuple[MemoryVersion, ...]
expired = working.sweep(state=state)  # returned, not discarded
cleared = working.clear()  # returned, not discarded
```

A bounded set that quietly discarded its overflow would be the one place in the module
where "nothing disappears" stopped being true — and the memories it dropped would be, by
construction, the ones nobody would notice were missing.

`WorkingMemory.snapshot()` produces the same `MemorySnapshot` a store does. One format.

---

## 9. Episodes

`MemoryEpisode` is §7's bounded sequence:

```text
EPISODE_STARTED → DATASET_USED → EXPERIMENT_RUN → RESULT_RECORDED
                → OBSERVATION_RECORDED → LESSON_RECORDED → EPISODE_ENDED
```

Eleven `EpisodeEventKind` members, each event carrying the caller's declared `ordinal`.
Events are held sorted by `(ordinal, kind, event_id)` — **total by construction**, so two
processes reading one episode see the same sequence, and nothing relies on insertion order
surviving a storage layer.

### The identity excludes the events

The one identity decision in the module that needed thinking about. An episode accumulates
events while a run is in progress, and memories recorded at the start carry the
`episode_id`. If appending changed the identifier, those memories would point at an
episode that no longer existed by the end.

So `me-` covers the label, the scope and the caller's origin key — fixed when the episode
opens — and membership is fingerprinted separately by `event_digest`. This departs from
Module 025's `KnowledgeCollection`, and ADR-0036 records why.

### Conclusions are supplied, never generated

`conclude(conclusion_ids=…, open_question_ids=…)` takes identifiers of memories somebody
recorded. There is no code path anywhere in the package that reads a sequence of events
and produces a lesson, a summary or an outcome. An episode that ended without a conclusion
has no conclusion, and that is a fact worth being able to see.

Open questions are recorded separately from conclusions because "we finished and did not
settle this" is a different statement from "we concluded nothing".

---

## 10. Experiences, lessons, failures, rejections, successes, decisions, questions

Seven structured records in `aqrp.memory.records`, each producing the content mapping a
version stores. Every field is what a caller wrote.

**`LessonRecord`** — observation, context, applicability, **limitations (required)**. A
lesson with no stated limits reads as a general truth and will be applied as one.

**`ExperienceRecord`** — what happened, **outcome (required)**, conditions, and opaque
identifiers for the experiment, run, dataset, dataset version, model configuration,
strategy and artifacts. `occurred_at` is carried only when the caller supplies it.

> **The point of this record is the field it does not have.** There is no `conclusion`
> key and no method that would fill one. "Experiment X produced instability under
> condition Y" is an `ExperienceRecord`; "therefore remove feature X" is a `LessonRecord`
> somebody wrote. They are separate classes so that the step between them has to be taken
> deliberately by an author rather than happening inside a constructor.

**`FailureRecord`** — what failed, context, `observed_reason` (**empty unless somebody
established one**), experiment/run reference, reproduction, stated confidence, and the
eight fields rev. §7 requires of a failure: `failure_kind`, `triggering_conditions`,
`affected_component`, `source_artifact_id`, `stated_severity`, `resolved`,
`resolution_reference` and `recurrence_count`.

`failure_kind` and `stated_severity` are **free text**, not enumerations. Research
failures are open-ended, so a closed list would need an `OTHER` member that swallowed the
interesting ones; and a numeric severity invites a sort, a sort invites a threshold, and a
threshold is a decision this layer must not make.

A failure marked `resolved` without a `resolution_reference` is **refused** — a failure
recorded as fixed with nothing naming the fix is the record that stops a later reader
checking. `has_observed_reason` and `is_resolved` exist so "failures whose cause is
known", "failures we never explained" and "failures still open" are separable sets.

`recurrence_count` is **a number the author supplies**. Nothing here increments it and
nothing scans the store for repeats: rev. §7 forbids repeated failures becoming rules, and an
engine that maintained this number would be performing the counting half of exactly that.
A failure does not become a permanent rule — one run failing is one run failing.

**`SuccessRecord`** — what succeeded, **conditions (required)**, **limitations
(required)**, references, stated confidence.

> **A success record does not mean "profitable strategy".** §11 says so in those words.
> The record says a stated thing worked under stated conditions. Nothing in this module —
> and nothing downstream that reads it — may infer profitability, generality or a reason
> to do it again. The stored content carries this warning under a `means` key, so a reader
> who finds the record in an export is told what it does not mean.

**`RejectionRecord`** — what was rejected, its `RejectionKind`, context, evidence,
**reason (required)**, source result, `occurred_at` and stated confidence.
`RejectionKind` is the closed five-member list rev. §9 names: `HYPOTHESIS` ·
`MODEL_CONFIGURATION` · `FEATURE_CONFIGURATION` · `EXPERIMENT_CONDITION` ·
`RESEARCH_DECISION`. The reason is required for the same argument that makes a lesson's
limitations required: the field easiest to omit is the one a later reader most needs.

> **A rejection is not a ranking.** Recording that one configuration was ruled out says
> nothing about any other, and **nothing reads the rejections and returns the survivors**.
> Elimination is selection performed backwards, and rev. §9 forbids this layer performing
> it in either direction. There is no `best()`, `winner()`, `optimal()`, `profitable()` or
> `recommended()` anywhere in this package, and `guard` fails the build on any name
> containing those fragments.

**`DecisionRecord`** — statement, alternatives, chosen, rationale, evidence references,
author, `superseded_by`. §12: the memory system **records** decisions; it does not make
them. There is no method that weighs alternatives or recommends one.

**`QuestionRecord`** — question, context, origin, related memories, status, resolution
reference, resolver. Five statuses: `OPEN` · `UNDER_INVESTIGATION` · `RESOLVED` ·
`DEFERRED` · `REJECTED`. **None is entered automatically** — recording a memory that
answers the question does not resolve it, and `RESOLVED` is refused without both a
resolution reference and a named resolver.

---

## 11. Consolidation

Five operations on `MemoryConsolidator`, and no others:

| Operation | What it does | What stops it concluding |
|---|---|---|
| `merge` | folds explicitly identical recordings into one | refuses anything whose members do not share a `duplicate_key` |
| `promote_episode` | turns an episode into a persistent memory | content comes from the **caller**; refuses an empty one |
| `derive` | records a memory drawn from stated sources | refuses no sources and refuses no content |
| `supersede` | marks a recording as replaced | refuses a recording superseding itself |
| `archive` | moves expired working memory to `ARCHIVED` | refuses anything not `EXPIRED` |

`duplicate_key` is a digest of the **content fingerprint plus the provenance
fingerprint**. Both halves are needed: content alone would call two independent recordings
of one phenomenon a single recording; provenance alone would call every memory from one
run the same memory. A key that tolerated near-matches would perform exactly the automatic
merge §10 forbids.

Every derived record carries `MemoryProvenance.consolidated_from`, which **refuses to be
built without naming its sources** — §10's "every derived memory must reference its source
memories", enforced at construction rather than asked for. It also carries a
`DERIVED_FROM` reference to each source, because the provenance is what refuses and the
reference is what a filter searches.

Each operation returns a `ConsolidationOutcome` and appends ledger events. Nothing edits:
the sources are marked `CONSOLIDATED` by successors carrying their content unchanged.

---

## 12. Knowledge base integration

`aqrp.memory.knowledge_link` is the **only** module in the package that imports
`aqrp.knowledge`. Everything else treats a `kv-` identifier exactly as it treats a `ds-`
identifier: an opaque string.

* **`KnowledgeRef`** — §20's reference type. A memory carries one instead of a copy of a
  `KnowledgeItem`. A copy would be stale the moment the knowledge record was revised —
  and since Module 025 revises by producing a new version rather than editing, the copy
  would not even be *wrong*, it would be a silently outdated statement that still looked
  current.
* **`knowledge_source`** — a `MemorySource` naming a knowledge record, for a memory
  written *from* something the knowledge base already held.
* **`promote_to_knowledge`** — builds a `KnowledgeVersion` whose type, label and content
  the **caller** supplies, with `DERIVED` knowledge provenance naming the memory. It
  returns the version **unstored**: writing into the knowledge base is the caller's act,
  and a function that did it silently would make a memory sweep capable of adding claims
  to the archive.

Promotion defaults to `UNVERIFIED` and `DRAFT`. Promoting a memory does not verify it, and
a default of anything else would make promotion a quiet upgrade. Module 025's own rules
apply on the way in — an unattributed `VERIFIED` is refused there.

The two vocabularies are **not** mapped onto each other. A memory `LESSON` might be a
knowledge `OBSERVATION`, `LIMITATION` or `METHODOLOGY` depending on what it says, and a
translation table here would be this module deciding what a memory means.

---

## 13. Retrieval

Exact and structural. `MemoryFilter` names values a stored version must literally carry;
`MemoryQuery` adds an ordering and a window the caller states; `MemoryResult` reports what
matched and how many matched before the window.

**There is no relevance anywhere.** `MemorySortField` has thirteen members and every one is
a field the record carries. `check_ordering_is_declared` refuses an ordering that arrives
as a free-form string, which is the only way a computed one could get in.

### Matching rules

* An empty field is **not** a constraint. A filter naming no types matches every type.
* Fields combine with **AND**; values within a field combine with **OR**.
* `tags_any` and `tags_all` are separate fields, because they are different questions.
* `TextMatch` offers four literal comparisons — `EXACT`, `PREFIX`, `SUFFIX`, `CONTAINS` —
  with case sensitivity stated. No stemming, tokenising, synonyms, edit distance,
  embeddings or similarity. `content` is compared against the canonical JSON of the
  content, which finds a string wherever it sits in the mapping and never pretends to
  understand what the mapping means.
* `ReferenceCriterion` requires a version to stand in a stated relation to a stated thing —
  §15's "related identity".
* Scope matching is **exact** unless the caller asks otherwise (§4).

### `MemoryRetrieval` — one named method per dimension §15 lists

`by_type` · `by_scope` · `by_episode` · `by_source` · `by_provenance` · `by_status` ·
`by_priority` · `by_tag` · `related_to` · `in_time_range` · `by_text`

Every one takes the ordering as an argument. There is no `most_relevant`, no
`best_matches` and no `top`. The default ordering is item then revision — structural,
stable, and obviously not a judgement.

### Ordering is total

Every sort key ends with a tie-break on the version identifier, so two processes asked the
same question of the same store return the same list — not merely the same set. A
descending sort is the exact reverse of the ascending one.

### The index is an optimisation and nothing else

`MemoryIndex` holds thirteen inverted maps and `candidates()` returns a **superset**, or
`None` when it cannot narrow. The filter is then evaluated in full against every
candidate, so a query answered with the index and one answered by scanning return
identical results in identical order.

There is no posting-list heuristic that picks the "most selective" field: a heuristic is a
choice, and a choice that changed which candidates were considered would change the
answer.

### A recall is a citable record

A `MemoryResult` is an answer. `MemoryRecall` is the **fact that the answer was given**,
and the two are separate because a decision recorded as "made after consulting memory" is
only checkable if the consultation left something a later reader can pull up.
`MemoryRecall.of(result)` builds one from a result without re-ordering it.

The **order is inside the `mr-` identity**. The same versions returned in a different
order came out of a different question, and folding the order into the identifier makes
that consequence structural rather than a convention. `matched` is carried too, so
`is_partial` can tell a reader they are citing a slice.

**There is no clock in it.** Two identical recalls of an unchanged store share an
identifier — which makes a recall replayable, and keeps rev. §14's rule that clock time never
determines logical identity true of this record as well as of the memories it names. A
caller with a timestamp puts it in `occurred_at`, which is carried and not fingerprinted.

### The cache

`MemoryQueryCache` is bounded, owned by one store, and keyed on the query fingerprint
**plus** the store's content stamp **plus** the policy identifier **plus** the schema and
engine versions. The content stamp includes the ledger fingerprint, so even a recall —
which changes no version — moves it. Writing anything makes every cached answer
unreachable rather than merely invalid: the stamp is inside the key.

There is no module-level cache and no singleton.

---

## 14. Context assembly

`assemble_context()` is §16, and §16 exists for one reason: *this prevents hidden memory
from influencing later decisions.*

A `MemoryContext` records **all five** things the contract asks for:

| Recorded | Field |
|---|---|
| what was included | `included`, `included_ids` |
| what was excluded, and why | `excluded` — each with an `ExclusionReason` |
| the selection policy | `selection_policy` (the query's canonical form) |
| the memory identities | `included_ids`, `state_version_ids` |
| the snapshot fingerprint | `snapshot_fingerprint` |

Seven exclusion reasons, all structural: `STATUS_EXCLUDED` · `TYPE_EXCLUDED` ·
`SCOPE_EXCLUDED` · `EXPIRED` · `RETRACTED` · `LIMIT_REACHED` · `EXPLICITLY_EXCLUDED`.
**None of them is "not relevant enough"**, because nothing measures relevance.

`LIMIT_REACHED` is recorded as a **count** rather than a list of identifiers — the query
never returned those memories, and asking again would be a second, different question. But
the count is recorded, because a context of ten drawn from forty matches is a different
object from one drawn from ten, and a reader must be able to tell.

Assembling a context **records a recall**: the ledger gains a `RECALLED` event per
included memory, naming why. A recall that left no trace would be hidden memory.

---

## 15. The ledger

Append-only. Ten event kinds: `CREATED` · `UPDATED` · `PROMOTED` · `DEMOTED` ·
`CONSOLIDATED` · `SUPERSEDED` · `RECALLED` · `EXPIRED` · `RETRACTED` · `ARCHIVED`.

Each event carries a deterministic identity, the memory, the previous version, the new
version, the reason, provenance, and a timestamp **as metadata only**. The event's
position in the sequence is in its identity, so recalling the same memory twice records two
events — which is the honest count, and the one §16 exists to make visible.

**There is no `remove`, no `update`, no `replace` and no `compact`.** Not because nobody
needs one — a long-lived store's ledger grows without bound, and that is recorded as a
limitation in §18 — but because the one property a ledger has is that nothing in it changed
after the fact, and a method that could change one entry would remove that property from
every entry, retrospectively.

`RECALLED` is the only kind that does not produce a new version, and
`MemoryEventKind.changes_version` says so, so the invariant can be asserted rather than
remembered.

---

## 16. Correction, retraction and conflict

### Correction preserves the original

§18: if a memory is wrong, do not silently edit history. Create a correction, preserve the
original, link the replacement, mark the original.

```python
withdrawn = stated.retract(reason="the feed was misconfigured", author="rk")
assert withdrawn.content == stated.content  # what it said has not changed
assert withdrawn.status is MemoryStatus.RETRACTED
```

A correction is a new memory carrying a `CORRECTS` reference to what it corrects, and
`CORRECTS` counts as a derivation — so the correction's provenance names its source and
refuses to be built without it.

### Conflicts are stored as conflicts

`MemoryConflict` carries both memories, both provenances and both contexts, symmetrically.
The identity sorts the pair, so one disagreement recorded from both sides is one conflict.
`describe()` renders both sides identically — there is no field a renderer could use to
put one above the other.

`ConflictState` has three members:

* `OPEN` — both sides are current. Structural.
* `DORMANT` — one side was withdrawn, superseded, expired, consolidated or archived.
  Structural.
* `RESOLVED_ELSEWHERE` — **refused unless the record names who resolved it and what they
  decided against.** §19 asks for a resolution status and forbids this module reaching
  one; a record of somebody else's judgement satisfies both.

`collect_conflicts` materialises the `CONTRADICTS` references somebody recorded. It does
not read two memories and decide they disagree, because deciding what two memories *mean*
is the semantic judgement §26 forbids.

---

## 17. Relationships

`MemoryLink` in `aqrp.memory.relations` is one recorded edge: a source recording, a
target, a `ReferenceRole` saying what the edge asserts, and a content-derived `mn-`
identity.

`ReferenceRole` carries fifteen roles plus one alias:

`DERIVED_FROM` · `SUPERSEDES` · `CORRECTS` · `CONTRADICTS` · `SUPPORTS` · `ANSWERS` ·
`RAISED_BY` · `RECORDED_IN` · `ABOUT` · `RELATES_TO` · `CAUSED_BY` · `REPRODUCES` ·
`RESOLVED_BY` · `REFERENCES` · `RECURS_WITH`

`CONFIRMS` is an **alias of `SUPPORTS`**, not a sixteenth role — `ReferenceRole.CONFIRMS
is ReferenceRole.SUPPORTS` is `True`. Two members meaning "bears out" would be two names
for one relation, and a store holding both would answer "what confirms this?" differently
depending on which name the author happened to pick.

### Identity depends on direction

Symmetric roles — `CONTRADICTS`, `RELATES_TO`, `RECURS_WITH` — **sort their endpoints into
the digest**, so one disagreement written down by both parties is one edge. Directional
roles keep their order, because "A was derived from B" and "B was derived from A" are
different claims and only one of them can be right.

### Four things are refused, and none is repaired

| Refused | Check |
|---|---|
| Invalid endpoints — a blank source or target | `MemoryLink.__post_init__` |
| Forbidden self-relations — a memory deriving from, superseding, correcting, causing, reproducing or resolving itself | `MemoryLink.__post_init__` |
| Duplicate conflicting edges — the same pair recorded as both contradicting and bearing out, or as each superseding the other | `check_no_conflicting_links` |
| Cycles under a role that runs one way | `check_links_acyclic` |

`ReferenceRole.is_acyclic` names the six roles a cycle contradicts: `DERIVED_FROM`,
`SUPERSEDES`, `CORRECTS`, `CAUSED_BY`, `REPRODUCES`, `RESOLVED_BY`. Under the symmetric
roles every recorded pair is trivially a cycle, so refusing those would refuse the
vocabulary.

`INCOMPATIBLE_ROLE_PAIRS` is deliberately short — two entries. A longer list would start
encoding judgements about which combinations are *unlikely* rather than which are
*impossible*, and an unlikely combination is exactly the kind of thing a research record
exists to preserve.

> **Nothing is repaired.** rev. §13 says never silently repair a relationship. Every check
> raises `MemoryRelationError` naming the edges involved and the caller decides which one
> was wrong. Every available repair — dropping the newest edge, dropping the weakest,
> breaking the cycle at whichever node the traversal reached first — produces a graph that
> describes something nobody recorded, and describes it convincingly enough that nobody
> checks. `_find_cycle` walks nodes and successors in sorted order so the same graph always
> reports the same cycle; a diagnostic that varied between runs would send two people
> looking at two different edges.

> **Nothing infers an edge.** There is no function that reads two memories and returns
> whether they contradict each other, and there could not be one: deciding that is deciding
> what two memories *mean*. `collect_link_conflicts` enumerates the conflicts among links
> somebody recorded and looks for nothing else.

---

## 18. Storage, snapshots and serialisation

`MemoryStore` is a Protocol. Two implementations ship:

* `InProcessMemoryStore` — three registers, a ledger, an index and a bounded cache.
* `FilesystemMemoryStore` — §9's "persistent memory should survive process restarts": a
  directory of canonical JSON (`items/`, `versions/`, `episodes/`, `ledger/`), one file
  per record, named by its identifier. It reads the whole state into an in-process view on
  construction and every write goes to both, which keeps the two from drifting.

**No external database.** A memory layer that required a server to be running would stop
recording whenever the server was down, and the run whose context was lost because the
database was unavailable is exactly the run that most needed it.

### Four invariants

1. Identity is content-derived, so storing the same recording twice is a no-op; different
   content under a held identifier raises `DuplicateMemoryError`.
2. Nothing is updated in place. There is no `update` and no `upsert`.
3. **The only removal is `remove_draft`**, which accepts a `DRAFT` and refuses one
   anything references.
4. Listings are ordered by identifier, never by insertion.

### Snapshots carry two digests

* `fingerprint` — the **logical** one, over the version, item and episode identifiers plus
  the ledger fingerprint, the policy identifier and the schema and engine versions. All
  content-derived and clock-free, so §22's promise holds: the same logical state
  fingerprints identically after a restore, on another machine, in another year.
* `document_digest` — the **byte-level** one, over the full documents including
  timestamps, because the logical one deliberately ignores metadata and a document whose
  `created_at` was edited afterwards would otherwise pass.

`verify()` checks both and is called by every restore. Nothing repairs what it finds.

A restore **replaces** the ledger with the captured one rather than appending. A restored
state is the state that was captured, history included; appending would produce a ledger
describing a sequence of events that never happened in that order.

### The export format *is* the snapshot format

`export_memory` / `import_memory` / `dumps_memory` / `loads_memory` / `write_memory` /
`read_memory`. Guarantees: stable ordering at every level, canonical encoding, an explicit
schema version, exact round-trip, provenance preserved, references preserved, version
history preserved, **ledger preserved**.

A document carrying a key this build does not know is **refused**, not partially read.

---

## 19. The boundary

`aqrp.memory` imports `aqrp.core`, `aqrp.utils` and **exactly one application package** —
`aqrp.knowledge`, confined to `aqrp.memory.knowledge_link`. The
`memory-remembers-and-does-not-decide` boundary in `architecture.yaml` forbids every other
application package, upward and downward alike, with `forbid_later_modules: true`.

`aqrp.memory.guard` enforces what the import checker cannot express:

| Function | Checked | When |
|---|---|---|
| `check_grounding` | no unwitnessed move to `OBSERVED` | every `put_version` |
| `check_classification_is_declared` | a stored memory declares its own type | every import |
| `check_content_is_data` | stored content is plain data | every `MemoryVersion` |
| `check_ordering_is_declared` | ordering names fields the record carries | every `MemoryQuery` |
| `verify_no_inference_surface` | no public name claims a forbidden capability | on demand |

`verify_no_inference_surface` walks **1,833 names** — every export and every public member
of every exported class — against 49 forbidden fragments, and it fails when handed
`rank_by_relevance`, `embed_memory`, `semantic_search`, `resolve_conflict`,
`auto_classify`, `select_best_memory`, `truth_score`, `most_useful`, `what_to_remember` or
`forget_stale`. A guard that has never been observed to fail is not known to be a guard,
so it accepts an explicit list of names precisely so it can be shown to fail.

**One name is permitted that looks forbidden.** §3 requires confidence metadata *where
explicitly supplied*, so `stated_confidence` exists — as **text**, never a number, never
parsed and never ordered by. A float would invite an average, then a comparison, then a
threshold, and the threshold is a decision.

### The nineteen forbidden capabilities

embedding or vector search · semantic similarity · learned or automatic relevance scoring ·
ranking, scoring or ordering by computed usefulness · deciding which of two conflicting
memories is correct · computing a truth, confidence or credibility score · weighing
evidence · automatic classification · automatic summarisation · automatically drawing a
lesson · automatically closing a question · deciding what to remember or forget · turning
an inference into an observation · inferring profitability from a success memory ·
generating a hypothesis or research plan · generating a strategy or parameter set ·
optimising, searching or selecting a best candidate · training or fitting a model ·
running an autonomous research loop

---

## 20. Limitations

Recorded plainly, because a limitation nobody wrote down is one somebody discovers under
pressure.

**Referenced identifiers cannot be validated.** Nothing here can confirm that a dataset,
experiment, run, model or knowledge identifier names something that exists — the boundary
forbids the imports that would let it. A source naming `xp-nonexistent` is stored. This is
a deliberate trade ([ADR-0036](adr/0036-memory-remembers-and-does-not-decide.md)); a
dangling reference is visible to anyone who looks, whereas a research layer reachable from
the memory engine is not.

**Dangling memory references are reported, not refused.** `dangling_references()` lists
them. Refusing at write time would make the store unusable for a recorder streaming an
episode, which writes memories that reference each other in whatever order the run
produced them.

**Text retrieval is literal.** Four comparisons over stored strings and the canonical JSON
of the content. A caller searching for "mean reversion" will not find a memory labelled
"reversion to the mean". This is the intended behaviour, not a gap to be filled by
similarity.

**Conflicts must be recorded to be seen.** Two memories that genuinely contradict each
other and that nobody linked are invisible to `collect_conflicts`.

**There is no relevance, and callers who want one must build it above.** A relevance
function belongs where it can be named, versioned and recorded. Module 027 can have one;
this layer must not, because a selection made here appears in no artefact.

**The ledger grows without bound.** There is no compaction, and there deliberately will
not be one in this module. A store with a very long history will hold a very long ledger.

**An episode value is replaced rather than versioned.** Appending an event produces a new
episode value under the same identifier. The events themselves are immutable and
content-identified and the ledger records every memory written during the episode, so
nothing about what happened is lost — but the episode record itself has no revision
history the way a memory does.

**Relabelling produces revisions.** Re-tagging a memory adds a revision with identical
content. That is auditable and correct, and it means a heavily re-filed memory accumulates
versions that differ only by a keyword.

**The filesystem store loads the whole state into memory** on construction, and holds it
there. Fine for a research memory of any realistic size; not a design for millions of
records. The Protocol exists so a different backend can be added without a caller changing.

**The filesystem store rewrites the ledger directory on every write.** `_flush_ledger`
writes every event rather than only the new ones. Correct and idempotent; not fast on a
very long ledger.

**Query evaluation is linear in the candidate set.** The index narrows on closed
vocabularies and identifiers; the time window, the text criterion, `tags_all`, the
reference criterion and scope widening are evaluated per candidate.

**The cache is per-process and per-store instance.** Two stores over the same directory do
not share one, and a write through one is not seen by the other until it is reopened.

**No CLI.** Modules 024 and 025 shipped without one and so does this. A command surface
invented before Module 027 exists would be a guess at what it needs.

**Relationship checking is caller-invoked, not a store invariant.** `check_links_acyclic`
and `check_no_conflicting_links` are functions a caller runs over a set of links. The store
holds no link register and does not run them on write. Wiring them into the write path
would change behaviour for every existing caller and belongs with a test tier that could
prove it safe.

**`MemoryLink` is not yet a queryable dimension.** `ReferenceCriterion` matches on the
reference records a version carries, not on `MemoryLink` values. The vocabularies agree —
`MemoryLink.role` *is* a `ReferenceRole` — but `MemoryRetrieval.related_to` cannot
currently find a link.

**`MemoryRecall` is not written to the ledger.** The ledger already records a `RECALLED`
event per memory returned by `MemoryRetrieval.recall`; `MemoryRecall` is the citable value
object for the act as a whole, and nothing yet persists one. A caller who wants it stored
records it as a `MemoryType.CONTEXT` memory.

**`MemoryIdentity` is not threaded through the existing records.** `MemoryVersion` still
carries `item_id`, `version_id` and `revision` as separate fields, which is what its
identity digest covers. Converting the internals would change no behaviour and touch every
module.

**Three of the five new memory types have no structured record.** `OBSERVATION`,
`HYPOTHESIS` and `LIMITATION` are used with a plain content mapping. Only `EXPERIENCE` and
`REJECTION` got records, because only those two have a clause naming the fields they owe.

**Dedicated tests are deferred.** Module 026 shipped as a build-only phase, and the
ADR-0037 extension did too — rev. §27 instructs it in as many words. What was
actually run is recorded in [BUILD_LEDGER.md](BUILD_LEDGER.md) — the doctest suite, the
architecture gate, `ruff`, `mypy --strict` and the full existing suite. **Build
verification is not equivalent to full behavioural proof.**

---

## 21. Related

* [ADR-0037 — The memory engine vocabulary is extended, not replaced](adr/0037-the-memory-engine-vocabulary-is-extended-not-replaced.md)
* [ADR-0036 — Memory remembers and does not decide](adr/0036-memory-remembers-and-does-not-decide.md)
* [ADR-0035 — Knowledge is stored and not concluded](adr/0035-knowledge-is-stored-and-not-concluded.md)
* [KNOWLEDGE.md](KNOWLEDGE.md) — Module 025, the durable layer memory consolidates into
* [RESEARCH.md](RESEARCH.md) — the orchestration layer whose runs produce episodes
* [EXPERIMENTS.md](EXPERIMENTS.md) — the recording layer whose identifiers memory stores
* [ROADMAP.md](ROADMAP.md) — Module 026's dependencies, deliverables and completion criteria
