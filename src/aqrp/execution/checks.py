"""Validation shared by every model in the package.

Four rules, written once, because a cost parameter validated at three of its
four construction sites is a cost parameter that is not validated. Each raises
:class:`~aqrp.execution.errors.ExecutionConfigurationError` with the parameter's
name and the value it was given, so the message names the setting a caller has
to change rather than the arithmetic that failed downstream of it.

**Nothing here repairs a value.** A negative commission is refused, not clamped
to zero; a participation rate of 1.5 is refused, not clipped to 1.0. A backtest
whose inputs were silently corrected is a backtest of a specification nobody
wrote.
"""

from __future__ import annotations

import math

from aqrp.execution.errors import ExecutionConfigurationError

__all__ = [
    "require_finite",
    "require_fraction",
    "require_magnitude",
    "require_non_negative",
    "require_positive",
    "require_whole",
]


def require_non_negative(name: str, value: float) -> float:
    """Refuse a parameter that is negative, ``nan`` or infinite.

    Args:
        name: The parameter's name, for the message.
        value: The supplied value.

    Returns:
        The value, unchanged.

    Raises:
        ExecutionConfigurationError: If it is negative or not finite. A negative
            cost pays a strategy to trade, which is the one thing a cost model
            must never do; a ``nan`` cost propagates into every later equity
            point and turns the whole curve into ``nan`` several hundred bars
            after the mistake was made.

    Example:
        >>> require_non_negative("commission", 2.5)
        2.5
    """
    if not math.isfinite(value) or value < 0:
        message = "an execution parameter must be a non-negative, finite number"
        raise ExecutionConfigurationError(
            message, context={"parameter": name, "value": repr(value)}
        )
    return value


def require_positive(name: str, value: float) -> float:
    """Refuse a parameter that is zero, negative, ``nan`` or infinite.

    Args:
        name: The parameter's name.
        value: The supplied value.

    Returns:
        The value, unchanged.

    Raises:
        ExecutionConfigurationError: If it is not strictly positive and finite.

    Example:
        >>> require_positive("bar duration", 60.0)
        60.0
    """
    if not math.isfinite(value) or value <= 0:
        message = "an execution parameter must be a positive, finite number"
        raise ExecutionConfigurationError(
            message, context={"parameter": name, "value": repr(value)}
        )
    return value


def require_fraction(name: str, value: float) -> float:
    """Refuse a rate outside ``(0, 1]``.

    Args:
        name: The parameter's name.
        value: The supplied value.

    Returns:
        The value, unchanged.

    Raises:
        ExecutionConfigurationError: If it is outside the interval. A
            participation rate above one claims more of a bar's volume than the
            bar traded, and a rate of zero disables trading entirely while
            looking like a configured limit rather than a switch.

    Example:
        >>> require_fraction("participation", 0.1)
        0.1
    """
    if not math.isfinite(value) or not 0 < value <= 1:
        message = "a participation rate must lie in (0, 1]"
        raise ExecutionConfigurationError(
            message, context={"parameter": name, "value": repr(value)}
        )
    return value


def require_finite(name: str, value: float) -> float:
    """Refuse a value that is ``nan`` or infinite, allowing either sign.

    Args:
        name: The parameter's name.
        value: The supplied value.

    Returns:
        The value, unchanged.

    Raises:
        ExecutionConfigurationError: If it is not finite.

    Example:
        >>> require_finite("reference price", -37.63)
        -37.63
    """
    if not math.isfinite(value):
        message = "an execution parameter must be a finite number"
        raise ExecutionConfigurationError(
            message, context={"parameter": name, "value": repr(value)}
        )
    return value


def require_whole(name: str, value: object) -> int:
    """Refuse a count that is negative or not an integer.

    Args:
        name: The parameter's name.
        value: The supplied value. Typed as ``object`` because the whole point
            is to reject something that is not an ``int`` - a parameter
            annotated ``int`` would make the check unreachable to a type
            checker and entirely reachable at runtime.

    Returns:
        The value, narrowed to ``int``.

    Raises:
        ExecutionConfigurationError: If it is negative or not an ``int``. A
            latency of 0.5 bars cannot be executed against bar data, and
            accepting it would create precision the series does not have.
            ``bool`` is refused too: ``True`` is an ``int`` in Python and a
            latency of ``True`` is a mistake rather than a delay of one bar.

    Example:
        >>> require_whole("latency bars", 2)
        2
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        message = "an execution parameter must be a non-negative whole number"
        raise ExecutionConfigurationError(
            message, context={"parameter": name, "value": repr(value)}
        )
    return value


def require_magnitude(component: str, value: float) -> float:
    """Refuse a cost a model returned that is negative or not finite.

    Args:
        component: Which component produced it - ``spread``, ``slippage``,
            ``impact``, ``commission`` or a fee's name - for the message.
        value: What the model returned.

    Returns:
        The value as a ``float``.

    Raises:
        ExecutionConfigurationError: If it is negative or not finite.

    Separate from :func:`require_non_negative`, which validates a *parameter* at
    construction. This validates a *result* at every fill, because a model is
    only as trustworthy as its worst input: a proportional spread is
    non-negative by construction, and a third-party model composed into the same
    channel is not. A component that returned a credit would improve every fill
    silently, and the improvement would land in the cost line - the last place
    anyone looks for a profit.

    Example:
        >>> require_magnitude("spread", 0.0002)
        0.0002
    """
    number = float(value)
    if not math.isfinite(number) or number < 0:
        message = "a cost component returned a negative or non-finite magnitude"
        raise ExecutionConfigurationError(
            message, context={"component": component, "value": repr(value)}
        )
    return number
