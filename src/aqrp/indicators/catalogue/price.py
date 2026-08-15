"""Price and range indicators: the named combinations of a bar's four prices.

Six conventions, and they are the shortest entries in the catalogue because
there is almost nothing to get wrong: a typical price is an average of three
numbers and a high-low range is a subtraction. They are here anyway, and not as
a convenience, for two reasons.

**They are what other indicators are defined *on*.** A commodity channel index
is specified against the typical price and a money flow index against it too. A
platform in which those two spell "typical price" inside their own code, and a
caller who wants to plot it spells it a third way, has three definitions of one
thing and no way to notice when they diverge.

**Two of them are bindings rather than implementations.** The close-to-close
return and the log return are exactly Module 011's ``returns.simple`` and
``returns.log``, at a stated horizon. Rather than compute them again, these
indicators *call the registered feature*, which is the strongest possible form
of the rule that no arithmetic is duplicated: there is one implementation, and
the indicator is a name and a default pointed at it.

The one convention worth stating is that a log return is ``nan`` where either
price is not positive, rather than negative infinity. A difference-adjusted
futures history genuinely goes below zero over a long span, and an infinity
produced there survives every later operation and turns a whole matrix into
``inf``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.features.registry import REGISTRY
from aqrp.features.spec import FeatureKind, FeatureSpec, normalise_params
from aqrp.indicators import warmup
from aqrp.indicators.contract import (
    IndicatorCategory,
    IndicatorDefinition,
    IndicatorOutput,
)
from aqrp.indicators.parameters import Parameter, ParameterSchema
from aqrp.indicators.registry import register_indicator
from aqrp.indicators.sources import PriceSource, price_series

if TYPE_CHECKING:
    from aqrp.features.context import FeatureContext
    from aqrp.indicators.contract import BoundIndicator, IndicatorValues

__all__: list[str] = []


def _from_feature(context: FeatureContext, factory: str, **parameters: Any) -> IndicatorValues:
    """Compute a registered Module 011 feature and return its primary output.

    Args:
        context: The bars.
        factory: The feature factory name.
        **parameters: Its parameters.

    Returns:
        The feature's outputs, unchanged.

    The literal form of the rule this module exists under: where a feature
    already *is* the computation an indicator names, the indicator calls it. A
    reimplementation would be a second copy of arithmetic whose first copy is
    tested, benchmarked and swept for look-ahead.
    """
    definition = REGISTRY.get(factory)
    spec = FeatureSpec(factory=factory, params=normalise_params(parameters))
    return definition.compute(context, definition.resolve(spec))


def _typical_price(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the typical price.

    Args:
        context: The bars.
        bound: The bound indicator, which takes no parameters.

    Returns:
        The average of high, low and close, as the primary output.
    """
    del bound
    return {"": price_series(context, PriceSource.TYPICAL)}


register_indicator(
    IndicatorDefinition(
        name="typical_price",
        version="1.0.0",
        category=IndicatorCategory.PRICE,
        kind=FeatureKind.PRICE,
        summary="Typical price: the average of the bar's high, low and close.",
        schema=ParameterSchema(),
        outputs=(
            IndicatorOutput(
                name="typical_price",
                description="(high + low + close) / 3.",
                warmup=warmup.immediate,
            ),
        ),
        compute=_typical_price,
        formula="(H + L + C) / 3",
        reference="What a commodity channel index and a money flow index are defined on.",
        reuses=("aqrp.features.context.FeatureContext.typical_price",),
    )
)


def _median_price(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the median price.

    Args:
        context: The bars.
        bound: The bound indicator, which takes no parameters.

    Returns:
        The midpoint of the bar's range, as the primary output.
    """
    del bound
    return {"": price_series(context, PriceSource.MEDIAN)}


register_indicator(
    IndicatorDefinition(
        name="median_price",
        version="1.0.0",
        category=IndicatorCategory.PRICE,
        kind=FeatureKind.PRICE,
        summary="Median price: the midpoint of the bar's high-low range.",
        schema=ParameterSchema(),
        outputs=(
            IndicatorOutput(
                name="median_price",
                description="(high + low) / 2.",
                warmup=warmup.immediate,
            ),
        ),
        compute=_median_price,
        formula="(H + L) / 2",
        reference="Not a median in the statistical sense; the name is the published one.",
    )
)


def _weighted_close(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the weighted close.

    Args:
        context: The bars.
        bound: The bound indicator, which takes no parameters.

    Returns:
        The close-weighted average of the bar's prices, as the primary output.
    """
    del bound
    return {"": price_series(context, PriceSource.WEIGHTED)}


register_indicator(
    IndicatorDefinition(
        name="weighted_close",
        version="1.0.0",
        category=IndicatorCategory.PRICE,
        kind=FeatureKind.PRICE,
        summary="Weighted close: the bar's prices averaged with the close counted twice.",
        schema=ParameterSchema(),
        outputs=(
            IndicatorOutput(
                name="weighted_close",
                description="(high + low + 2*close) / 4.",
                warmup=warmup.immediate,
            ),
        ),
        compute=_weighted_close,
        formula="(H + L + 2*C) / 4",
        reference="Weights the close twice; the typical price weights all three equally.",
    )
)


def _high_low_range(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the bar's own range.

    Args:
        context: The bars.
        bound: The bound indicator, which takes no parameters.

    Returns:
        High less low, in price units, as the primary output.
    """
    del bound
    return {"": context.chunk.high - context.chunk.low}


register_indicator(
    IndicatorDefinition(
        name="high_low_range",
        version="1.0.0",
        category=IndicatorCategory.PRICE,
        kind=FeatureKind.RANGE,
        summary="High-low range: how far the bar travelled, in price units.",
        schema=ParameterSchema(),
        outputs=(
            IndicatorOutput(
                name="high_low_range",
                description="high - low, always at or above zero.",
                warmup=warmup.immediate,
            ),
        ),
        compute=_high_low_range,
        formula="H - L",
        reference=(
            "The true range is this extended by any gap from the previous close; "
            "on an unbroken intraday series the two agree."
        ),
    )
)


def _close_to_close_return(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the simple return over a horizon.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        The proportional change, as the primary output.
    """
    return _from_feature(context, "returns.simple", periods=bound.integer("period"))


register_indicator(
    IndicatorDefinition(
        name="close_to_close_return",
        version="1.0.0",
        category=IndicatorCategory.PRICE,
        kind=FeatureKind.RETURN,
        summary="Simple close-to-close return over a horizon, as a fraction.",
        schema=ParameterSchema(
            parameters=(Parameter.integer("period", 1, "How many bars back the change spans."),)
        ),
        outputs=(
            IndicatorOutput(
                name="close_to_close_return",
                description="C(t)/C(t-n) - 1; 0.01 is one per cent.",
                warmup=lambda bound: warmup.lag(bound.integer("period")),
            ),
        ),
        compute=_close_to_close_return,
        formula="C(t) / C(t-n) - 1",
        reference=(
            "The definition that aggregates across instruments; bound to Module 011's "
            "returns.simple feature rather than recomputed."
        ),
        reuses=("returns.simple",),
    )
)


def _log_return(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the logarithmic return over a horizon.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        The log change, as the primary output.
    """
    return _from_feature(context, "returns.log", periods=bound.integer("period"))


register_indicator(
    IndicatorDefinition(
        name="log_return",
        version="1.0.0",
        category=IndicatorCategory.PRICE,
        kind=FeatureKind.RETURN,
        summary="Logarithmic close-to-close return over a horizon.",
        schema=ParameterSchema(
            parameters=(Parameter.integer("period", 1, "How many bars back the change spans."),)
        ),
        outputs=(
            IndicatorOutput(
                name="log_return",
                description="ln(C(t)/C(t-n)); nan where either price is not positive.",
                warmup=lambda bound: warmup.lag(bound.integer("period")),
            ),
        ),
        compute=_log_return,
        formula="ln(C(t) / C(t-n))",
        reference=(
            "The definition that aggregates across time - an n-bar log return is the sum "
            "of n one-bar ones; bound to Module 011's returns.log feature."
        ),
        reuses=("returns.log",),
    )
)
