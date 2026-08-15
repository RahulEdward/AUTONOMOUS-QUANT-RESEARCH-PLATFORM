"""What an order's own size does to the price it gets.

Impact is the cost that does not go away when execution improves. Slippage is
the drift between deciding and trading, and a faster route shrinks it; impact is
the market moving because the order is *in* it, and routing cannot help. The two
are separated here for one practical reason: only impact grows with size, so
only a study that keeps them apart can answer whether a rule that works at one
lot survives at a thousand. A blended figure cannot, and the blend is what most
backtests report.

**Three models, and two of them need calibration before they mean anything.**

* :class:`NoImpact` is the deterministic baseline. It is honest for a study at
  sizes far below the bar's volume, and it is a fiction anywhere else.
* :class:`LinearImpact` charges in proportion to participation. Simple, and the
  shape that is right for small participations.
* :class:`SquareRootImpact` is the published square-root law:
  ``coefficient * volatility * sqrt(quantity / volume)``. It is the standard
  functional form and its *coefficient is not*: the constant is venue-,
  instrument- and period-specific, and it has to be estimated from execution
  records the platform does not have.

The module therefore ships the forms and refuses to ship a default constant.
``coefficient`` has no default on either model, so a caller cannot get a number
out of one without having chosen it. This is the whole of the mission's "do not
build a sophisticated proprietary market-impact model without data": the
abstraction is here and future models drop into it without the engine changing,
and what is not here is a fabricated calibration wearing the authority of a
shipped default.

**Volume is required data and is not invented.** Both size-driven models need
the bar's volume as a denominator. Where a feed reports none, ``without_volume``
says what happens, exactly as it does for the participation slippage model, and
the default charges the declared floor rather than nothing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.execution.checks import require_non_negative

if TYPE_CHECKING:
    from aqrp.domain.enums import Side
    from aqrp.engine.specs import BarSnapshot, TradingSpec

__all__ = ["LinearImpact", "NoImpact", "SquareRootImpact"]


@dataclass(frozen=True, slots=True)
class NoImpact:
    """An order that does not move the market.

    The deterministic baseline, and the default everywhere in this package. It
    is a defensible model of a small order in a deep book and a fiction for a
    large one - which is the same thing
    :class:`~aqrp.engine.costs.NoSpread` is, and it is offered for the same
    reason: the alternative is a coefficient nobody chose.

    Example:
        >>> NoImpact().impact(price=100.0, quantity=1_000_000.0)
        0.0
    """

    def impact(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
    ) -> float:
        """Return zero.

        Args:
            price: Reference price. Unused.
            quantity: Size. Unused.
            bar: The bar. Unused.
            spec: The instrument. Unused.
            side: The direction. Unused.

        Returns:
            ``0.0``.
        """
        del price, quantity, bar, spec, side
        return 0.0

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"impact": "none"}


@dataclass(frozen=True, slots=True, kw_only=True)
class LinearImpact:
    """Impact proportional to the order's share of the bar's volume.

    ``coefficient * (quantity / volume) * price``. The right shape at small
    participations and an over-estimate at large ones, where the square-root law
    fits better - which is the trade a caller makes knowingly by choosing this
    one.

    Attributes:
        coefficient: Multiplier on the participation rate. No default: see the
            module docstring.
        floor_points: Impact applied regardless of participation, in price
            units.
        without_volume: Impact in price units for a bar reporting no usable
            volume. ``None`` falls back to ``floor_points``.
        cap_points: Upper bound in price units, ``None`` for none.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot
        >>> bar = BarSnapshot(
        ...     symbol="ES",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=100.0,
        ...     high=100.0,
        ...     low=100.0,
        ...     close=100.0,
        ...     volume=2000.0,
        ... )
        >>> model = LinearImpact(coefficient=0.5)
        >>> round(model.impact(price=100.0, quantity=200.0, bar=bar), 6)
        5.0
    """

    coefficient: float
    floor_points: float = 0.0
    without_volume: float | None = None
    cap_points: float | None = None

    def __post_init__(self) -> None:
        """Validate the parameters.

        Raises:
            ExecutionConfigurationError: If any is negative or not finite.
        """
        require_non_negative("linear impact coefficient", self.coefficient)
        _validate_bounds("linear impact", self.floor_points, self.without_volume, self.cap_points)

    def impact(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
    ) -> float:
        """Return the adverse move this order's size causes.

        Args:
            price: Reference price; the move is proportional to it.
            quantity: Size traded, unsigned.
            bar: The bar, whose volume is the denominator.
            spec: The instrument. Unused.
            side: The direction. Unused - impact is symmetric in this model, and
                a model that charged a buy more than an equivalent sell would be
                asserting an order-flow imbalance it has no data for.

        Returns:
            A non-negative magnitude, in price units.
        """
        del spec, side
        participation = _participation(quantity, bar)
        if participation is None:
            return _bounded(
                self.floor_points if self.without_volume is None else self.without_volume,
                self.cap_points,
            )
        return _bounded(
            max(abs(price) * participation * self.coefficient, self.floor_points), self.cap_points
        )

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "impact": "linear",
            "coefficient": self.coefficient,
            "floor_points": self.floor_points,
            "without_volume": self.without_volume,
            "cap_points": self.cap_points,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class SquareRootImpact:
    """The square-root law: impact grows with the root of participation.

    ``coefficient * volatility * sqrt(quantity / volume) * price``, where
    volatility is the bar's range as a fraction of its price - the only
    volatility measurement available inside the closed execution context, and
    the same proxy :class:`~aqrp.execution.slippage.VolatilitySlippage` uses.

    The functional form is published and widely reproduced. **The coefficient is
    not shipped** and has no default: it is estimated from a venue's own
    execution records, it differs by instrument and by period, and a number
    invented here would be indistinguishable from a measured one at the point
    where somebody quotes the result. See the module docstring.

    Attributes:
        coefficient: Multiplier on the law. No default, deliberately.
        floor_points: Impact applied regardless of size, in price units.
        without_volume: Impact for a bar with no usable volume. ``None`` falls
            back to ``floor_points``.
        cap_points: Upper bound in price units, ``None`` for none.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot
        >>> bar = BarSnapshot(
        ...     symbol="ES",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=100.0,
        ...     high=102.0,
        ...     low=98.0,
        ...     close=100.0,
        ...     volume=400.0,
        ... )
        >>> model = SquareRootImpact(coefficient=1.0)
        >>> round(model.impact(price=100.0, quantity=100.0, bar=bar), 6)
        2.0
    """

    coefficient: float
    floor_points: float = 0.0
    without_volume: float | None = None
    cap_points: float | None = None

    def __post_init__(self) -> None:
        """Validate the parameters.

        Raises:
            ExecutionConfigurationError: If any is negative or not finite.
        """
        require_non_negative("square-root impact coefficient", self.coefficient)
        _validate_bounds(
            "square-root impact", self.floor_points, self.without_volume, self.cap_points
        )

    def impact(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
    ) -> float:
        """Return the adverse move this order's size causes.

        Args:
            price: Reference price.
            quantity: Size traded, unsigned.
            bar: The bar, supplying both the volume and the volatility proxy.
            spec: The instrument. Unused.
            side: The direction. Unused, for the reason
                :class:`LinearImpact` gives.

        Returns:
            A non-negative magnitude, in price units.
        """
        del spec, side
        participation = _participation(quantity, bar)
        if participation is None or bar is None:
            return _bounded(
                self.floor_points if self.without_volume is None else self.without_volume,
                self.cap_points,
            )
        volatility = _relative_range(bar)
        points = abs(price) * self.coefficient * volatility * math.sqrt(participation)
        return _bounded(max(points, self.floor_points), self.cap_points)

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "impact": "square_root",
            "coefficient": self.coefficient,
            "floor_points": self.floor_points,
            "without_volume": self.without_volume,
            "cap_points": self.cap_points,
        }


def _participation(quantity: float, bar: BarSnapshot | None) -> float | None:
    """Return an order's share of a bar's volume.

    Args:
        quantity: Size traded, unsigned.
        bar: The bar.

    Returns:
        The rate, or ``None`` when the bar reports no usable volume - which is
        different from a rate of zero and must not be collapsed into one.
    """
    if bar is None or not math.isfinite(bar.volume) or bar.volume <= 0:
        return None
    if not math.isfinite(quantity):
        return None
    return abs(quantity) / bar.volume


def _relative_range(bar: BarSnapshot) -> float:
    """Return a bar's range as a fraction of its price.

    Args:
        bar: The bar.

    Returns:
        ``(high - low) / close``, or ``0.0`` when the bar has no usable range or
        a non-positive close. Returning zero rather than guessing means the
        impact reduces to the declared floor, which is a stated fallback rather
        than a fabricated volatility.
    """
    span = bar.high - bar.low
    reference = abs(bar.close)
    if not math.isfinite(span) or span <= 0 or reference <= 0:
        return 0.0
    return span / reference


def _bounded(points: float, cap: float | None) -> float:
    """Apply an optional cap to a magnitude.

    Args:
        points: The unbounded magnitude.
        cap: The cap, or ``None``.

    Returns:
        The magnitude, capped when a cap is declared.
    """
    return points if cap is None else min(points, cap)


def _validate_bounds(
    name: str, floor: float, without_volume: float | None, cap: float | None
) -> None:
    """Validate the three bounds every size-driven impact model shares.

    Args:
        name: The model's name, for the message.
        floor: The floor in price units.
        without_volume: The no-volume fallback, or ``None``.
        cap: The cap, or ``None``.

    Raises:
        ExecutionConfigurationError: If any is negative or not finite, or if the
            cap is below the floor.
    """
    from aqrp.execution.errors import (  # noqa: PLC0415 - local to the failure path
        ExecutionConfigurationError,
    )

    require_non_negative(f"{name} floor", floor)
    if without_volume is not None:
        require_non_negative(f"{name} without volume", without_volume)
    if cap is not None:
        require_non_negative(f"{name} cap", cap)
        if cap < floor:
            message = "an impact cap below its floor cannot be satisfied"
            raise ExecutionConfigurationError(
                message, context={"model": name, "cap_points": cap, "floor_points": floor}
            )
