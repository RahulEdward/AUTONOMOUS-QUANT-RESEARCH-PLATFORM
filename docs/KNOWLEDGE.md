# Knowledge base

**Module 025 stores knowledge; it does not conclude anything.**

`aqrp.knowledge` is a deterministic, provenance-first store for what a research
programme has learned. It holds observations, results, hypotheses, assumptions,
decisions, definitions, methodology, limitations and citations; it records where each
came from and what supports it; it keeps contradictions as contradictions; and it
answers exact, structural, deterministically ordered queries about all of it.

It does not rank, score, embed, summarise, tag, resolve, promote, optimise, fit or
decide. Those refusals are the subject of
[ADR-0035](adr/0035-knowledge-is-stored-and-not-concluded.md) and are enforced by
`aqrp.knowledge.guard` and by the `knowledge-stores-and-does-not-conclude` boundary in
`architecture.yaml`.

> **Extended on 2026-08-24.** A revised knowledge-engine contract arrived numbered
> "Module 028" — an ordinal this platform had already spent on *Reporting & Charting*,
> with the knowledge base sitting at 025. It was implemented as an **extension of
> Module 025**, not a renumbering and not a second package, for the reasons recorded in
> [ADR-0039](adr/0039-the-knowledge-base-gains-a-claim-model.md). Sections 17–21 below
> cover what it added: a structured claim model, evidence stance, temporal validity, a
> categorical assurance label, and a quality report. No existing identifier changed, no
> name was removed, and no refusal was relaxed.

---

## 1. The data model

Two records carry the substance, and the split between them is the one thing in the
package that has to be right.

| Record | Answers | Identity |
|---|---|---|
| `KnowledgeItem` | *What is known?* | `ki-`, from the type, the normalised label and the scope |
| `KnowledgeVersion` | *What was said about it, when, by whom, on what basis?* | `kv-`, from the item, content, provenance, revision, parent, status, quality, author and annotations |

An **item** is the logical claim. It is coarse on purpose: every statement ever made
about it shares one `ki-` identifier, which is what makes "show me the history of this
claim" a lookup rather than a search.

A **version** is one immutable statement of it. It is frozen, identified by its content,
and nothing anywhere edits one.

Everything else hangs off those two:

```text
KnowledgeItem  ──┐
                 ├─ KnowledgeVersion ──┬─ KnowledgeProvenance ──┬─ KnowledgeSource   (ks-)
                 │       (kv-)         │        (kp-)           ├─ KnowledgeReference (kf-)
                 │                     │                        └─ ProvenanceChain
                 │                     ├─ KnowledgeEvidence (ke-)
                 │                     └─ tags, categories, status, quality, author
                 │
                 └─ KnowledgeRelation (kr-) ── KnowledgeRelationGraph
                                                       │
                                                       └─ KnowledgeConflict

KnowledgeCollection (kc-)   KnowledgeSnapshot (kn-)   KnowledgeIndex   KnowledgeQueryCache
```

### The ten knowledge types

`KnowledgeType` keeps apart the eight kinds the module contract names, plus two the
contract's own list of stored knowledge requires:

`FACT` · `OBSERVATION` · `HYPOTHESIS` · `ASSUMPTION` · `DECISION` · `RESULT` ·
`LIMITATION` · `REFERENCE` · `DEFINITION` · `METHODOLOGY`

There is no `OTHER` and no `GENERIC`. A kind that does not fit is a kind somebody has to
name, and a catch-all is where the distinction goes to die.

`RESULT` explicitly includes **negative** results. The majority of what a research
programme learns is which things did not work, and an archive that only kept the
successes charges the firm repeatedly for the same lesson.

`KnowledgeType.is_claim` marks the five kinds that assert something contradictable —
fact, observation, hypothesis, result, limitation — and separates them from the five that
record a choice, a meaning, a procedure or a pointer.

### Content is structured, never a blob

`KnowledgeVersion.content` is a canonically serialisable mapping. An observation carries
`{"metric": "sharpe", "value": 0.31, "sample": "2019-2021"}`, not a sentence. That is
what lets it be queried, fingerprinted and compared without anybody interpreting prose.

---

## 2. Identity

Nine registers, every one a digest of the thing it names. **No clock reaches any of
them.**

| Prefix | Register | Derived from |
|---|---|---|
| `ki-` | item | type, normalised label, scope |
| `kv-` | version | item, content fp, provenance fp, revision, parent, status, quality, author, annotation fp |
| `ks-` | source | kind, reference id, reference version, locator |
| `kf-` | reference | kind, citation, locator, external id |
| `ke-` | evidence | kind, source, artefact, locator, evidence digest |
| `kp-` | provenance | origin and every reference, transformation and chain link |
| `kr-` | relation | kind and endpoints (sorted, for symmetric kinds) |
| `kc-` | collection | name, purpose, sorted membership |
| `kn-` | snapshot | schema version and logical fingerprint |

Two researchers recording the same finding from the same run on two continents in two
years derive the same `kv-` identifier. That is what makes storing it twice a no-op
rather than a duplicate, and it is the property the whole base rests on: without it, "do
we already know this?" is unanswerable.

Timestamps are metadata everywhere and identity nowhere. `created_at` exists because a
reader wants to know a claim is four years old, and a query can filter on a date range —
but an identifier can be computed before the thing it names is stored, which is exactly
when a caller needs it.

**Labels are normalised only into the identity.** `normalise_label` collapses whitespace
and folds case; the stored label keeps whatever the author wrote. Three normalisations
and no more: anything further — stripping punctuation, stemming, removing stop words —
starts guessing at meaning.

**Tags and categories *are* in the version identity.** This departs from Module 022 and
the reason is set out in ADR-0035: a version here is immutable by contract, so the
alternative would be a store that edits a stored record in place when somebody re-files
it. Re-tagging produces revision *n+1* with an identical `content_fingerprint`, and it
still groups with its predecessor under `duplicate_key`.

---

## 3. Provenance

`KnowledgeProvenance` is the module contract's eight provenance questions turned into
fields.

| Question | Field |
|---|---|
| Where did this come from? | `sources` |
| Which artefact produced it? | `artifact_ids` |
| Which dataset and version? | `dataset_id`, `dataset_version` |
| Which experiment or run? | `experiment_id`, `experiment_version`, `run_id` |
| Which model and version? | `model_id`, `model_version` |
| Which citation supports it? | `references` |
| What transformations occurred? | `transformations` |
| Original, derived, imported or manual? | `origin` |

### Three refusals make the record trustworthy

**Derived knowledge may not be detached from its source.** `ProvenanceOrigin.DERIVED`
with nothing in `derived_from`, `sources` or `artifact_ids` is refused at construction —
before it has an identifier and before anything has cited it.

**Absence is said, not implied.** `ProvenanceOrigin.UNKNOWN` is a legitimate and often
correct answer, and `KnowledgeProvenance.unknown()` is how it is given. An `UNKNOWN`
carrying sources, artefacts or half a chain is refused: that is a guess wearing the label
for absence, and it is worse than either honest alternative because it reads as though
somebody checked.

**Provenance is never invented.** Nothing infers an origin from a timestamp, a name, a
shared fingerprint or the fact that two items were stored in one call.

### The chain

`ProvenanceChain` is the ladder the contract draws:

```text
SOURCE → ARTIFACT → OBSERVATION → FINDING → KNOWLEDGE_ITEM
```

Recorded as an ordered tuple of `ProvenanceLink` and checked to be non-descending.
Repeats are fine — two artefacts can contribute at the same rung — but a chain that runs
backwards describes a derivation that did not happen, and would still look perfectly
ordinary in a listing.

---

## 4. Versioning

**An update is a new version, never an overwrite.** Six methods produce a successor and
none edits anything:

| Method | Produces | Content |
|---|---|---|
| `revise(content=…)` | revision *n+1* | new |
| `relabel(tags=…)` | revision *n+1* | **unchanged** |
| `activate()` | revision *n+1*, `ACTIVE` | **unchanged** |
| `supersede()` | revision *n+1*, `SUPERSEDED` | **unchanged** |
| `retract(reason=…)` | revision *n+1*, `RETRACTED` | **unchanged** |
| `archive()` | revision *n+1*, `ARCHIVED` | **unchanged** |

Each names its predecessor as `parent_version` and leaves it exactly as it was.

The status transitions carry the **same content fingerprint** as the version they follow,
which is the honest encoding of what happened: retracting a claim does not change what
the claim said, it changes whether anybody stands behind it. A reader three years later
sees both facts, separately, with the author of each.

`retract` requires a reason. An unexplained retraction is indistinguishable from a lost
record, and the reason is usually the most valuable thing the archive learns from the
episode.

### Status

`DRAFT` · `ACTIVE` · `SUPERSEDED` · `RETRACTED` · `ARCHIVED`

`KnowledgeStatus.preserves_history` answers `True` for every member. There is no
`DELETED`.

### Quality

`VERIFIED` · `UNVERIFIED` · `DISPUTED` · `DERIVED` · `OBSERVED` · `ASSUMED`

These are **labels**, not computed judgements. Nothing in the package computes one —
there is no code path that could — and `check_quality_label`, called by the store on
every write, refuses `VERIFIED` or `DISPUTED` without a named author. Both are assertions
*about* somebody's work, and an unattributed one is the single kind of entry an archive
cannot act on.

---

## 5. Relations

Ten kinds: `supports` · `contradicts` · `derived_from` · `references` · `supersedes` ·
`duplicates` · `related_to` · `depends_on` · `produced_by` · `observed_in`.

Three structural properties live on the enumeration rather than in a table somebody has
to remember:

* **`is_acyclic`** — `derived_from`, `supersedes`, `depends_on`, `produced_by`. Each
  describes a derivation or a precedence, and a cycle makes ancestor traversal
  non-terminating. The other six may cycle honestly: three claims can each contradict the
  next, and that is a fact about the knowledge rather than a defect in the graph.
* **`is_symmetric`** — `contradicts`, `duplicates`, `related_to`. Their identity is
  computed over the *sorted* endpoint pair, so "A contradicts B" and "B contradicts A"
  are one edge. Recording a disagreement from both sides is the normal thing for two
  researchers to do, and an archive that counted it twice would report twice as many
  contradictions as it holds.
* **`incompatible_with`** — `supports` and `contradicts` cannot both hold between one
  pair, and neither can `duplicates` and `contradicts`.

### Five refusals, none of them repaired

Dangling endpoints (checked by the store against what it holds), self-references, cycles
in the four acyclic kinds, self-contradicting edge pairs, and — not an error — a repeat
of an edge already recorded, which is a no-op.

Nothing is silently fixed. An edge this module deleted on a caller's behalf is a
relationship the caller recorded and can no longer see.

Traversal is deterministic throughout: neighbours are visited in identifier order and
results are returned in identifier order.

---

## 6. Conflicts

Two findings can say opposite things and both can be honestly recorded:

```text
A: "Feature X improved out-of-sample performance."   run 2024-03,   800 bars
B: "Feature X did not improve performance."          run 2025-11, 40,000 bars
```

**The knowledge base does nothing about this.** It does not decide which is correct,
compute a truth score, weigh the evidence, prefer the more recent claim, prefer the larger
sample or prefer the profitable conclusion. It stores both claims, both provenances, both
bodies of evidence and the context of each, and it makes the disagreement *visible* so a
researcher sees it rather than reading whichever one the query happened to return.

`detect_conflicts` materialises the `contradicts` edges somebody recorded into
`KnowledgeConflict` records carrying both sides in full, symmetrically — there is no
"primary" side and no field a renderer could use to put one above the other.

`ConflictState` has two members:

* `OPEN` — both sides are `ACTIVE`.
* `DORMANT` — at least one side has been retracted, superseded or archived.

**There is no `RESOLVED`.** A conflict stops standing only because somebody withdrew a
claim, which is an act that is itself recorded, attributed and reversible — never because
this module concluded anything.

Detection is enumeration, not inference. Two items that disagree in their prose without
anybody having said so do not become a conflict: inferring one would mean deciding what
two sentences mean.

---

## 7. Evidence

`KnowledgeEvidence` points from a claim to something that bears on it, across ten kinds
(dataset, experiment, backtest, statistics, robustness, optimisation, ML result,
validation, document, manual).

The **evidence fingerprint** is the point of the record. `from_payload` digests the
canonical form of the payload the caller actually read, and `matches_payload` lets a
reader three years later ask whether the artefact still says what it said when it was
cited. An unfingerprinted citation returns `False` rather than claiming a match —
reporting a match would be the most misleading possible answer.

**Evidence is stored, not weighed.** There is no strength, weight, confidence, p-value or
threshold anywhere, and nothing counts supporting evidence against contradicting evidence
to reach a total. A claim with nine supporting citations and one contradicting citation is
stored as exactly that, and what it means is the reading researcher's judgement.

Evidence with no source is refused: an observation floating free of what was observed is
not evidence.

---

## 8. Retrieval

Exact and structural. `KnowledgeFilter` names values a stored version must literally
carry; `KnowledgeQuery` adds an ordering and a window the caller states;
`KnowledgeResult` reports what matched and how many matched before the window.

**There is no relevance anywhere.** `SortField` has nine members and every one is a field
the record carries. `check_ordering_is_declared` refuses an ordering that arrives as a
free-form string, which is the only way a relevance score could get in.

### Matching rules

* An empty field is **not** a constraint. A filter naming no types matches every type.
* Fields combine with **AND**; values within a field combine with **OR**.
* `tags_any` and `tags_all` are separate fields, because they are different questions and
  the store must not guess which the caller meant.
* `TextMatch` offers four literal comparisons — `EXACT`, `PREFIX`, `SUFFIX`, `CONTAINS` —
  with case sensitivity stated. No stemming, tokenising, synonyms, edit distance,
  embeddings or similarity.
* `RelationCriterion` requires a version to stand in a stated relation to a stated node;
  it is evaluated by the store, which is the only thing holding the graph.

### Ordering is total

Every sort key ends with a tie-break on the version identifier, so two processes asked
the same question of the same store return the same list — not merely the same set. A
listing whose order depends on insertion is a listing two people cannot compare, and
comparing listings is most of what an audit does.

### The index is an optimisation and nothing else

`KnowledgeIndex` holds inverted maps and `candidates()` returns a **superset** of the
answer, or `None` when it cannot narrow. The filter is then evaluated in full against
every candidate, so a query answered with the index and one answered by scanning return
identical results. An index that could decide would be an index that could be wrong.

### The cache

`KnowledgeQueryCache` is bounded, owned by one store, keyed on the query fingerprint
*plus* the store's content stamp *plus* the schema and engine versions. Writing anything
changes the stamp, which changes every key, which makes every cached answer unreachable.
A cache that had to be told to invalidate is a cache that will eventually not be told.

There is no module-level cache and no singleton.

---

## 9. Duplicates

`duplicate_key` is a digest of the **content fingerprint plus the provenance
fingerprint**. Both halves are needed. Content alone would call two independent
observations of one phenomenon a single observation, destroying the fact that two runs
found it; provenance alone would call every claim from one run the same claim.

`store.duplicate_groups()` reports the groups. **Nothing merges.** Two items that merely
look similar have different keys and are never brought together — a key that tolerated
near-matches would perform exactly the automatic merge the contract forbids.

---

## 10. Storage

`KnowledgeStore` is a Protocol. Two implementations ship:

* `InMemoryKnowledgeStore` — four dictionaries, a relation graph and a bounded cache.
* `FilesystemKnowledgeStore` — a directory of canonical JSON, one file per record, named
  by its identifier. It reads the whole base into an in-memory view on construction and
  every write goes to both, which keeps the two implementations from drifting: all the
  logic lives in one place and the filesystem store only adds bytes on disk.

**No external database.** A knowledge base that required a server to be running would be
one that stopped recording whenever the server was down — and the finding lost because
the archive was unavailable is exactly the finding that most needed recording.

### Four invariants

1. Identity is content-derived, so storing the same version twice is a no-op; different
   content under a held identifier raises `DuplicateKnowledgeError` rather than
   overwriting.
2. Nothing is updated in place. There is no `update` and no `upsert`.
3. **The only removal is `remove_draft`**, which accepts a `DRAFT` and refuses one
   anything references. Every other status is history.
4. Listings are ordered by identifier, never by insertion.

Relations are validated against what is held: a `put_relation` naming an absent node is
refused rather than accepted and reported later.

---

## 11. Snapshots

`KnowledgeSnapshot` captures selected identities, their versions, the relationship graph
between them, provenance, the schema version and a content digest — and restores without
changing a single identity.

**Two digests, because they answer two different questions:**

* `fingerprint` — the **logical** one, over the version, item, relation and collection
  *identifiers* plus the schema and engine versions. Every one of those is content-derived
  and clock-free, so the same logical state fingerprints identically whether captured
  today, restored next year, or taken on another machine. `snapshot_id` is built from it.
* `document_digest` — the **byte-level** one, over the full canonical documents,
  timestamps included. The logical fingerprint deliberately ignores metadata, so a
  document whose `created_at` was edited afterwards would otherwise pass.

`verify()` checks both and is called by every restore. Nothing repairs what it finds: a
snapshot that half-restored would leave a store in a state nobody selected.

---

## 12. Import and export

The export format **is** the snapshot format. Two serialisations of one thing drift, and
the second is always the one forgotten when a field is added.

`export_knowledge` / `import_knowledge` / `dumps_knowledge` / `loads_knowledge` /
`write_knowledge` / `read_knowledge` are the surface. Guarantees: stable ordering at every
level, canonical encoding, an explicit schema version, exact round-trip, provenance
preserved, relationships preserved, version identities preserved.

A document carrying a key this build does not know is **refused**, not partially read. An
unexpected key means the sender believed the format meant something else, and importing
the part that happens to parse would report success for a partial import.

---

## 13. Content safety

Imported text is data.

* `check_content_is_data` walks the structure and refuses anything that is not a string,
  number, boolean, null, list or string-keyed mapping — naming the offending key.
* Every record is rebuilt through its own `from_dict`, with the type fixed by which
  register the document put it in. There is no `__class__` key, no dotted path resolved to
  an import, no `eval` and no pickle.
* Nothing stored is imported, evaluated or called. There is no code path that could.

---

## 14. The boundary

`aqrp.knowledge` imports `aqrp.core` and `aqrp.utils`, and **nothing else from the
platform**. The `knowledge-stores-and-does-not-conclude` boundary in `architecture.yaml`
forbids the entire application layer, downward and upward alike, with
`forbid_later_modules: true`.

Every reference to another module's work — a dataset, an experiment, a run, a model, an
artefact — is an opaque string, never parsed. That is what the module contract asks for
and what keeps a storage layer from acquiring the ability to run the research it is meant
to be a neutral record of.

`aqrp.knowledge.guard` enforces what the import checker cannot express:

| Function | Checked | When |
|---|---|---|
| `check_quality_label` | no unattributed promotion to `VERIFIED`/`DISPUTED` | every `put_version` |
| `check_content_is_data` | stored content is plain data | every `KnowledgeVersion` |
| `check_ordering_is_declared` | ordering names fields the record carries | every `KnowledgeQuery` |
| `verify_no_search_surface` | no public name claims a forbidden capability | on demand |
| `check_assurance_is_not_ordered` | no sort field and no numeric value can order the assurance label | on demand |

`verify_no_search_surface` walks 1,565 names — every export and every public member of
every exported class — against 45 forbidden fragments, and it fails on
`rank_by_relevance`, `embed_content`, `semantic_search`, `resolve_conflict`,
`auto_tag_item`, `select_best_claim`, `truth_score`, `train_classifier`, `similarity_of`
and `confidence_for`. A guard that has never been observed to fail is not known to be a
guard, so it accepts an explicit list of names precisely so it can be shown to fail.

### The fifteen forbidden capabilities

embedding or vector search · semantic similarity · learned or automatic relevance
scoring · ranking or scoring retrieval results · deciding which of two contradicting
claims is correct · computing a truth, confidence or credibility score · weighing
evidence · automatic tagging · automatic summarisation · automatic promotion from
unverified to verified · generating a hypothesis, conclusion or research plan ·
generating a strategy or parameter set · optimising, searching or selecting a best
candidate · training or fitting a model · running an autonomous research loop

---

## 15. Claims

Added by [ADR-0039](adr/0039-the-knowledge-base-gains-a-claim-model.md).

A `KnowledgeClaim` is an assertion with a **subject, a predicate and an object**, rather
than a paragraph in a mapping. It also carries the statement in the author's own words,
the kind, the scope, a state, an assurance label, a validity interval, a provenance,
evidence, counter-evidence and limitations.

```python
from aqrp.knowledge import ClaimState, KnowledgeClaim, KnowledgeType

claim = KnowledgeClaim(
    subject="ema-cross",
    predicate="outperforms",
    object_value="buy-and-hold",
    statement="EMA crossover beat buy-and-hold on the 2015-2020 EURUSD sample.",
    knowledge_type=KnowledgeType.RESULT,
    scope={"instrument": "EURUSD", "timeframe": "1d"},
)
version = claim.as_version(author="r.okafor")  # a normal KnowledgeVersion
```

### A claim is a content shape, not a second archive

`to_content()` renders the claim into a `KnowledgeVersion`'s `content`; `from_content()`
and `from_version()` read it back. Everything Module 025 already does then applies
unchanged — versioning, immutability, the six successor methods, the relation graph,
snapshots, canonical JSON, both stores and the whole query surface.

So a claim has **two identifiers answering two questions**:

| Identifier | Question | Changes when |
|---|---|---|
| `kq-` | which assertion is this? | the triple, statement, kind or scope changes |
| `kv-` | which statement of it is this? | anything at all changes, state included |

"Has anybody claimed this before?" is the first. "What did we believe in March?" is the
second.

### The claim lifecycle

Six states, and **every move is an act by a named caller**:

```
                 ┌──────────────┐
                 │   PROPOSED   │  ← every claim starts here, and nothing returns to it
                 └──────┬───────┘
                        │
        ┌───────────────┼───────────────┬───────────────┐
        ▼               ▼               ▼               ▼
   ┌─────────┐    ┌───────────┐   ┌─────────┐   ┌────────────┐
   │SUPPORTED│◄──►│ CONTESTED │◄─►│ REFUTED │◄─►│ SUPERSEDED │
   └────┬────┘    └─────┬─────┘   └────┬────┘   └─────┬──────┘
        └───────────────┴──────┬───────┴──────────────┘
                               ▼
                        ┌─────────────┐
                        │  RETRACTED  │  ← terminal
                        └─────────────┘
```

```python
refuted = claim.transition_to(
    ClaimState.REFUTED,
    reason="the out-of-sample re-run disagreed at every horizon",
    author="r.okafor",
)
```

`transition_to` is the **only** way a state moves. It requires a reason and an author and
refuses blank ones. **Nothing in this package calls it.** There is no code path from
evidence to state: attaching nine supporting attestations to a `PROPOSED` claim leaves it
`PROPOSED`, because promoting it would be this layer deciding that nine is enough.

Two moves are refused: leaving `RETRACTED`, and re-entering `PROPOSED`. A claim that has
been argued about cannot become un-argued-about. Everything else is permitted in both
directions, because a refutation can itself be refuted.

### Why `REFUTED` is allowed here and `RESOLVED` is not allowed on a conflict

The line is **computed versus supplied**. `ConflictState`, `KnowledgeStatus` and
`KnowledgeQuality` are derived — from the graph, the version chain and the write path —
so a verdict member in any of them would be an opinion the archive formed by itself, with
nobody to attribute it to. A `ClaimState` is only ever an argument a named caller passed
with a reason attached. Recording that somebody refuted a claim is holding a fact about
the research record; concluding it is not.

---

## 16. Evidence stance and counter-evidence

`KnowledgeEvidence` is unchanged from Module 025 and still holds the kind, source,
artefact, locator, fingerprint and provenance. What it never held is anything about a
*claim* — it was built to be citable from many.

`KnowledgeAttestation` (`kx-`) is the binding: one evidence, one claim, one **stance**.

| Stance | Means |
|---|---|
| `SUPPORTS` | bears the claim out, in the citing author's reading |
| `CONTRADICTS` | goes against it |
| `QUALIFIES` | narrows where it holds without denying it |
| `DERIVES_FROM` | the claim was computed from this, not merely checked against it |
| `REPLICATES` | an independent reproduction |
| `SUPERSEDES` | replaces earlier evidence for the same claim |

The attestation also carries the **source version**, the **methodology** and the
**observation range** — the last by reusing `TemporalValidity` rather than declaring two
more datetime fields. `recorded_at` is metadata and never reaches the identity.

The stance is **inside** the `kx-` identity. That is what stops the same table cited for
and against one claim collapsing into one record: those are two attestations, they
disagree, and the disagreement survives.

### Nothing is weighed

There is no strength, no multiplier, no threshold and no method that reads a set of
attestations and reports which way they point. Four supporting and one contradicting is
four and one. What that amounts to is a judgement belonging to whoever produced the
evidence.

### Counter-evidence is a type, not a flag

`KnowledgeCounterEvidence` wraps an attestation whose stance opposes the claim, and
refuses one whose stance does not. A claim keeps its supporting and opposing attestations
in two separately-typed tuples, so "do not silently merge contradictory evidence" is
enforced by the type system rather than by everyone remembering to check a field.

```python
claim = claim.with_evidence(attestation)  # routed by its own stance, never by inference
claim.is_contested_by_evidence  # a fact about the record, not a verdict
```

---

## 17. Temporal validity

Four kinds of time, kept apart, because conflating any two of them produces an archive
that answers "was this true in March?" with the date somebody typed a record.

| Time | Where it lives | Means |
|---|---|---|
| **Validity** | `TemporalValidity.valid_from` / `valid_until` | when the claim is asserted to hold |
| **Observation** | `TemporalValidity.observed_from` / `observed_until` | the data window it was read out of |
| **Source** | `TemporalValidity.source_published_at` | when the cited source was published |
| **Creation** | `KnowledgeVersion.created_at` | when the record was written — **not** in `TemporalValidity` |

Creation time is deliberately excluded from the validity record: it already exists on the
version, and copying it would give the archive two answers to one question.

Intervals are **half-open** — `[from, until)` — so two consecutive claims can abut without
overlapping by one instant. A backwards interval is **refused, not swapped**: reversing it
silently would store a window nobody wrote and destroy the evidence that anything went
wrong. An unstated bound is **unbounded**, never the current clock — a claim with no
stated end has no stated end, and inventing one would be the archive deciding when
somebody's finding expired.

The gap between a claim's observation window and its validity window is exactly the
extrapolation its author is making. An archive storing only one of them cannot show a
reader that gap, which is the single most useful thing it could show them.

---

## 18. Assurance — the categorical answer to confidence

The revised contract asks for caller-supplied confidence and then provides the exit this
architecture needs: *if the existing architecture prohibits ordered confidence because it
creates hidden ranking, use a categorical/non-ordered representation instead, and record
the decision in an ADR.*

This architecture does prohibit it. `confidence` has been a forbidden name fragment since
Module 025 shipped, and "computing a truth, confidence or credibility score" is one of
the fifteen forbidden capabilities. An ordered scalar would also be ranking by the back
door: any query able to sort on it returns knowledge in an order nobody declared.

`KnowledgeAssurance` names **where** an author's backing comes from, not **how much** of
it there is:

`UNSPECIFIED` · `ASSERTED` · `OBSERVED` · `DERIVED` · `ATTESTED` · `REPLICATED` ·
`DISPUTED`

Four things keep the non-ordering structural rather than promised:

1. no member carries a numeric value;
2. there is no ordering method, so nothing can sequence two members;
3. there is no `SortField` member for it, so no query can order by it;
4. no code path in the package sets it — it arrives from a caller or it is `UNSPECIFIED`.

`check_assurance_is_not_ordered()` enforces (1) and (3) mechanically. An author who wants
to say how sure they are writes it in the statement, where it is attributable prose rather
than a sortable column.

---

## 19. Quality inspection

`inspect_knowledge()` checks an archive against the eleven defects the revised contract
names and **returns a report**. There is no `repair`, no `fix`, no `prune` and no argument
that turns one on, because a repair is a decision about which of two disagreeing records
is right.

```python
from aqrp.knowledge import InspectionCode, inspect_knowledge

report = inspect_knowledge(versions, relations=edges, source_ids=known)
report.is_clean
report.count(InspectionCode.BROKEN_CITATION)
report.findings_for(InspectionCode.INVALID_VERSION_CHAIN)
```

| Code | Found when |
|---|---|
| `MISSING_PROVENANCE` | no origin, source, artefact or chain — nothing to follow back |
| `INVALID_IDENTITY` | an identifier lacks its register's prefix, or a version disagrees with its item |
| `INVALID_VERSION_CHAIN` | a revision ordinal, a parent link, or the two together, describe a history that cannot have happened |
| `MISSING_SOURCE` | a piece of evidence names a source the caller does not hold |
| `BROKEN_CITATION` | a version's provenance cites a source the caller does not hold |
| `INVALID_TEMPORAL_INTERVAL` | an interval in stored content ends before it begins |
| `IMPOSSIBLE_RELATION` | an edge names an endpoint that is not held |
| `DUPLICATE_RELATION` | the same edge appears more than once in the supplied set |
| `FORBIDDEN_SELF_RELATION` | an edge joins a node to itself |
| `CONTRADICTORY_STATE_TRANSITION` | a claim moved between states its lifecycle does not permit |
| `ORPHANED_EVIDENCE` | an attestation names a claim that is not held |

**There is no severity and no score.** Ranking eleven kinds of defect against one another
is a judgement about what matters to a particular reader, and this layer does not have
that reader. Findings are de-duplicated and sorted on `(code, subject, detail)`, so two
processes given the same archive produce the same report in the same order.

The two source checks are reported only when `source_ids` is supplied, and neither
duplicates a constructor refusal: `KnowledgeProvenance` already refuses imported
knowledge naming no source and derived knowledge naming nothing it was derived from, so
those cannot reach the report. What a constructor cannot know is whether an identifier a
caller *did* supply names anything that exists.

Most of these defects cannot be built through this package's own records —
`TemporalValidity` refuses a backwards interval, the graph refuses a cycle and a
self-relation, a claim refuses a mismatched attestation. The checks exist anyway, because
knowledge arrives from documents written by other builds, hand-edited files and imports,
and the constructor refusals only guard the door this package owns.

`is_clean` is **not a certificate**: it says these eleven checks found nothing, not that
the knowledge is correct. No check reads what a claim asserts.

---

## 20. Named retrieval

Nine named lookups over the query layer Module 025 shipped. They are **free functions
taking a store**, not store methods — adding methods to the `KnowledgeStore` protocol
would break every implementation of it, including the two already shipped.

| Function | Answers |
|---|---|
| `get(store, item_id)` | one item |
| `get_version(store, version_id)` | one statement |
| `find_by_kind(store, *kinds)` | every statement of these kinds |
| `find_by_source(store, *source_ids)` | every statement whose provenance names these sources |
| `find_by_status(store, *statuses)` | by **version** lifecycle |
| `find_by_state(store, *states)` | by **claim** state |
| `find_by_subject(store, *subjects)` | exact match on a structured subject |
| `find_by_relation(store, kind, node)` | every statement joined to a node by an edge |
| `find_by_validity(store, moment)` | every statement asserted to hold at an instant |
| `retrieve_snapshot(snapshot)` | the statements a snapshot holds, verified first |

Every one takes `order_by` and `direction` and defaults them to the same `DEFAULT_ORDER`
— item, then revision, then the version-identifier tie-break the query layer appends. A
default that varied per function would be a ranking chosen by whoever wrote the function,
invisible at the call site.

`find_by_status` and `find_by_state` are different questions and the four-character
difference in their names is unfortunate but honest: a version can be `ACTIVE` while the
claim it carries is `CONTESTED`.

**Still no ranking.** `find_by_subject` is an exact string comparison, optionally
case-folded. `find_by_validity` is interval containment against a **caller-supplied**
instant — no clock is read, so the same question asked twice gets the same answer.
Neither is a similarity test, and there is no "best match" anywhere.

---

## 21. Limitations

Recorded plainly, because a limitation nobody wrote down is one somebody discovers under
pressure.

**Referenced identifiers cannot be validated.** Nothing here can confirm that a dataset,
experiment, run, model or artefact identifier names something that exists — the boundary
forbids the imports that would let it. A source naming `ds-nonexistent` is stored. This
is a deliberate trade ([ADR-0035](adr/0035-knowledge-is-stored-and-not-concluded.md)); a
dangling reference is visible to anyone who looks, whereas a research layer reachable
from the archive is not. The check belongs in a higher layer that holds both.

**Text retrieval is literal.** Four comparisons over stored strings and the canonical JSON
of the content. A researcher who searches for "mean reversion" will not find an item
labelled "reversion to the mean". This is the intended behaviour, not a gap to be filled
by similarity.

**Conflicts must be recorded to be seen.** The base surfaces `contradicts` edges somebody
wrote down. Two stored claims that genuinely contradict each other and that nobody linked
are invisible to `detect_conflicts`.

**Relabelling produces revisions.** Re-tagging a statement adds a revision with identical
content. That is auditable and correct, and it means a heavily re-filed item accumulates
versions that differ only by a keyword.

**The filesystem store loads the whole base into memory** on construction, and holds it
there. Fine for a research archive of any realistic size; not a design for millions of
records. The Protocol exists so a different backend can be added without a caller
changing.

**Query evaluation is linear in the candidate set.** The index narrows on closed
vocabularies and identifiers, but the date window, the text criterion, `tags_all` and the
relation criterion are all evaluated per candidate.

**The cache is per-process and per-store instance.** Two stores over the same directory do
not share one, and a write through one is not seen by the other until it is reopened.

**No CLI.** Module 024 shipped without one and so does this. A knowledge base is written
to by the layers above it, and a command surface invented before Modules 026 and 027
exist would be a guess at what they need.

**A claim's subject is a string this layer never resolves.** Two authors writing
`ema-cross` and `EMA crossover` have written two claims, and `find_by_subject` will not
connect them. Connecting them means deciding they mean the same thing, which is semantic
comparison and is forbidden.

**`find_by_subject` and `find_by_validity` are linear.** They read structured content,
which the index does not cover — the index narrows on filter fields. Making them indexed
would mean promoting subject and validity to indexed filter fields, a change to Module
025's completed query layer that this extension does not need enough to justify.

**Two state vocabularies must be kept apart.** `KnowledgeStatus` is the version lifecycle
and `ClaimState` is the claim's, and a version can be `ACTIVE` while the claim it carries
is `CONTESTED`. The distinction is real — the second is an author's position, the first is
the record's — but it is one more thing to hold in mind, and `find_by_status` and
`find_by_state` differ by four characters.

**Nothing validates a cited source unless you say what exists.** `inspect_knowledge`
reports a broken citation only when `source_ids` is supplied; with an empty register it
reports none, because "I am not telling you which sources exist" must not read as "every
citation is broken".

**Dedicated tests are deferred.** Module 025 shipped as a build-only phase, and the
ADR-0039 extension follows the same instruction. What was actually run is recorded in
[BUILD_LEDGER.md](BUILD_LEDGER.md) — the doctest suite, the architecture gate,
`mypy --strict`, the conclusion guard and the full existing suite.
**Build verification is not equivalent to full behavioural proof.**

---

## 22. Related

* [ADR-0035 — Knowledge is stored and not concluded](adr/0035-knowledge-is-stored-and-not-concluded.md)
* [ADR-0039 — The knowledge base gains a claim model, and still concludes nothing](adr/0039-the-knowledge-base-gains-a-claim-model.md)
* [ADR-0037 — The memory engine vocabulary is extended, not replaced](adr/0037-the-memory-engine-vocabulary-is-extended-not-replaced.md) — the precedent for a revised contract arriving under a spent ordinal
* [ADR-0031 — Module 022 records research and does not perform it](adr/0031-module-022-records-research-and-does-not-perform-it.md)
* [EXPERIMENTS.md](EXPERIMENTS.md) — the recording layer whose identifiers this module stores
* [RESEARCH.md](RESEARCH.md) — the orchestration layer whose runs produce what is recorded here
* [MEMORY.md](MEMORY.md) — the layer that consolidates into this one, and the memory/knowledge distinction
* [ROADMAP.md](ROADMAP.md) — Module 025's dependencies, deliverables and completion criteria
