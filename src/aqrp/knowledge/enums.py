"""The closed vocabularies knowledge is written in.

Thirteen enumerations. Each one names a distinction a reader has to be able to
make years later, from the stored record alone, with nobody left to ask.

Ten shipped with Module 025. :class:`ClaimState`, :class:`EvidenceStance` and
:class:`KnowledgeAssurance` were added under
``docs/adr/0039-the-knowledge-base-gains-a-claim-model.md`` against a
revised contract; no existing member was removed or given a new meaning.

**A claim, an observation and a guess are not the same thing**, and
:class:`KnowledgeType` is where that is kept true. §2 of this module's contract
names eight kinds - fact, observation, hypothesis, assumption, decision, result,
limitation, reference - and forbids collapsing them into a generic text blob. Two
more are added because §2's own list of what knowledge *may include* names them:
a feature or indicator definition is a ``DEFINITION`` and a methodology note is
``METHODOLOGY``. Ten members, no ``OTHER`` and no ``GENERIC``: a kind that does not
fit is a kind somebody has to name, and a catch-all is where the distinction goes
to die.

**Five absences are as deliberate as the members.**

*There is no ``TRUE``, ``FALSE`` or ``CONFIRMED``.* Not in
:class:`KnowledgeStatus`, not in :class:`KnowledgeQuality`, not in
:class:`ConflictState`. This module stores claims and the evidence attached to
them; deciding which claim is correct is a research judgement and belongs to the
layer doing the research.

:class:`ClaimState` does have ``SUPPORTED``, ``CONTESTED`` and ``REFUTED``, and
the line between it and the three enumerations above is the line this whole
package is built on: **those three are computed and it is not.**
:class:`ConflictState` is derived from the graph, :class:`KnowledgeStatus` from
the version chain, :class:`KnowledgeQuality` is checked on every write - so a
``REFUTED`` member in any of them would be a verdict the archive reached by
itself. A :class:`ClaimState` is only ever an argument a named caller passed with
a provenance attached. Recording that Dr Okafor refuted a claim on a stated date
is holding a fact about the research record; concluding it is not.

*There is no ``RESOLVED`` conflict.* A contradiction between two live claims is
``OPEN`` and one where a side has been retracted or superseded is ``DORMANT``.
Both are structural facts about the graph. "Resolved" would be an opinion, and an
opinion recorded by the archive is one nobody can attribute.

*There is no ``RELEVANT`` and no ``SCORE`` anywhere.* Ordering is by
:class:`SortField`, every member of which is a field the record actually carries.
There is no member meaning "how well this matched", because computing one is
ranking and §8 and §21 forbid it.

*There is no ordered confidence.* :class:`KnowledgeAssurance` is the categorical
form §16 of the revised contract asks for when the architecture forbids the
ordered one, and this architecture does forbid it. It names *where* an author's
backing comes from, never *how much* of it there is; it has no numeric value, no
ordering, and no :class:`SortField` member, so no query can rank on it.

*There is no ``AUTO``.* Not for quality, not for status, not for provenance
origin. Every one of them is asserted by a caller or is ``UNKNOWN``.

*There is no ``DELETED``.* :class:`KnowledgeStatus` offers ``RETRACTED`` and
``ARCHIVED``, both of which preserve what was said. §16 requires that history
survive being wrong.
"""

from __future__ import annotations

import enum

__all__ = [
    "ActorKind",
    "ClaimState",
    "ConflictState",
    "EvidenceKind",
    "EvidenceStance",
    "KnowledgeAssurance",
    "KnowledgeQuality",
    "KnowledgeStatus",
    "KnowledgeType",
    "ProvenanceOrigin",
    "ProvenanceStage",
    "RelationKind",
    "SortDirection",
    "SortField",
    "SourceKind",
    "TextMatch",
]


class KnowledgeType(enum.StrEnum):
    """What kind of thing a knowledge item is.

    The distinction this vocabulary protects is the one §2 of the contract puts
    first: a fact, an observation, a hypothesis and an assumption are four
    different epistemic objects, and a store that flattened them into "notes"
    would make the archive unable to answer the only question that matters about a
    claim - how much weight it can carry.
    """

    FACT = "fact"
    """Something taken as given and not derived here: an instrument's contract
    size, a session's opening time, a stated definition of a metric. A fact can
    still be wrong; it is a fact in the sense that this archive did not measure
    it."""

    OBSERVATION = "observation"
    """Something seen in evidence. "The equity curve fell 12% between March and
    May of the sample." An observation is bound to the artefact it was seen in;
    without that it is a memory rather than a record."""

    HYPOTHESIS = "hypothesis"
    """Something proposed and not yet tested. Stated before the work, which is
    what makes the later result interpretable at all."""

    ASSUMPTION = "assumption"
    """Something relied upon without being established. "Fills are available at
    the touch." An assumption is the most valuable thing in a research archive and
    the most frequently unrecorded, because it is the thing everybody knew at the
    time."""

    DECISION = "decision"
    """A choice that was made, by whom, and on what basis. An architecture
    decision, a threshold somebody set, a family that was abandoned."""

    RESULT = "result"
    """An outcome produced by a run: what a backtest, a validation pass, an
    optimisation or a fit actually returned. **Including a negative one** - the
    majority of what a research programme learns is which things did not work, and
    an archive that only kept the successes charges the firm repeatedly for the
    same lesson."""

    LIMITATION = "limitation"
    """A stated boundary on what a result can support: the sample it came from,
    the regime it was measured in, the cost model it assumed."""

    REFERENCE = "reference"
    """A citation or pointer to something outside the platform: a paper, a book, a
    vendor document, an internal memo."""

    DEFINITION = "definition"
    """The meaning of a named thing the platform uses: a feature, an indicator, a
    dataset column, a metric. Present because §2 lists feature and indicator
    definitions among the knowledge this module stores, and a definition is not an
    observation about the thing it defines."""

    METHODOLOGY = "methodology"
    """How something is done: a procedure, a protocol, a convention. Present for
    the same reason as ``DEFINITION`` - §2 names methodology notes - and kept
    apart from ``DECISION`` because a method is followed repeatedly and a decision
    is made once."""

    @property
    def is_claim(self) -> bool:
        """Return whether this kind asserts something that could be contradicted.

        Returns:
            ``True`` for the five kinds that make an assertion about the world -
            fact, observation, hypothesis, result and limitation - and ``False``
            for the five that record a choice, a meaning, a procedure or a
            pointer. A contradiction between two definitions is a naming clash and
            not a disagreement about evidence, and the two want different remedies.

        Example:
            >>> KnowledgeType.OBSERVATION.is_claim
            True
            >>> KnowledgeType.REFERENCE.is_claim
            False
        """
        return self in {
            KnowledgeType.FACT,
            KnowledgeType.OBSERVATION,
            KnowledgeType.HYPOTHESIS,
            KnowledgeType.RESULT,
            KnowledgeType.LIMITATION,
        }


class KnowledgeStatus(enum.StrEnum):
    """Where a version of a knowledge item stands in its life.

    The five members §16 of the contract requires. Nothing here erases: the two
    endings both keep the text, and the difference between them is *why* the claim
    stopped being current.
    """

    DRAFT = "draft"
    """Written and not yet asserted. The only status whose version may be removed
    from a store, and only while nothing references it."""

    ACTIVE = "active"
    """Asserted and current."""

    SUPERSEDED = "superseded"
    """Replaced by a later version of the same item. The content stays exactly as
    it was; the ``supersedes`` relation says what replaced it."""

    RETRACTED = "retracted"
    """Withdrawn by its author. **The record is preserved.** A retraction says
    "we no longer stand behind this", which is a different and far more useful
    statement than the claim having never existed - a reader tracing a decision
    made three years ago needs to see what was believed at the time."""

    ARCHIVED = "archived"
    """No longer current and not withdrawn: a finding about a dataset that is no
    longer traded, a methodology for a system that was decommissioned. Kept out of
    default listings and never deleted."""

    @property
    def is_current(self) -> bool:
        """Return whether this status describes a live claim.

        Returns:
            ``True`` only for ``ACTIVE``. ``DRAFT`` is deliberately not current: a
            draft that counted as live would let unasserted text be cited.

        Example:
            >>> KnowledgeStatus.ACTIVE.is_current
            True
            >>> KnowledgeStatus.DRAFT.is_current
            False
        """
        return self is KnowledgeStatus.ACTIVE

    @property
    def preserves_history(self) -> bool:
        """Return whether reaching this status keeps the content intact.

        Returns:
            ``True`` for every member. The property exists to be asserted against
            rather than to discriminate: if a sixth status is ever added that
            answers ``False``, that is the moment somebody has to justify deleting
            a research record.
        """
        return True


class KnowledgeQuality(enum.StrEnum):
    """How much a stored claim has been established, as a label.

    §17 of the contract is explicit that these are labels rather than automatic
    truth judgements, and that nothing may promote an item from unverified to
    verified on its own. Nothing in this package computes a member of this
    enumeration: every value is supplied by the caller and attributed to an author,
    and :func:`aqrp.knowledge.guard.check_quality_label` refuses a move to
    ``VERIFIED`` that nobody signed.
    """

    VERIFIED = "verified"
    """Checked by a named author or a named process, which is recorded."""

    UNVERIFIED = "unverified"
    """Not checked. The default, because it is the honest one."""

    DISPUTED = "disputed"
    """Contradicted by other stored knowledge, and the contradiction stands. Not
    a verdict on either side."""

    DERIVED = "derived"
    """Computed from other knowledge rather than observed directly."""

    OBSERVED = "observed"
    """Seen in evidence held by the archive."""

    ASSUMED = "assumed"
    """Relied upon without being established."""

    @property
    def requires_author(self) -> bool:
        """Return whether asserting this label requires a named author.

        Returns:
            ``True`` for ``VERIFIED`` and ``DISPUTED``. Both are assertions *about*
            other work, and an unattributed assertion about somebody's result is
            the one kind of entry an archive cannot act on.

        Example:
            >>> KnowledgeQuality.VERIFIED.requires_author
            True
            >>> KnowledgeQuality.UNVERIFIED.requires_author
            False
        """
        return self in {KnowledgeQuality.VERIFIED, KnowledgeQuality.DISPUTED}


class ProvenanceOrigin(enum.StrEnum):
    """How a knowledge item came to exist.

    §4 of the contract asks every stored item to answer whether it is original,
    derived, imported or manually entered, and to say ``UNKNOWN`` explicitly when
    it cannot. Those five members are exactly this vocabulary, and
    :class:`~aqrp.knowledge.provenance.KnowledgeProvenance` refuses the
    combinations that would make one of them a lie.
    """

    ORIGINAL = "original"
    """Produced by this platform, from an artefact or run it holds."""

    DERIVED = "derived"
    """Computed from other knowledge already in the base. Must name what it was
    derived from; §4 forbids silently detaching derived knowledge from its
    source."""

    IMPORTED = "imported"
    """Brought in from outside: a paper, a vendor note, another system's export.
    Must name a source."""

    MANUAL = "manual"
    """Typed in by a person, on their own authority. Must name that person."""

    UNKNOWN = "unknown"
    """Nothing is known about where this came from. **This is a legitimate
    answer** and the only honest one when the origin is genuinely lost. It must be
    empty of everything else: an ``UNKNOWN`` carrying half a chain is a guess
    wearing the label for absence."""


class ProvenanceStage(enum.StrEnum):
    """One rung of the derivation ladder §4 of the contract draws.

    ``SOURCE`` to ``ARTIFACT`` to ``OBSERVATION`` to ``FINDING`` to
    ``KNOWLEDGE_ITEM``. A :class:`~aqrp.knowledge.provenance.ProvenanceChain` is
    checked to run in this order and no other, because a chain that ran backwards
    would describe a derivation that did not happen and would still look perfectly
    ordinary in a listing.
    """

    SOURCE = "source"
    """Where the information entered the platform: a dataset, a document, a
    person."""

    ARTIFACT = "artifact"
    """A recorded output that carries it: a backtest result, an evaluation, a
    validation report."""

    OBSERVATION = "observation"
    """Something noticed in that artefact."""

    FINDING = "finding"
    """An observation carried into a statement about the research."""

    KNOWLEDGE_ITEM = "knowledge_item"
    """The stored item itself, at the top of the ladder."""

    @property
    def rung(self) -> int:
        """Return this stage's position, counting from the source.

        Returns:
            ``0`` through ``4``. Used to check that a chain is non-descending;
            repeats are permitted, because two artefacts can contribute at the
            same rung.

        Example:
            >>> ProvenanceStage.SOURCE.rung < ProvenanceStage.FINDING.rung
            True
        """
        order = (
            ProvenanceStage.SOURCE,
            ProvenanceStage.ARTIFACT,
            ProvenanceStage.OBSERVATION,
            ProvenanceStage.FINDING,
            ProvenanceStage.KNOWLEDGE_ITEM,
        )
        return order.index(self)


class SourceKind(enum.StrEnum):
    """What sort of thing a knowledge source is.

    Every member names something identified by an opaque identifier that some
    other module minted. This package never imports those modules and never parses
    their identifiers - §12 of the contract asks for references rather than
    imports - so the kind is what tells a reader which register an identifier
    belongs to.
    """

    DATASET = "dataset"
    """A Module 017 dataset, identified by its identity and version."""

    EXPERIMENT = "experiment"
    """A Module 022 experiment or experiment version."""

    RESEARCH_RUN = "research_run"
    """A Module 023 research run."""

    BACKTEST = "backtest"
    """A Module 013 backtest result."""

    MODEL = "model"
    """A Module 024 fit or artefact."""

    ARTIFACT = "artifact"
    """A recorded artefact of any producing module, identified by artefact
    identity."""

    DOCUMENT = "document"
    """Something written: a paper, a memo, a vendor specification."""

    EXTERNAL = "external"
    """A system outside the platform."""

    MANUAL = "manual"
    """A person."""

    UNKNOWN = "unknown"
    """Not known. Explicit, for the same reason ``ProvenanceOrigin.UNKNOWN`` is."""


class EvidenceKind(enum.StrEnum):
    """What sort of evidence supports a claim.

    §11 of the contract lists these. The knowledge base *stores* evidence; it does
    not decide whether the evidence is statistically adequate. There is no member
    meaning "strong" or "weak", and no field anywhere carrying a weight.
    """

    DATASET = "dataset"
    """The data itself, at a stated identity and version."""

    EXPERIMENT = "experiment"
    """A recorded experiment run."""

    BACKTEST = "backtest"
    """A backtest result."""

    STATISTICS = "statistics"
    """A performance measurement."""

    ROBUSTNESS = "robustness"
    """A robustness or perturbation report."""

    OPTIMIZATION = "optimization"
    """An optimisation record, including the candidates it proposed."""

    ML_RESULT = "ml_result"
    """A fit or an evaluation from the modelling layer."""

    VALIDATION = "validation"
    """A data-validation report."""

    DOCUMENT = "document"
    """An external document, with the section it was read at."""

    MANUAL = "manual"
    """Supplied by a person, on their own authority."""


class RelationKind(enum.StrEnum):
    """How two knowledge nodes stand to one another.

    Thirteen kinds. The first ten are the ones §5 of the original contract names;
    ``qualifies``, ``replicates`` and ``defines`` were added under
    ``docs/adr/0039-the-knowledge-base-gains-a-claim-model.md``, which
    records why the revised contract's relation vocabulary is a superset of this
    one rather than a replacement for it.

    Three properties on this enumeration carry the structural rules the graph
    enforces, so that the rules live with the vocabulary rather than in a table
    somebody has to remember to update.
    """

    SUPPORTS = "supports"
    """The source is evidence for the target."""

    CONTRADICTS = "contradicts"
    """The two cannot both hold. **Recording this decides nothing**: §10 requires
    both claims, both provenances and both bodies of evidence to be kept, and
    forbids computing which is right."""

    DERIVED_FROM = "derived_from"
    """The source was computed from the target."""

    REFERENCES = "references"
    """The source cites the target."""

    SUPERSEDES = "supersedes"
    """The source replaces the target."""

    DUPLICATES = "duplicates"
    """The two say the same thing. **Recording this merges nothing** - §9 requires
    separate source references to be preserved."""

    RELATED_TO = "related_to"
    """A stated association with no direction implied."""

    DEPENDS_ON = "depends_on"
    """The source is only meaningful while the target holds."""

    PRODUCED_BY = "produced_by"
    """The source came out of the run, model or process the target names."""

    OBSERVED_IN = "observed_in"
    """The source was seen in the artefact the target names."""

    QUALIFIES = "qualifies"
    """The source narrows the conditions under which the target holds. **Not a
    weaker ``contradicts``**: a qualification says *where* a claim applies, and
    collapsing the two would lose the distinction between "this is wrong" and
    "this is right on daily bars and untested intraday"."""

    REPLICATES = "replicates"
    """The source reproduced the target independently. Directed, because a
    replication and the thing it replicated are not interchangeable - one came
    second, and which came second is the whole content of the claim."""

    DEFINES = "defines"
    """The source gives the target its meaning - a definition and the term it
    fixes."""

    @property
    def is_acyclic(self) -> bool:
        """Return whether the graph of this kind must remain acyclic.

        Returns:
            ``True`` for ``derived_from``, ``supersedes``, ``depends_on``,
            ``produced_by``, ``replicates`` and ``defines``. Each describes a
            derivation or a precedence, and a cycle in any of them makes ancestor
            traversal non-terminating - which is to say, makes the archive
            unreadable at exactly the moment somebody audits it. A replication
            chain that loops says two results each came second, and a definition
            cycle says a term is defined in terms of itself. The other seven may
            form cycles honestly: three claims can each contradict the next, and
            that is a fact about the knowledge rather than a defect in the graph.

        Example:
            >>> RelationKind.SUPERSEDES.is_acyclic
            True
            >>> RelationKind.DEFINES.is_acyclic
            True
            >>> RelationKind.CONTRADICTS.is_acyclic
            False
            >>> RelationKind.QUALIFIES.is_acyclic
            False
        """
        return self in {
            RelationKind.DERIVED_FROM,
            RelationKind.SUPERSEDES,
            RelationKind.DEPENDS_ON,
            RelationKind.PRODUCED_BY,
            RelationKind.REPLICATES,
            RelationKind.DEFINES,
        }

    @property
    def is_symmetric(self) -> bool:
        """Return whether the relation means the same read backwards.

        Returns:
            ``True`` for ``contradicts``, ``duplicates`` and ``related_to``. Their
            identity is computed over the *sorted* endpoint pair, so recording
            "A contradicts B" and "B contradicts A" produces one edge rather than
            two - which is what stops one disagreement being counted twice.

        Example:
            >>> RelationKind.CONTRADICTS.is_symmetric
            True
            >>> RelationKind.DERIVED_FROM.is_symmetric
            False
        """
        return self in {
            RelationKind.CONTRADICTS,
            RelationKind.DUPLICATES,
            RelationKind.RELATED_TO,
        }

    @property
    def incompatible_with(self) -> frozenset[RelationKind]:
        """Return the kinds this one may not coexist with between one pair.

        Returns:
            The kinds that would make the pair of edges self-contradicting.
            ``supports`` and ``contradicts`` cannot both hold between the same two
            nodes, and neither can ``duplicates`` and ``contradicts``: an archive
            that accepted both would be recording a disagreement and its own denial
            under the same two identifiers, and no reader could act on that.

            Everything else may coexist. "A is derived from B" and "A references B"
            are both true of the same pair routinely.

        Example:
            >>> RelationKind.SUPPORTS.incompatible_with == frozenset({RelationKind.CONTRADICTS})
            True
            >>> RelationKind.REFERENCES.incompatible_with == frozenset()
            True
        """
        if self is RelationKind.SUPPORTS or self is RelationKind.DUPLICATES:
            return frozenset({RelationKind.CONTRADICTS})
        if self is RelationKind.CONTRADICTS:
            return frozenset({RelationKind.SUPPORTS, RelationKind.DUPLICATES})
        return frozenset()


class ConflictState(enum.StrEnum):
    """Whether a recorded contradiction is between two live claims.

    Two members, both structural. There is deliberately no ``RESOLVED``: deciding
    that a contradiction has been settled is a judgement about which side was
    right, and §10 of the contract leaves that to the research layer. A
    contradiction stops being ``OPEN`` here only because somebody retracted,
    superseded or archived one of the two claims - an action that is itself
    recorded, attributed and reversible.
    """

    OPEN = "open"
    """Both sides are ``ACTIVE``. The archive holds two live claims that cannot
    both be true, and says so."""

    DORMANT = "dormant"
    """At least one side is no longer current. The contradiction is preserved
    because the history is preserved; it simply no longer stands between two live
    claims."""


class ActorKind(enum.StrEnum):
    """Who or what asserted something.

    Named locally rather than borrowed from the recording layer, because §12 of
    the contract asks this package to reference other modules by identifier rather
    than by import. ``IMPORT`` has no counterpart there and is needed here: an
    item that arrived in a bulk import was asserted by the import, and attributing
    it to a person would be a small, permanent lie.
    """

    HUMAN = "human"
    """A named person."""

    SYSTEM = "system"
    """The platform itself, acting under a caller's instruction."""

    MODULE = "module"
    """A named module, at a named version."""

    IMPORT = "import"
    """A bulk import, named by the document it came from."""

    UNKNOWN = "unknown"
    """Not known."""


class SortField(enum.StrEnum):
    """The fields a query may order by.

    Every member is a field the stored record actually carries. **There is no
    ``RELEVANCE`` and no ``SCORE``**, and their absence is the point: computing how
    well a record matched is ranking, §8 and §21 of the contract forbid it, and a
    vocabulary that could express it would be filled in by the first caller who
    wanted a leaderboard.

    Every ordering is made total by a final tie-break on the version identifier,
    so two processes asked the same question of the same store return the same
    list in the same order.
    """

    ITEM_ID = "item_id"
    VERSION_ID = "version_id"
    REVISION = "revision"
    CREATED_AT = "created_at"
    LABEL = "label"
    KNOWLEDGE_TYPE = "knowledge_type"
    STATUS = "status"
    QUALITY = "quality"
    CONTENT_FINGERPRINT = "content_fingerprint"


class SortDirection(enum.StrEnum):
    """Which way a sort field runs."""

    ASCENDING = "ascending"
    DESCENDING = "descending"


class TextMatch(enum.StrEnum):
    """How a text term is compared against a stored string.

    Four literal comparisons and nothing else. No stemming, no tokenisation, no
    synonym expansion, no edit distance, no embedding and no similarity of any
    kind: §8 and §21 of the contract require retrieval here to be exact and
    structural, and every member of this vocabulary is a comparison a reader can
    perform by eye on the stored text.
    """

    EXACT = "exact"
    """The whole string equals the term."""

    PREFIX = "prefix"
    """The string starts with the term."""

    SUFFIX = "suffix"
    """The string ends with the term."""

    CONTAINS = "contains"
    """The term appears somewhere in the string."""

    def compare(self, haystack: str, needle: str) -> bool:
        """Return whether a stored string matches a term under this rule.

        Args:
            haystack: The stored text.
            needle: The term being looked for.

        Returns:
            Whether the literal comparison holds. Case sensitivity is the caller's
            to decide and is applied by
            :class:`~aqrp.knowledge.query.TextCriterion` before this is reached, so
            that the rule here stays one comparison with no hidden normalisation.

        Example:
            >>> TextMatch.PREFIX.compare("mean reversion in EURUSD", "mean")
            True
            >>> TextMatch.EXACT.compare("mean reversion in EURUSD", "mean")
            False
        """
        if self is TextMatch.EXACT:
            return haystack == needle
        if self is TextMatch.PREFIX:
            return haystack.startswith(needle)
        if self is TextMatch.SUFFIX:
            return haystack.endswith(needle)
        return needle in haystack


class ClaimState(enum.StrEnum):
    """Where a structured claim stands, according to whoever last said so.

    The six §6 of the revised contract names. This enumeration is the one place in
    the package where ``SUPPORTED``, ``CONTESTED`` and ``REFUTED`` appear, and the
    reason it is allowed to have them is worth stating precisely, because the
    module docstring above says no such member exists anywhere.

    **The prohibition is on the engine deciding, not on the vocabulary.**
    :class:`ConflictState` has no ``RESOLVED`` because ``ConflictState`` is
    *computed* - :func:`aqrp.knowledge.conflicts.detect_conflicts` derives it from
    the graph, so a ``RESOLVED`` member would be an opinion the archive formed by
    itself. :class:`ClaimState` is never computed. Nothing in this package reads
    evidence, counts it, weighs it or moves a claim between these members; every
    transition is an argument a caller passes and a provenance a caller signs. A
    claim is ``REFUTED`` because a named person recorded that they refuted it, on a
    stated date, citing stated evidence - which is a fact about the research record
    and exactly the kind of thing an archive exists to hold.

    :meth:`may_become` carries the permitted transitions, so the lifecycle lives
    with the vocabulary rather than in a table elsewhere.
    """

    PROPOSED = "proposed"
    """Stated, with nobody yet standing behind it. Every claim starts here."""

    SUPPORTED = "supported"
    """An author recorded that the evidence they cited bears it out. **Not
    "true"** - it is a statement about what somebody concluded, attributable to
    them."""

    CONTESTED = "contested"
    """An author recorded that it is disputed. The disagreement itself lives in a
    ``contradicts`` edge and a :class:`~aqrp.knowledge.conflicts.KnowledgeConflict`;
    this member only records that somebody noticed."""

    REFUTED = "refuted"
    """An author recorded that it does not hold. What it said is preserved
    verbatim: §11 of the revised contract requires that a version never be edited,
    and being wrong is not a reason to lose the record of having said it."""

    SUPERSEDED = "superseded"
    """A later claim replaced it. The successor is named by a ``supersedes``
    edge."""

    RETRACTED = "retracted"
    """Its author withdrew it. Distinct from ``REFUTED``: refuted means the
    evidence went against it, retracted means whoever said it no longer stands
    behind it, and those are different things for a reader deciding whether to
    re-run the work."""

    @property
    def is_terminal(self) -> bool:
        """Return whether nothing may follow this state.

        Returns:
            ``True`` for ``RETRACTED`` alone. A refuted claim can be replaced by a
            successor and a superseded one can be contested again, but a withdrawal
            is the author stepping away from the claim entirely.

        Example:
            >>> ClaimState.RETRACTED.is_terminal
            True
            >>> ClaimState.REFUTED.is_terminal
            False
        """
        return self is ClaimState.RETRACTED

    @property
    def is_live(self) -> bool:
        """Return whether the claim is still being asserted.

        Returns:
            ``True`` for ``PROPOSED``, ``SUPPORTED`` and ``CONTESTED``. A contested
            claim is live - that is the whole point of keeping both sides.

        Example:
            >>> ClaimState.CONTESTED.is_live
            True
            >>> ClaimState.SUPERSEDED.is_live
            False
        """
        return self in {ClaimState.PROPOSED, ClaimState.SUPPORTED, ClaimState.CONTESTED}

    def may_become(self, other: ClaimState) -> bool:
        """Return whether a caller may move a claim from this state to another.

        Args:
            other: The state being asked for.

        Returns:
            Whether the transition is permitted. Every live state may reach every
            other state, because research goes in every direction: a supported
            claim can be refuted and a refuted one can be supported again when
            somebody finds the bug in the first refutation. What is refused is
            leaving ``RETRACTED``, and re-entering ``PROPOSED`` from anywhere - a
            claim that has been argued about cannot become un-argued-about, and an
            archive that let it would lose the fact that the argument happened.

            **This method permits; it never performs.** Nothing in this package
            calls it on its own behalf.

        Example:
            >>> ClaimState.SUPPORTED.may_become(ClaimState.REFUTED)
            True
            >>> ClaimState.REFUTED.may_become(ClaimState.SUPPORTED)
            True
            >>> ClaimState.RETRACTED.may_become(ClaimState.SUPPORTED)
            False
            >>> ClaimState.SUPPORTED.may_become(ClaimState.PROPOSED)
            False
        """
        if self is other:
            return False
        if self.is_terminal:
            return False
        return other is not ClaimState.PROPOSED


class EvidenceStance(enum.StrEnum):
    """How one piece of evidence bears on one claim.

    The six §7 of the revised contract names. Deliberately *not* merged into
    :class:`RelationKind`: a relation joins two knowledge items, whereas a stance
    joins evidence to a claim, and the two graphs have different endpoints and
    different rules. Sharing one enumeration between them would make "which edges
    point at claims?" unanswerable without inspecting every endpoint.

    **Nothing here is weighted.** There is no strength, no multiplier and no
    arithmetic that would let three ``SUPPORTS`` outvote one ``CONTRADICTS``.
    Counting evidence is weighing it, and §16 forbids this layer to weigh it.
    """

    SUPPORTS = "supports"
    """The evidence bears the claim out, in the citing author's reading."""

    CONTRADICTS = "contradicts"
    """The evidence goes against it. Stored alongside supporting evidence and
    never merged with it: §7 requires both bodies to survive intact."""

    QUALIFIES = "qualifies"
    """The evidence narrows where the claim holds without denying it."""

    DERIVES_FROM = "derives_from"
    """The claim was computed from this evidence rather than merely checked
    against it."""

    REPLICATES = "replicates"
    """The evidence is an independent reproduction of what the claim asserts."""

    SUPERSEDES = "supersedes"
    """The evidence replaces earlier evidence for the same claim - a re-run on
    corrected data, say. The earlier evidence stays in the record."""

    @property
    def is_opposing(self) -> bool:
        """Return whether this stance counts as counter-evidence.

        Returns:
            ``True`` for ``CONTRADICTS`` and ``QUALIFIES``. Both cut against the
            claim as stated, and
            :class:`~aqrp.knowledge.attestation.KnowledgeCounterEvidence` accepts
            exactly these two. A qualification is included because a claim that
            holds only under conditions its statement does not mention is a claim
            whose statement is wrong.

        Example:
            >>> EvidenceStance.CONTRADICTS.is_opposing
            True
            >>> EvidenceStance.SUPPORTS.is_opposing
            False
        """
        return self in {EvidenceStance.CONTRADICTS, EvidenceStance.QUALIFIES}


class KnowledgeAssurance(enum.StrEnum):
    """What kind of backing an author claims for a statement, in their words.

    This is the module's answer to §16 of the revised contract, which asks for
    confidence and then says: *if the existing architecture prohibits ordered
    confidence because it creates hidden ranking, use a categorical/non-ordered
    representation instead, and record the decision in an ADR.* This architecture
    does prohibit it - ``confidence`` has been a forbidden name fragment in
    :data:`aqrp.knowledge.guard.FORBIDDEN_NAME_FRAGMENTS` since Module 025 shipped,
    and "computing a truth, confidence or credibility score" is a forbidden
    capability. So this is the categorical form, and
    ``docs/adr/0039-the-knowledge-base-gains-a-claim-model.md`` is the
    record.

    **Four things make the non-ordering structural rather than promised.** There is
    no numeric value on any member and no mapping to one. There is no ordering
    method, so nothing in the package can put two members in sequence. There is no
    :class:`SortField` member for it, so a query cannot order by it even by
    accident. And no code path in this package sets it: it arrives from a caller or
    it is ``UNSPECIFIED``.

    The members name *where the backing comes from*, which is a categorical
    question, rather than *how much* there is, which is the ordered one this layer
    refuses to answer. An author who wants to say how sure they are writes it in
    the statement, where it is attributable prose rather than a sortable column.
    """

    UNSPECIFIED = "unspecified"
    """The author did not say. The default, and honest: an absent assurance is an
    absent assurance, not a middling one."""

    ASSERTED = "asserted"
    """The author states it on their own authority, without citing anything."""

    OBSERVED = "observed"
    """The author saw it in data they name."""

    DERIVED = "derived"
    """The author computed it from something else they name."""

    ATTESTED = "attested"
    """A named source outside the author states it."""

    REPLICATED = "replicated"
    """It was reproduced independently, and the reproduction is cited."""

    DISPUTED = "disputed"
    """The author records that the backing is itself in dispute."""
