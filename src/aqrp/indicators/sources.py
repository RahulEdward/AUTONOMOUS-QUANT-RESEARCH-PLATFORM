"""Which series an indicator is computed on.

Almost every single-series indicator takes a *source*: a fourteen-period RSI of
the close and a fourteen-period RSI of the typical price are both RSI(14), and
which one a study meant is a parameter rather than a footnote.

Two kinds of source, resolved by one function::

    series_for(context, bound)

If the binding names an **input column**, that column is the series - which is
what makes ``RSI of an average true range``, ``EMA of an RSI`` and ``z-score of
a MACD histogram`` ordinary compositions rather than special cases. Module 011's
dependency graph orders the two, so the input is computed before the indicator
that reads it, and the warm-ups compose along the chain.

Otherwise the ``source`` parameter names one of the seven price series a bar can
produce. Four are the bar's own prices; three are averages of them, and each
exists because a published indicator specifies it: the typical price is what a
commodity channel index and a money flow index are defined on, the median price
is what a Donchian mid-line and several oscillators use, and the weighted close
is the one that counts the close twice.

**The averages are computed here once, not in each indicator.** The typical
price already exists as :meth:`aqrp.features.context.FeatureContext.typical_price`
and is used from there rather than recomputed; the other two are one line of
arithmetic over the bar's four prices, which is not a statistical kernel and has
no Module 011 counterpart to bind to.
"""

from __future__ import annotations

import enum
from typing import TYPE_CHECKING, Final

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.indicators.parameters import Parameter

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.indicators.contract import BoundIndicator

__all__ = [
    "SOURCE_PARAMETER",
    "PriceSource",
    "price_series",
    "series_for",
    "source_parameter",
]


class PriceSource(enum.StrEnum):
    """Which series of a bar an indicator reads."""

    OPEN = "open"
    """The bar's opening price."""

    HIGH = "high"
    """The bar's highest traded price."""

    LOW = "low"
    """The bar's lowest traded price."""

    CLOSE = "close"
    """The bar's closing price. The default everywhere, because every published
    default is the close."""

    TYPICAL = "typical"
    """``(high + low + close) / 3``. What a commodity channel index and a money
    flow index are defined on."""

    MEDIAN = "median"
    """``(high + low) / 2``. The midpoint of the bar's range."""

    WEIGHTED = "weighted"
    """``(high + low + 2 · close) / 4``. The close, weighted toward where the
    bar settled."""


#: The name of the source parameter, spelled once. Every indicator that accepts
#: one uses this, so a study can vary the source across a whole catalogue
#: without knowing which indicators spell it which way.
SOURCE_PARAMETER: Final[str] = "source"

#: Every source, in the order a listing shows them.
_CHOICES: Final[tuple[str, ...]] = tuple(source.value for source in PriceSource)


def source_parameter(default: PriceSource = PriceSource.CLOSE) -> Parameter:
    """Return the declaration of the price-source parameter.

    Args:
        default: The published default source for the indicator declaring it.
            The close for almost everything; the typical price for the two
            indicators whose published definition names it.

    Returns:
        The parameter declaration.

    Example:
        >>> source_parameter().default
        'close'
        >>> "typical" in source_parameter().choices
        True
    """
    return Parameter.text(
        SOURCE_PARAMETER,
        default.value,
        "Which price series the indicator is computed on.",
        choices=_CHOICES,
    )


def price_series(  # noqa: PLR0911 - one arm per source; a lookup table would lose the
    # exhaustiveness check that makes adding a source fail the build
    context: FeatureContext,
    source: PriceSource,
) -> NDArray[np.float64]:
    """Return one of a bar's price series.

    Args:
        context: The bars.
        source: Which series.

    Returns:
        One value per bar.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.features.context import FeatureContext
        >>> stamps = np.array(["2026-01-01"], dtype="datetime64[ns]")
        >>> chunk = BarChunk.from_arrays(stamps, [1.0], [4.0], [2.0], [3.0], [10.0])
        >>> context = FeatureContext(chunk=chunk)
        >>> price_series(context, PriceSource.MEDIAN).tolist()
        [3.0]
        >>> price_series(context, PriceSource.WEIGHTED).tolist()
        [3.0]
    """
    chunk = context.chunk
    match source:
        case PriceSource.OPEN:
            return chunk.open.astype(np.float64, copy=False)
        case PriceSource.HIGH:
            return chunk.high.astype(np.float64, copy=False)
        case PriceSource.LOW:
            return chunk.low.astype(np.float64, copy=False)
        case PriceSource.CLOSE:
            return chunk.close.astype(np.float64, copy=False)
        case PriceSource.TYPICAL:
            return context.typical_price()
        case PriceSource.MEDIAN:
            return (chunk.high + chunk.low) / 2.0
        case PriceSource.WEIGHTED:
            return (chunk.high + chunk.low + 2.0 * chunk.close) / 4.0


def series_for(context: FeatureContext, bound: BoundIndicator) -> NDArray[np.float64]:
    """Return the series a bound indicator is computed on.

    Args:
        context: The bars, and every column computed alongside them.
        bound: The bound indicator.

    Returns:
        The named input column when the binding has one, otherwise the price
        series its ``source`` parameter names.

    Raises:
        NotFoundError: If the binding names a column the context does not carry.
            Through a pipeline this cannot happen - Module 011's graph refuses an
            unsatisfied input before any work starts - so reaching it means an
            indicator was computed directly against the wrong context.
        ValidationError: If the indicator declares no source parameter and names
            no input, which is an indicator that has not said what it reads.
    """
    if bound.inputs:
        return context.column(bound.inputs[0])
    if SOURCE_PARAMETER not in bound.definition.schema:
        message = "this indicator names neither an input column nor a price source"
        raise ValidationError(message, context={"indicator": bound.name})
    return price_series(context, PriceSource(bound.text(SOURCE_PARAMETER)))
