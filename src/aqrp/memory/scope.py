"""Where a memory belongs, and what it takes to read it somewhere else.

§5 of this module's contract asks for explicit scopes, a deterministic hierarchy,
and one guarantee stated in a single sentence: *a memory belonging to one
experiment must not silently become global memory*. This file is that sentence
implemented.

**A scope is a path, not a label.** :class:`MemoryScope` holds an ordered tuple of
:class:`ScopeSegment`, each naming one thing, running from broad to narrow:

.. code-block:: text

    project:aqrp / research:fx-mean-reversion / dataset:eurusd-m5 / run:rr-118

Containment is then prefix containment, which is the only definition of "inside"
that is decidable without anybody's judgement. ``project:aqrp`` contains
everything under it; ``run:rr-118`` contains nothing but itself; and neither of
them contains a sibling.

**Global is the empty path.** Not a segment, not a keyword, not a flag - there is
nothing for a ``GLOBAL`` segment to name, and a scope kind that had to carry a
meaningless identifier would eventually carry a meaningful one somebody invented.
:meth:`MemoryScope.global_scope` is how a caller says *this belongs to everything*,
and the check that refuses a ``GLOBAL`` segment is what stops the word being used
for anything else.

**Order is checked, not assumed.** Every kind carries a
:attr:`~aqrp.memory.enums.MemoryScopeKind.rung`, and a path whose rungs descend is
refused at construction. A path reading ``run:rr-118 / project:aqrp`` describes a
project inside a run, which is not a thing that exists, and it would sort and
compare as though it were.

**Inheritance is asked for by name.** :meth:`MemoryScope.contains` answers whether
one scope encloses another and nothing calls it on a caller's behalf. A retrieval
sees memories in the scope it was given, and it sees memories from enclosing
scopes only when the caller passes ``include_ancestors=True`` - which is a
decision that appears in the query, in the assembled context's selection policy,
and in the record of what the context contained. The alternative - a lookup that
quietly walked upward - is precisely the silent widening §5 forbids, and it would
be invisible in every artefact afterwards.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import MemoryScopeKind
from aqrp.memory.errors import MemoryScopeError, MemorySpecError
from aqrp.memory.serialization import (
    check_known_keys,
    field_str,
    read_schema_version,
    require_text,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

__all__ = ["SCOPE_SEPARATOR", "MemoryScope", "ScopeSegment"]

#: What separates two segments in a rendered scope path. Chosen because it cannot
#: appear in an identifier the platform mints and reads as a path to any human.
SCOPE_SEPARATOR = "/"

#: What separates a segment's kind from its identifier.
_KIND_SEPARATOR = ":"


@dataclass(frozen=True, slots=True, kw_only=True)
class ScopeSegment:
    """One named thing in a scope path.

    Attributes:
        kind: What is being named. Never ``GLOBAL``: global memory is the empty
            path, and a ``GLOBAL`` segment would have to name something that does
            not exist.
        identifier: The thing's identifier, as an opaque string. Never parsed -
            this package does not import the modules that mint them, so it has no
            business asserting what their shape is.

    Raises:
        MemoryScopeError: If the kind is ``GLOBAL`` or the identifier is blank.

    Example:
        >>> segment = ScopeSegment(kind=MemoryScopeKind.EXPERIMENT, identifier="xp-4")
        >>> str(segment)
        'experiment:xp-4'
        >>> segment.rung
        4
    """

    kind: MemoryScopeKind
    identifier: str

    def __post_init__(self) -> None:
        """Refuse a segment that names nothing.

        Raises:
            MemoryScopeError: If the kind is ``GLOBAL``, or the identifier is
                blank, or the identifier carries a path separator - which would
                render into a path that reads as two segments and parses back as
                one.
        """
        if self.kind is MemoryScopeKind.GLOBAL:
            message = "global memory is the empty scope; a global segment names nothing"
            raise MemoryScopeError(message, context={"identifier": self.identifier})
        try:
            cleaned = require_text(self.identifier, field="identifier", subject="a scope segment")
        except MemorySpecError as exc:
            # Re-raised as a scope error rather than allowed through: a caller
            # catching MemoryScopeError is asking about where a memory belongs, and
            # a blank identifier is exactly that question failing.
            message = "a scope segment names something; an unnamed segment scopes nothing"
            raise MemoryScopeError(message, context={"kind": self.kind.value}, cause=exc) from exc
        if SCOPE_SEPARATOR in cleaned or _KIND_SEPARATOR in cleaned:
            message = "a scope identifier may not contain a path separator"
            raise MemoryScopeError(
                message,
                context={
                    "kind": self.kind.value,
                    "identifier": cleaned,
                    "separators": [SCOPE_SEPARATOR, _KIND_SEPARATOR],
                },
            )
        object.__setattr__(self, "identifier", cleaned)

    @property
    def rung(self) -> int:
        """Return the segment's position in the containment ladder.

        Returns:
            The kind's rung. Broad kinds are low and narrow kinds are high.
        """
        return self.kind.rung

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return {"kind": self.kind.value, "identifier": self.identifier}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ScopeSegment:
        """Rebuild a segment from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed segment.

        Raises:
            MemoryScopeError: If the kind is not a member of the vocabulary, or the
                segment is otherwise malformed.
        """
        raw = field_str(payload, "kind")
        try:
            kind = MemoryScopeKind(raw)
        except ValueError as exc:
            message = "stored scope segment names a kind that is not in the vocabulary"
            raise MemoryScopeError(
                message,
                context={"value": raw, "known": [member.value for member in MemoryScopeKind]},
                cause=exc,
            ) from exc
        return cls(kind=kind, identifier=field_str(payload, "identifier"))

    def __str__(self) -> str:
        """Return the segment as ``kind:identifier``."""
        return f"{self.kind.value}{_KIND_SEPARATOR}{self.identifier}"


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryScope:
    """An ordered path from broad to narrow saying where a memory belongs.

    Attributes:
        segments: The path, outermost first. Empty for global memory.

    Raises:
        MemoryScopeError: If the segments do not run from broad to narrow, or two
            segments name the same kind at the same rung.

    Example:
        >>> scope = MemoryScope.of(
        ...     (MemoryScopeKind.PROJECT, "aqrp"),
        ...     (MemoryScopeKind.EXPERIMENT, "xp-4"),
        ... )
        >>> scope.path
        'project:aqrp/experiment:xp-4'
        >>> scope.is_global
        False
        >>> MemoryScope.global_scope().contains(scope)
        True
        >>> scope.contains(MemoryScope.global_scope())
        False
    """

    segments: tuple[ScopeSegment, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a path that does not describe a containment.

        Raises:
            MemoryScopeError: If the rungs descend, or two segments share a rung.
                Both describe a shape that cannot exist: a project inside a run,
                or a memory that belongs to two datasets at once. The second is
                refused rather than sorted because a memory about two datasets is
                a memory about the pair, and somebody has to name the pair.
        """
        previous = -1
        for position, segment in enumerate(self.segments):
            if segment.rung < previous:
                message = "a scope path runs from broad to narrow; this one runs backwards"
                raise MemoryScopeError(
                    message,
                    context={
                        "path": SCOPE_SEPARATOR.join(str(part) for part in self.segments),
                        "position": position,
                        "segment": str(segment),
                    },
                )
            if segment.rung == previous:
                message = "a scope path names two things at the same level"
                raise MemoryScopeError(
                    message,
                    context={
                        "path": SCOPE_SEPARATOR.join(str(part) for part in self.segments),
                        "position": position,
                        "segment": str(segment),
                    },
                )
            previous = segment.rung

    @classmethod
    def global_scope(cls) -> MemoryScope:
        """Return the scope that encloses everything.

        Returns:
            The empty path. This is the only way to say "global" and there is no
            other spelling of it, which is what makes the guarantee in §5
            checkable: a memory is global exactly when its scope has no segments,
            and nothing widens a scope on a caller's behalf.

        Example:
            >>> MemoryScope.global_scope().is_global
            True
            >>> MemoryScope.global_scope().path
            ''
        """
        return cls()

    @classmethod
    def of(cls, *segments: tuple[MemoryScopeKind, str]) -> MemoryScope:
        """Build a scope from ``(kind, identifier)`` pairs.

        Args:
            *segments: The pairs, outermost first.

        Returns:
            The scope.

        Raises:
            MemoryScopeError: If any pair is malformed or the path does not run
                from broad to narrow.

        Example:
            >>> MemoryScope.of((MemoryScopeKind.RUN, "rr-1")).path
            'run:rr-1'
        """
        return cls(
            segments=tuple(
                ScopeSegment(kind=kind, identifier=identifier) for kind, identifier in segments
            )
        )

    @classmethod
    def parse(cls, path: str) -> MemoryScope:
        """Rebuild a scope from its rendered path.

        Args:
            path: The text produced by :attr:`path`.

        Returns:
            The scope. An empty string is the global scope.

        Raises:
            MemoryScopeError: If a segment is not ``kind:identifier``, or the kind
                is not a member of the vocabulary, or the path does not run from
                broad to narrow.

        Example:
            >>> MemoryScope.parse("project:aqrp/session:s-9").segments[1].identifier
            's-9'
            >>> MemoryScope.parse("").is_global
            True
        """
        stripped = path.strip()
        if not stripped:
            return cls.global_scope()
        parsed: list[ScopeSegment] = []
        for part in stripped.split(SCOPE_SEPARATOR):
            kind_text, separator, identifier = part.partition(_KIND_SEPARATOR)
            if not separator:
                message = "a scope path segment reads 'kind:identifier'"
                raise MemoryScopeError(message, context={"path": path, "segment": part})
            parsed.append(ScopeSegment.from_dict({"kind": kind_text, "identifier": identifier}))
        return cls(segments=tuple(parsed))

    @property
    def is_global(self) -> bool:
        """Return whether this scope encloses everything.

        Returns:
            ``True`` for the empty path and nothing else.
        """
        return not self.segments

    @property
    def path(self) -> str:
        """Return the rendered path.

        Returns:
            The segments joined by ``/``, or the empty string for global memory.
            This is what reaches the memory identity, which is why it is derived
            from the segments rather than stored alongside them: two spellings of
            one scope would be two memories.

        Example:
            >>> MemoryScope.of((MemoryScopeKind.PROJECT, "aqrp")).path
            'project:aqrp'
        """
        return SCOPE_SEPARATOR.join(str(segment) for segment in self.segments)

    @property
    def depth(self) -> int:
        """Return how many segments the path has."""
        return len(self.segments)

    @property
    def leaf(self) -> ScopeSegment | None:
        """Return the narrowest segment, or ``None`` for global memory."""
        return self.segments[-1] if self.segments else None

    def kind_identifier(self, kind: MemoryScopeKind) -> str:
        """Return the identifier this scope names for one kind.

        Args:
            kind: The kind to look for.

        Returns:
            The identifier, or the empty string when the scope does not name that
            kind. Used by retention, which needs to know which session or run a
            memory belongs to without parsing the path.

        Example:
            >>> scope = MemoryScope.of((MemoryScopeKind.SESSION, "s-2"))
            >>> scope.kind_identifier(MemoryScopeKind.SESSION)
            's-2'
            >>> scope.kind_identifier(MemoryScopeKind.RUN)
            ''
        """
        for segment in self.segments:
            if segment.kind is kind:
                return segment.identifier
        return ""

    def child(self, kind: MemoryScopeKind, identifier: str) -> MemoryScope:
        """Return this scope with one more segment on the end.

        Args:
            kind: What the new segment names.
            identifier: Its identifier.

        Returns:
            A new scope. Narrowing is always allowed and always explicit.

        Raises:
            MemoryScopeError: If the new segment is not narrower than the last.

        Example:
            >>> base = MemoryScope.of((MemoryScopeKind.PROJECT, "aqrp"))
            >>> base.child(MemoryScopeKind.RUN, "rr-1").path
            'project:aqrp/run:rr-1'
        """
        return MemoryScope(
            segments=(*self.segments, ScopeSegment(kind=kind, identifier=identifier))
        )

    @property
    def parent(self) -> MemoryScope | None:
        """Return the scope one level out, or ``None`` at the global scope.

        Returns:
            The enclosing scope. **Nothing calls this on a caller's behalf**: it is
            here so that a caller who wants to look outward can say so, and every
            path that does is visible in the query it appears in.

        Example:
            >>> MemoryScope.of(
            ...     (MemoryScopeKind.PROJECT, "aqrp"), (MemoryScopeKind.RUN, "rr-1")
            ... ).parent.path
            'project:aqrp'
            >>> MemoryScope.global_scope().parent is None
            True
        """
        if not self.segments:
            return None
        return MemoryScope(segments=self.segments[:-1])

    def ancestors(self) -> tuple[MemoryScope, ...]:
        """Return every scope that encloses this one, broadest first.

        Returns:
            The chain from the global scope down to this scope's parent. Empty when
            this *is* the global scope.

        Example:
            >>> scope = MemoryScope.of(
            ...     (MemoryScopeKind.PROJECT, "aqrp"), (MemoryScopeKind.RUN, "rr-1")
            ... )
            >>> [ancestor.path for ancestor in scope.ancestors()]
            ['', 'project:aqrp']
        """
        return tuple(
            MemoryScope(segments=self.segments[:depth]) for depth in range(len(self.segments))
        )

    def contains(self, other: MemoryScope) -> bool:
        """Return whether this scope encloses another.

        Args:
            other: The candidate inner scope.

        Returns:
            ``True`` when this scope's path is a prefix of the other's, which
            includes the case where they are equal. The global scope contains
            everything; nothing but the global scope contains the global scope.

            Prefix containment is the whole of the hierarchy, and it is decidable
            without judgement - which is what §5 means by a deterministic scope
            hierarchy.

        Example:
            >>> project = MemoryScope.of((MemoryScopeKind.PROJECT, "aqrp"))
            >>> run = project.child(MemoryScopeKind.RUN, "rr-1")
            >>> project.contains(run)
            True
            >>> run.contains(project)
            False
            >>> project.contains(project)
            True
        """
        if len(self.segments) > len(other.segments):
            return False
        return other.segments[: len(self.segments)] == self.segments

    def is_within(self, other: MemoryScope) -> bool:
        """Return whether this scope is enclosed by another.

        Args:
            other: The candidate outer scope.

        Returns:
            The inverse of :meth:`contains`, spelled the way a caller asking about
            a memory naturally reads it.
        """
        return other.contains(self)

    def __len__(self) -> int:
        """Return how many segments the path has."""
        return len(self.segments)

    def __iter__(self) -> Iterator[ScopeSegment]:
        """Iterate the segments, broadest first."""
        return iter(self.segments)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp({"segments": [segment.to_dict() for segment in self.segments]})

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MemoryScope:
        """Rebuild a scope from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed scope.

        Raises:
            MemorySpecError: If the schema version is unsupported or the document
                carries an unknown key.
            MemoryScopeError: If a segment is malformed or the path runs backwards.

        Example:
            >>> scope = MemoryScope.of((MemoryScopeKind.MODEL, "ml-3"))
            >>> MemoryScope.from_dict(scope.to_dict()) == scope
            True
        """
        read_schema_version(payload, record="scope")
        check_known_keys(payload, known=["segments"], record="scope")
        raw = payload.get("segments") or ()
        return cls(segments=tuple(ScopeSegment.from_dict(entry) for entry in _mappings(raw)))

    def describe(self) -> dict[str, Any]:
        """Return the scope as a JSON-ready mapping, path included."""
        return {
            **self.to_dict(),
            "path": self.path,
            "depth": self.depth,
            "is_global": self.is_global,
        }

    def __str__(self) -> str:
        """Return the rendered path, or ``global`` for the empty one."""
        return self.path or MemoryScopeKind.GLOBAL.value


def _mappings(raw: Iterable[Any]) -> Sequence[Mapping[str, Any]]:
    """Return stored entries as mappings, refusing anything else.

    Args:
        raw: The stored sequence.

    Returns:
        The entries.

    Raises:
        MemoryScopeError: If an entry is not a mapping.
    """
    entries: list[Mapping[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            message = "a stored scope segment is not a JSON object"
            raise MemoryScopeError(message, context={"type": type(entry).__name__})
        entries.append(entry)
    return entries
