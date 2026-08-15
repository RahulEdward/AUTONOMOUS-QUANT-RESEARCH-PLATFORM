"""What the portfolio is exposed to, aggregated every way a limit needs.

One number is never enough. A market-neutral book has a net exposure near zero
and a gross exposure of twice its capital, and a report quoting only the net
understates what is at stake by exactly the amount that matters. A book of
fifteen instruments in one sector is concentrated whatever its instrument count
says. So exposure is computed once, at every level, and every limit reads the
level it is about.

**Every formula is stated, and there is one of each.** Gross sums absolute
notionals; net signs them; long and short are the positive and negative halves,
both reported positive. Leverage is exposure divided by equity, with the
zero-equity case handled rather than divided through. Concentration is the
largest share of gross, and the Herfindahl index is the sum of squared shares -
both defined below, because "concentration" without a formula is a number two
readers will interpret differently.

**Aggregation never invents a classification.** An instrument whose group was
not declared aggregates under :data:`~aqrp.portfolio.metadata.UNKNOWN`, visibly,
as its own bucket. A book that is forty per cent unclassified should look like
one rather than like a book with a small technology weighting.

**An unvaluable position is named, not dropped.** When a rate source cannot
convert a position into the account currency, the position is listed in
``unvaluable`` and excluded from the totals - and every limit that reads a total
knows it is incomplete, because the report says so.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from aqrp.engine.positions import EnginePosition
    from aqrp.portfolio.metadata import InstrumentRegistry
    from aqrp.portfolio.valuation import Valuation

__all__ = ["ExposureReport", "compute_exposure", "safe_ratio"]


def safe_ratio(numerator: float, denominator: float) -> float:
    """Return a ratio, or ``0.0`` when the denominator cannot support one.

    Args:
        numerator: The top of the ratio.
        denominator: The bottom.

    Returns:
        The quotient, or ``0.0`` when the denominator is not positive and finite
        or the result would not be finite. Every leverage, margin and
        concentration figure in this package routes through here, so the
        zero-equity case is answered once rather than in eleven places that
        might not agree.

    Example:
        >>> safe_ratio(150.0, 100.0)
        1.5
        >>> safe_ratio(150.0, 0.0)
        0.0
        >>> safe_ratio(150.0, -20.0)
        0.0
    """
    if not math.isfinite(denominator) or denominator <= 0 or not math.isfinite(numerator):
        return 0.0
    result = numerator / denominator
    return result if math.isfinite(result) else 0.0


@dataclass(frozen=True, slots=True, kw_only=True)
class ExposureReport:
    """Every exposure aggregate at one instant.

    Attributes:
        equity: Account worth the fractions are taken against.
        gross: Sum of absolute notionals - what the book has on.
        net: Sum of signed notionals - which way the book leans.
        long: Sum of the long notionals, reported positive.
        short: Sum of the short notionals, reported positive.
        by_instrument: Signed notional per symbol.
        by_asset_class: Signed notional per instrument family.
        by_group: Signed notional per declared group, including ``unknown``.
        gross_by_instrument: Absolute notional per symbol, which is what a
            concentration measure is taken over.
        unvaluable: Symbols excluded from every total because no exchange rate
            was available. Non-empty means every figure here is incomplete.
        assumed: Symbols converted at an assumed rate of one, under
            :attr:`~aqrp.portfolio.enums.MissingRatePolicy.ASSUME_PARITY`.
        currency: The currency every figure is expressed in.

    Example:
        >>> report = ExposureReport(
        ...     equity=100_000.0,
        ...     gross=150_000.0,
        ...     net=50_000.0,
        ...     long=100_000.0,
        ...     short=50_000.0,
        ...     by_instrument={"A": 100_000.0, "B": -50_000.0},
        ...     gross_by_instrument={"A": 100_000.0, "B": 50_000.0},
        ... )
        >>> report.gross_leverage
        1.5
        >>> report.net_leverage
        0.5
        >>> round(report.largest_instrument_fraction, 4)
        0.6667
        >>> round(report.herfindahl, 4)
        0.5556
        >>> report.is_complete
        True
    """

    equity: float
    gross: float = 0.0
    net: float = 0.0
    long: float = 0.0
    short: float = 0.0
    by_instrument: Mapping[str, float] = field(default_factory=dict)
    by_asset_class: Mapping[str, float] = field(default_factory=dict)
    by_group: Mapping[str, float] = field(default_factory=dict)
    gross_by_instrument: Mapping[str, float] = field(default_factory=dict)
    unvaluable: tuple[str, ...] = ()
    assumed: tuple[str, ...] = ()
    currency: str = "USD"

    @property
    def is_complete(self) -> bool:
        """Return whether every held position could be valued."""
        return not self.unvaluable

    @property
    def gross_leverage(self) -> float:
        """Return gross notional as a multiple of equity.

        Returns:
            ``gross / equity``, or ``0.0`` when equity is not positive. A
            portfolio at or below zero equity has no meaningful leverage; it has
            a margin call, and a large number here would be read as the former.
        """
        return safe_ratio(self.gross, self.equity)

    @property
    def net_leverage(self) -> float:
        """Return the absolute net notional as a multiple of equity.

        Returns:
            ``abs(net) / equity``, or ``0.0`` when equity is not positive. The
            absolute value is deliberate: a book that is net short by twice its
            capital is exactly as levered as one that is net long by twice, and
            a signed figure compared against a positive cap would let one of
            them through.
        """
        return safe_ratio(abs(self.net), self.equity)

    @property
    def largest_instrument_fraction(self) -> float:
        """Return the largest instrument's share of gross exposure.

        Returns:
            ``max(abs(notional)) / gross`` in ``[0, 1]``, or ``0.0`` for an
            empty book.
        """
        if not self.gross_by_instrument:
            return 0.0
        return safe_ratio(max(self.gross_by_instrument.values()), self.gross)

    @property
    def largest_group_fraction(self) -> float:
        """Return the largest group's share of gross exposure.

        Returns:
            The fraction in ``[0, 1]``, taken over the *absolute* group
            exposures - a group holding a long and an offsetting short is not
            concentrated, and netting first is what says so.
        """
        if not self.by_group:
            return 0.0
        return safe_ratio(max(abs(value) for value in self.by_group.values()), self.gross)

    @property
    def herfindahl(self) -> float:
        """Return the Herfindahl-Hirschman concentration index.

        Returns:
            ``sum((abs(notional_i) / gross) ** 2)`` in ``(0, 1]``, or ``0.0``
            for an empty book. One position gives ``1.0``; *n* equal positions
            give ``1 / n``, so its reciprocal reads as an effective number of
            positions. Offered alongside
            :attr:`largest_instrument_fraction` rather than instead of it: the
            largest share misses a book of twenty similar positions, and the
            index misses a book of one large position and forty tiny ones.
        """
        if self.gross <= 0:
            return 0.0
        return sum((value / self.gross) ** 2 for value in self.gross_by_instrument.values())

    def instrument_fraction(self, symbol: str) -> float:
        """Return one instrument's absolute exposure as a fraction of equity.

        Args:
            symbol: The instrument.

        Returns:
            The fraction, or ``0.0`` when equity is not positive or the
            instrument is not held.
        """
        return safe_ratio(self.gross_by_instrument.get(symbol, 0.0), self.equity)

    def group_fraction(self, group: str) -> float:
        """Return one group's absolute exposure as a fraction of equity.

        Args:
            group: The group label.

        Returns:
            The fraction, or ``0.0`` when equity is not positive.
        """
        return safe_ratio(abs(self.by_group.get(group, 0.0)), self.equity)

    def to_dict(self) -> dict[str, object]:
        """Return the report as a JSON-serialisable mapping."""
        return {
            "currency": self.currency,
            "equity": self.equity,
            "gross": self.gross,
            "net": self.net,
            "long": self.long,
            "short": self.short,
            "gross_leverage": self.gross_leverage,
            "net_leverage": self.net_leverage,
            "by_instrument": dict(sorted(self.by_instrument.items())),
            "by_asset_class": dict(sorted(self.by_asset_class.items())),
            "by_group": dict(sorted(self.by_group.items())),
            "largest_instrument_fraction": self.largest_instrument_fraction,
            "herfindahl": self.herfindahl,
            "unvaluable": list(self.unvaluable),
            "assumed": list(self.assumed),
        }


def compute_exposure(
    positions: Sequence[EnginePosition],
    *,
    prices: Mapping[str, float],
    registry: InstrumentRegistry,
    valuation: Valuation,
    equity: float,
    at: datetime,
) -> ExposureReport:
    """Aggregate a book's exposure at every level, in the account currency.

    Args:
        positions: The open positions or legs.
        prices: Marking price per symbol. A symbol with no price is marked at
            its own average entry, matching Module 013's rule - a position that
            vanished from the totals because its instrument did not print would
            make exposure jump when the price returned.
        registry: The instruments' metadata, for the group and currency.
        valuation: How to express a foreign-currency position in the account
            currency.
        equity: Account worth, for the leverage figures.
        at: The instant, for a rate source that varies with it.

    Returns:
        The report. Positions that could not be valued are named in
        ``unvaluable`` and excluded from every total, so a limit reading a total
        can tell that it is incomplete.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import TradingSpec
        >>> from aqrp.portfolio.metadata import InstrumentRegistry
        >>> from aqrp.portfolio.valuation import Valuation
        >>> registry = InstrumentRegistry.from_specs({"AAPL": TradingSpec.equity("AAPL")})
        >>> report = compute_exposure(
        ...     (),
        ...     prices={},
        ...     registry=registry,
        ...     valuation=Valuation(currency="USD"),
        ...     equity=100_000.0,
        ...     at=datetime(2026, 1, 1, tzinfo=UTC),
        ... )
        >>> report.gross
        0.0
        >>> report.is_complete
        True
    """
    by_instrument: dict[str, float] = {}
    gross_by_instrument: dict[str, float] = {}
    by_asset_class: dict[str, float] = {}
    by_group: dict[str, float] = {}
    unvaluable: list[str] = []
    assumed: list[str] = []
    gross = net = long = short = 0.0

    for position in positions:
        metadata = registry.require(position.symbol)
        price = prices.get(position.symbol, position.average_entry_price)
        notional = position.notional(price) * position.side.sign
        converted = valuation.convert(notional, currency=metadata.currency, at=at)
        if not converted.available:
            if position.symbol not in unvaluable:
                unvaluable.append(position.symbol)
            continue
        if converted.assumed and position.symbol not in assumed:
            assumed.append(position.symbol)

        value = converted.amount
        magnitude = abs(value)
        gross += magnitude
        net += value
        if value >= 0:
            long += value
        else:
            short += magnitude
        by_instrument[position.symbol] = by_instrument.get(position.symbol, 0.0) + value
        gross_by_instrument[position.symbol] = (
            gross_by_instrument.get(position.symbol, 0.0) + magnitude
        )
        by_asset_class[metadata.asset_class] = by_asset_class.get(metadata.asset_class, 0.0) + value
        by_group[metadata.group] = by_group.get(metadata.group, 0.0) + value

    return ExposureReport(
        equity=equity,
        gross=gross,
        net=net,
        long=long,
        short=short,
        by_instrument=dict(sorted(by_instrument.items())),
        by_asset_class=dict(sorted(by_asset_class.items())),
        by_group=dict(sorted(by_group.items())),
        gross_by_instrument=dict(sorted(gross_by_instrument.items())),
        unvaluable=tuple(sorted(unvaluable)),
        assumed=tuple(sorted(assumed)),
        currency=valuation.currency,
    )
