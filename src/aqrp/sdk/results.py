"""What comes back: the envelope, the page, and the result type that already existed.

Three things, and one of them is deliberately not new.

:class:`Response` — the envelope every service method returns. It holds the
value the platform produced, the :class:`~aqrp.sdk.identity.Provenance` saying
where it came from, and nothing else. It does **not** hold a success flag: a
``Response`` only ever exists because work completed, and a failure raises an
:class:`~aqrp.sdk.errors.SDKError`. Rule "Do not convert failures into successful
responses" is enforced by there being no way to construct a failed one.

:class:`Pagination` — a window over a sequence the platform already produced.
It slices; it does not fetch, does not cache and does not hold a cursor into
anything live. A page is a value.

``Result`` — **re-exported from** :mod:`aqrp.core.result`. Module 001 has had
``Ok``/``Err`` since the first commit and half the platform returns them. The
requested public API names ``Result``, and the honest way to provide it is to
publish the one that exists rather than define a second with the same name and
different semantics — which is how a caller ends up holding two incompatible
``Result`` types and discovering it at a type check months later.

**Returned objects are not copied, and not mutated.** A ``Response`` holds the
object the platform module returned, by reference. Every artefact those modules
produce is a frozen dataclass, so "by reference" is safe; where a module returns
a mutable container, the service that returns it says so in its docstring. The
SDK never mutates what it is handed — rule 11 — and never quietly deep-copies
either, because a copy would break the identity comparisons the platform's own
fingerprints exist to support.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.core.result import Err, Ok, Result
from aqrp.sdk.errors import SDKErrorCode, SDKRequestError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from aqrp.sdk.identity import Provenance

__all__ = ["Err", "Ok", "Page", "Pagination", "Response", "Result"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Response[T]:
    """One completed SDK operation: what came back, and where it came from.

    Attributes:
        value: What the platform module produced, by reference and unmodified.
        provenance: Which module produced it, what identity that module gave it,
            which SDK call asked, and any warnings or limitations the module
            attached.

    Note:
        There is no ``ok`` flag and no ``error`` field. A ``Response`` exists
        only because the operation completed; anything else raises. What
        :attr:`Provenance.status` records is a different question — whether the
        *platform* considers the answer complete, partial, unavailable or
        skipped — and those four stay distinguishable (rule 16).

    Example:
        >>> from aqrp.sdk.identity import Provenance
        >>> resp = Response(value=[1, 2, 3], provenance=Provenance(source_module="aqrp.demo"))
        >>> resp.value
        [1, 2, 3]
        >>> resp.provenance.source_module
        'aqrp.demo'
        >>> resp.map(len).value
        3
    """

    value: T
    provenance: Provenance

    def map[U](self, function: Callable[[T], U]) -> Response[U]:
        """Return a new response holding a transformed value.

        Args:
            function: The transformation. Applied to :attr:`value` only; the
                provenance is carried across untouched, because transforming a
                value does not change where it came from.

        Returns:
            A new response. The original is not modified - rule 11.
        """
        return Response(value=function(self.value), provenance=self.provenance)

    def to_dict(self, *, render: Callable[[T], Any] | None = None) -> dict[str, Any]:
        """Return a JSON-ready mapping for this response.

        Args:
            render: How to render the value. When omitted, the value's own
                ``to_dict`` is used if it has one, and otherwise the value is
                included as-is - which is correct for the primitives and lists
                the services return, and which fails loudly at serialisation
                time rather than silently producing a repr string.

        Returns:
            The mapping, with the provenance always present.
        """
        if render is not None:
            rendered: Any = render(self.value)
        else:
            to_dict = getattr(self.value, "to_dict", None)
            rendered = to_dict() if callable(to_dict) else self.value
        return {"value": rendered, "provenance": self.provenance.to_dict()}


@dataclass(frozen=True, slots=True, kw_only=True)
class Pagination:
    """A window over a sequence, expressed as an offset and a limit.

    A value, not a cursor. It holds no connection, no query and no position in
    anything live: :meth:`apply` slices a sequence the platform has already
    produced. That is a real limitation and it is stated rather than hidden -
    see ``docs/SDK.md`` §"Known limitations".

    Attributes:
        offset: How many items to skip. Zero or more.
        limit: How many to return. ``None`` means all of them from the offset,
            which is different from zero.

    Raises:
        SDKRequestError: If the offset is negative or the limit is not positive.

    Example:
        >>> page = Pagination(offset=1, limit=2).apply([10, 20, 30, 40])
        >>> page.items
        (20, 30)
        >>> page.total, page.has_more
        (4, True)
        >>> Pagination().apply([1, 2]).items
        (1, 2)
    """

    offset: int = 0
    limit: int | None = None

    def __post_init__(self) -> None:
        """Refuse a window that cannot describe a page.

        Raises:
            SDKRequestError: If the offset is negative, or the limit is present
                and not positive. A limit of zero is refused rather than read as
                "everything", because the two readings are opposite and a
                caller who meant one would silently get the other.
        """
        if self.offset < 0:
            message = "a pagination offset must not be negative"
            raise SDKRequestError(
                message, code=SDKErrorCode.REQUEST, context={"offset": self.offset}
            )
        if self.limit is not None and self.limit <= 0:
            message = "a pagination limit must be positive; omit it to request everything"
            raise SDKRequestError(message, code=SDKErrorCode.REQUEST, context={"limit": self.limit})

    def apply[T](self, items: Sequence[T]) -> Page[T]:
        """Slice a sequence into a page.

        Args:
            items: The full sequence, as the platform produced it. Not copied
                beyond the slice, not sorted and not filtered - the SDK does not
                reorder what a module returned.

        Returns:
            The page, carrying the total so a caller can tell a short page from
            the last one.
        """
        stop = None if self.limit is None else self.offset + self.limit
        window = tuple(items[self.offset : stop])
        return Page(
            items=window,
            offset=self.offset,
            limit=self.limit,
            total=len(items),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this window.

        Returns:
            A JSON-ready mapping. An absent limit is ``null``, never ``0``.
        """
        return {"offset": self.offset, "limit": self.limit}


@dataclass(frozen=True, slots=True, kw_only=True)
class Page[T]:
    """One window of items, and enough context to know what is missing.

    Attributes:
        items: The items in this window, in the order the platform produced
            them.
        offset: Where the window started.
        limit: The requested size, or ``None`` for everything.
        total: How many items there were in total. Present so that a short page
            and the last page are distinguishable, which they are not from the
            items alone.

    Example:
        >>> page = Page(items=(1, 2), offset=0, limit=2, total=5)
        >>> page.has_more
        True
        >>> page.next_page().offset
        2
        >>> Page(items=(), offset=4, limit=2, total=4).next_page() is None
        True
    """

    items: tuple[T, ...]
    offset: int
    limit: int | None
    total: int

    @property
    def has_more(self) -> bool:
        """Return whether items remain beyond this window.

        Returns:
            ``True`` when the window ends before the total.
        """
        return self.offset + len(self.items) < self.total

    def next_page(self) -> Pagination | None:
        """Return the window that follows this one.

        Returns:
            The next :class:`Pagination`, or ``None`` when nothing remains. A
            value the caller passes back; it fetches nothing itself.
        """
        if not self.has_more:
            return None
        return Pagination(offset=self.offset + len(self.items), limit=self.limit)

    def to_dict(self, *, render: Callable[[T], Any] | None = None) -> dict[str, Any]:
        """Return a JSON-ready mapping for this page.

        Args:
            render: How to render each item; each item's own ``to_dict`` when
                omitted.

        Returns:
            The mapping, including the total and whether more remain.
        """

        def _render(item: T) -> Any:
            if render is not None:
                return render(item)
            to_dict = getattr(item, "to_dict", None)
            return to_dict() if callable(to_dict) else item

        return {
            "items": [_render(item) for item in self.items],
            "offset": self.offset,
            "limit": self.limit,
            "total": self.total,
            "has_more": self.has_more,
        }
