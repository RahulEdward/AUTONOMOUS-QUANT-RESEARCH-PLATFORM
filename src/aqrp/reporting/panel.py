"""A group of named values, displayed together.

:class:`MetricPanel` is the summary block at the top of a tear sheet: a handful of
headline numbers, each with its unit, its sample size and - where there is no
number - its stated reason.

**The panel is a group, not a ranking.** Values appear in the order the caller
supplied and nothing here reorders them, highlights one, or computes a headline
from the rest. A panel that put the best number first would be choosing what a
reader looks at, in the block readers look at first.

**Absences are shown, not skipped.** A panel of eight metrics where three are
undefined displays eight entries, three of them saying what could not be computed
and why. Dropping them would leave a panel that looks complete and is not, and a
reader would have no way to tell that a metric was attempted at all.
:attr:`MetricPanel.absent_count` puts the number where a renderer can show it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.reporting.errors import ReportSpecError
from aqrp.reporting.identity import canonical_payload, content_digest
from aqrp.reporting.serialization import (
    field_documents,
    field_mapping,
    field_str,
    field_tuple,
    sorted_mapping,
    stamp,
)
from aqrp.reporting.value import ReportValue

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["MetricPanel"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MetricPanel:
    """A named group of reported values, in the order supplied.

    Attributes:
        values: The values, **in display order**. Never reordered.
        title: The panel heading.
        caption: Explanatory text. The caller's words.
        source_ids: The ``sr-`` citations behind the panel.
        metadata: Structured metadata. Not in the digest.

    Raises:
        ReportSpecError: If two values share a label, which would make a panel
            entry ambiguous, or if the metadata is not canonically serialisable.

    Example:
        >>> panel = MetricPanel(
        ...     title="Headline",
        ...     values=(
        ...         ReportValue(label="Sharpe ratio", number=1.42),
        ...         ReportValue.undefined("Sortino", reason="no downside deviations"),
        ...     ),
        ... )
        >>> panel.value_count, panel.absent_count
        (2, 1)
        >>> panel.labels
        ('Sharpe ratio', 'Sortino')
    """

    values: tuple[ReportValue, ...] = ()
    title: str = ""
    caption: str = ""
    source_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a panel with two entries a reader could not tell apart.

        Raises:
            ReportSpecError: If two values share a label, or the metadata cannot
                be canonically serialised.
        """
        labels = [value.label for value in self.values]
        duplicates = sorted({label for label in labels if labels.count(label) > 1})
        if duplicates:
            message = "a metric panel holds two values with the same label"
            raise ReportSpecError(message, context={"labels": duplicates, "title": self.title})
        canonical_payload(dict(self.metadata), field="panel.metadata")

    @property
    def labels(self) -> tuple[str, ...]:
        """Return the value labels, **in display order**."""
        return tuple(value.label for value in self.values)

    @property
    def value_count(self) -> int:
        """Return how many values the panel holds, absences included."""
        return len(self.values)

    @property
    def absent_count(self) -> int:
        """Return how many of them carry no value.

        Returns:
            The count. Surfaced so a renderer can say "8 metrics, 3 unavailable"
            rather than quietly showing five - a panel that hid its gaps would
            look complete and would not be.
        """
        return sum(1 for value in self.values if not value.is_present)

    @property
    def digest(self) -> str:
        """Return the panel's content fingerprint.

        Returns:
            A digest over the title and every value **in order**, so a reordered
            panel is a different panel.
        """
        return content_digest(
            {
                "title": self.title,
                "values": [value.digest for value in self.values],
                "source_ids": list(self.source_ids),
            },
            field="panel",
        )

    def value(self, label: str) -> ReportValue | None:
        """Return one value by label, or ``None``.

        Args:
            label: The value's label.

        Returns:
            The value, or ``None`` when the panel does not carry it. ``None``
            means *this panel says nothing about that metric*, which is different
            again from an ``UNDEFINED`` value, which says the metric was
            attempted.
        """
        for value in self.values:
            if value.label == label:
                return value
        return None

    def to_dict(self) -> dict[str, Any]:
        """Return the panel as a canonical JSON-ready mapping."""
        return stamp(
            {
                "title": self.title,
                "caption": self.caption,
                "values": [value.to_dict() for value in self.values],
                "source_ids": list(self.source_ids),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the panel as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "digest": self.digest,
            "value_count": self.value_count,
            "absent_count": self.absent_count,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MetricPanel:
        """Rebuild a panel from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The panel, values in their recorded order.

        Raises:
            ReportSpecError: If the rebuilt panel is invalid.
        """
        return cls(
            values=tuple(
                ReportValue.from_dict(entry) for entry in field_documents(payload, "values")
            ),
            title=field_str(payload, "title"),
            caption=field_str(payload, "caption"),
            source_ids=field_tuple(payload, "source_ids"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering, gaps counted rather than hidden."""
        return f"{self.title or 'panel'} ({self.value_count} values, {self.absent_count} absent)"
