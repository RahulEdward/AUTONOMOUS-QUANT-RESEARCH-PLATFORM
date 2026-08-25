# ADR-0035 — Knowledge is stored and not concluded

* **Status.** Accepted
* **Date.** 2026-08-21
* **Supersedes.** Nothing.
* **Amends.** Nothing in the roadmap's ordinals or dependencies. It adds the boundary
  `knowledge-stores-and-does-not-conclude` to `architecture.yaml`, and it records that
  Module 025's declared dependency on Modules 022 and 023 is satisfied by identifiers
  rather than by imports.

## Context

Module 025 is the first module in the platform that stores a **claim**.

Every module before it stores a *measurement*. A backtest result is what the replay
produced. A performance table is arithmetic over that. A robustness report is a stated
perturbation applied. An experiment record is a payload the caller handed over. None of
them says anything is *true*; each says what happened when a specified thing was run.

A knowledge base does say things. "Feature X carries no signal after costs" is a claim
about the world, made by a person, on the basis of evidence, and it can be wrong. That
changes the shape of the risk, and it changes it in two directions at once.

### The upward risk is the familiar one

The eleven boundaries below this one (ADRs 0017, 0023, 0025, 0026, 0027, 0028, 0029,
0031, 0033, 0034) are versions of one argument: *a layer that can reach upward into
research can choose what it evaluates, and a choice nobody recorded is invisible in the
artefact.* It applies here unchanged. A storage layer that could import
`aqrp.optimization` could run a search to decide what to store; one that could import
`aqrp.research` could run a study; one that could import `aqrp.ml` could fit a model.
Modules 026 and 027 sit above this one and call into it, so the edge must not point
back.

### The downward risk is the new one, and it is not about imports at all

The dangerous thing a knowledge base can do is not *call* something. It is *conclude*
something, using nothing but the records it already holds.

Three doors, all of which open by themselves if nobody nails them shut:

1. **Relevance.** The moment retrieval returns "the best matches first", the base is
   deciding which of the things it holds a researcher sees. Two people asking the same
   question get the same set in a different order, act on the first three results, and
   reach different conclusions — and nothing in any artefact records that an ordering was
   chosen for them. Semantic search, embeddings and learned relevance are the same door
   with a model behind it: the answer now depends on a model version nobody recorded and
   changes when it is retrained.

2. **Conflict resolution.** The base will hold contradictions — a 2024 run saying a
   feature helps and a 2025 run saying it does not. It is trivially easy to write a rule
   that picks one: prefer the more recent, prefer the larger sample, prefer the one with
   more supporting evidence, compute a confidence from the count. Each of those is a
   research judgement, each is defensible in some circumstances and wrong in others, and
   each, once encoded, is applied silently to every disagreement the base ever holds. The
   reader sees one claim and does not learn that there were two.

3. **Automatic labels.** A base that could compute a quality label would eventually
   promote a claim from unverified to verified because enough evidence accumulated. At
   that point "verified" means "the arithmetic was satisfied", nobody can be asked what
   they checked, and the label — which exists precisely so that a reader can tell checked
   work from unchecked work — means nothing.

All three are worse than the ordinary form of research bias, because they leave no
trace. An over-fitted strategy at least has a suspicious equity curve. A knowledge base
that quietly ranked, quietly resolved and quietly promoted produces records that look
exactly like records a careful person wrote.

### There is a third risk, specific to storage

Knowledge arrives from outside: imports, pasted text, documents. A store that could
execute what it holds is a store that executes text somebody else wrote. This is not an
epistemic problem; it is the ordinary one, and it needs the ordinary answer.

## Decision

**1. Module 025 stores and retrieves. It does not judge.**

There is no ranking, no scoring, no relevance, no similarity, no embedding, no vector
search, no automatic tagging, no automatic summarisation and no conflict resolution
anywhere in `aqrp.knowledge`. `SortField` has nine members and every one of them is a
field a stored record carries, so an ordering built from them cannot be a relevance
score; `check_ordering_is_declared` refuses an ordering that arrives as a free-form
string, which is the only way one could get in.

**2. A contradiction is stored as a contradiction.**

`KnowledgeConflict` carries both claims, both provenances and both bodies of evidence,
symmetrically — there is no "primary" side and no field a renderer could use to put one
above the other. `ConflictState` has two members, `OPEN` and `DORMANT`, both structural:
a conflict is open while both sides are `ACTIVE`, and dormant once somebody retracted,
superseded or archived one. **There is deliberately no `RESOLVED`.** Resolution is a
judgement about which side was right, and it belongs to whoever produced the evidence.

Detection is enumeration, not inference: `detect_conflicts` materialises the
`contradicts` edges somebody recorded. It does not read two pieces of content and decide
they disagree, because deciding what two claims *mean* is the semantic judgement this
record exists to forbid.

**3. Nothing counts evidence.**

There is no method returning how many pieces of evidence support each side of a
disagreement. A caller handed two numbers compares them, and a comparison of evidence
counts is a verdict reached by arithmetic nobody chose. The evidence is on the record, in
full, on both sides, and the researcher reads it.

**4. A quality label is asserted by somebody, never computed.**

`KnowledgeQuality` is a label. Nothing in the package computes one — there is no code
path that could — and `check_quality_label`, called by the store on every write, refuses
`VERIFIED` or `DISPUTED` without a named author. §17 of the module contract says the base
must never promote an item from unverified to verified; this is that sentence with an
exception type behind it.

**5. Identity is content-derived, and no clock reaches one.**

Nine registers, all digests of what they name. Two researchers recording the same finding
from the same run derive the same `kv-` identifier on two continents in two years, which
is what makes storing it twice a no-op rather than a duplicate. A snapshot's logical
fingerprint is built from those identifiers alone, so the same logical state fingerprints
identically whether it was captured today or restored next year.

**6. A version is immutable, and history survives being wrong.**

`revise`, `retract`, `archive`, `supersede`, `activate` and `relabel` each produce
revision *n+1* naming *n* as its parent; none edits anything. The status transitions carry
the **same content fingerprint** as the version they follow, which is the honest encoding
of what happened — retracting a claim does not change what the claim said, it changes
whether anybody stands behind it, and a reader three years later needs both facts with
the author of each.

The only removal is `remove_draft`, which accepts a `DRAFT` and refuses one anything
references. Every other status is history: an `ACTIVE` claim was asserted, a `RETRACTED`
one records that somebody withdrew it, a `SUPERSEDED` one records what was believed
before, an `ARCHIVED` one records what was true of a system that is gone.

**7. Provenance is stated or declared unknown, and never invented.**

`ProvenanceOrigin.DERIVED` with nothing it was derived from is refused.
`IMPORTED` with no source is refused. `MANUAL` with no author is refused. And an
`UNKNOWN` carrying sources, artefacts or half a chain is refused — that is a guess wearing
the label for absence, and it is worse than either honest alternative because it reads as
though somebody checked. `KnowledgeProvenance.unknown()` is the supported way to say
nothing is known, and it is the default everywhere provenance is optional.

**8. Stored knowledge is data.**

`check_content_is_data` walks the structure and refuses anything that is not a string,
number, boolean, null, list or string-keyed mapping, naming the offending key. Snapshots
and documents rebuild every record through its own `from_dict`, with the type fixed by
which register the document put it in: there is no `__class__` key, no dotted path
resolved to an import, no `eval` and no pickle. An imported document carrying a key this
build does not know is refused rather than partially read.

**9. The boundary is machine-enforced, and it forbids the whole application layer.**

`architecture.yaml` gains `knowledge-stores-and-does-not-conclude`, with
`forbid_later_modules: true` and a `must_not_import` list naming **every** application
package. `aqrp.knowledge` imports `aqrp.core` and `aqrp.utils` and nothing else from the
platform.

## Consequences

### Module 025's declared dependency on 022 and 023 is conceptual, not an import edge

The roadmap declares `depends_on: [22, 23]` and this ADR leaves it exactly as it is. The
dependency is real — the knowledge base exists to record what a completed experiment or
research run produced, and its vocabulary is shaped by theirs — but it is realised
through **identifiers**, which is what §12 of the module contract asks for: *prefer
IDs/references over importing large implementation packages*.

Module 022 is the precedent and the argument is the same one ADR-0031 makes. That module
records research and is forbidden the evaluation layers beneath it, because it never
reads evidence: every result reaches it as a payload the caller produced. The same holds
here with one more turn of the screw. A knowledge base that could import
`aqrp.experiments` could go and read the archive to decide what to store; one that can
only hold an `xp-` string can record what it was told and nothing else. An identifier is
also the more durable reference: it survives the producing module changing its record
shapes, and it is still resolvable by whoever holds that module years later.

The cost is stated plainly: **nothing in `aqrp.knowledge` can validate that a referenced
dataset, experiment, run, model or artefact exists.** A source naming `ds-nonexistent` is
stored. That is a real limitation and it is recorded in `docs/KNOWLEDGE.md` §Limitations.
It is the right trade — the alternative is a storage layer wired into ten application
packages, and a dangling reference is visible to anyone who looks, whereas a research
layer reachable from the archive is not.

### Tags and categories are in the version identity, departing from Module 022

Module 022's identity module states that a digest never covers a tag, because adding a
label to an experiment must not create a second experiment. That reasoning does not carry
over. There, tags annotate a study that exists independently of them. Here the version
*is* the record and it is immutable by contract (§6), so the only alternative would be a
store that edits a stored version in place when somebody re-files it — which is the one
thing this module promises never to do.

Re-tagging therefore produces revision *n+1* with an identical `content_fingerprint`.
That is cheap, fully auditable, and still groups with its predecessor under
`duplicate_key`, which is computed from content and provenance and not from how the item
was filed.

### `KnowledgeStore` is the surface the roadmap called `KnowledgeBase`

The roadmap's planned entry named `KnowledgeBase`, `Finding`, `Provenance` and
`Contradiction`. The delivered surface is `KnowledgeStore` (the protocol, with an
in-memory and a filesystem implementation), `KnowledgeItem` plus `KnowledgeVersion` —
which separate the claim from each statement of it, a distinction `Finding` cannot make —
`KnowledgeProvenance`, and `KnowledgeConflict`. The mapping is recorded in
`docs/ROADMAP.md` under this module's "Changed from the planned entry".

### There is no CLI surface

Module 024 shipped without one and so does this. A knowledge base is written to by the
layers above it, not by hand at a prompt, and a command surface invented before Modules
026 and 027 exist would be a guess at what they need.

### Dedicated tests are deferred

Module 025 ships as a build-only phase, as Modules 017 to 024 did. Its four test tiers
are deferred to the platform-wide validation pass. What was actually run is recorded in
`docs/BUILD_LEDGER.md`; the architecture suite's completed-module assertion is updated to
`001–025` and passes. **Build verification is not equivalent to behavioural proof**, and
the ledger says so in those words.

## Alternatives considered

**Let the base rank results by recency.** Rejected. Recency is a research judgement
dressed as a default: a 2019 finding on 40,000 bars is frequently better evidence than a
2025 finding on 800, and a base that put the 2025 one first would be making that call for
every reader, silently, forever. A caller who wants recency asks for
`SortField.CREATED_AT`, and then the ordering is in the query and visible in the record.

**Let the base compute a confidence from the evidence count.** Rejected, and it is the
most tempting of the three. It would produce a number that looks objective, is trivially
gamed by recording the same run twice, and would be quoted in reports as though somebody
had assessed it.

**Merge duplicates automatically.** Rejected. §9 asks for a deterministic duplicate
*identity*, and that is what `duplicate_key` is: content plus provenance. Two statements
sharing it say the same thing on the same basis and are reported as a group. Merging them
would discard one of the two sets of source references, and two independent observations
of one phenomenon are more valuable than one observation asserted twice.

**Add text search with stemming and tokenisation.** Rejected as the first step onto the
ranking road. Four literal comparisons — equal, starts-with, ends-with, contains, with
case sensitivity stated — are what `TextMatch` offers. Anything beyond them starts
guessing at meaning, and a base that guessed would return different findings to two
researchers who typed the same query differently.

**Permit `aqrp.knowledge` to import `aqrp.experiments` so that references could be
validated.** Rejected, as set out above. The validation it would buy is worth less than
the boundary it would cost, and the same check can be performed at a higher layer that is
allowed to hold both.
