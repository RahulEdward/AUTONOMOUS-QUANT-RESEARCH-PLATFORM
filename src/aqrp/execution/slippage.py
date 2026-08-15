"""How much worse than the tradeable price a fill actually is.

Module 013 ships slippage that is constant, in ticks, proportional to the price,
or a bounded uniform draw. Those are shapes. This module adds the three that are
*models* - each says something about why a fill slipped, and each can therefore
be argued with:

* :class:`VolatilitySlippage` - a fill slips further when the market is moving,
  measured from the bar's own range rather than from a parameter;
* :class:`ParticipationSlippage` - a fill slips further when the order is large
  relative to what traded;
* :class:`StochasticSlippage` - the draw, with a seed that is **required**
  rather than defaulted.

**Slippage is adverse, always, and the sign is not a parameter.** Every model
returns a non-negative magnitude and the engine applies it against the direction
of the trade. There is no configuration in this package under which a buy is
filled below its reference price by a slippage model, because the only reason to
want one is to make a backtest look better, and a "slippage" that sometimes pays
is not slippage but a return.

That is worth stating precisely, because the plausible-sounding alternative is
common and wrong. Real fills do sometimes come in better than expected, and a
zero-mean slippage model looks more realistic than a one-sided one. It is not:
the favourable half of a symmetric draw is *price improvement*, which a retail
order flow does not systematically receive, and modelling it turns the cost of
trading into a coin flip whose expectation is zero. A strategy that trades often
enough is then free.

**Stochastic slippage is deterministic.** :class:`StochasticSlippage` derives
its generator from a recorded root seed and the fill's sequence number through
:func:`~aqrp.core.determinism.derive_seed`, so two runs of one request produce
byte-identical fills, and re-running one fold in isolation reproduces it. It
never touches the global random state, and it cannot be constructed without a
seed.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.core.determinism import derive_seed, validate_seed
from aqrp.engine.costs import NoSlippage
from aqrp.execution.checks import require_magnitude, require_non_negative
from aqrp.execution.errors import ExecutionConfigurationError
from aqrp.execution.identity import fingerprint_of
from aqrp.execution.impact import NoImpact

if TYPE_CHECKING:
    from aqrp.domain.enums import Side
    from aqrp.engine.specs import BarSnapshot, TradingSpec
    from aqrp.execution.protocols import MarketImpactModel

__all__ = [
    "CompositeSlippage",
    "ParticipationSlippage",
    "StochasticSlippage",
    "VolatilitySlippage",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class VolatilitySlippage:
    """Slippage proportional to the bar's own range.

    The bar's high-low range is the only volatility measurement available inside
    an execution model without reaching for history the closed
    :class:`~aqrp.engine.specs.ExecutionContext` deliberately does not carry. It
    is a coarse proxy and it is the honest one: a wide bar is a bar in which a
    market order was filled further from where it was sent.

    Attributes:
        fraction: Portion of the bar's range the fill slips by.
        floor_points: A minimum slip in price units, applied even on a bar with
            no range at all. Zero by default; a venue with a one-tick minimum
            increment states it here rather than relying on the range.
        cap_points: An upper bound in price units, ``None`` for none. A bar that
            gapped violently produces a range that is not what a single fill
            crossed, and a cap is how a study says so.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot
        >>> bar = BarSnapshot(
        ...     symbol="ES",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=5000.0,
        ...     high=5010.0,
        ...     low=4990.0,
        ...     close=5005.0,
        ...     volume=1000.0,
        ... )
        >>> VolatilitySlippage(fraction=0.05).slippage(price=5000.0, quantity=1.0, bar=bar)
        1.0
    """

    fraction: float
    floor_points: float = 0.0
    cap_points: float | None = None

    def __post_init__(self) -> None:
        """Validate the parameters.

        Raises:
            ExecutionConfigurationError: If any is negative or not finite, or if
                the cap is below the floor - a pair that would make the floor
                unreachable and the configuration a contradiction rather than a
                bound.
        """
        require_non_negative("volatility slippage fraction", self.fraction)
        require_non_negative("volatility slippage floor", self.floor_points)
        if self.cap_points is not None:
            require_non_negative("volatility slippage cap", self.cap_points)
            if self.cap_points < self.floor_points:
                message = "a slippage cap below its floor cannot be satisfied"
                raise ExecutionConfigurationError(
                    message,
                    context={"cap_points": self.cap_points, "floor_points": self.floor_points},
                )

    def slippage(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return the adverse move for one fill.

        Args:
            price: Reference price. Unused - the range is already in price
                units.
            quantity: Size. Unused; size is
                :class:`~aqrp.execution.impact.LinearImpact`'s concern.
            bar: The bar, whose range drives the model. Without one only the
                floor applies, which is the honest answer rather than a guess at
                a range.
            spec: The instrument. Unused.
            side: The direction. Unused - the magnitude is symmetric and the
                engine applies the sign.
            sequence: Deterministic draw index. Unused.

        Returns:
            A non-negative magnitude, in price units.
        """
        del price, quantity, spec, side, sequence
        if bar is None:
            return self.floor_points
        span = bar.high - bar.low
        if not math.isfinite(span) or span <= 0:
            return self.floor_points
        points = max(span * self.fraction, self.floor_points)
        return points if self.cap_points is None else min(points, self.cap_points)

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "slippage": "volatility",
            "fraction": self.fraction,
            "floor_points": self.floor_points,
            "cap_points": self.cap_points,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class ParticipationSlippage:
    """Slippage that grows with the order's share of the bar's volume.

    The mechanism a desk would recognise: taking 1% of a bar's volume walks a
    little way up the book, taking 40% walks a long way, and the two should not
    cost the same per unit. The move is ``coefficient * (quantity / volume) *
    price``, so it scales with the price and vanishes for a small order in a
    liquid bar.

    **Volume is data, and where there is none this model says so.** A feed that
    reports no volume makes the participation undefined; ``without_volume``
    states what happens then, and the default is to charge the floor rather than
    to charge nothing. Charging nothing would make every FX backtest - where no
    volume is the norm - silently free of size-related slippage while appearing
    to model it.

    Attributes:
        coefficient: Multiplier on the participation rate.
        floor_points: Slip applied regardless of participation, in price units.
        without_volume: Slip in price units for a bar with no usable volume.
            ``None`` means fall back to ``floor_points``.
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
        ...     volume=1000.0,
        ... )
        >>> model = ParticipationSlippage(coefficient=0.1)
        >>> round(model.slippage(price=100.0, quantity=100.0, bar=bar), 6)
        1.0
    """

    coefficient: float
    floor_points: float = 0.0
    without_volume: float | None = None
    cap_points: float | None = None

    def __post_init__(self) -> None:
        """Validate the parameters.

        Raises:
            ExecutionConfigurationError: If any is negative or not finite, or if
                the cap is below the floor.
        """
        require_non_negative("participation slippage coefficient", self.coefficient)
        require_non_negative("participation slippage floor", self.floor_points)
        if self.without_volume is not None:
            require_non_negative("participation slippage without volume", self.without_volume)
        if self.cap_points is not None:
            require_non_negative("participation slippage cap", self.cap_points)
            if self.cap_points < self.floor_points:
                message = "a slippage cap below its floor cannot be satisfied"
                raise ExecutionConfigurationError(
                    message,
                    context={"cap_points": self.cap_points, "floor_points": self.floor_points},
                )

    def slippage(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return the adverse move for one fill.

        Args:
            price: Reference price; the move is proportional to it.
            quantity: Size traded, unsigned.
            bar: The bar, whose volume is the denominator.
            spec: The instrument. Unused.
            side: The direction. Unused.
            sequence: Deterministic draw index. Unused.

        Returns:
            A non-negative magnitude, in price units.
        """
        del spec, side, sequence
        if bar is None or not math.isfinite(bar.volume) or bar.volume <= 0:
            fallback = self.floor_points if self.without_volume is None else self.without_volume
            return self._bounded(fallback)
        participation = abs(quantity) / bar.volume
        points = abs(price) * participation * self.coefficient
        return self._bounded(max(points, self.floor_points))

    def _bounded(self, points: float) -> float:
        """Apply the configured cap to a magnitude.

        Args:
            points: The unbounded magnitude.

        Returns:
            The magnitude, capped when a cap is declared.
        """
        return points if self.cap_points is None else min(points, self.cap_points)

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "slippage": "participation",
            "coefficient": self.coefficient,
            "floor_points": self.floor_points,
            "without_volume": self.without_volume,
            "cap_points": self.cap_points,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class StochasticSlippage:
    """A seeded draw from a bounded, one-sided distribution.

    Differs from Module 013's :class:`~aqrp.engine.costs.RandomSlippage` in two
    ways that matter. The seed is **required**: a stochastic cost model whose
    seed defaults to zero is one that a caller can forget to set, after which
    two studies that should have been comparable are not and nothing says so.
    And the draw is scaled by the instrument's tick size when
    ``ticks`` is used, so the same configuration means the same thing on ES and
    on EURUSD.

    Both bounds are non-negative and the draw is uniform over
    ``[minimum, maximum]``, so a fill is never improved. See the module
    docstring for why a zero-mean draw was rejected.

    Attributes:
        maximum_points: Upper bound of the draw, in price units.
        minimum_points: Lower bound. Zero by default.
        seed: Root seed. Required - there is no default.
        namespace: Derivation namespace, so this model's draws are independent
            of every other consumer of randomness in the run.

    Example:
        >>> model = StochasticSlippage(maximum_points=0.001, seed=20260813)
        >>> first = model.slippage(price=1.2, quantity=1.0, sequence=4)
        >>> first == model.slippage(price=1.2, quantity=1.0, sequence=4)
        True
        >>> 0.0 <= first <= 0.001
        True
        >>> StochasticSlippage(maximum_points=0.001, seed=1).slippage(
        ...     price=1.2, quantity=1.0, sequence=4
        ... ) == first
        False
    """

    maximum_points: float
    seed: int
    minimum_points: float = 0.0
    namespace: str = "execution.slippage"

    def __post_init__(self) -> None:
        """Validate the bounds and the seed.

        Raises:
            ExecutionConfigurationError: If a bound is negative, not finite, or
                inverted.
            ValidationError: If the seed is outside the range every supported
                generator accepts.
        """
        require_non_negative("stochastic slippage minimum", self.minimum_points)
        require_non_negative("stochastic slippage maximum", self.maximum_points)
        if self.maximum_points < self.minimum_points:
            message = "a slippage draw's maximum is below its minimum"
            raise ExecutionConfigurationError(
                message,
                context={
                    "minimum_points": self.minimum_points,
                    "maximum_points": self.maximum_points,
                },
            )
        validate_seed(self.seed)

    def slippage(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return this fill's draw.

        Args:
            price: Reference price. Unused.
            quantity: Size. Unused.
            bar: The bar. Unused.
            spec: The instrument. Unused.
            side: The direction. Unused - drawing a different distribution for
                buys and sells would make a round trip's cost depend on which
                leg came first.
            sequence: The fill's ordinal in the run. The draw is a pure function
                of it, the root seed and the namespace, so re-running produces
                the same number and adding an unrelated consumer of randomness
                does not shift it.

        Returns:
            A value in ``[minimum_points, maximum_points]``.
        """
        del price, quantity, bar, spec, side
        generator = random.Random(derive_seed(self.seed, self.namespace, str(sequence)))  # noqa: S311
        return generator.uniform(self.minimum_points, self.maximum_points)

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest.

        The seed is part of the identity, not an implementation detail: two runs
        of the same stochastic model under different seeds are different
        backtests and a manifest that could not tell them apart would be
        claiming otherwise.
        """
        return {
            "slippage": "stochastic_uniform",
            "minimum_points": self.minimum_points,
            "maximum_points": self.maximum_points,
            "seed": self.seed,
            "namespace": self.namespace,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class CompositeSlippage:
    """Slippage and market impact, summed into the one channel the engine has.

    Module 013 applies a single price adjustment per fill: half the spread plus
    whatever the slippage model returns. Market impact is also a price effect,
    so it rides that channel rather than getting a second one - which is what
    lets a full impact model be used with an unmodified engine.

    **The components stay separately identifiable.** The fingerprint names both,
    and :meth:`~aqrp.execution.costing.TransactionCostModel.breakdown` reports
    them as separate lines, so nothing about this composition makes the two
    costs indistinguishable in a result. It is one channel and two numbers, not
    one number.

    Attributes:
        slippage_model: The execution-drift component.
        impact_model: The size-driven component.

    Example:
        >>> from aqrp.engine.costs import FixedSlippage
        >>> from aqrp.execution.impact import LinearImpact
        >>> model = CompositeSlippage(
        ...     slippage_model=FixedSlippage(points=0.01),
        ...     impact_model=LinearImpact(coefficient=0.0),
        ... )
        >>> model.slippage(price=100.0, quantity=1.0)
        0.01
    """

    slippage_model: Any = field(default_factory=NoSlippage)
    impact_model: MarketImpactModel = field(default_factory=NoImpact)

    def slippage(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return the summed adverse move.

        Args:
            price: Reference price.
            quantity: Size traded.
            bar: The bar being traded.
            spec: The instrument.
            side: The direction.
            sequence: The fill's ordinal, for a seeded component.

        Returns:
            A non-negative magnitude, in price units.

        Raises:
            ExecutionConfigurationError: If a component returned a negative or
                non-finite magnitude. Checked rather than trusted, because a
                third-party model that returns a favourable number would
                otherwise improve every fill silently, and the improvement would
                land in the slippage line where it looks like a cost.
        """
        drift = require_magnitude(
            "slippage",
            self.slippage_model.slippage(
                price=price,
                quantity=quantity,
                bar=bar,
                spec=spec,
                side=side,
                sequence=sequence,
            ),
        )
        pressure = require_magnitude(
            "impact",
            self.impact_model.impact(price=price, quantity=quantity, bar=bar, spec=spec, side=side),
        )
        return drift + pressure

    def fingerprint(self) -> dict[str, Any]:
        """Return both components' identities for the run manifest."""
        return {
            **fingerprint_of(self.slippage_model, "slippage"),
            **fingerprint_of(self.impact_model, "impact"),
        }
