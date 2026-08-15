"""The shipped indicator catalogue: thirty-eight published conventions.

Each submodule registers its family on import, so importing
:mod:`aqrp.indicators` is what makes the catalogue available. Importing lazily
instead would make ``INDICATORS.list()`` depend on whether anything had built a
pipeline yet, which is the same reason Module 011's catalogue is eager.

``trend``
    Which way, and how smoothly: SMA, EMA, WMA, HMA, DEMA, TEMA, MACD, ADX,
    Aroon, linear regression and its slope.
``momentum``
    How fast, and how stretched: RSI, stochastic, stochastic RSI, rate of
    change, momentum, Williams %R, CCI, ultimate oscillator.
``volatility``
    How far it travelled, and the channels drawn from it: true range, ATR,
    standard deviation, historical volatility, Bollinger, Keltner, Donchian.
``volume``
    How much traded: OBV, accumulation/distribution, VWAP, volume average,
    volume ratio, money flow index.
``price``
    The named combinations of four prices: typical, median, weighted close,
    high-low range, simple return, log return.

The directional indicators, the channel bands and the oscillator signal lines
are **outputs** of the indicators above rather than entries of their own -
``adx.plus_di``, ``bollinger_bands.upper``, ``macd.signal``. Registering an
upper band as a separate indicator would compute its own middle line, which is
the same arithmetic written twice; every output is nevertheless addressable by
name and carries its own description, warm-up and look-ahead class.
"""

from __future__ import annotations

# Imported for their side effect as well as their names: every definition in
# them calls `register_indicator`, and importing this package is what populates
# the registry.
from aqrp.indicators.catalogue import (
    momentum,
    price,
    trend,
    volatility,
    volume,
)

__all__ = [
    "momentum",
    "price",
    "trend",
    "volatility",
    "volume",
]
