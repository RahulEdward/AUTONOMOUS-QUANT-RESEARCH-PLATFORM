"""The portfolio's policies and its limits, typed and validated once.

Everything that changes what the portfolio permits lives here, so a decision's
audit record can name the configuration that produced it and two portfolios can
be told apart without running them.

**An invalid configuration is refused, never clamped.** A maximum leverage of
``-1`` does not become ``0``; a drawdown threshold of ``1.5`` does not become
``1.0``. Both clamps look, from the outside, like the engine misbehaving: the
first refuses every order and the second refuses orders the caller meant to
allow, and in neither case does anything in the output name the configuration as
the cause.

**Every limit is optional and none is imposed.** A portfolio with no limits
configured enforces only the margin arithmetic, which is not a policy - an order
that cannot be funded is refused by a venue rather than by a risk committee.
Every other limit is a decision about how much risk to take, and a default would
be this module deciding that for a study it knows nothing about.

**Units are stated on every field**, because "maximum exposure of 100" is
meaningless: it is a fraction of equity, a currency amount, a multiple or a
count, and the four are off by orders of magnitude from each other.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.portfolio.daily import TradingDay
from aqrp.portfolio.enums import PositionModel
from aqrp.portfolio.errors import RiskConfigurationError
from aqrp.portfolio.margin import MarginModel, SpecLeverageMargin
from aqrp.portfolio.metadata import InstrumentRegistry
from aqrp.portfolio.valuation import Valuation

if TYPE_CHECKING:
    from aqrp.portfolio.correlation import CorrelationSource

__all__ = ["PortfolioConfig", "RiskLimits"]


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskLimits:
    """Every portfolio-level limit, each independently configurable.

    A limit left at ``None`` is not enforced and does not appear in a decision's
    rule list. That is different from a limit set to a permissive value: the
    first says nothing was asked for, the second says something was asked for
    and passed, and an audit trail that could not distinguish them would be
    unable to show which rules a run was actually operating under.

    Attributes:
        max_position_quantity: Largest size held in one instrument, in contracts
            or lots.
        max_position_notional: Largest notional held in one instrument, in the
            account currency.
        max_instrument_exposure: Largest absolute exposure to one instrument, as
            a **fraction of equity**. May exceed one where leverage permits.
        max_group_exposure: Largest absolute exposure to one declared group, as
            a fraction of equity.
        max_gross_exposure: Largest sum of absolute exposures, as a fraction of
            equity.
        max_net_exposure: Largest absolute *net* exposure, as a fraction of
            equity. Absolute on purpose: a book net short by twice its capital
            is as exposed as one net long by twice.
        max_leverage: Largest gross notional as a multiple of equity. Distinct
            from the margin check: margin asks whether the account *can* fund
            the position, this asks whether it *should*.
        max_capital_allocation: Largest committed margin as a fraction of
            equity.
        max_open_positions: Largest number of instruments held at once.
        max_concentration: Largest single instrument's share of **gross
            exposure**, in ``(0, 1]``. A fraction of gross rather than of equity,
            because concentration is a question about the shape of the book.
        max_order_risk: Largest loss one order may risk if its stop is reached,
            as a fraction of equity, in ``(0, 1]``. Enforceable only for an
            order that declares a stop; an order without one is reported as
            unmeasurable rather than passed.
        max_portfolio_risk: Largest total loss the open book plus the proposed
            order may risk if every stop is reached, as a fraction of equity, in
            ``(0, 1]``.
        max_daily_loss: Largest loss inside one trading day, as a fraction of
            the day's starting equity, in ``(0, 1]``. Breaching it halts.
        max_drawdown: Largest fall from peak equity, as a fraction of the peak,
            in ``(0, 1]``. Breaching it halts.
        margin_buffer: Fraction of free margin to hold back from the margin
            check, in ``[0, 1)``. ``0.0`` permits an order that consumes the
            last currency unit of margin, which is arithmetic rather than a
            plausible account.
        warning_ratio: Share of a limit at which the portfolio reports
            :attr:`~aqrp.portfolio.enums.RiskState.WARNING`, in ``(0, 1]``.
            Nothing is refused for a warning; it exists so a study can see how
            long a run spent near its limits, which an equity curve does not
            show.
        allow_reducing_when_halted: Whether a halted portfolio still permits
            protective exits. Default true, and turning it off traps every
            position that caused the halt.
        require_complete_valuation: Whether an unvaluable position blocks
            risk-increasing orders. Default true: a limit checked against a
            total that is missing a position is not a limit.

    Example:
        >>> limits = RiskLimits(max_gross_exposure=1.0, max_drawdown=0.2)
        >>> limits.configured()
        ('max_drawdown', 'max_gross_exposure')
        >>> RiskLimits(max_leverage=-1.0)
        Traceback (most recent call last):
            ...
        aqrp.portfolio.errors.RiskConfigurationError: a risk limit must be a positive, ...
    """

    max_position_quantity: float | None = None
    max_position_notional: float | None = None
    max_instrument_exposure: float | None = None
    max_group_exposure: float | None = None
    max_gross_exposure: float | None = None
    max_net_exposure: float | None = None
    max_leverage: float | None = None
    max_capital_allocation: float | None = None
    max_open_positions: int | None = None
    max_concentration: float | None = None
    max_order_risk: float | None = None
    max_portfolio_risk: float | None = None
    max_daily_loss: float | None = None
    max_drawdown: float | None = None
    margin_buffer: float = 0.0
    warning_ratio: float = 0.8
    allow_reducing_when_halted: bool = True
    require_complete_valuation: bool = True

    def __post_init__(self) -> None:
        """Validate every configured limit.

        Raises:
            RiskConfigurationError: If any limit is negative, zero, not finite,
                or - for a limit whose unit is a fraction of something - outside
                ``(0, 1]``. Nothing is repaired: see the module docstring.
        """
        for name in _POSITIVE_LIMITS:
            value = getattr(self, name)
            if value is not None:
                _require_positive(name, float(value))
        for name in _FRACTIONAL_LIMITS:
            value = getattr(self, name)
            if value is not None:
                _require_fraction(name, float(value))
        if self.max_open_positions is not None and (
            self.max_open_positions < 1 or int(self.max_open_positions) != self.max_open_positions
        ):
            message = "the maximum number of open positions must be a whole number of at least one"
            raise RiskConfigurationError(
                message, context={"max_open_positions": repr(self.max_open_positions)}
            )
        if not math.isfinite(self.margin_buffer) or not 0 <= self.margin_buffer < 1:
            message = "the margin buffer must lie in [0, 1)"
            raise RiskConfigurationError(
                message, context={"margin_buffer": repr(self.margin_buffer)}
            )
        _require_fraction("warning_ratio", self.warning_ratio)

    def configured(self) -> tuple[str, ...]:
        """Return the names of every limit that was set, sorted.

        Returns:
            The limit names. Empty for a portfolio enforcing only the margin
            arithmetic.
        """
        return tuple(
            sorted(
                name
                for name in (*_POSITIVE_LIMITS, *_FRACTIONAL_LIMITS, "max_open_positions")
                if getattr(self, name) is not None
            )
        )

    def with_(self, **changes: Any) -> RiskLimits:
        """Return a copy with limits replaced.

        Args:
            **changes: Limits to change.

        Returns:
            A new, revalidated configuration.
        """
        return replace(self, **changes)

    def fingerprint(self) -> dict[str, Any]:
        """Return every limit, for the portfolio's record."""
        return {
            name: getattr(self, name)
            for name in (
                *_POSITIVE_LIMITS,
                *_FRACTIONAL_LIMITS,
                "max_open_positions",
                "margin_buffer",
                "warning_ratio",
                "allow_reducing_when_halted",
                "require_complete_valuation",
            )
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class PortfolioConfig:
    """Everything the portfolio needs before it sees a single event.

    Attributes:
        initial_capital: Starting cash, in the account currency.
        instruments: The instruments the portfolio may hold, with their terms
            and classifications.
        limits: The risk limits in force.
        position_model: Netting or hedging. Netting by default, matching Module
            013 and the domain's portfolio snapshot.
        valuation: How a foreign-currency position is expressed in the account
            currency.
        margin: What a position ties up.
        trading_day: Where one day ends, for the daily loss limit.
        correlation: Where a covariance matrix comes from, ``None`` for a
            portfolio that declared none. Portfolio-variance figures are then
            reported unavailable rather than assumed.
        name: A label for reports, excluded from the fingerprint.

    Example:
        >>> from aqrp.engine.specs import TradingSpec
        >>> config = PortfolioConfig(
        ...     initial_capital=100_000.0,
        ...     instruments=InstrumentRegistry.from_specs(
        ...         {"ES": TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)}
        ...     ),
        ...     limits=RiskLimits(max_leverage=4.0),
        ... )
        >>> config.currency
        'USD'
        >>> config.position_model
        <PositionModel.NETTING: 'netting'>
    """

    initial_capital: float
    instruments: InstrumentRegistry = field(default_factory=InstrumentRegistry)
    limits: RiskLimits = field(default_factory=RiskLimits)
    position_model: PositionModel = PositionModel.NETTING
    valuation: Valuation = field(default_factory=Valuation)
    margin: MarginModel = field(default_factory=SpecLeverageMargin)
    trading_day: TradingDay = field(default_factory=TradingDay)
    correlation: CorrelationSource | None = None
    name: str = ""

    def __post_init__(self) -> None:
        """Validate the configuration as a whole.

        Raises:
            RiskConfigurationError: If the starting capital is not a positive,
                finite number. A run starting at zero can never open a position,
                and one starting at ``nan`` produces an equity curve of ``nan``
                that reads as a plotting bug rather than an accounting one.

        A currency the valuation cannot reach is deliberately *not* fatal here:
        :meth:`unreachable_currencies` names them, the snapshot reports them, and
        the configured :class:`~aqrp.portfolio.enums.MissingRatePolicy` decides
        what happens. A portfolio that refused to be constructed would deny a
        study the ability to measure how much of its book is affected.
        """
        if not math.isfinite(self.initial_capital) or self.initial_capital <= 0:
            message = "initial capital must be a positive, finite number"
            raise RiskConfigurationError(
                message, context={"initial_capital": repr(self.initial_capital)}
            )

    @property
    def currency(self) -> str:
        """Return the currency every figure is reported in."""
        return self.valuation.currency

    @property
    def is_single_currency(self) -> bool:
        """Return whether every declared instrument settles in the account currency."""
        return self.valuation.is_trivial(self.instruments.currencies())

    def unreachable_currencies(self) -> tuple[str, ...]:
        """Return the currencies no rate source can convert, sorted.

        Returns:
            The currencies that would make a position unvaluable, checked
            without applying a fill. Empty for a single-currency portfolio.
        """
        if self.valuation.source is None:
            return tuple(
                currency for currency in self.instruments.currencies() if currency != self.currency
            )
        return ()

    def fingerprint(self) -> dict[str, Any]:
        """Return everything that changes what the portfolio permits.

        Returns:
            A JSON-serialisable mapping. The name is excluded: two portfolios
            that differ only in their label are the same portfolio.
        """
        return {
            "initial_capital": self.initial_capital,
            "position_model": str(self.position_model),
            "limits": self.limits.fingerprint(),
            "valuation": self.valuation.fingerprint(),
            "margin": self.margin.fingerprint(),
            "trading_day": self.trading_day.fingerprint(),
            "instruments": self.instruments.fingerprint(),
            "correlation": (
                {"source": "none"} if self.correlation is None else self.correlation.fingerprint()
            ),
        }

    def with_(self, **changes: Any) -> PortfolioConfig:
        """Return a copy with fields replaced.

        Args:
            **changes: Fields to change.

        Returns:
            A new, revalidated configuration.
        """
        return replace(self, **changes)


#: Limits whose unit is a quantity, a notional, a multiple or a fraction that
#: may legitimately exceed one - a gross exposure of 3x equity is leverage, not
#: an error. Validated as positive and finite, and nothing more.
_POSITIVE_LIMITS: tuple[str, ...] = (
    "max_position_quantity",
    "max_position_notional",
    "max_instrument_exposure",
    "max_group_exposure",
    "max_gross_exposure",
    "max_net_exposure",
    "max_leverage",
    "max_capital_allocation",
)

#: Limits whose unit is a share of something and which are meaningless above
#: one: a concentration of 1.3 would mean one position is 130% of the book, and
#: a drawdown limit of 1.5 would mean the account may lose half again as much as
#: it ever had.
_FRACTIONAL_LIMITS: tuple[str, ...] = (
    "max_concentration",
    "max_order_risk",
    "max_portfolio_risk",
    "max_daily_loss",
    "max_drawdown",
)


def _require_positive(name: str, value: float) -> None:
    """Refuse a limit that is not a positive, finite number.

    Args:
        name: The limit's name, for the message.
        value: The supplied value.

    Raises:
        RiskConfigurationError: If the value is not usable.
    """
    if not math.isfinite(value) or value <= 0:
        message = "a risk limit must be a positive, finite number"
        raise RiskConfigurationError(message, context={"limit": name, "value": repr(value)})


def _require_fraction(name: str, value: float) -> None:
    """Refuse a fractional limit outside ``(0, 1]``.

    Args:
        name: The limit's name, for the message.
        value: The supplied value.

    Raises:
        RiskConfigurationError: If the value is outside the range or not finite.
    """
    if not math.isfinite(value) or not 0 < value <= 1:
        message = "a fractional risk limit must lie in (0, 1]"
        raise RiskConfigurationError(message, context={"limit": name, "value": repr(value)})
