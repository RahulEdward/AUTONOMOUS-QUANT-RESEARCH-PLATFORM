"""Selection and importance hooks.

Feature *selection* and feature *importance* are modelling decisions, and the
modelling layer is Module 021. What belongs here is the seam they plug into, and
the handful of measures that are properties of the features themselves rather
than of any model fitted on them.

So this module ships two things and deliberately not a third.

**A protocol.** :class:`FeatureSelector` and :class:`ImportanceScorer` are
:class:`typing.Protocol` classes, so a selector written against scikit-learn, or
a firm's own, satisfies them structurally without importing platform code - the
same inversion :mod:`aqrp.ports` makes and for the same reason.

**Model-free selectors.** Variance, missingness, correlation clustering and
mutual-information ranking against a label are computable from the frame alone,
carry no fitting procedure, and are what a practitioner reaches for before any
model exists. They are here because they would otherwise be reinvented, slightly
differently, in every study.

**No wrapper methods.** Recursive elimination, permutation importance and
anything else that needs a fitted model belongs to Module 021, and putting a
half-version here would give the platform two answers to the same question.

**Selection is fitted on training data only.** Every selector takes the frame it
is fitted on and returns a :class:`Selection` - a list of names - which is then
*applied* to any frame. Selecting on the whole sample and then splitting is
look-ahead that no split can undo, and it is the most common way a
cross-validation score becomes fictional. The two-step shape is what makes the
mistake visible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.features.kernels import safe_divide

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from numpy.typing import NDArray

    from aqrp.features.frame import FeatureFrame

__all__ = [
    "FeatureSelector",
    "ImportanceScorer",
    "Selection",
    "combine",
    "correlation_selection",
    "missingness_selection",
    "mutual_information",
    "rank_by_importance",
    "variance_selection",
]

#: Bins used when discretising a continuous column for mutual information.
#: Sixteen: enough resolution to see a nonlinear relationship, few enough that a
#: thousand-row training fold still has sixty observations per bin.
_MI_BINS: Final[int] = 16

#: Correlation above which two columns are treated as the same measurement.
_DEFAULT_CORRELATION: Final[float] = 0.95


@runtime_checkable
class FeatureSelector(Protocol):
    """Chooses which columns a model should see.

    Structural rather than inherited, so a selector from another library
    satisfies it without importing anything from here.
    """

    def fit(self, frame: FeatureFrame) -> Selection:
        """Choose columns from a training frame.

        Args:
            frame: The frame to fit on. **Training data only** - fitting on the
                whole sample and splitting afterwards is look-ahead no split can
                undo.

        Returns:
            The selection.
        """
        ...


@runtime_checkable
class ImportanceScorer(Protocol):
    """Scores how much each column contributes."""

    def score(self, frame: FeatureFrame, target: NDArray[np.float64]) -> dict[str, float]:
        """Score every column against a target.

        Args:
            frame: The frame.
            target: The values being predicted.

        Returns:
            Column name to score, higher meaning more important.
        """
        ...


@dataclass(frozen=True, slots=True)
class Selection:
    """A chosen set of columns, and why each of the others was dropped.

    Attributes:
        kept: The chosen column names, in the frame's own order.
        dropped: Dropped column name to the reason.
        method: What produced the selection.
        scores: The measure each column was judged on, for a report.

    Example:
        >>> selection = Selection(
        ...     kept=("a",), dropped={"b": "variance 0 below 1e-08"}, method="variance"
        ... )
        >>> selection.kept_count, selection.dropped_count
        (1, 1)
        >>> selection.summary()
        'variance: kept 1 of 2 column(s)'
    """

    kept: tuple[str, ...]
    dropped: dict[str, str]
    method: str
    scores: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the selection.

        Raises:
            ValidationError: If a column appears in both the kept and dropped
                sets, which would make "was this selected?" have two answers.
        """
        overlap = set(self.kept) & set(self.dropped)
        if overlap:
            message = "a column is both kept and dropped"
            raise ValidationError(message, context={"columns": sorted(overlap)})

    @property
    def kept_count(self) -> int:
        """Return how many columns were chosen."""
        return len(self.kept)

    @property
    def dropped_count(self) -> int:
        """Return how many columns were rejected."""
        return len(self.dropped)

    def apply(self, frame: FeatureFrame) -> FeatureFrame:
        """Narrow a frame to the chosen columns.

        Args:
            frame: The frame, which need not be the one the selection was fitted
                on - applying a training fold's selection to a test fold is the
                point.

        Returns:
            A new frame holding the chosen columns that are present.

        Raises:
            ValidationError: If the frame holds none of them. Refused rather
                than returning an empty frame: a model fitted on nothing
                produces a number, and the number means nothing.
        """
        present = [name for name in self.kept if name in frame]
        if not present:
            message = "the frame holds none of the selected columns"
            raise ValidationError(
                message, context={"method": self.method, "selected": list(self.kept)[:10]}
            )
        return frame.select(present)

    def summary(self) -> str:
        """Return a one-line human rendering.

        Returns:
            The line a report prints.
        """
        total = self.kept_count + self.dropped_count
        return f"{self.method}: kept {self.kept_count} of {total} column(s)"

    def lines(self) -> list[str]:
        """Return the selection as human-readable lines.

        Returns:
            The summary, then one line per dropped column with its reason.
        """
        return [
            self.summary(),
            *[f"  dropped {name}: {reason}" for name, reason in sorted(self.dropped.items())],
        ]

    def describe(self) -> dict[str, Any]:
        """Return the selection as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "method": self.method,
            "kept": list(self.kept),
            "dropped": dict(sorted(self.dropped.items())),
            "scores": dict(sorted(self.scores.items())),
        }


def variance_selection(frame: FeatureFrame, *, minimum: float = 1e-8) -> Selection:
    """Drop columns that barely vary.

    Args:
        frame: The frame to fit on.
        minimum: The variance below which a column is dropped.

    Returns:
        The selection.

    Raises:
        ValidationError: If the threshold is negative.

    The cheapest useful selector, and the one that catches the commonest
    accident: a window longer than the sample produces a column that is entirely
    warm-up followed by three identical values.

    Example:
        >>> import numpy as np
        >>> from aqrp.features.frame import FeatureFrame, FeatureMetadata
        >>> from aqrp.features.spec import FeatureKind, FeatureSpec
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> frame = (
        ...     FeatureFrame.empty(stamps)
        ...     .with_column(
        ...         np.array([1.0, 2.0]),
        ...         FeatureMetadata.of(FeatureSpec.of("returns.simple"), kind=FeatureKind.RETURN),
        ...     )
        ...     .with_column(
        ...         np.array([5.0, 5.0]),
        ...         FeatureMetadata.of(FeatureSpec.of("price.close"), kind=FeatureKind.PRICE),
        ...     )
        ... )
        >>> selection = variance_selection(frame)
        >>> selection.kept
        ('returns_simple',)
    """
    if minimum < 0:
        message = "a variance threshold must not be negative"
        raise ValidationError(message, context={"minimum": minimum})
    kept: list[str] = []
    dropped: dict[str, str] = {}
    scores: dict[str, float] = {}
    for name, values in frame.columns.items():
        finite = values[np.isfinite(values)]
        variance = float(np.var(finite)) if finite.size > 1 else 0.0
        scores[name] = variance
        if variance >= minimum:
            kept.append(name)
        else:
            dropped[name] = f"variance {variance:.3g} below {minimum:g}"
    return Selection(kept=tuple(kept), dropped=dropped, method="variance", scores=scores)


def missingness_selection(frame: FeatureFrame, *, maximum: float = 0.5) -> Selection:
    """Drop columns that are missing too often after their warm-up.

    Args:
        frame: The frame to fit on.
        maximum: The share of missing values above which a column is dropped.

    Returns:
        The selection.

    Raises:
        ValidationError: If the threshold is outside ``[0, 1]``.

    Measured *after* each column's declared warm-up, because warm-up is missing
    by construction and counting it would drop every long-window feature on a
    short sample.

    Example:
        >>> import numpy as np
        >>> from aqrp.features.frame import FeatureFrame, FeatureMetadata
        >>> from aqrp.features.spec import FeatureKind, FeatureSpec
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> frame = FeatureFrame.empty(stamps).with_column(
        ...     np.array([np.nan, np.nan]),
        ...     FeatureMetadata.of(FeatureSpec.of("returns.simple"), kind=FeatureKind.RETURN),
        ... )
        >>> missingness_selection(frame).kept
        ()
    """
    if not 0.0 <= maximum <= 1.0:
        message = "a missingness threshold must be a fraction"
        raise ValidationError(message, context={"maximum": maximum})
    kept: list[str] = []
    dropped: dict[str, str] = {}
    scores: dict[str, float] = {}
    for name, values in frame.columns.items():
        tail = values[frame.metadata[name].warmup :]
        share = float(np.mean(~np.isfinite(tail))) if tail.size else 1.0
        scores[name] = share
        if share <= maximum:
            kept.append(name)
        else:
            dropped[name] = f"missing {share:.1%} of the sample after warm-up"
    return Selection(kept=tuple(kept), dropped=dropped, method="missingness", scores=scores)


def correlation_selection(
    frame: FeatureFrame, *, threshold: float = _DEFAULT_CORRELATION
) -> Selection:
    """Drop columns nearly identical to one already kept.

    Args:
        frame: The frame to fit on.
        threshold: The absolute correlation above which a column is redundant.

    Returns:
        The selection, keeping the *first* member of each correlated group in
        the frame's own order - which is deterministic, and which puts the
        feature the study asked for first ahead of the one derived from it.

    Raises:
        ValidationError: If the threshold is outside ``(0, 1]``.

    Example:
        >>> import numpy as np
        >>> from aqrp.features.frame import FeatureFrame, FeatureMetadata
        >>> from aqrp.features.spec import FeatureKind, FeatureSpec
        >>> stamps = np.array(["2026-01-01", "2026-01-02", "2026-01-03"], dtype="datetime64[ns]")
        >>> base = np.array([1.0, 2.0, 3.0])
        >>> frame = (
        ...     FeatureFrame.empty(stamps)
        ...     .with_column(
        ...         base,
        ...         FeatureMetadata.of(FeatureSpec.of("returns.simple"), kind=FeatureKind.RETURN),
        ...     )
        ...     .with_column(
        ...         base * 2.0,
        ...         FeatureMetadata.of(FeatureSpec.of("returns.log"), kind=FeatureKind.RETURN),
        ...     )
        ... )
        >>> correlation_selection(frame).kept
        ('returns_simple',)
    """
    if not 0.0 < threshold <= 1.0:
        message = "a correlation threshold must lie in (0, 1]"
        raise ValidationError(message, context={"threshold": threshold})

    names = list(frame.columns)
    usable = frame.finite_rows()
    kept: list[str] = []
    dropped: dict[str, str] = {}
    scores: dict[str, float] = {}
    columns = {name: frame[name][usable] for name in names}

    for name in names:
        candidate = columns[name]
        worst = 0.0
        partner = ""
        for chosen in kept:
            correlation = _pearson(candidate, columns[chosen])
            if abs(correlation) > abs(worst):
                worst, partner = correlation, chosen
        scores[name] = worst
        if abs(worst) >= threshold and partner:
            dropped[name] = f"correlation {worst:+.3f} with {partner}"
        else:
            kept.append(name)
    return Selection(kept=tuple(kept), dropped=dropped, method="correlation", scores=scores)


def _pearson(left: NDArray[np.float64], right: NDArray[np.float64]) -> float:
    """Return the Pearson correlation of two aligned columns.

    Args:
        left: The first column.
        right: The second.

    Returns:
        The correlation, or ``0.0`` where either column is constant - which
        reports "no relationship" rather than ``nan``, so a constant column is
        kept by the correlation selector and dropped by the variance one, where
        it belongs.
    """
    if left.size < 2:  # noqa: PLR2004 - a single point has no correlation
        return 0.0
    centred_left = left - left.mean()
    centred_right = right - right.mean()
    scale = float(
        np.sqrt(np.dot(centred_left, centred_left) * np.dot(centred_right, centred_right))
    )
    if scale <= 0:
        return 0.0
    return float(np.dot(centred_left, centred_right) / scale)


def mutual_information(
    frame: FeatureFrame, target: NDArray[np.float64], *, bins: int = _MI_BINS
) -> dict[str, float]:
    """Score every column by its mutual information with a target.

    Args:
        frame: The frame.
        target: The values being predicted, one per row.
        bins: How many equal-frequency bins each series is discretised into.

    Returns:
        Column name to information in bits, higher meaning more informative.
        Zero for a column with no finite overlap with the target.

    Raises:
        ValidationError: If the target does not match the frame's length, or if
            the bin count is below two.

    A model-free ranking, which is its whole value: it sees a nonlinear
    relationship a correlation misses, and it commits to no model, so a feature
    that ranks highly here is worth trying with *any* model rather than with the
    one that happened to be used for the ranking.

    Equal-frequency bins rather than equal-width: a financial series' histogram
    is dominated by its centre, and equal-width binning puts 95% of the
    observations in two bins and measures nothing.

    Example:
        >>> import numpy as np
        >>> from aqrp.features.frame import FeatureFrame, FeatureMetadata
        >>> from aqrp.features.spec import FeatureKind, FeatureSpec
        >>> stamps = np.arange(np.datetime64("2026-01-01"), np.datetime64("2026-03-01")).astype(
        ...     "datetime64[ns]"
        ... )
        >>> signal = np.linspace(0.0, 1.0, len(stamps))
        >>> frame = FeatureFrame.empty(stamps).with_column(
        ...     signal,
        ...     FeatureMetadata.of(FeatureSpec.of("returns.simple"), kind=FeatureKind.RETURN),
        ... )
        >>> mutual_information(frame, signal, bins=4)["returns_simple"] > 1.9
        True
    """
    if target.shape[0] != len(frame):
        message = "the target must have one value per row"
        raise ValidationError(message, context={"rows": len(frame), "target": int(target.shape[0])})
    if bins < 2:  # noqa: PLR2004 - one bin carries no information
        message = "mutual information needs at least two bins"
        raise ValidationError(message, context={"bins": bins})

    scores: dict[str, float] = {}
    for name, values in frame.columns.items():
        usable = np.isfinite(values) & np.isfinite(target)
        if int(np.count_nonzero(usable)) < bins:
            scores[name] = 0.0
            continue
        scores[name] = _mutual_information(values[usable], target[usable], bins)
    return scores


def _mutual_information(left: NDArray[np.float64], right: NDArray[np.float64], bins: int) -> float:
    """Return the mutual information of two columns, in bits.

    Args:
        left: The first column.
        right: The second.
        bins: How many equal-frequency bins each is discretised into.

    Returns:
        The information.
    """
    joint = np.histogram2d(_quantise(left, bins), _quantise(right, bins), bins=bins)[0]
    total = joint.sum()
    if total <= 0:
        return 0.0
    probabilities = joint / total
    marginal_left = probabilities.sum(axis=1, keepdims=True)
    marginal_right = probabilities.sum(axis=0, keepdims=True)
    expected = marginal_left * marginal_right
    ratio = safe_divide(probabilities, expected)
    with np.errstate(divide="ignore", invalid="ignore"):
        terms = np.where(probabilities > 0, probabilities * np.log2(ratio), 0.0)
    return float(max(np.nansum(terms), 0.0))


def _quantise(values: NDArray[np.float64], bins: int) -> NDArray[np.float64]:
    """Map a column onto equal-frequency bin indices.

    Args:
        values: The column.
        bins: How many bins.

    Returns:
        One bin index per value, as floats so ``histogram2d`` can consume them.
    """
    edges = np.quantile(values, np.linspace(0.0, 1.0, bins + 1))
    return np.clip(np.searchsorted(edges[1:-1], values, side="right"), 0, bins - 1).astype(
        np.float64
    )


def rank_by_importance(
    scores: Mapping[str, float], *, keep: int = 0, minimum: float = 0.0
) -> Selection:
    """Turn a score mapping into a selection.

    Args:
        scores: Column name to score, from any :class:`ImportanceScorer` - this
            module's :func:`mutual_information`, or a fitted model's own.
        keep: How many of the highest-scoring columns to keep; ``0`` keeps every
            column above ``minimum``.
        minimum: The score below which a column is dropped.

    Returns:
        The selection, with ties broken by name so that two runs over the same
        scores produce the same set.

    Raises:
        ValidationError: If ``keep`` is negative.

    The hook Module 021 plugs into: a fitted model produces a mapping and this
    turns it into something that can be applied to another fold, without this
    package knowing anything about the model.

    Example:
        >>> selection = rank_by_importance({"a": 0.9, "b": 0.1, "c": 0.5}, keep=2)
        >>> selection.kept
        ('a', 'c')
    """
    if keep < 0:
        message = "the number of features to keep must not be negative"
        raise ValidationError(message, context={"keep": keep})
    ranked = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
    above = [(name, score) for name, score in ranked if score >= minimum]
    chosen = above[:keep] if keep else above
    kept = {name for name, _ in chosen}
    dropped = {
        name: (
            f"score {score:.4g} below {minimum:g}"
            if score < minimum
            else f"score {score:.4g} outside the top {keep}"
        )
        for name, score in ranked
        if name not in kept
    }
    return Selection(
        kept=tuple(name for name, _ in chosen),
        dropped=dropped,
        method="importance",
        scores=dict(scores),
    )


def combine(frame: FeatureFrame, selections: Iterable[Selection]) -> Selection:
    """Apply several selections in sequence.

    Args:
        frame: The frame the first selection was fitted on.
        selections: The selections, in order.

    Returns:
        One selection keeping the intersection, with each column's *first*
        rejection reason - which is the one that matters, because a column
        dropped for having no variance was never going to survive the
        correlation filter either.

    Example:
        >>> import numpy as np
        >>> from aqrp.features.frame import FeatureFrame, FeatureMetadata
        >>> from aqrp.features.spec import FeatureKind, FeatureSpec
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> frame = FeatureFrame.empty(stamps).with_column(
        ...     np.array([1.0, 2.0]),
        ...     FeatureMetadata.of(FeatureSpec.of("returns.simple"), kind=FeatureKind.RETURN),
        ... )
        >>> combine(frame, [variance_selection(frame)]).kept
        ('returns_simple',)
    """
    kept = list(frame.columns)
    dropped: dict[str, str] = {}
    methods: list[str] = []
    for selection in selections:
        methods.append(selection.method)
        for name, reason in selection.dropped.items():
            dropped.setdefault(name, f"{selection.method}: {reason}")
        kept = [name for name in kept if name in set(selection.kept)]
    return Selection(
        kept=tuple(kept),
        dropped={name: reason for name, reason in dropped.items() if name not in set(kept)},
        method=" + ".join(methods) or "none",
    )
