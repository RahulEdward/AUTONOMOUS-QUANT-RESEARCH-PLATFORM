"""Warm-up, derived rather than declared.

An indicator's warm-up is the number of leading bars whose values are not yet
meaningful, and it is the single number a study is most likely to get wrong in
the direction that cannot be seen: too small, and a model is fitted on rows
computed from a partial window; too large, and data is wasted, which at least
announces itself.

Module 011 composes warm-up along a *dependency graph* of separate features.
Within one indicator there is no graph - MACD is one column that happens to be
three averages deep - so the composition is expressed here instead, in the same
two operations the graph uses::

    chain(longest(exponential(fast), exponential(slow)), exponential(signal))

**Chained stages add; parallel stages take the longest.** A nine-period average
of a twenty-six-period average is not meaningful for thirty-three bars, because
the inner average's own warm-up shifts the outer window along. Taking the
maximum instead - the cheap alternative - is exactly the error Module 011's
graph exists to prevent, and writing it out with these two functions makes the
derivation visible in the definition rather than hidden in a constant.

**Nothing here returns a hard-coded number.** Every function is a statement
about a *convention*: that a simple average of ``n`` values is defined from the
``n``-th bar, that an average seeded from a simple mean inherits that same
warm-up, and that a quantity needing a previous bar starts one bar later. Those
three statements generate every warm-up in the catalogue.
"""

from __future__ import annotations

from aqrp.core.errors import ValidationError

__all__ = [
    "chain",
    "exponential",
    "immediate",
    "lag",
    "longest",
    "needs_previous_bar",
    "simple",
    "wilder",
]


def immediate(bound: object) -> int:
    """Return zero, for an output defined at the very first bar.

    Args:
        bound: The bound indicator, which nothing about the answer depends on.

    Returns:
        Zero.

    A named function rather than a lambda at each call site, so that "this
    output has no warm-up" is a statement in the catalogue rather than a literal
    a reader has to interpret - and so that the handful of indicators making the
    claim are one grep apart.

    Example:
        >>> immediate(None)
        0
    """
    del bound
    return 0


def simple(period: int) -> int:
    """Return the warm-up of a simple moving average.

    Args:
        period: How many observations the average is taken over.

    Returns:
        ``period - 1``: the first bar with a full window is the ``period``-th,
        which is at index ``period - 1``.

    Raises:
        ValidationError: If the period is not positive.

    Example:
        >>> simple(20)
        19
    """
    return _positive("period", period) - 1


def exponential(period: int) -> int:
    """Return the warm-up of an exponential average under this module's seeding.

    Args:
        period: The averaging length.

    Returns:
        ``period - 1``, the same as :func:`simple`.

    Raises:
        ValidationError: If the period is not positive.

    An exponential average has no *natural* warm-up: the recursion has infinite
    memory, so no number of bars makes the seed's influence exactly zero. What
    gives it a finite one is the seeding convention this package adopts - the
    recursion starts from the simple mean of the first ``period`` observations
    (see :mod:`aqrp.indicators.smoothing`) - and under that convention the first
    defined value sits exactly where a simple average's does.

    Seeding instead from the first observation, which is what
    :func:`aqrp.features.kernels.ewm_mean` does on its own, would make the
    warm-up unbounded and every declared value a guess.

    Example:
        >>> exponential(12)
        11
    """
    return simple(period)


def wilder(period: int) -> int:
    """Return the warm-up of a Wilder-smoothed average.

    Args:
        period: The averaging length.

    Returns:
        ``period - 1``.

    Raises:
        ValidationError: If the period is not positive.

    Identical to :func:`exponential` because the seeding is identical; only the
    decay differs (``1/n`` rather than ``2/(n+1)``). It is a separate function
    because the two appear in different indicators and a reader tracing a
    warm-up should see which smoothing produced it.

    Example:
        >>> wilder(14)
        13
    """
    return simple(period)


def lag(periods: int) -> int:
    """Return the warm-up of a quantity compared against a bar some way back.

    Args:
        periods: How many bars back the comparison reaches.

    Returns:
        ``periods``: the first bar with a predecessor that far back is the
        ``periods``-th, at index ``periods``.

    Raises:
        ValidationError: If the distance is not positive.

    One *more* than :func:`simple` of the same number, and the difference is the
    whole point: a window of ``n`` observations closes at index ``n - 1`` because
    the current bar is one of them, while a comparison against the bar ``n`` back
    needs a bar that is not.

    Example:
        >>> lag(10)
        10
    """
    return _positive("periods", periods)


def needs_previous_bar(warmup: int = 0) -> int:
    """Return a warm-up shifted by one bar for a quantity defined from a change.

    Args:
        warmup: The warm-up of whatever is computed from the change.

    Returns:
        ``warmup + 1``.

    Raises:
        ValidationError: If the warm-up is negative.

    A true range, a directional movement and a price change are all undefined at
    the first bar, because each needs the bar before it. Everything computed from
    them therefore starts one bar later than the same computation over a raw
    price would - which is why a fourteen-period average true range is defined
    from bar fourteen and a fourteen-period simple average of the close from bar
    thirteen.

    Example:
        >>> needs_previous_bar(wilder(14))
        14
    """
    return _non_negative("warmup", warmup) + 1


def chain(*stages: int) -> int:
    """Return the warm-up of stages applied one after another.

    Args:
        *stages: Each stage's own warm-up.

    Returns:
        Their sum, or zero when no stage is given.

    Raises:
        ValidationError: If a stage's warm-up is negative.

    Summed rather than maximised. A stage computed over a column whose first
    ``k`` rows are ``nan`` does not reach a full window until ``k`` bars after it
    otherwise would, so the shifts accumulate. This is the same accounting
    :func:`aqrp.features.graph.build_graph` performs across features, applied
    within one.

    Example:
        >>> chain(simple(26), simple(9))
        33
    """
    return sum(_non_negative("stage", stage) for stage in stages)


def longest(*branches: int) -> int:
    """Return the warm-up of branches computed side by side.

    Args:
        *branches: Each branch's own warm-up.

    Returns:
        The largest, or zero when no branch is given.

    Raises:
        ValidationError: If a branch's warm-up is negative.

    Maximised rather than summed: a difference of two averages is defined as soon
    as *both* are, and the branches do not shift each other along.

    Example:
        >>> longest(exponential(12), exponential(26))
        25
    """
    return max((_non_negative("branch", branch) for branch in branches), default=0)


def _positive(label: str, value: int) -> int:
    """Check that a declared length is positive.

    Args:
        label: What the value is, for the error.
        value: The length.

    Returns:
        The length.

    Raises:
        ValidationError: If it is not positive.
    """
    if value < 1:
        message = "an indicator period must be positive"
        raise ValidationError(message, context={label: value})
    return value


def _non_negative(label: str, value: int) -> int:
    """Check that a composed warm-up is not negative.

    Args:
        label: What the value is, for the error.
        value: The warm-up.

    Returns:
        The warm-up.

    Raises:
        ValidationError: If it is negative. A negative warm-up would trim
            *backwards* and hand a model rows the indicator could not compute.
    """
    if value < 0:
        message = "a composed warm-up must not be negative"
        raise ValidationError(message, context={label: value})
    return value
