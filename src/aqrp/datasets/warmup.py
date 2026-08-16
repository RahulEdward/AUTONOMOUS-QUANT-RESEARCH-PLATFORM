"""Warm-up accounting: where a dataset actually becomes usable.

A research dataset has three starts and two ends, and conflating any of them
produces a study that silently measured a different period from the one it
reported.

* **Raw start** - the first instant the source supplied a bar.
* **Dependency start** - the first instant every declared feature and indicator
  has a full window behind it. A 20-bar z-score of a 14-bar average is not
  meaningful for 33 bars, not 20, and Module 011 composes that figure along the
  whole chain rather than taking the longest single window.
* **Effective research start** - where a model may be fitted: the dependency
  start, plus anything the alignment or the missing-data policy removed from the
  front.

And at the other end:

* **Raw end** - the last instant the source supplied a bar.
* **Effective research end** - the last instant every *label* is computable. A
  five-bar forward return cannot be known for the final five bars, so a dataset
  with labels is shorter at the tail than its bars are, and a study that fitted
  on those rows fitted on ``nan``.

:class:`WarmupAccount` records all five, per column and in aggregate, whatever
the :class:`~aqrp.datasets.enums.WarmupPolicy` does to the frame. That is the
point: the policy decides which rows *survive*, and the account decides what a
reader is told. A dataset that trimmed its warm-up without recording how many
rows it removed is a dataset whose coverage cannot be compared with anything.

**The account is derived, never asserted.** Every per-column figure comes from
the producing layer - Module 011's composed warm-up for a feature, Module 012's
parameter-derived warm-up for an indicator, and the declared horizon for a label
- and the aggregate is the maximum over them, because a row is usable only when
all of its columns are.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from aqrp.datasets.enums import WarmupPolicy

__all__ = ["WarmupAccount"]


@dataclass(frozen=True, slots=True, kw_only=True)
class WarmupAccount:
    """Where a dataset's data begins, where it becomes usable, and where it ends.

    Attributes:
        policy: What the dataset did with the warm-up rows.
        rows: How many rows the aligned panel held before any trimming.
        dependency_warmup: The composed warm-up over every feature and
            indicator, in rows.
        label_horizon: How many tail rows no label can fill.
        trimmed_rows: How many leading rows the policy actually removed.
        raw_start: The first instant the source supplied.
        raw_end: The last instant the source supplied.
        effective_start: The first instant every declared column is valid.
        effective_end: The last instant every declared column is valid,
            including the labels.
        per_column: Each column's own warm-up, so a single long-windowed feature
            that is costing the study four years of sample can be found rather
            than guessed at.

    Example:
        >>> from aqrp.datasets.enums import WarmupPolicy
        >>> account = WarmupAccount(
        ...     policy=WarmupPolicy.MARK,
        ...     rows=1000,
        ...     dependency_warmup=33,
        ...     label_horizon=5,
        ...     per_column={"atr": 14, "zscore": 33, "fwd": 0},
        ... )
        >>> account.effective_start_row, account.effective_stop_row
        (33, 995)
        >>> account.usable_rows
        962
        >>> account.is_usable
        True
    """

    policy: WarmupPolicy
    rows: int
    dependency_warmup: int = 0
    label_horizon: int = 0
    trimmed_rows: int = 0
    raw_start: datetime | None = None
    raw_end: datetime | None = None
    effective_start: datetime | None = None
    effective_end: datetime | None = None
    per_column: dict[str, int] = field(default_factory=dict)

    @property
    def effective_start_row(self) -> int:
        """Return the first row on which every declared column is valid.

        Returns:
            The dependency warm-up, reduced by whatever the policy already
            trimmed. A dataset that trimmed its warm-up has an effective start
            of row zero, and the rows it removed are still recorded in
            :attr:`trimmed_rows` - so "usable from the first row" and "there was
            never any warm-up" stay distinguishable.
        """
        return max(self.dependency_warmup - self.trimmed_rows, 0)

    @property
    def effective_stop_row(self) -> int:
        """Return the exclusive last row on which every declared column is valid.

        Returns:
            The row count less the label horizon. Equal to the row count for a
            dataset with no labels, which is why a backtest dataset is usable to
            its final bar and a supervised one is not.
        """
        return max(self.rows - self.label_horizon, 0)

    @property
    def usable_rows(self) -> int:
        """Return how many rows a model may be fitted on."""
        return max(self.effective_stop_row - self.effective_start_row, 0)

    @property
    def is_usable(self) -> bool:
        """Return whether any row survives the warm-up and the horizon.

        Returns:
            ``False`` when the sample is shorter than the composed warm-up plus
            the label horizon - which is the commonest way a feature-engineering
            configuration fails, and one that produces a frame of ``nan`` rather
            than an error unless something asks this question.
        """
        return self.usable_rows > 0

    @property
    def usable_fraction(self) -> float:
        """Return the share of the rows a model may be fitted on."""
        return self.usable_rows / self.rows if self.rows else 0.0

    def widest_columns(self, limit: int = 5) -> tuple[tuple[str, int], ...]:
        """Return the columns costing the most warm-up.

        Args:
            limit: How many to return.

        Returns:
            ``(column, warmup)`` pairs, longest first, then by name so the
            ordering is deterministic when several columns tie. The answer to
            "which feature is eating my sample?", which is otherwise a manual
            scan of two hundred entries.
        """
        ranked = sorted(self.per_column.items(), key=lambda pair: (-pair[1], pair[0]))
        return tuple(ranked[:limit])

    def fingerprint(self) -> str:
        """Return a content digest of the account.

        Returns:
            A hex digest over every figure. Part of the manifest, because two
            datasets over one period whose warm-ups differ are two different
            samples wearing the same date range.
        """
        return hash_value(self.describe())

    def describe(self) -> dict[str, Any]:
        """Return the account as a JSON-ready mapping.

        Returns:
            Every figure, with the per-column mapping sorted.
        """
        return {
            "policy": self.policy.value,
            "rows": self.rows,
            "dependency_warmup": self.dependency_warmup,
            "label_horizon": self.label_horizon,
            "trimmed_rows": self.trimmed_rows,
            "effective_start_row": self.effective_start_row,
            "effective_stop_row": self.effective_stop_row,
            "usable_rows": self.usable_rows,
            "usable_fraction": self.usable_fraction,
            "raw_start": self.raw_start.isoformat() if self.raw_start else None,
            "raw_end": self.raw_end.isoformat() if self.raw_end else None,
            "effective_start": (self.effective_start.isoformat() if self.effective_start else None),
            "effective_end": self.effective_end.isoformat() if self.effective_end else None,
            "per_column": dict(sorted(self.per_column.items())),
        }

    def lines(self) -> list[str]:
        """Return the account as human-readable lines.

        Returns:
            A summary line, the span lines, and the columns costing the most.
        """
        span = (
            f"  raw {self.raw_start.date()} .. {self.raw_end.date()}"
            if self.raw_start and self.raw_end
            else "  raw span: unknown"
        )
        effective = (
            f"  usable {self.effective_start.date()} .. {self.effective_end.date()}"
            if self.effective_start and self.effective_end
            else "  usable span: none"
        )
        widest = [
            f"  widest warm-up: {name} ({warmup} bar(s))"
            for name, warmup in self.widest_columns(3)
            if warmup
        ]
        return [
            (
                f"warm-up {self.policy.value}: {self.usable_rows}/{self.rows} row(s) usable "
                f"({self.usable_fraction * 100:.1f}%), dependency {self.dependency_warmup}, "
                f"label horizon {self.label_horizon}"
            ),
            span,
            effective,
            *widest,
        ]

    @classmethod
    def of(
        cls,
        *,
        policy: WarmupPolicy,
        rows: int,
        per_column: Mapping[str, int],
        label_horizon: int,
        trimmed_rows: int = 0,
        raw_span: tuple[datetime | None, datetime | None] = (None, None),
    ) -> WarmupAccount:
        """Build an account from the per-column figures.

        Args:
            policy: What the dataset did with the warm-up rows.
            rows: How many rows the panel holds.
            per_column: Each column's own warm-up.
            label_horizon: How many tail rows no label can fill.
            trimmed_rows: How many leading rows the policy removed.
            raw_span: The first and last instants the source supplied, before
                any trimming. One argument rather than two because the pair is
                always known together and a caller with only one half of it has
                a bug rather than a partial answer.

        Returns:
            The account, with the aggregate warm-up composed as the maximum over
            the columns - because a row is usable only when all of them are, and
            a mean or a median would hand a model rows computed from fewer
            observations than the rest. The *effective* span is left unset: it
            depends on the row positions this call computes, so the builder fills
            it in once those are known.
        """
        return cls(
            policy=policy,
            rows=rows,
            dependency_warmup=max(per_column.values(), default=0),
            label_horizon=label_horizon,
            trimmed_rows=trimmed_rows,
            raw_start=raw_span[0],
            raw_end=raw_span[1],
            per_column=dict(per_column),
        )
