"""The shipped feature catalogue.

Fourteen families, registered into :data:`aqrp.features.registry.REGISTRY` when
:mod:`aqrp.features` is imported. Every one is registered through the same
:func:`~aqrp.features.registry.register_feature` decorator a deployment uses for
its own, because a shipped feature that took a private path would be a shipped
feature nobody could imitate.

Two rules govern what is here and what is not.

**Nothing here claims a parameterisation is standard.** A twenty-period rolling
standard deviation is a feature; a Bollinger band is an *indicator*, because
being wrong about its window makes the output not-a-Bollinger-band. The named
conventions and the reference values that prove them are Module 012's, and it
will bind them to these kernels rather than reimplement them - see
`ADR-0014 <../../../../docs/adr/0014-features-before-indicators.md>`_.

**Nothing here reads a future bar except the label family.** Every other family
computes bar ``t`` from bars up to and including ``t``. The label family is
where forward returns and forward extremes live, it is the only family whose
kind is :attr:`~aqrp.features.spec.FeatureKind.LABEL`, and its columns are
flagged, excluded from
:meth:`~aqrp.features.frame.FeatureFrame.to_matrix` by default, and reported by
:func:`~aqrp.features.validation.validate_frame`.

Submodules:
    correlation: Autocorrelation, cross-correlation and rolling beta.
    labels: Forward-looking targets - the one legitimate look-ahead.
    momentum: Rate of change, relative strength, streaks and acceleration.
    price: Levels and transformations of them.
    returns: Simple, logarithmic, rolling, overnight and intraday changes.
    statistical: Distribution shape over a window.
    structure: The bar's own geometry - range, body, wicks, gaps.
    temporal: Calendar position, session position and regime classification.
    transform: Scaling, ranking, winsorising, lagging and filling.
    trend: Fitted direction, its quality and its curvature.
    volatility: Six dispersion estimators and the true range.
    volume: Traded quantity, turnover and the liquidity measures built on them.
"""

from __future__ import annotations

from aqrp.features.catalogue import (
    correlation,
    labels,
    momentum,
    price,
    returns,
    statistical,
    structure,
    temporal,
    transform,
    trend,
    volatility,
    volume,
)

__all__ = [
    "correlation",
    "labels",
    "momentum",
    "price",
    "returns",
    "statistical",
    "structure",
    "temporal",
    "transform",
    "trend",
    "volatility",
    "volume",
]
