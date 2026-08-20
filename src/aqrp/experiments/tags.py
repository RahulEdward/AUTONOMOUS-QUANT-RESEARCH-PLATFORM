"""Labels, and the labels this module will not apply.

Tags are how a record is found. They are user-supplied or system-supplied strings,
they are outside every identity in this package, and adding one never creates a
new version of anything.

**No tag is ever derived from a financial result.** Not ``profitable``, not
``unprofitable``, not ``best``, ``worst``, ``promising``, ``winner`` or ``loser``.
There is no function here that reads a metric, and the reserved set below is
refused outright at the point of tagging.

The prohibition looks pedantic and is not. A tag written by a person is a claim
somebody is accountable for. A tag written by a rule over a P&L is a *decision*
made by the recording layer - and once one exists, it will be filtered on, which
makes the archive a leaderboard, which makes retrieval a selection step, which is
the exact mechanism by which a research programme reads back only its own good
luck. Module 021 records every candidate including the failures for the same
reason; this is that argument applied to retrieval.

A caller who genuinely wants to mark something writes the mark as a
:class:`~aqrp.experiments.notes.ResearchNote` with an author on it, or tags it with
a word that describes the study rather than the outcome - ``walk-forward``,
``eurusd``, ``q3-review``, ``needs-rerun``. Those are all permitted; nothing here
narrows what a person may say about their own work. What is refused is this module
saying it on their behalf.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from aqrp.experiments.errors import ExperimentSpecError

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["RESERVED_TAGS", "check_tags", "normalise_tags"]

#: Labels this module refuses to apply and refuses to accept, because each one is
#: a verdict about a financial outcome rather than a description of a study. The
#: refusal is at the boundary rather than in a docstring: a rule that is only
#: written down is a rule that is followed until somebody is in a hurry.
RESERVED_TAGS: Final[frozenset[str]] = frozenset(
    {
        "best",
        "worst",
        "winner",
        "loser",
        "profitable",
        "unprofitable",
        "promising",
        "top",
        "champion",
        "successful-strategy",
    }
)


def check_tags(tags: Iterable[str]) -> tuple[str, ...]:
    """Return the tags, refusing any that state a verdict.

    Args:
        tags: The candidate labels.

    Returns:
        The labels, sorted and de-duplicated.

    Raises:
        ExperimentSpecError: If any label is in :data:`RESERVED_TAGS`. The message
            names the alternative - a note, with an author - because the caller
            usually has something real to say and this is not an attempt to stop
            them saying it.

    Example:
        >>> check_tags(["eurusd", "walk-forward"])
        ('eurusd', 'walk-forward')
        >>> try:
        ...     check_tags(["best"])
        ... except ExperimentSpecError as error:
        ...     print(error.message)
        that tag states a verdict about a result
    """
    normalised = normalise_tags(tags)
    offending = sorted(set(normalised) & RESERVED_TAGS)
    if offending:
        message = "that tag states a verdict about a result"
        raise ExperimentSpecError(
            message,
            context={
                "tags": offending,
                "reserved": sorted(RESERVED_TAGS),
                "remedy": (
                    "record the judgement as a ResearchNote with an author, or tag "
                    "the study rather than its outcome"
                ),
            },
        )
    return normalised


def normalise_tags(tags: Iterable[str]) -> tuple[str, ...]:
    """Return labels in canonical form.

    Args:
        tags: The candidate labels.

    Returns:
        Lower-cased, stripped, sorted and de-duplicated labels, with empties
        dropped. Canonical so that ``EURUSD`` and ``eurusd`` are one label rather
        than two, which is the difference between a retrieval that finds
        everything and one that quietly finds half.
    """
    return tuple(sorted({item.strip().lower() for item in tags if item.strip()}))
