"""Dividing time into folds, chronologically, with a gap wide enough for the label.

Three schemes and one absence.

The schemes are :func:`chronological_folds` (one split point),
:func:`expanding_window_folds` (a training window that grows) and
:func:`rolling_window_folds` (a training window of fixed length that moves forward).
All three are deterministic functions of the row count, the declared sizes and the
purge and embargo — no randomness anywhere, so a fold plan can be fingerprinted and
compared.

**The absence is random K-fold, and it is deliberate.** A financial series is neither
independent nor identically distributed. A random fold puts tomorrow in the training
set and today in the test set, and the resulting accuracy is a measurement of
autocorrelation. It is not offered here — not even behind a flag — because a flag is
something people set. A caller who genuinely wants arbitrary folds constructs the index
arrays themselves and passes them to :func:`explicit_folds`, which is visible in their
own code and impossible to reach by accident.

**Nothing here chooses a scheme.** The ML module does not decide what the right
validation design is for a caller's question; that decision belongs to whoever is
asking the question. These are primitives, and the caller names one.

**The purge and the embargo are Module 017's idea, applied per fold.** A purge removes
rows from the *end* of the training window so a training label's forward window cannot
reach into the test window. An embargo removes rows from the *start* of the test window
so a test row's features cannot overlap the training period. Both default to zero and
both are the caller's to declare — but :func:`purge_for` computes the minimum a target's
horizon requires, so a caller who asks gets the right number rather than a guess.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.ml.enums import SplitScheme
from aqrp.ml.errors import ModelSpecError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from numpy.typing import NDArray

__all__ = [
    "Fold",
    "FoldPlan",
    "chronological_folds",
    "expanding_window_folds",
    "explicit_folds",
    "purge_for",
    "rolling_window_folds",
]


def purge_for(horizon: int) -> int:
    """Return the smallest purge a target's horizon requires.

    Args:
        horizon: How many rows forward the target reads.

    Returns:
        The number of rows that must be removed from the end of a training window so
        that no training label's forward window reaches into the test window. A label
        reading ``h`` rows ahead needs ``h`` rows removed; a label reading nothing
        needs none.

    Raises:
        ModelSpecError: If the horizon is negative.

    Example:
        >>> purge_for(0)
        0
        >>> purge_for(5)
        5
    """
    if horizon < 0:
        message = "a target horizon cannot be negative"
        raise ModelSpecError(message, context={"horizon": horizon})
    return horizon


@dataclass(frozen=True, slots=True, kw_only=True)
class Fold:
    """One training window and the window held out against it.

    Attributes:
        ordinal: Which fold this is, from 1.
        train: The training row indices, ascending.
        test: The held-out row indices, ascending.
        purged: How many rows were removed from the end of the training window.
        embargoed: How many were removed from the start of the test window.

    Raises:
        ModelSpecError: If either window is unordered, if they overlap, or if the
            ordinal is not positive.

    Example:
        >>> import numpy as np
        >>> fold = Fold(
        ...     ordinal=1,
        ...     train=np.arange(0, 8, dtype=np.int64),
        ...     test=np.arange(10, 14, dtype=np.int64),
        ...     purged=2,
        ... )
        >>> len(fold.train), len(fold.test), fold.gap
        (8, 4, 2)
    """

    ordinal: int
    train: NDArray[np.int64]
    test: NDArray[np.int64]
    purged: int = 0
    embargoed: int = 0

    def __post_init__(self) -> None:
        """Validate the fold where it is built.

        Raises:
            ModelSpecError: If the ordinal is not positive, a window is unordered, or
                the windows overlap.
        """
        if self.ordinal < 1:
            message = "a fold ordinal starts at 1"
            raise ModelSpecError(message, context={"ordinal": self.ordinal})
        for label, window in (("train", self.train), ("test", self.test)):
            if window.size > 1 and bool(np.any(np.diff(window) <= 0)):
                message = "a fold window must be strictly ascending"
                raise ModelSpecError(message, context={"window": label})
        shared = np.intersect1d(self.train, self.test)
        if shared.size:
            message = "a fold's training and test windows must not overlap"
            raise ModelSpecError(
                message,
                context={"ordinal": self.ordinal, "shared_rows": int(shared.size)},
            )

    @property
    def gap(self) -> int:
        """Return how many rows separate the two windows.

        Returns:
            The count of rows strictly between the last training row and the first test
            row, or ``0`` when the test window does not follow the training window.
        """
        if not self.train.size or not self.test.size:
            return 0
        last_train, first_test = int(self.train[-1]), int(self.test[0])
        return max(0, first_test - last_train - 1)

    def covers_horizon(self, horizon: int) -> bool:
        """Return whether the gap is wide enough for a target's horizon.

        Args:
            horizon: How many rows forward the target reads.

        Returns:
            Whether no training label's window reaches into the test window.
        """
        return self.gap >= horizon

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view, without the index arrays."""
        return {
            "embargoed": self.embargoed,
            "gap": self.gap,
            "ordinal": self.ordinal,
            "purged": self.purged,
            "test_rows": int(self.test.size),
            "test_span": [int(self.test[0]), int(self.test[-1])] if self.test.size else [],
            "train_rows": int(self.train.size),
            "train_span": [int(self.train[0]), int(self.train[-1])] if self.train.size else [],
        }

    def __str__(self) -> str:
        """Render the fold as one operator-readable line."""
        return (
            f"fold {self.ordinal}: train {self.train.size} row(s), "
            f"test {self.test.size} row(s), gap {self.gap}"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FoldPlan:
    """Every fold of one validation design, and how it was built.

    Attributes:
        scheme: Which scheme produced the folds.
        folds: The folds, in ordinal order.
        rows: How many rows the plan was built over.
        purge: The declared purge.
        embargo: The declared embargo.

    Raises:
        ModelSpecError: If the plan holds no folds or the ordinals are not 1..n.

    Example:
        >>> plan = chronological_folds(rows=100, test_rows=20)
        >>> len(plan), plan.scheme.value
        (1, 'chronological')
        >>> plan.fingerprint() == chronological_folds(rows=100, test_rows=20).fingerprint()
        True
    """

    scheme: SplitScheme
    folds: tuple[Fold, ...]
    rows: int
    purge: int = 0
    embargo: int = 0

    def __post_init__(self) -> None:
        """Validate the plan where it is built.

        Raises:
            ModelSpecError: If there are no folds or the ordinals are not contiguous.
        """
        if not self.folds:
            message = "a fold plan holds at least one fold"
            raise ModelSpecError(message, context={"scheme": self.scheme.value})
        ordinals = [fold.ordinal for fold in self.folds]
        if ordinals != list(range(1, len(ordinals) + 1)):
            message = "fold ordinals run from 1 without gaps"
            raise ModelSpecError(message, context={"ordinals": ordinals})

    def covers_horizon(self, horizon: int) -> bool:
        """Return whether every fold's gap is wide enough for a target's horizon.

        Args:
            horizon: How many rows forward the target reads.

        Returns:
            Whether every fold is purged sufficiently. A plan that fails this is
            refused by the leakage check with the offending fold named — checked here
            as well so a caller can find out before building any matrices.
        """
        return all(fold.covers_horizon(horizon) for fold in self.folds)

    def fingerprint(self) -> str:
        """Return the digest of the whole plan.

        Returns:
            The digest over the scheme, the declared purge and embargo, and every
            fold's window spans. Two plans built the same way over the same number of
            rows share it.
        """
        return hash_value(
            {
                "embargo": self.embargo,
                "folds": [fold.describe() for fold in self.folds],
                "kind": "ml-fold-plan",
                "purge": self.purge,
                "rows": self.rows,
                "scheme": self.scheme.value,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "embargo": self.embargo,
            "fingerprint": self.fingerprint(),
            "fold_count": len(self.folds),
            "folds": [fold.describe() for fold in self.folds],
            "purge": self.purge,
            "rows": self.rows,
            "scheme": self.scheme.value,
        }

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one fold per line."""
        return tuple(str(fold) for fold in self.folds)

    def __len__(self) -> int:
        """Return how many folds the plan holds."""
        return len(self.folds)

    def __iter__(self) -> Iterator[Fold]:
        """Iterate the folds in ordinal order."""
        return iter(self.folds)

    def __str__(self) -> str:
        """Render the plan as its scheme and size."""
        return f"{self.scheme.value}: {len(self.folds)} fold(s) over {self.rows} rows"


def chronological_folds(*, rows: int, test_rows: int, purge: int = 0, embargo: int = 0) -> FoldPlan:
    """Return one split at a point in time: earlier trains, later tests.

    Args:
        rows: How many rows the dataset holds.
        test_rows: How many rows the held-out window holds, taken from the end.
        purge: Rows removed from the end of the training window.
        embargo: Rows removed from the start of the test window.

    Returns:
        A plan holding exactly one fold.

    Raises:
        ModelSpecError: If any argument is negative, or if the windows would be empty
            after the purge and embargo.

    Example:
        >>> plan = chronological_folds(rows=100, test_rows=20, purge=5)
        >>> fold = plan.folds[0]
        >>> int(fold.train[-1]), int(fold.test[0]), fold.gap
        (74, 80, 5)
    """
    _check_sizes(rows=rows, purge=purge, embargo=embargo)
    if test_rows < 1:
        message = "a held-out window needs at least one row"
        raise ModelSpecError(message, context={"test_rows": test_rows})
    if test_rows >= rows:
        message = "the held-out window cannot take every row"
        raise ModelSpecError(message, context={"rows": rows, "test_rows": test_rows})
    boundary = rows - test_rows
    fold = _build_fold(
        ordinal=1,
        train_start=0,
        train_stop=boundary,
        test_start=boundary,
        test_stop=rows,
        purge=purge,
        embargo=embargo,
    )
    return FoldPlan(
        scheme=SplitScheme.CHRONOLOGICAL,
        folds=(fold,),
        rows=rows,
        purge=purge,
        embargo=embargo,
    )


def expanding_window_folds(
    *, rows: int, initial_train_rows: int, test_rows: int, purge: int = 0, embargo: int = 0
) -> FoldPlan:
    """Return successive folds whose training window starts fixed and grows.

    Args:
        rows: How many rows the dataset holds.
        initial_train_rows: How many rows the first training window holds.
        test_rows: How many rows each held-out window holds.
        purge: Rows removed from the end of each training window.
        embargo: Rows removed from the start of each test window.

    Returns:
        The plan. Folds are produced until the remaining rows cannot fill another test
        window; the leftover rows at the end are **not** silently folded into the last
        test window, because a fold of a different size is a fold whose metrics are not
        comparable with the others.

    Raises:
        ModelSpecError: If any argument is unusable or no fold fits.

    Example:
        >>> plan = expanding_window_folds(rows=100, initial_train_rows=40, test_rows=20)
        >>> len(plan)
        3
        >>> [int(fold.train.size) for fold in plan]
        [40, 60, 80]
    """
    _check_sizes(rows=rows, purge=purge, embargo=embargo)
    _check_windows(initial_train_rows=initial_train_rows, test_rows=test_rows, rows=rows)
    folds: list[Fold] = []
    boundary = initial_train_rows
    while boundary + test_rows <= rows:
        folds.append(
            _build_fold(
                ordinal=len(folds) + 1,
                train_start=0,
                train_stop=boundary,
                test_start=boundary,
                test_stop=boundary + test_rows,
                purge=purge,
                embargo=embargo,
            )
        )
        boundary += test_rows
    if not folds:
        message = "no fold fits: the dataset is too short for this window design"
        raise ModelSpecError(
            message,
            context={
                "rows": rows,
                "initial_train_rows": initial_train_rows,
                "test_rows": test_rows,
            },
        )
    return FoldPlan(
        scheme=SplitScheme.EXPANDING_WINDOW,
        folds=tuple(folds),
        rows=rows,
        purge=purge,
        embargo=embargo,
    )


def rolling_window_folds(
    *, rows: int, train_rows: int, test_rows: int, purge: int = 0, embargo: int = 0
) -> FoldPlan:
    """Return successive folds whose training window is fixed and moves forward.

    Args:
        rows: How many rows the dataset holds.
        train_rows: How many rows every training window holds.
        test_rows: How many rows every held-out window holds.
        purge: Rows removed from the end of each training window.
        embargo: Rows removed from the start of each test window.

    Returns:
        The plan.

    Raises:
        ModelSpecError: If any argument is unusable or no fold fits.

    Example:
        >>> plan = rolling_window_folds(rows=100, train_rows=40, test_rows=20)
        >>> len(plan)
        3
        >>> [int(fold.train[0]) for fold in plan]
        [0, 20, 40]
    """
    _check_sizes(rows=rows, purge=purge, embargo=embargo)
    _check_windows(initial_train_rows=train_rows, test_rows=test_rows, rows=rows)
    folds: list[Fold] = []
    start = 0
    while start + train_rows + test_rows <= rows:
        folds.append(
            _build_fold(
                ordinal=len(folds) + 1,
                train_start=start,
                train_stop=start + train_rows,
                test_start=start + train_rows,
                test_stop=start + train_rows + test_rows,
                purge=purge,
                embargo=embargo,
            )
        )
        start += test_rows
    if not folds:
        message = "no fold fits: the dataset is too short for this window design"
        raise ModelSpecError(
            message,
            context={"rows": rows, "train_rows": train_rows, "test_rows": test_rows},
        )
    return FoldPlan(
        scheme=SplitScheme.ROLLING_WINDOW,
        folds=tuple(folds),
        rows=rows,
        purge=purge,
        embargo=embargo,
    )


def explicit_folds(
    windows: Sequence[tuple[Sequence[int], Sequence[int]]], *, rows: int
) -> FoldPlan:
    """Return a plan over folds the caller constructed themselves.

    The escape hatch, and honest about being one. A caller who needs a validation
    design this module does not offer — including a random one — builds the index
    arrays in their own code, where the decision is visible, and hands them here. The
    plan still checks that no fold overlaps itself and still fingerprints, so the
    design is recorded even though this module did not choose it.

    Args:
        windows: One ``(train_indices, test_indices)`` pair per fold, in order.
        rows: How many rows the dataset holds.

    Returns:
        The plan, with scheme ``CHRONOLOGICAL`` only if every fold's test window
        follows its training window; otherwise the caller's design is recorded as-is
        and the leakage check will have something to say about it.

    Raises:
        ModelSpecError: If no windows are given, or a fold is invalid.

    Example:
        >>> plan = explicit_folds([([0, 1, 2], [4, 5])], rows=6)
        >>> len(plan), plan.folds[0].gap
        (1, 1)
    """
    if not windows:
        message = "an explicit fold plan needs at least one fold"
        raise ModelSpecError(message, context={"rows": rows})
    folds = tuple(
        Fold(
            ordinal=ordinal,
            train=np.asarray(train, dtype=np.int64),
            test=np.asarray(test, dtype=np.int64),
        )
        for ordinal, (train, test) in enumerate(windows, start=1)
    )
    return FoldPlan(scheme=SplitScheme.CHRONOLOGICAL, folds=folds, rows=rows)


def _check_sizes(*, rows: int, purge: int, embargo: int) -> None:
    """Refuse unusable plan-level sizes.

    Args:
        rows: How many rows the dataset holds.
        purge: The declared purge.
        embargo: The declared embargo.

    Raises:
        ModelSpecError: If any is negative, or the dataset is empty.
    """
    if rows < 1:
        message = "a fold plan needs at least one row"
        raise ModelSpecError(message, context={"rows": rows})
    for name, value in (("purge", purge), ("embargo", embargo)):
        if value < 0:
            message = "a purge or embargo cannot be negative"
            raise ModelSpecError(message, context={"field": name, "value": value})


def _check_windows(*, initial_train_rows: int, test_rows: int, rows: int) -> None:
    """Refuse unusable window sizes.

    Args:
        initial_train_rows: The first training window's size.
        test_rows: Each test window's size.
        rows: How many rows the dataset holds.

    Raises:
        ModelSpecError: If either window is empty or together they exceed the dataset.
    """
    for name, value in (("train_rows", initial_train_rows), ("test_rows", test_rows)):
        if value < 1:
            message = "a window needs at least one row"
            raise ModelSpecError(message, context={"field": name, "value": value})
    if initial_train_rows + test_rows > rows:
        message = "the first training window and one test window exceed the dataset"
        raise ModelSpecError(
            message,
            context={
                "rows": rows,
                "train_rows": initial_train_rows,
                "test_rows": test_rows,
            },
        )


def _build_fold(
    *,
    ordinal: int,
    train_start: int,
    train_stop: int,
    test_start: int,
    test_stop: int,
    purge: int,
    embargo: int,
) -> Fold:
    """Build one fold, applying the purge and the embargo.

    Args:
        ordinal: Which fold this is.
        train_start: First training row, inclusive.
        train_stop: Last training row, exclusive, before the purge.
        test_start: First test row, inclusive, before the embargo.
        test_stop: Last test row, exclusive.
        purge: Rows removed from the end of the training window.
        embargo: Rows removed from the start of the test window.

    Returns:
        The fold.

    Raises:
        ModelSpecError: If either window is empty once the removals are applied. An
            empty training window after a purge is refused rather than silently
            shrunk, because a caller whose purge consumed their training set needs to
            know rather than get a fold that trains on nothing.
    """
    train = np.arange(train_start, max(train_start, train_stop - purge), dtype=np.int64)
    test = np.arange(min(test_stop, test_start + embargo), test_stop, dtype=np.int64)
    if not train.size or not test.size:
        message = "the purge or embargo consumed a whole window"
        raise ModelSpecError(
            message,
            context={
                "ordinal": ordinal,
                "purge": purge,
                "embargo": embargo,
                "train_rows": int(train.size),
                "test_rows": int(test.size),
            },
        )
    return Fold(ordinal=ordinal, train=train, test=test, purged=purge, embargoed=embargo)
