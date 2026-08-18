"""The return series, derived once from an equity curve under a stated policy.

Almost every metric in this package reads returns rather than equity, and the
derivation is where the two policies that a report must state are actually
applied: what happens to a non-finite observation, and what happens when equity
reaches zero.

**A non-finite observation is not dropped by default.** Under
:attr:`~aqrp.statistics.enums.NonFinitePolicy.UNDEFINED` a single ``nan`` makes
every return-derived metric undefined, and a warning says how many observations
were bad. That is deliberately inconvenient: a mean computed after quietly
discarding the interesting observations is a mean of the boring ones, and the
report reads exactly as though nothing had happened. ``EXCLUDE`` is available and
records what it removed.

**A return needs a positive prior equity.** ``(e1 - e0) / e0`` has no meaning when
``e0`` is zero or negative. Under :attr:`~aqrp.statistics.enums.EquityPolicy.TRUNCATE`
the series ends at the last observation with positive equity and a warning records
where; under ``UNDEFINED`` nothing return-derived is reported at all. Neither
substitutes a zero, because an account that reached zero did not earn nothing - it
stopped existing.

**Log returns require both endpoints positive.** They are derived from the same
usable window and are the empty array whenever the simple returns are.

**Order is preserved throughout.** Nothing here sorts, shuffles, resamples or
looks beyond the window it was given. The ``i``-th return is the move from
observation ``i`` to observation ``i + 1``, and it is computed from those two
observations and from nothing later.

Complexity. :func:`derive` is ``O(n)``: one scan for finiteness, one for the first
non-positive equity, and one vectorised division.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.statistics.enums import EquityPolicy, NonFinitePolicy
from aqrp.statistics.errors import SourceUnusableError

if TYPE_CHECKING:
    from numpy.typing import NDArray

__all__ = ["ReturnSeries", "derive"]

#: A return needs two observations. A curve with one has no return, not a zero one.
_MINIMUM_FOR_RETURNS = 2


@dataclass(frozen=True, slots=True, kw_only=True)
class ReturnSeries:
    """The returns a curve supports, and an account of what it could not.

    Attributes:
        simple: Per-observation simple returns over the usable window.
        logarithmic: Per-observation log returns over the same window, empty when
            an endpoint was not positive.
        usable_observations: How many equity observations the window covered.
        truncated_at: The observation the window stopped at, or ``-1`` when the
            whole curve was usable.
        reason: Why the series is empty or short, when it is. Empty otherwise.
        warnings: What the derivation had to note.

    Example:
        >>> import numpy as np
        >>> series = derive(np.array([100.0, 110.0, 99.0]))
        >>> series.simple.round(6).tolist()
        [0.1, -0.1]
        >>> series.is_usable
        True
        >>> derive(np.array([100.0])).is_usable
        False
    """

    simple: NDArray[np.float64]
    logarithmic: NDArray[np.float64]
    usable_observations: int = 0
    truncated_at: int = -1
    reason: str = ""
    warnings: tuple[str, ...] = ()

    def __len__(self) -> int:
        """Return how many returns the series holds."""
        return int(self.simple.shape[0])

    @property
    def is_usable(self) -> bool:
        """Return whether the series holds at least one return."""
        return len(self) > 0

    @property
    def is_truncated(self) -> bool:
        """Return whether the window stopped before the curve ended."""
        return self.truncated_at >= 0

    @property
    def has_logarithmic(self) -> bool:
        """Return whether log returns could be derived over the whole window."""
        return int(self.logarithmic.shape[0]) == len(self) and len(self) > 0

    def describe(self) -> dict[str, Any]:
        """Return a JSON-ready account of the derivation.

        Returns:
            The counts, the truncation point and every warning - never the values,
            which belong to the metrics computed from them.
        """
        return {
            "returns": len(self),
            "usable_observations": self.usable_observations,
            "truncated_at": self.truncated_at,
            "has_logarithmic": self.has_logarithmic,
            "reason": self.reason,
            "warnings": list(self.warnings),
        }


def derive(
    equity: NDArray[np.float64],
    *,
    non_finite: NonFinitePolicy = NonFinitePolicy.UNDEFINED,
    equity_policy: EquityPolicy = EquityPolicy.TRUNCATE,
) -> ReturnSeries:
    """Return the return series an equity curve supports.

    Args:
        equity: The curve, in chronological order.
        non_finite: What to do about a ``nan`` or an infinity.
        equity_policy: What to do when equity reaches zero or goes negative.

    Returns:
        The series. Empty with a reason rather than raising, so that a result over
        an unusable curve is a report saying why rather than an exception a caller
        has to catch to learn anything.

    Raises:
        SourceUnusableError: Only under
            :attr:`~aqrp.statistics.enums.NonFinitePolicy.RAISE`, for a caller who
            would rather fail than measure a curve with holes in it.

    Example:
        >>> import numpy as np
        >>> derive(np.array([100.0, 50.0, 0.0, 10.0])).truncated_at
        2
        >>> derive(np.array([100.0, float("nan")])).reason
        'the equity curve holds 1 non-finite observation(s)'
    """
    count = int(equity.shape[0])
    if count < _MINIMUM_FOR_RETURNS:
        return _empty(f"the equity curve holds {count} observation(s); a return needs two")

    working, warnings, refusal = _apply_non_finite(equity, non_finite)
    if refusal:
        return _empty(refusal)

    window, truncated, note = _apply_equity_policy(working, equity_policy)
    if note:
        warnings = (*warnings, note)
    if window.shape[0] < _MINIMUM_FOR_RETURNS:
        return _empty(
            "no two consecutive observations had positive equity",
            warnings=warnings,
            truncated_at=truncated,
        )

    previous = window[:-1]
    current = window[1:]
    simple = (current - previous) / previous
    logarithmic = (
        np.log(current / previous)
        if bool(np.all(previous > 0.0)) and bool(np.all(current > 0.0))
        else np.zeros(0, dtype=np.float64)
    )
    return ReturnSeries(
        simple=simple,
        logarithmic=logarithmic,
        usable_observations=int(window.shape[0]),
        truncated_at=truncated,
        warnings=warnings,
    )


def _empty(
    reason: str,
    *,
    warnings: tuple[str, ...] = (),
    truncated_at: int = -1,
) -> ReturnSeries:
    """Return a series holding nothing, with the reason recorded.

    Args:
        reason: Why there are no returns.
        warnings: Anything the derivation noted before giving up.
        truncated_at: Where the window stopped, when it did.

    Returns:
        The empty series.
    """
    empty = np.zeros(0, dtype=np.float64)
    return ReturnSeries(
        simple=empty,
        logarithmic=empty,
        usable_observations=0,
        truncated_at=truncated_at,
        reason=reason,
        warnings=warnings,
    )


def _apply_non_finite(
    equity: NDArray[np.float64],
    policy: NonFinitePolicy,
) -> tuple[NDArray[np.float64], tuple[str, ...], str]:
    """Apply the non-finite policy to an equity curve.

    Args:
        equity: The curve.
        policy: What to do about a bad observation.

    Returns:
        The curve to work with, any warnings, and a refusal reason - non-empty
        when the policy says the series cannot be derived at all.

    Raises:
        SourceUnusableError: Under ``RAISE``, when any observation is not finite.
    """
    finite = np.isfinite(equity)
    bad = int(equity.shape[0] - int(np.count_nonzero(finite)))
    if bad == 0:
        return equity, (), ""
    if policy is NonFinitePolicy.RAISE:
        message = "the equity curve holds non-finite observations"
        raise SourceUnusableError(message, context={"observations": bad})
    if policy is NonFinitePolicy.UNDEFINED:
        return equity, (), f"the equity curve holds {bad} non-finite observation(s)"
    return (
        equity[finite],
        (f"excluded {bad} non-finite observation(s) from the equity curve",),
        "",
    )


def _apply_equity_policy(
    equity: NDArray[np.float64],
    policy: EquityPolicy,
) -> tuple[NDArray[np.float64], int, str]:
    """Apply the non-positive-equity policy to a curve.

    Args:
        equity: The curve, already filtered for finiteness.
        policy: What to do when equity reaches zero.

    Returns:
        The usable window, the observation the window stopped at (``-1`` when it
        did not), and a warning to record.
    """
    positive = equity > 0.0
    if bool(np.all(positive)):
        return equity, -1, ""
    first_bad = int(np.argmin(positive))
    if policy is EquityPolicy.UNDEFINED:
        return (
            np.zeros(0, dtype=np.float64),
            first_bad,
            f"equity reached {equity[first_bad]:g} at observation {first_bad}",
        )
    return (
        equity[: first_bad + 1],
        first_bad,
        (
            f"equity reached {equity[first_bad]:g} at observation {first_bad}; "
            "the return series ends there"
        ),
    )
