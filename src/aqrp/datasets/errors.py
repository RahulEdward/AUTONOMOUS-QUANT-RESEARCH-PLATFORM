"""Typed failures the dataset engine raises.

Five kinds, separated because the correct response to each is different and
because one exception type for all five would make a mistyped column name
indistinguishable from a leak.

**The specification is wrong.** An empty universe, a range that ends before it
starts, a feature naming a factory nobody registered, a forward-fill permitted
for a price column. :class:`DatasetSpecError`, raised at construction so an
unbuildable dataset fails in the first millisecond rather than after ninety
million bars have been read.

**The instruments cannot be put on one timeline.** A reference instrument that
is not in the universe, a series that is not time-ordered, an alignment that
would produce no rows at all. :class:`AlignmentError`.

**The data has holes the policy will not accept.**
:class:`MissingDataError`, raised only under :attr:`MissingPolicy.REJECT` - the
other three policies are outcomes rather than failures, and each is recorded.

**A forward-looking column reached somewhere it may not be.**
:class:`LabelLeakError`. This one is a framework failure rather than a user one:
the builder separates roles structurally, so reaching it means the separation
was circumvented, and it exists so that the circumvention is loud rather than
plausible.

**The split does not partition time.** Overlapping segments, a validation window
before its training window, a purge wider than the gap it is purging.
:class:`SplitError`.

Every class derives from :class:`~aqrp.core.errors.PlatformError`, so each
carries a machine-readable ``code`` and JSON-serialisable ``context``.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "AlignmentError",
    "DatasetError",
    "DatasetSpecError",
    "LabelLeakError",
    "MissingDataError",
    "SplitError",
]


class DatasetError(PlatformError):
    """Base class for every failure originating in the dataset engine."""


class DatasetSpecError(DatasetError):
    """The specification cannot be turned into a dataset.

    An empty universe, an inverted date range, a column declared twice, a
    dependency naming an unregistered factory, or a fill policy applied to a
    column the specification did not permit it for. Raised at construction: a
    specification is the thing a study records, and one that cannot be built is
    a record of an experiment that never happened.
    """


class AlignmentError(DatasetError):
    """Several instruments cannot be placed on one timeline.

    A reference instrument outside the declared universe, a source series that
    is not time-ordered, or an intersection that is empty. Raised rather than
    resolved: an alignment that silently fell back to the union would change
    what the study measures without changing what it recorded.
    """


class MissingDataError(DatasetError):
    """The data has gaps and the declared policy refuses them.

    Raised only under :attr:`~aqrp.datasets.enums.MissingPolicy.REJECT`. The
    other three policies produce a dataset and a count of what they did to it,
    because a gap is a property of the market as often as it is a defect.
    """


class LabelLeakError(DatasetError):
    """A forward-looking column reached a decision-time surface.

    The builder assigns roles from the declaration and
    :meth:`~aqrp.datasets.dataset.Dataset.features` filters on them, so this is
    raised only when the separation has been circumvented - a label registered
    under a non-label role, or a view constructed with an explicit column list
    that includes one. It is a framework failure, and it is loud on purpose: a
    feature matrix that quietly contained its own target is the single most
    expensive mistake this package exists to prevent.
    """


class SplitError(DatasetError):
    """The split specification does not partition time.

    Overlapping segments, a segment out of chronological order, a boundary
    outside the dataset's coverage, or a purge window that would consume a
    segment entirely. Raised rather than clipped: a split silently narrowed to
    fit is a study reporting on a period it did not choose.
    """
