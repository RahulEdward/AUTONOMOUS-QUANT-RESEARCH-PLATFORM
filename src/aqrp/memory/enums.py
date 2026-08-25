"""The closed vocabularies memory is written in.

Sixteen enumerations. Each one names a distinction a reader has to be able to make
years later, from the stored record alone, with nobody left to ask.

**What kind of memory this is, and how the platform came to hold it, are two
different questions.** §2 of this module's contract lists eleven names that must
stay apart - ``OBSERVED``, ``INFERRED``, ``REPORTED``, ``USER_SUPPLIED``,
``SYSTEM_STATE``, ``LESSON``, ``DECISION``, ``QUESTION``, ``FAILURE``,
``SUCCESS``, ``CONTEXT`` - and they are not eleven values of one thing. Six of
them say what the memory *is* and live in :class:`MemoryType` alongside the five
§4 adds; five say how it *came to be believed* and live in
:class:`MemoryGrounding`. Splitting them is what makes "an observed failure" and
"an inferred failure" two recordable states rather than one word that has to serve
for both.

The mapping is exact, and it is the first thing to check when reading this module
against its contract:

===================  =============================================
§2 name              Where it lives
===================  =============================================
``OBSERVED``         :attr:`MemoryGrounding.OBSERVED`
``INFERRED``         :attr:`MemoryGrounding.INFERRED`
``REPORTED``         :attr:`MemoryGrounding.REPORTED`
``USER_SUPPLIED``    :attr:`MemoryGrounding.USER_SUPPLIED`
``SYSTEM_STATE``     :attr:`MemoryGrounding.SYSTEM_STATE`
``LESSON``           :attr:`MemoryType.LESSON`
``DECISION``         :attr:`MemoryType.DECISION`
``QUESTION``         :attr:`MemoryType.QUESTION`
``FAILURE``          :attr:`MemoryType.FAILURE`
``SUCCESS``          :attr:`MemoryType.SUCCESS`
``CONTEXT``          :attr:`MemoryType.CONTEXT`
===================  =============================================

``SYSTEM_STATE`` appears twice on purpose: it is a grounding, and
:attr:`MemoryType.STATE` is the kind of memory it usually grounds. A state
snapshot the platform read from itself is ``STATE``/``SYSTEM_STATE``; a state a
person described from memory is ``STATE``/``REPORTED``, and the difference matters
to anybody replaying what the system believed.

**Seven absences are as deliberate as the members.**

*There is no ``RELEVANT``, no ``RELEVANCE`` and no ``SCORE``.* Ordering is by
:class:`MemorySortField`, every member of which is a field the record actually
carries. There is no member meaning "how useful this memory is", because computing
one is ranking and §15 forbids it by name.

*There is no ``AUTO`` and no ``INFERRED_TYPE``.* §4 says classification must be
explicit or supplied by a caller. A memory type nobody chose is a memory type
nobody can be asked about.

*There is no ``TRUE``, ``FALSE``, ``CONFIRMED`` or ``REFUTED``.* Not in
:class:`MemoryStatus`, not in :class:`ConflictState`. §19 puts truth judgement
outside this module.

*There is no ``PROFITABLE``, ``PROMISING`` or ``BEST``.* :attr:`MemoryType.SUCCESS`
records that a stated thing worked under stated conditions. §11 is explicit that a
success record does **not** mean "profitable strategy", and a vocabulary offering
the word would invite exactly that reading.

*There is no ``FORGOTTEN`` and no ``DELETED``.* :class:`MemoryStatus` offers
``EXPIRED``, ``RETRACTED`` and ``ARCHIVED``, all of which keep what was recorded.
§14 says an expired memory becomes ``EXPIRED`` rather than silently disappearing.

*There is no ``RESOLVED`` reached by this module.* :class:`ConflictState` has
``OPEN``, ``DORMANT`` and ``RESOLVED_ELSEWHERE`` - and the third one is a record of
a judgement made somewhere else, refused unless it names who made it and what they
decided against.

*There is no ``CLOSED`` question this module can reach.* :class:`QuestionStatus`
offers five states and §13 says none of them is entered automatically.
"""

from __future__ import annotations

import enum

__all__ = [
    "ActorKind",
    "ConflictState",
    "ConsolidationKind",
    "EpisodeEventKind",
    "ExclusionReason",
    "MemoryEventKind",
    "MemoryGrounding",
    "MemoryPriority",
    "MemoryScopeKind",
    "MemorySortField",
    "MemoryStatus",
    "MemoryType",
    "ProvenanceOrigin",
    "QuestionStatus",
    "ReferenceKind",
    "ReferenceRole",
    "RejectionKind",
    "RetentionKind",
    "SortDirection",
    "SourceKind",
    "TextMatch",
]


class MemoryType(enum.StrEnum):
    """What kind of memory this is.

    Sixteen kinds. There is no ``OTHER`` and no ``GENERIC``: a kind that does not
    fit is a kind somebody has to name, and a catch-all is where the distinction
    goes to die.

    The vocabulary answers two questions that a single list would run together.
    Four members - ``WORKING``, ``EPISODIC``, ``SEMANTIC``, ``PROCEDURAL`` - say
    which *layer* a memory belongs to. The other twelve say what the memory *is*:
    an experience, an observation, a lesson, a decision, a question, a hypothesis,
    a rejection, a limitation, a failure, a success, background, or a state. Both
    halves are needed and neither is derivable from the other, which is why they
    are members of one enum rather than two: a record carries exactly one kind and
    a caller that had to supply two would supply the second one wrongly.

    **Nothing in this package assigns one.** §4 says classification must be
    explicit or supplied by a caller, so ``memory_type`` is a required field with
    no default and there is no function anywhere that reads content and returns a
    type. A memory engine that classified text would be one whose ``LESSON``
    records nobody wrote.
    """

    WORKING = "working"
    """Currently in play: what is being investigated right now, what was just
    tried. Bounded by construction - see :class:`~aqrp.memory.working.WorkingMemory` -
    and the only kind whose eviction is routine rather than exceptional."""

    EPISODIC = "episodic"
    """Part of a bounded sequence that happened: this run, on this dataset, with
    this result. Carries an episode identifier and takes its ordering from the
    episode rather than from a clock."""

    SEMANTIC = "semantic"
    """A durable statement held independently of the episode that produced it.
    The kind most likely to be consolidated into the knowledge base, and the kind
    whose provenance matters most, because by the time it is read the run that
    produced it is long finished."""

    PROCEDURAL = "procedural"
    """How something is done here: a protocol, a sequence of steps, a convention
    that was adopted. Kept apart from ``DECISION`` because a procedure is followed
    repeatedly and a decision is made once."""

    LESSON = "lesson"
    """Something learned, with the context it was learned in and the limits of
    where it applies. §11 requires all four parts; a lesson stored without its
    limitations is the shape of advice that gets misapplied years later by
    somebody who never saw the original run."""

    DECISION = "decision"
    """A choice that was made, what else was considered, and why. §12 is explicit
    that this module *records* decisions and does not make them."""

    QUESTION = "question"
    """Something unresolved. Carries a :class:`QuestionStatus`, and §13 forbids
    closing one automatically - a question that stopped being asked is not a
    question that was answered."""

    FAILURE = "failure"
    """Something that did not work, with the context and, where somebody supplied
    one, an observed reason. §11 says a failure must not automatically become a
    permanent rule: one run failing is one run failing."""

    SUCCESS = "success"
    """Something that worked, under stated conditions, with stated limitations.
    **This does not mean "profitable strategy".** §11 says so in those words, and
    it is the single most important sentence in this vocabulary: nothing here or
    anywhere downstream may infer profitability or general validity from a success
    memory."""

    EXPERIENCE = "experience"
    """Something the programme went through: an attempt, under stated conditions,
    with a stated outcome. See :class:`~aqrp.memory.records.ExperienceRecord`.

    **An experience carries no conclusion.** "Experiment X produced instability
    under condition Y" is an experience; "therefore drop feature X" is a
    ``LESSON``, and it exists only because somebody wrote it. There is no code path
    in this package that reads an experience and produces the second from the
    first."""

    OBSERVATION = "observation"
    """Something noticed and written down, without a claim about what it means.
    Kept apart from ``EXPERIENCE`` because an experience has an outcome and an
    observation need not, and apart from ``SEMANTIC`` because a durable statement
    is one somebody committed to."""

    HYPOTHESIS = "hypothesis"
    """Something proposed and not yet settled. Kept apart from ``QUESTION``
    because a hypothesis asserts an answer and a question does not, and apart from
    ``SEMANTIC`` for the same reason. **Nothing here proposes one**: rev. §3 forbids
    this module generating hypotheses, so a hypothesis memory is one a caller
    supplied."""

    REJECTION = "rejection"
    """Something that was ruled out - a hypothesis, a model configuration, a
    feature set, an experiment condition, a research decision - with the context,
    the evidence and the reason. See
    :class:`~aqrp.memory.records.RejectionRecord`.

    A rejection is the negative half of the record and is kept because it is the
    half that is otherwise lost: an approach nobody wrote down as rejected is an
    approach somebody tries again in two years. It is **not** a ranking. Recording
    that A was rejected says nothing about B, and there is no method anywhere that
    reads the rejections and returns what is left."""

    LIMITATION = "limitation"
    """A boundary somebody established on where something applies: the regime it
    was tested in, the instrument it was not, the assumption it rests on. Kept as
    a kind of its own rather than a field because a limitation is discovered
    separately from the thing it limits and usually later."""

    CONTEXT = "context"
    """Background a later reader needs in order to understand the rest: what the
    programme was doing, what was assumed, what the situation was."""

    STATE = "state"
    """A summary of what some part of the system was, at a point somebody named.
    Usually grounded ``SYSTEM_STATE``; not always, which is why the two
    vocabularies are separate."""

    @property
    def is_outcome(self) -> bool:
        """Return whether this kind records how something turned out.

        Returns:
            ``True`` for ``FAILURE`` and ``SUCCESS``. The property exists so that
            the one rule that applies to both - that neither generalises on its
            own - can be asserted against a single predicate rather than
            re-derived at each call site.

        Example:
            >>> MemoryType.SUCCESS.is_outcome
            True
            >>> MemoryType.CONTEXT.is_outcome
            False
        """
        return self in {MemoryType.FAILURE, MemoryType.SUCCESS}

    @property
    def is_durable_by_default(self) -> bool:
        """Return whether this kind is normally kept beyond one session.

        Returns:
            ``False`` for ``WORKING`` and ``True`` for everything else. This is a
            statement about the *usual* case for documentation and diagnostics; it
            decides nothing. The retention policy on the version is what governs
            expiry, and it is always supplied rather than derived from here.

        Example:
            >>> MemoryType.WORKING.is_durable_by_default
            False
            >>> MemoryType.LESSON.is_durable_by_default
            True
        """
        return self is not MemoryType.WORKING


class MemoryGrounding(enum.StrEnum):
    """How the platform came to hold a memory.

    The five epistemic kinds §2 of the contract names. This is the one field a
    later reader cannot reconstruct from anything else in the record: the content
    of an observed failure and an inferred failure can be word for word identical,
    and the difference between them is the whole of what a reader needs.

    **Never silently turn an inference into an observation.** That sentence is §2's
    and it is enforced rather than promised: grounding is part of the version
    identity, changing it produces a new version rather than editing one, and
    :func:`~aqrp.memory.guard.check_grounding` refuses a move to ``OBSERVED`` that
    names no author and no source.
    """

    OBSERVED = "observed"
    """The platform saw it: a recorded result, a measured value, a captured state.
    The strongest grounding and the only one that is refused unless somebody says
    what was observed and who is asserting it."""

    INFERRED = "inferred"
    """Somebody concluded it from something else. The conclusion was reached
    outside this module - §26 forbids this package inferring anything - and what is
    stored is the fact that a named actor drew it."""

    REPORTED = "reported"
    """A third party said so: a paper, a vendor note, a colleague, another system.
    Kept apart from ``OBSERVED`` because a report of an observation is not an
    observation, however reliable the reporter."""

    USER_SUPPLIED = "user_supplied"
    """A person told the platform directly. Distinct from ``REPORTED`` because the
    person is reachable: an ambiguity in a user-supplied memory can be asked
    about, and one in a reported memory frequently cannot."""

    SYSTEM_STATE = "system_state"
    """The platform read it from itself: a configuration, a version, a queue
    depth, a run's own status. Machine-generated and non-controversial, and worth
    its own member precisely so it never has to borrow ``OBSERVED``."""

    @property
    def is_direct(self) -> bool:
        """Return whether the platform itself is the witness.

        Returns:
            ``True`` for ``OBSERVED`` and ``SYSTEM_STATE``, ``False`` for the three
            that arrived from somebody else or from a chain of reasoning.

        Example:
            >>> MemoryGrounding.SYSTEM_STATE.is_direct
            True
            >>> MemoryGrounding.REPORTED.is_direct
            False
        """
        return self in {MemoryGrounding.OBSERVED, MemoryGrounding.SYSTEM_STATE}

    @property
    def requires_witness(self) -> bool:
        """Return whether claiming this grounding needs an author and a source.

        Returns:
            ``True`` only for ``OBSERVED``. It is the grounding a reader trusts
            most, so it is the one that must never be reachable by restating an
            inference more confidently.

        Example:
            >>> MemoryGrounding.OBSERVED.requires_witness
            True
            >>> MemoryGrounding.INFERRED.requires_witness
            False
        """
        return self is MemoryGrounding.OBSERVED


class MemoryStatus(enum.StrEnum):
    """Where a version of a memory stands in its life.

    Seven members and **none of them erases**. §14 requires an expired memory to
    become ``EXPIRED`` rather than vanish, and §18 requires a wrong memory to be
    corrected rather than edited, so every ending here keeps the content and
    differs only in *why* the memory stopped being current.
    """

    DRAFT = "draft"
    """Recorded and not yet asserted. The only status whose version may be removed
    from a store, and only while nothing references it."""

    ACTIVE = "active"
    """Asserted and current."""

    SUPERSEDED = "superseded"
    """Replaced by a later version of the same memory. The content stays exactly
    as it was and the successor names it as parent."""

    RETRACTED = "retracted"
    """Withdrawn by its author. **The record is preserved.** §18 requires a
    correction rather than a silent edit: a retraction says "we no longer stand
    behind this", which is a different and more useful statement than the memory
    having never existed."""

    EXPIRED = "expired"
    """The retention policy's condition was met. Kept, because §14 says an expired
    memory becomes ``EXPIRED`` rather than disappearing: a research programme that
    cannot see what it used to hold cannot explain why it did what it did."""

    CONSOLIDATED = "consolidated"
    """Folded into a durable record - another memory, or a knowledge item - by an
    explicit consolidation that names both sides. Not an ending so much as a
    forwarding address, and the derived record names this one as a source."""

    ARCHIVED = "archived"
    """No longer current and not withdrawn: a memory about a dataset that is no
    longer traded, a procedure for a system that was decommissioned. Kept out of
    default listings and never deleted."""

    @property
    def is_current(self) -> bool:
        """Return whether this status describes a live memory.

        Returns:
            ``True`` only for ``ACTIVE``. ``DRAFT`` is deliberately not current: a
            draft that counted as live would let unasserted text be recalled into
            a context and acted on.

        Example:
            >>> MemoryStatus.ACTIVE.is_current
            True
            >>> MemoryStatus.EXPIRED.is_current
            False
        """
        return self is MemoryStatus.ACTIVE

    @property
    def preserves_history(self) -> bool:
        """Return whether reaching this status keeps the content intact.

        Returns:
            ``True`` for every member. The property exists to be asserted against
            rather than to discriminate: if an eighth status is ever added that
            answers ``False``, that is the moment somebody has to justify deleting
            a record of what the platform believed.
        """
        return True


class MemoryPriority(enum.StrEnum):
    """How a caller asked for a memory to be handled under pressure.

    **This is a handling instruction, not an importance score.** Nothing computes
    it, nothing adjusts it and nothing reads it to decide what a caller sees. It
    has exactly one mechanical use: §8 requires working-memory eviction to be
    deterministic, and priority is the first key of the ordering the caller
    declared. A memory the caller marked ``CRITICAL`` is evicted last; that is the
    whole of what the label means.

    Retrieval never orders by priority unless the caller asks for
    :attr:`MemorySortField.PRIORITY` explicitly, which puts the choice in the query
    where a reader can see it.
    """

    CRITICAL = "critical"
    """Evicted last. Reserved for what a session cannot continue without."""

    HIGH = "high"
    """Evicted after ``NORMAL``."""

    NORMAL = "normal"
    """The default, and the one to use when nobody has thought about it - which is
    honest, and better than a guess dressed as a decision."""

    LOW = "low"
    """Evicted before ``NORMAL``."""

    BACKGROUND = "background"
    """Evicted first. Recorded because it might matter, kept while there is room."""

    @property
    def rank(self) -> int:
        """Return the eviction ordinal, lowest evicted first.

        Returns:
            ``0`` for ``BACKGROUND`` through ``4`` for ``CRITICAL``. An integer
            rather than the declaration order of the enumeration, so that
            re-ordering the members - a cosmetic edit - can never change which
            memory a bounded store drops.

        Example:
            >>> MemoryPriority.CRITICAL.rank > MemoryPriority.NORMAL.rank
            True
            >>> MemoryPriority.BACKGROUND.rank
            0
        """
        return {
            MemoryPriority.BACKGROUND: 0,
            MemoryPriority.LOW: 1,
            MemoryPriority.NORMAL: 2,
            MemoryPriority.HIGH: 3,
            MemoryPriority.CRITICAL: 4,
        }[self]


class MemoryScopeKind(enum.StrEnum):
    """What a scope segment names.

    §5 requires explicit scopes and a deterministic hierarchy. The hierarchy here
    is a *path*: a scope is an ordered sequence of segments running from broad to
    narrow, and :attr:`rung` is what makes "broad to narrow" checkable rather than
    conventional. A path whose rungs descend is refused, because it describes a
    containment that does not exist.
    """

    GLOBAL = "global"
    """Everything. **Never a segment.** Global memory is the empty path - see
    :meth:`~aqrp.memory.scope.MemoryScope.global_scope` - because a segment of this
    kind would have to name something, and there is nothing for it to name. The
    member exists so that a filter and a report can say the word."""

    PROJECT = "project"
    """One body of work with its own goals and constraints."""

    RESEARCH = "research"
    """One research programme or line of enquiry within a project."""

    DATASET = "dataset"
    """One dataset, at the rung where the three subject scopes sit: a memory can
    be about a dataset, a model or a strategy without being about the others."""

    MODEL = "model"
    """One model."""

    STRATEGY = "strategy"
    """One strategy."""

    EXPERIMENT = "experiment"
    """One experiment: narrower than the subject it is about, because an
    experiment is performed *on* a dataset, model or strategy."""

    SESSION = "session"
    """One working session. The unit :attr:`RetentionKind.SESSION` is bound to."""

    RUN = "run"
    """One execution. The narrowest scope there is, and the unit
    :attr:`RetentionKind.RUN` is bound to."""

    @property
    def rung(self) -> int:
        """Return this kind's position in the containment ladder.

        Returns:
            ``0`` for ``GLOBAL`` through ``6`` for ``RUN``. ``DATASET``, ``MODEL``
            and ``STRATEGY`` share rung ``3`` because they are siblings: a memory
            about a dataset is not inside a memory about a model, and pretending
            otherwise would make one of the three arbitrarily subordinate.

        Example:
            >>> MemoryScopeKind.RUN.rung > MemoryScopeKind.PROJECT.rung
            True
            >>> MemoryScopeKind.MODEL.rung == MemoryScopeKind.DATASET.rung
            True
        """
        return {
            MemoryScopeKind.GLOBAL: 0,
            MemoryScopeKind.PROJECT: 1,
            MemoryScopeKind.RESEARCH: 2,
            MemoryScopeKind.DATASET: 3,
            MemoryScopeKind.MODEL: 3,
            MemoryScopeKind.STRATEGY: 3,
            MemoryScopeKind.EXPERIMENT: 4,
            MemoryScopeKind.SESSION: 5,
            MemoryScopeKind.RUN: 6,
        }[self]


class SourceKind(enum.StrEnum):
    """What produced a memory, or where it came from.

    Identifiers of these kinds are **opaque strings**. This package imports no
    module that mints one, so it never parses, resolves or validates them - see
    the boundary note in :mod:`aqrp.memory`.
    """

    DATASET = "dataset"
    """A dataset or a version of one."""

    EXPERIMENT = "experiment"
    """An experiment record."""

    RESEARCH_RUN = "research_run"
    """One orchestrated research run."""

    BACKTEST = "backtest"
    """One backtest execution."""

    MODEL = "model"
    """A fitted model."""

    STRATEGY = "strategy"
    """A strategy definition."""

    ARTIFACT = "artifact"
    """A recorded output: a table, a figure, a serialised object."""

    KNOWLEDGE = "knowledge"
    """An item or version in the Module 025 knowledge base."""

    EPISODE = "episode"
    """An episode held by this module."""

    MEMORY = "memory"
    """Another memory held by this module."""

    DOCUMENT = "document"
    """Something written: a paper, a note, a ticket, a message."""

    SYSTEM = "system"
    """The platform reporting on itself."""

    USER = "user"
    """A person, directly."""

    EXTERNAL = "external"
    """Outside the platform and not one of the above."""

    UNKNOWN = "unknown"
    """Not known. Said explicitly, never implied by an empty field."""


class ReferenceKind(enum.StrEnum):
    """What a reference points at.

    Deliberately the same vocabulary as :class:`SourceKind` would give, minus the
    kinds that cannot be a *target* of a link. A reference and a source answer
    different questions - "what does this memory point at?" and "where did this
    memory come from?" - and collapsing them would lose the difference between a
    memory derived from a run and a memory merely mentioning one.
    """

    MEMORY = "memory"
    """Another memory version, by its ``mv-`` identifier."""

    MEMORY_ITEM = "memory_item"
    """A logical memory, by its ``mi-`` identifier - every version of it at once."""

    EPISODE = "episode"
    """An episode, by its ``me-`` identifier."""

    EPISODE_EVENT = "episode_event"
    """One event within an episode, by its ``mo-`` identifier."""

    KNOWLEDGE = "knowledge"
    """A knowledge item or version in Module 025. Held as an opaque string; §20
    says memory carries a reference rather than a copy."""

    DATASET = "dataset"
    """A dataset."""

    EXPERIMENT = "experiment"
    """An experiment."""

    RESEARCH_RUN = "research_run"
    """A research run."""

    BACKTEST = "backtest"
    """A backtest."""

    MODEL = "model"
    """A model."""

    STRATEGY = "strategy"
    """A strategy."""

    ARTIFACT = "artifact"
    """A recorded output."""

    DOCUMENT = "document"
    """Something written."""

    EXTERNAL = "external"
    """Anything else, outside the platform."""


class ReferenceRole(enum.StrEnum):
    """What a reference asserts about the thing it points at.

    Fifteen roles, plus one alias. The role is what makes a reference a
    *statement* rather than a pointer: "this memory was derived from that one"
    and "this memory is about that one" have different consequences, and a link
    that could not say which would leave both to be guessed at.

    **Nothing infers a role.** §19 forbids automatic conflict resolution, and a
    module that could decide two memories contradict each other would be deciding
    what they mean. A ``CONTRADICTS`` reference exists because somebody recorded
    it, and :func:`~aqrp.memory.conflicts.collect_conflicts` enumerates the ones
    that were recorded and does not look for more.
    """

    DERIVED_FROM = "derived_from"
    """This memory was produced from that one. Required on every derived or
    consolidated memory - §10 says a derived memory must reference its sources, and
    the provenance record refuses to be built without them."""

    SUPERSEDES = "supersedes"
    """This memory replaces that one."""

    CORRECTS = "corrects"
    """This memory corrects that one. §18's mechanism: the original is preserved
    and marked, and the correction names what it corrects."""

    CONTRADICTS = "contradicts"
    """This memory says something incompatible with that one. Symmetric: recorded
    once whichever side writes it down."""

    SUPPORTS = "supports"
    """This memory bears out that one. Carries no weight, no count and no
    strength: §11 and §19 leave the judgement to the reader."""

    ANSWERS = "answers"
    """This memory answers that question. Recording it does **not** close the
    question - §13 forbids automatic closure, so somebody has to set the status."""

    RAISED_BY = "raised_by"
    """This question came out of that memory or episode."""

    RECORDED_IN = "recorded_in"
    """This memory belongs to that episode."""

    ABOUT = "about"
    """This memory concerns that thing - a dataset, a model, a strategy, a run."""

    RELATES_TO = "relates_to"
    """A link somebody drew that is none of the above. Symmetric, and deliberately
    vague: the alternative to a general role is callers overloading a specific one,
    which is worse because it looks precise."""

    CAUSED_BY = "caused_by"
    """That memory brought this one about. **Recorded, never inferred.** Two
    things happening in sequence is not one causing the other, and a module that
    could decide otherwise would be writing the most consequential kind of memory
    it holds without an author. Acyclic: see :attr:`is_acyclic`."""

    REPRODUCES = "reproduces"
    """This memory reproduced that earlier one - the same thing was tried again
    and came out the same way. Directional, because the later attempt is the one
    that reproduces, and acyclic for that reason."""

    RESOLVED_BY = "resolved_by"
    """That memory resolved this failure or question. Recording it does **not**
    change any status: §13 forbids automatic closure, so somebody still has to
    mark the question answered or the failure resolved, and the ledger records
    who."""

    REFERENCES = "references"
    """This memory cites that thing. Directional, which is what separates it from
    ``RELATES_TO``: a citation runs one way and a general association runs both,
    and collapsing the two loses the direction in every case where it mattered."""

    RECURS_WITH = "recurs_with"
    """This failure occurred alongside that one, as recorded by whoever noticed.
    Symmetric.

    **This is not a pattern detector.** rev. §7 forbids repeated failures becoming
    rules automatically, and this role is where that would happen if anything were
    allowed to write it: nothing in this package walks the failures looking for
    recurrences, and
    :attr:`~aqrp.memory.records.FailureRecord.recurrence_count` is a number a
    caller supplies for the same reason."""

    #: §13's ``confirms``, which is this vocabulary's ``SUPPORTS`` under its other
    #: name. An **alias**, not a sixteenth role: two members meaning "bears out"
    #: would be two names for one relation, and a store holding both would answer
    #: "what confirms this?" differently depending on which name the author
    #: happened to pick. ``ReferenceRole.CONFIRMS is ReferenceRole.SUPPORTS``.
    CONFIRMS = "supports"

    @property
    def is_symmetric(self) -> bool:
        """Return whether the role reads the same in both directions.

        Returns:
            ``True`` for ``CONTRADICTS``, ``RELATES_TO`` and ``RECURS_WITH``.
            Recording a
            disagreement from both sides is the normal thing for two people to do,
            and a conflict counted twice would report twice as many disagreements
            as the store holds.

        Example:
            >>> ReferenceRole.CONTRADICTS.is_symmetric
            True
            >>> ReferenceRole.DERIVED_FROM.is_symmetric
            False
        """
        return self in {
            ReferenceRole.CONTRADICTS,
            ReferenceRole.RELATES_TO,
            ReferenceRole.RECURS_WITH,
        }

    @property
    def implies_derivation(self) -> bool:
        """Return whether the role means the source contributed to this memory.

        Returns:
            ``True`` for ``DERIVED_FROM`` and ``CORRECTS``. Used by the provenance
            check that refuses a derived memory naming nothing it came from.

        Example:
            >>> ReferenceRole.DERIVED_FROM.implies_derivation
            True
            >>> ReferenceRole.ABOUT.implies_derivation
            False
        """
        return self in {ReferenceRole.DERIVED_FROM, ReferenceRole.CORRECTS}

    @property
    def is_acyclic(self) -> bool:
        """Return whether a cycle in this role is a contradiction rather than data.

        Returns:
            ``True`` for the six roles that run one way in time or in derivation -
            ``DERIVED_FROM``, ``SUPERSEDES``, ``CORRECTS``, ``CAUSED_BY``,
            ``REPRODUCES`` and ``RESOLVED_BY``. A memory cannot be derived from
            something derived from it, and a chain saying otherwise is a mistake
            somebody made rather than a fact about the research.

            rev. §13 requires cycles in these to be **refused**, and
            :func:`~aqrp.memory.relations.check_links_acyclic` refuses them. It
            does not break the cycle, drop the newest edge or pick a winner:
            silently repairing a link is how a provenance chain stops describing
            what happened.

            ``False`` for the rest. ``RELATES_TO`` and ``CONTRADICTS`` are
            symmetric and every recorded pair is trivially a cycle; ``SUPPORTS``,
            ``ABOUT``, ``ANSWERS``, ``RAISED_BY``, ``RECORDED_IN``, ``REFERENCES``
            and ``RECURS_WITH`` can legitimately close a loop.

        Example:
            >>> ReferenceRole.DERIVED_FROM.is_acyclic
            True
            >>> ReferenceRole.RELATES_TO.is_acyclic
            False
        """
        return self in {
            ReferenceRole.DERIVED_FROM,
            ReferenceRole.SUPERSEDES,
            ReferenceRole.CORRECTS,
            ReferenceRole.CAUSED_BY,
            ReferenceRole.REPRODUCES,
            ReferenceRole.RESOLVED_BY,
        }


class ProvenanceOrigin(enum.StrEnum):
    """How a memory came to be recorded.

    Five members, and the same shape as Module 025's vocabulary of the same name
    with one addition: ``CONSOLIDATED``, which is this module's own lifecycle
    event. A memory promoted out of an episode or merged from duplicates has a
    different origin from one derived by a person reasoning over records, and §10
    requires the consolidation to be traceable as a consolidation.
    """

    RECORDED = "recorded"
    """Written down as it happened, from whatever produced it."""

    DERIVED = "derived"
    """Produced from other memories or records by somebody reasoning over them.
    Refused unless it names what it was derived from."""

    CONSOLIDATED = "consolidated"
    """Produced by an explicit consolidation in this module - a merge, a promotion
    from an episode, or an archival. Refused unless it names the source memories,
    and always accompanied by a ledger event."""

    IMPORTED = "imported"
    """Brought in from outside the platform. Refused unless it names a source."""

    UNKNOWN = "unknown"
    """Not known. A legitimate and frequently correct answer, and the only honest
    one when the origin was lost. Refused if it carries sources, references or a
    chain, because that is a guess wearing the label for absence."""


class RetentionKind(enum.StrEnum):
    """How long a memory is kept, and what ends it.

    The six §14 requires. Every one of them is evaluated against state a caller
    supplies - a moment, a set of ended sessions, a set of ended runs, a position
    within a bound - and never against a clock this module reads for itself. That
    is what makes expiry deterministic and replayable: the same memory and the
    same state produce the same decision on any machine, in any year.
    """

    PERMANENT = "permanent"
    """Never expires. The default, because the failure mode of keeping too much is
    an operator's problem and the failure mode of dropping too much is a research
    programme that cannot explain itself."""

    SESSION = "session"
    """Expires when the named session ends."""

    RUN = "run"
    """Expires when the named run ends."""

    TTL = "ttl"
    """Expires a stated number of seconds after the memory was recorded. The one
    kind whose evaluation involves time, and the moment is always passed in."""

    BOUNDED_COUNT = "bounded_count"
    """Kept while it is within a stated count of memories sharing the bound. The
    ones outside the bound expire, chosen by the same deterministic ordering
    working memory evicts by - priority, then declared sequence, then identity."""

    BOUNDED_SIZE = "bounded_size"
    """Kept while the memories sharing the bound stay within a stated size in
    bytes, measured over the canonical JSON of the stored content. Same ordering,
    same determinism."""

    @property
    def needs_bound(self) -> bool:
        """Return whether this kind is meaningless without a numeric bound.

        Returns:
            ``True`` for ``TTL``, ``BOUNDED_COUNT`` and ``BOUNDED_SIZE``. Building
            one of those without its bound raises
            :class:`~aqrp.memory.errors.RetentionError` rather than defaulting,
            because a policy that silently became permanent is indistinguishable
            afterwards from one somebody chose.

        Example:
            >>> RetentionKind.TTL.needs_bound
            True
            >>> RetentionKind.PERMANENT.needs_bound
            False
        """
        return self in {
            RetentionKind.TTL,
            RetentionKind.BOUNDED_COUNT,
            RetentionKind.BOUNDED_SIZE,
        }

    @property
    def needs_lifecycle_reference(self) -> bool:
        """Return whether this kind is bound to a named session or run.

        Returns:
            ``True`` for ``SESSION`` and ``RUN``. One built without the identifier
            it is bound to could never expire, which is a policy that says the
            opposite of what its author wrote.

        Example:
            >>> RetentionKind.SESSION.needs_lifecycle_reference
            True
            >>> RetentionKind.TTL.needs_lifecycle_reference
            False
        """
        return self in {RetentionKind.SESSION, RetentionKind.RUN}


class QuestionStatus(enum.StrEnum):
    """Where an unresolved question stands.

    The five §13 names. **None of them is entered automatically.** A question does
    not become ``RESOLVED`` because a memory answering it was recorded, and it does
    not become ``DEFERRED`` because nobody looked at it for a while. Somebody moves
    it, and the ledger records who.
    """

    OPEN = "open"
    """Asked and not being worked on."""

    UNDER_INVESTIGATION = "under_investigation"
    """Being worked on now."""

    RESOLVED = "resolved"
    """Answered. Carries a resolution reference naming the memory or knowledge
    record that answered it - a resolution nobody can follow is a status change
    and not an answer."""

    DEFERRED = "deferred"
    """Still open, deliberately not being worked on. Distinct from ``OPEN``
    because "we decided not to pursue this" is itself worth recording."""

    REJECTED = "rejected"
    """No longer considered worth asking. Kept, like everything else here."""

    @property
    def is_open(self) -> bool:
        """Return whether the question is still awaiting an answer.

        Returns:
            ``True`` for ``OPEN``, ``UNDER_INVESTIGATION`` and ``DEFERRED``.
            ``DEFERRED`` counts as open because the question was never answered -
            somebody chose not to pursue it, which is a different fact.

        Example:
            >>> QuestionStatus.DEFERRED.is_open
            True
            >>> QuestionStatus.RESOLVED.is_open
            False
        """
        return self in {
            QuestionStatus.OPEN,
            QuestionStatus.UNDER_INVESTIGATION,
            QuestionStatus.DEFERRED,
        }


class RejectionKind(enum.StrEnum):
    """What kind of thing was ruled out.

    The five rev. §9 of the module contract names, and no more. The list is closed
    because the clause is: these are the five things a research programme rules
    out, and a sixth member called ``OTHER`` would collect every rejection whose
    author could not be bothered to look.

    **A rejection kind is not a verdict on the alternatives.** Recording that one
    model configuration was rejected says nothing about any other, and nothing in
    this package reads the rejections and returns what survives - that is the
    ranking rev. §11 forbids, arrived at by elimination.
    """

    HYPOTHESIS = "hypothesis"
    """A proposed explanation that was ruled out."""

    MODEL_CONFIGURATION = "model_configuration"
    """A model and its settings, as an opaque identifier plus whatever the author
    wrote down."""

    FEATURE_CONFIGURATION = "feature_configuration"
    """A feature set, transform or selection that was ruled out."""

    EXPERIMENT_CONDITION = "experiment_condition"
    """A condition an experiment was to be run under - a window, a regime, a
    universe, a fold plan."""

    RESEARCH_DECISION = "research_decision"
    """A course of action that was considered and not taken. The counterpart of
    :class:`~aqrp.memory.records.DecisionRecord`'s ``alternatives``, recorded in
    its own right when the rejection outlives the decision that produced it."""


class MemoryEventKind(enum.StrEnum):
    """What happened to a memory, as recorded in the ledger.

    The ten §17 names. Every one is an event somebody or something caused, and the
    ledger records it once, in order, and never again.
    """

    CREATED = "created"
    """A memory was recorded for the first time."""

    UPDATED = "updated"
    """A new version was recorded, naming the previous one as parent. The old
    version is untouched; "updated" describes the memory, not the record."""

    PROMOTED = "promoted"
    """A memory's declared priority was raised, or it moved from working memory
    into a persistent store."""

    DEMOTED = "demoted"
    """A memory's declared priority was lowered."""

    CONSOLIDATED = "consolidated"
    """An explicit consolidation produced a derived record naming this one."""

    SUPERSEDED = "superseded"
    """A later version replaced this one."""

    RECALLED = "recalled"
    """A memory was returned by a retrieval, or included in an assembled context.
    Recorded because §16's whole purpose is that nothing influences a later
    decision invisibly - a recall that left no trace is hidden memory."""

    EXPIRED = "expired"
    """A retention policy's condition was met and the memory's status changed."""

    RETRACTED = "retracted"
    """Somebody withdrew the memory. The content is preserved."""

    ARCHIVED = "archived"
    """The memory was moved out of the current set without being withdrawn."""

    @property
    def changes_version(self) -> bool:
        """Return whether this kind of event produces a new version.

        Returns:
            ``False`` for ``RECALLED``, which observes a memory without altering
            it, and ``True`` for the other nine. A ``RECALLED`` event whose
            ``new_version`` differed from its ``previous_version`` would mean a
            read had changed something.

        Example:
            >>> MemoryEventKind.RECALLED.changes_version
            False
            >>> MemoryEventKind.RETRACTED.changes_version
            True
        """
        return self is not MemoryEventKind.RECALLED


class EpisodeEventKind(enum.StrEnum):
    """What happened at one point inside an episode.

    §7 draws the sequence this vocabulary is taken from - research run, dataset
    used, experiment, result, observation, lesson - and adds the two ends and the
    two things a run produces that are not results.

    Ordering between events is by the caller's declared ordinal, never by a clock
    and never by this vocabulary's declaration order. An episode is a record of
    what happened in the order somebody said it happened.
    """

    EPISODE_STARTED = "episode_started"
    """The bounded sequence began."""

    DATASET_USED = "dataset_used"
    """A dataset was brought in."""

    EXPERIMENT_RUN = "experiment_run"
    """An experiment was performed."""

    RESULT_RECORDED = "result_recorded"
    """A result came back."""

    OBSERVATION_RECORDED = "observation_recorded"
    """Somebody noted something about a result."""

    LESSON_RECORDED = "lesson_recorded"
    """Somebody drew a lesson. Recorded, never generated - §7 says conclusions are
    supplied by the caller."""

    QUESTION_RAISED = "question_raised"
    """Something was left unresolved."""

    ARTIFACT_PRODUCED = "artifact_produced"
    """The episode produced something durable."""

    DECISION_TAKEN = "decision_taken"
    """A choice was made during the episode."""

    NOTE = "note"
    """Anything else worth putting in the sequence."""

    EPISODE_ENDED = "episode_ended"
    """The bounded sequence finished."""


class ConsolidationKind(enum.StrEnum):
    """What an explicit consolidation did.

    The five operations §10 permits, and there are no others. Each moves records
    between layers or marks a relationship somebody stated; none of them invents a
    fact, infers a cause, decides what is true, ranks anything or rewrites
    history.
    """

    MERGE = "merge"
    """Two or more explicitly identical memories became one derived memory naming
    all of them. "Explicitly identical" means sharing a duplicate key - the same
    content on the same provenance - and nothing else is merged, ever."""

    PROMOTE = "promote"
    """An episode became a persistent memory whose content the caller supplied."""

    SUPERSEDE = "supersede"
    """A memory was marked as replaced by a stated successor."""

    DERIVE = "derive"
    """A new memory was recorded from stated source memories, with content the
    caller supplied."""

    ARCHIVE = "archive"
    """Expired working memory was moved into the archived set, unchanged."""

    @property
    def produces_derived_memory(self) -> bool:
        """Return whether this kind creates a new memory record.

        Returns:
            ``True`` for ``MERGE``, ``PROMOTE`` and ``DERIVE``. ``SUPERSEDE`` and
            ``ARCHIVE`` produce a new *version* of an existing memory rather than a
            new memory, which is a different thing and is why the two are listed
            separately.

        Example:
            >>> ConsolidationKind.MERGE.produces_derived_memory
            True
            >>> ConsolidationKind.ARCHIVE.produces_derived_memory
            False
        """
        return self in {
            ConsolidationKind.MERGE,
            ConsolidationKind.PROMOTE,
            ConsolidationKind.DERIVE,
        }


class ConflictState(enum.StrEnum):
    """Where a recorded disagreement between two memories stands.

    Three members, and the third one is the interesting one. §19 asks for a
    resolution status and simultaneously forbids this module resolving anything,
    which is not a contradiction: a *record* of a resolution reached elsewhere is
    exactly what a memory engine should hold, and reaching one itself is exactly
    what it should not do.
    """

    OPEN = "open"
    """Both sides are current. A structural fact about the two versions, computed
    from their statuses and nothing else."""

    DORMANT = "dormant"
    """At least one side has been retracted, superseded, expired, consolidated or
    archived. Also structural: the disagreement stopped standing because somebody
    withdrew a side, which is an act that is itself recorded and reversible."""

    RESOLVED_ELSEWHERE = "resolved_elsewhere"
    """Somebody outside this module decided the matter, and said so. Refused
    unless the record names **who** resolved it and **what** they decided against -
    a resolution with neither is an opinion the memory engine appears to hold."""


class ExclusionReason(enum.StrEnum):
    """Why a candidate memory was left out of an assembled context.

    §16 requires a context to record what was excluded as well as what was
    included, and a list of excluded identifiers with no reasons would answer half
    the question. Every member here is a structural fact about the candidate or the
    policy - none of them is "not relevant enough", because nothing here measures
    relevance.
    """

    STATUS_EXCLUDED = "status_excluded"
    """The policy asked for particular statuses and this one is not among them."""

    TYPE_EXCLUDED = "type_excluded"
    """The policy asked for particular memory types and this one is not among
    them."""

    SCOPE_EXCLUDED = "scope_excluded"
    """The memory is outside the scope the policy named, and the policy did not
    ask for ancestors."""

    EXPIRED = "expired"
    """The memory's retention policy has been met."""

    RETRACTED = "retracted"
    """The memory was withdrawn."""

    LIMIT_REACHED = "limit_reached"
    """The memory matched and fell outside the window the caller stated. The
    honest name for the most common exclusion, and the one a caller most needs to
    see: a context assembled under a limit of ten from forty matches is a different
    object from one assembled from ten matches."""

    EXPLICITLY_EXCLUDED = "explicitly_excluded"
    """The caller named this memory and asked for it to be left out."""


class ActorKind(enum.StrEnum):
    """What kind of thing acted.

    Present so that "who recorded this?" has an answer with a type on it. An
    automated recorder and a person writing a note are different, and a reader
    weighing a memory needs to know which they are looking at.
    """

    HUMAN = "human"
    """A person."""

    SYSTEM = "system"
    """The platform itself, acting without a person in the loop."""

    MODULE = "module"
    """A named module of the platform."""

    AGENT = "agent"
    """An autonomous agent. Module 027's, held here as an opaque name: this module
    never imports agents, never runs one, and records what one asserted with the
    agent named as author so that its conclusions stay attributable to it."""

    IMPORT = "import"
    """A bulk import from outside."""

    UNKNOWN = "unknown"
    """Not known. Said explicitly, never implied."""


class MemorySortField(enum.StrEnum):
    """The fields a retrieval may order by.

    Thirteen members, and **every one of them is a field a stored version actually
    carries**. That is the whole design: an ordering assembled from these cannot
    be a relevance score, cannot depend on the query, and produces the same list
    for two callers who asked the same question.

    There is deliberately no ``RELEVANCE``, no ``SCORE``, no ``USEFULNESS`` and no
    ``IMPORTANCE``. §15 forbids semantic ranking, learned relevance and automatic
    "most useful memory" scoring by name, and
    :func:`~aqrp.memory.guard.check_ordering_is_declared` refuses an ordering that
    arrives as a free-form string - which is the only way one could get in.
    """

    ITEM_ID = "item_id"
    """The logical memory identifier."""

    VERSION_ID = "version_id"
    """The version identifier. Every ordering ends with this as a tie-break, so
    every ordering is total."""

    REVISION = "revision"
    """The revision ordinal within the memory."""

    SEQUENCE = "sequence"
    """The caller's declared recency ordinal. §8's "explicit recency": a counter
    the caller maintains, not a clock this module read."""

    CREATED_AT = "created_at"
    """When the version was recorded. Metadata, and usable as an ordering because
    the caller asked for it by name - which is different from it being the
    default nobody chose."""

    LABEL = "label"
    """The memory's title, compared as stored text."""

    MEMORY_TYPE = "memory_type"
    """The kind of memory."""

    GROUNDING = "grounding"
    """How the platform came to hold it."""

    STATUS = "status"
    """Where the version stands in its life."""

    PRIORITY = "priority"
    """The caller's declared handling priority, ordered by
    :attr:`MemoryPriority.rank`."""

    SCOPE_PATH = "scope_path"
    """The scope's rendered path, compared as text, which sorts a hierarchy into
    breadth-first order because a parent's path is a prefix of its children's."""

    EPISODE_ID = "episode_id"
    """The episode the memory belongs to, empty for memories outside one."""

    CONTENT_FINGERPRINT = "content_fingerprint"
    """The digest of the content. Rarely wanted, and present because grouping
    identical content without ordering by it means sorting in the caller."""


class SortDirection(enum.StrEnum):
    """Which way an ordering runs."""

    ASCENDING = "ascending"
    """Smallest first."""

    DESCENDING = "descending"
    """Largest first. The exact reverse of the ascending order, tie-break
    included, so two callers comparing listings compare the same list."""


class TextMatch(enum.StrEnum):
    """How a text term is compared against a stored string.

    Four literal comparisons and nothing else. No stemming, no tokenisation, no
    synonym expansion, no edit distance, no embedding and no similarity of any
    kind: §15 of the contract requires retrieval here to be exact, and every member
    of this vocabulary is a comparison a reader can perform by eye on the stored
    text.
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
            :class:`~aqrp.memory.query.TextCriterion` before this is reached, so
            that the rule here stays one comparison with no hidden normalisation.

        Example:
            >>> TextMatch.PREFIX.compare("costs dominate the edge", "costs")
            True
            >>> TextMatch.EXACT.compare("costs dominate the edge", "costs")
            False
        """
        if self is TextMatch.EXACT:
            return haystack == needle
        if self is TextMatch.PREFIX:
            return haystack.startswith(needle)
        if self is TextMatch.SUFFIX:
            return haystack.endswith(needle)
        return needle in haystack
