"""How the positions move together, when there is enough data to say.

A portfolio of ten positions that all rise and fall together is one position
with ten commissions. Position-level limits cannot see that; only a measure that
looks at the instruments jointly can, and it needs return data that a portfolio
does not always have.

**Observed and configured correlation are different things and are never
mixed.** :class:`ReturnWindow` estimates a covariance matrix from returns the
portfolio has actually seen. :class:`StaticCorrelation` carries a matrix somebody
supplied. Both satisfy :class:`CorrelationSource`, both report which they are on
every result they produce, and a report that says ``observed`` was measured.

**Nothing is fabricated.** With fewer observations than
``minimum_observations``, the estimate is *unavailable* - a result with
``available=False`` and a reason, not a matrix of zeros and not an identity
matrix. Both of those fillers are worse than nothing: an identity matrix says
the positions are independent, which is the single most flattering assumption a
portfolio risk measure can make, and a study reading it cannot tell it from a
measurement.

**The window only ever holds the past.** Returns are appended when the portfolio
is marked, computed against the previous mark's prices, and the estimator reads
the buffer and nothing else. There is no method that takes a price series, which
is what makes look-ahead unexpressible here rather than merely absent.

Formulas, stated once:

* returns are simple: ``r_t = p_t / p_{t-1} - 1``;
* covariance is the **sample** covariance, dividing by ``n - 1``;
* weights are signed notional over equity, so a short contributes a negative
  weight and a hedge reduces portfolio variance rather than adding to it;
* portfolio variance is ``w' C w`` and volatility is its square root, per period
  - **not** annualised, because the period is the caller's and annualising it
  here would require a convention this module has no business choosing;
* marginal contribution is ``(Sw)_i / sigma`` and component contribution is
  ``w_i (Sw)_i / sigma``, which sum to ``sigma`` exactly.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

import numpy as np

from aqrp.portfolio.errors import RiskConfigurationError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from numpy.typing import NDArray

__all__ = [
    "CorrelationEstimate",
    "CorrelationSource",
    "PortfolioRiskReport",
    "ReturnWindow",
    "RiskContribution",
    "StaticCorrelation",
    "portfolio_risk",
]

#: Fewest observations that make a sample covariance meaningful at all. Two
#: points give a covariance with one degree of freedom, which is arithmetic
#: rather than an estimate; the default asks for enough that the number is not
#: dominated by its own noise, and a caller who disagrees says so.
DEFAULT_MINIMUM_OBSERVATIONS = 30


@dataclass(frozen=True, slots=True, kw_only=True)
class CorrelationEstimate:
    """A covariance matrix and where it came from.

    Attributes:
        symbols: The instruments, in the matrix's row and column order.
        covariance: The covariance matrix, empty when unavailable.
        observations: How many return observations produced it.
        source: ``observed``, ``configured`` or ``unavailable``.
        reason: Why it is unavailable, empty otherwise.

    Example:
        >>> estimate = CorrelationEstimate.unavailable("only 4 observations, 30 required")
        >>> estimate.available
        False
        >>> estimate.source
        'unavailable'
    """

    symbols: tuple[str, ...] = ()
    covariance: NDArray[np.float64] = field(default_factory=lambda: np.zeros((0, 0)))
    observations: int = 0
    source: str = "unavailable"
    reason: str = ""

    @property
    def available(self) -> bool:
        """Return whether an estimate exists."""
        return self.source != "unavailable" and self.covariance.size > 0

    @classmethod
    def unavailable(cls, reason: str) -> CorrelationEstimate:
        """Return the estimate meaning "not enough data to say".

        Args:
            reason: What is missing, for the audit record.

        Returns:
            An unavailable estimate.
        """
        return cls(reason=reason)

    def correlation(self) -> NDArray[np.float64]:
        """Return the correlation matrix implied by the covariance.

        Returns:
            The matrix, or an empty array when unavailable. An instrument with
            zero variance correlates with nothing rather than dividing by zero:
            a constant price has no correlation, and reporting one would be an
            artefact of the arithmetic.
        """
        if not self.available:
            return np.zeros((0, 0))
        deviations = np.sqrt(np.diag(self.covariance))
        outer = np.outer(deviations, deviations)
        result = np.zeros_like(self.covariance)
        np.divide(self.covariance, outer, out=result, where=outer > 0)
        return result

    def index_of(self, symbol: str) -> int:
        """Return an instrument's row in the matrix, or ``-1`` when absent.

        Args:
            symbol: The instrument.

        Returns:
            The index.
        """
        return self.symbols.index(symbol) if symbol in self.symbols else -1


@runtime_checkable
class CorrelationSource(Protocol):
    """Supplies a covariance matrix over a set of instruments."""

    @property
    def name(self) -> str:
        """Return a short identifier, recorded in the portfolio's record."""
        ...

    def estimate(self, symbols: Sequence[str]) -> CorrelationEstimate:
        """Return the covariance over the given instruments.

        Args:
            symbols: The instruments wanted, in the caller's order.

        Returns:
            The estimate, which may be unavailable. A source that knows some of
            the instruments and not others returns unavailable rather than a
            submatrix: a portfolio variance computed over half a book is not a
            portfolio variance.
        """
        ...

    def fingerprint(self) -> dict[str, object]:
        """Return the source's identity and parameters."""
        ...


class ReturnWindow:
    """A bounded ring of observed returns, one column per instrument.

    Example:
        >>> from datetime import UTC, datetime, timedelta
        >>> window = ReturnWindow(size=8, minimum_observations=2)
        >>> start = datetime(2026, 1, 1, tzinfo=UTC)
        >>> for day, price in enumerate([100.0, 101.0, 99.0, 102.0]):
        ...     window.observe(prices={"A": price, "B": price * 2}, at=start + timedelta(days=day))
        >>> estimate = window.estimate(("A", "B"))
        >>> estimate.source
        'observed'
        >>> estimate.observations
        3
        >>> round(float(estimate.correlation()[0, 1]), 6)
        1.0
    """

    __slots__ = ("_maximum", "_minimum", "_previous", "_returns", "_size")

    def __init__(
        self, *, size: int = 256, minimum_observations: int = DEFAULT_MINIMUM_OBSERVATIONS
    ) -> None:
        """Create an empty window.

        Args:
            size: How many observations to retain. Bounded on purpose: a
                covariance over ten years of one-minute bars is a covariance
                over a market that no longer exists, and an unbounded buffer
                would also make the memory of a long run unbounded.
            minimum_observations: Fewest observations before an estimate is
                produced at all.

        Raises:
            RiskConfigurationError: If either is not a positive integer, or the
                window is smaller than the minimum it would have to satisfy.
        """
        if size < 1 or minimum_observations < 1:
            message = "a return window's size and minimum must be positive"
            raise RiskConfigurationError(
                message, context={"size": size, "minimum_observations": minimum_observations}
            )
        if size < minimum_observations:
            message = "a return window cannot hold as many observations as it requires"
            raise RiskConfigurationError(
                message, context={"size": size, "minimum_observations": minimum_observations}
            )
        self._size = size
        self._minimum = minimum_observations
        self._maximum = size
        self._returns: dict[str, deque[float]] = {}
        self._previous: dict[str, float] = {}

    def __len__(self) -> int:
        """Return how many observations the fullest column holds."""
        return max((len(column) for column in self._returns.values()), default=0)

    @property
    def minimum_observations(self) -> int:
        """Return how many observations an estimate requires."""
        return self._minimum

    @property
    def symbols(self) -> tuple[str, ...]:
        """Return the instruments observed so far, sorted."""
        return tuple(sorted(self._returns))

    def observe(self, *, prices: Mapping[str, float], at: datetime) -> None:
        """Append one period's returns, computed against the previous prices.

        Args:
            prices: Price per symbol at this instant.
            at: The instant. Unused by the arithmetic and taken so that a source
                which needs it - a window keyed by session, say - satisfies the
                same call.

        The first observation of an instrument establishes its previous price
        and contributes no return, which is arithmetic rather than a special
        case: a return needs two prices.
        """
        del at
        for symbol in sorted(prices):
            price = prices[symbol]
            if not math.isfinite(price) or price <= 0:
                continue
            previous = self._previous.get(symbol)
            self._previous[symbol] = price
            if previous is None or previous <= 0:
                continue
            column = self._returns.setdefault(symbol, deque(maxlen=self._maximum))
            column.append(price / previous - 1.0)

    def estimate(self, symbols: Sequence[str]) -> CorrelationEstimate:
        """Return the sample covariance over a set of instruments.

        Args:
            symbols: The instruments wanted.

        Returns:
            The estimate, or an unavailable one naming what is missing: an
            instrument the window has never seen, or too few observations shared
            by all of them.
        """
        wanted = tuple(symbols)
        if not wanted:
            return CorrelationEstimate.unavailable("no instruments were requested")
        missing = [symbol for symbol in wanted if symbol not in self._returns]
        if missing:
            return CorrelationEstimate.unavailable(
                f"no observed returns for {', '.join(sorted(missing))}"
            )
        shared = min(len(self._returns[symbol]) for symbol in wanted)
        if shared < self._minimum:
            return CorrelationEstimate.unavailable(
                f"{shared} shared observations, {self._minimum} required"
            )
        matrix = np.vstack(
            [np.fromiter(self._returns[symbol], dtype=np.float64)[-shared:] for symbol in wanted]
        )
        covariance = np.cov(matrix, ddof=1)
        covariance = np.atleast_2d(np.asarray(covariance, dtype=np.float64))
        return CorrelationEstimate(
            symbols=wanted,
            covariance=covariance,
            observations=shared,
            source="observed",
        )

    @property
    def name(self) -> str:
        """Return the source's short identifier."""
        return "observed_returns"

    def fingerprint(self) -> dict[str, object]:
        """Return the window's identity and parameters."""
        return {
            "source": self.name,
            "size": self._size,
            "minimum_observations": self._minimum,
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ReturnWindow(observations={len(self)}, symbols={len(self._returns)})"


@dataclass(frozen=True, slots=True, kw_only=True)
class StaticCorrelation:
    """A covariance matrix somebody supplied, constant across the run.

    What a study uses when it has an external estimate, or when it wants to
    stress a book against an assumed correlation regime. Every estimate it
    produces reports ``configured`` rather than ``observed``, so a report cannot
    present an assumption as a measurement.

    Attributes:
        symbols: The instruments, in the matrix's order.
        volatilities: Per-period standard deviation per instrument, in the same
            order.
        correlations: The correlation matrix, in the same order.

    Example:
        >>> source = StaticCorrelation(
        ...     symbols=("A", "B"),
        ...     volatilities=(0.02, 0.01),
        ...     correlations=((1.0, 0.5), (0.5, 1.0)),
        ... )
        >>> estimate = source.estimate(("A", "B"))
        >>> estimate.source
        'configured'
        >>> round(float(estimate.covariance[0, 1]), 8)
        0.0001
    """

    symbols: tuple[str, ...]
    volatilities: tuple[float, ...]
    correlations: tuple[tuple[float, ...], ...]

    def __post_init__(self) -> None:
        """Validate the supplied matrix.

        Raises:
            RiskConfigurationError: If the shapes disagree, a volatility is
                negative or not finite, a diagonal entry is not one, the matrix
                is not symmetric, or an entry lies outside ``[-1, 1]``. Every
                one of these produces a portfolio variance that is quietly wrong
                rather than obviously so, and a negative variance is the only
                symptom that ever reaches the surface.
        """
        width = len(self.symbols)
        if len(self.volatilities) != width or len(self.correlations) != width:
            message = "a configured correlation must be square and match its instruments"
            raise RiskConfigurationError(
                message,
                context={
                    "symbols": width,
                    "volatilities": len(self.volatilities),
                    "rows": len(self.correlations),
                },
            )
        for symbol, volatility in zip(self.symbols, self.volatilities, strict=True):
            if not math.isfinite(volatility) or volatility < 0:
                message = "a configured volatility must be a non-negative, finite number"
                raise RiskConfigurationError(
                    message, context={"symbol": symbol, "volatility": repr(volatility)}
                )
        for row_index, row in enumerate(self.correlations):
            if len(row) != width:
                message = "a configured correlation must be square"
                raise RiskConfigurationError(
                    message, context={"row": row_index, "width": len(row), "expected": width}
                )
            for column_index, value in enumerate(row):
                if not math.isfinite(value) or not -1.0 <= value <= 1.0:
                    message = "a correlation must lie in [-1, 1]"
                    raise RiskConfigurationError(
                        message,
                        context={"row": row_index, "column": column_index, "value": repr(value)},
                    )
                if row_index == column_index and value != 1.0:
                    message = "a correlation matrix's diagonal must be one"
                    raise RiskConfigurationError(
                        message, context={"index": row_index, "value": value}
                    )
                if value != self.correlations[column_index][row_index]:
                    message = "a correlation matrix must be symmetric"
                    raise RiskConfigurationError(
                        message, context={"row": row_index, "column": column_index}
                    )

    @property
    def name(self) -> str:
        """Return the source's short identifier."""
        return "configured_correlation"

    def estimate(self, symbols: Sequence[str]) -> CorrelationEstimate:
        """Return the covariance implied by the configured correlation.

        Args:
            symbols: The instruments wanted.

        Returns:
            The estimate, or an unavailable one when an instrument was not
            configured.
        """
        wanted = tuple(symbols)
        missing = [symbol for symbol in wanted if symbol not in self.symbols]
        if missing:
            return CorrelationEstimate.unavailable(
                f"no configured correlation for {', '.join(sorted(missing))}"
            )
        indices = [self.symbols.index(symbol) for symbol in wanted]
        volatilities = np.array([self.volatilities[index] for index in indices], dtype=np.float64)
        correlation = np.array(
            [[self.correlations[row][column] for column in indices] for row in indices],
            dtype=np.float64,
        )
        covariance = correlation * np.outer(volatilities, volatilities)
        return CorrelationEstimate(
            symbols=wanted,
            covariance=covariance,
            observations=0,
            source="configured",
        )

    def fingerprint(self) -> dict[str, object]:
        """Return the source's identity and parameters."""
        return {
            "source": self.name,
            "symbols": list(self.symbols),
            "volatilities": list(self.volatilities),
            "correlations": [list(row) for row in self.correlations],
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskContribution:
    """One instrument's share of the portfolio's volatility.

    Attributes:
        symbol: The instrument.
        weight: Signed notional over equity.
        marginal: ``(Sw)_i / sigma`` - how portfolio volatility moves per unit of
            added weight.
        component: ``w_i * marginal`` - this instrument's share of ``sigma``. The
            components sum to ``sigma`` exactly, which is the property that makes
            them a decomposition rather than a set of unrelated numbers.
        fraction: ``component / sigma``, so the fractions sum to one.
    """

    symbol: str
    weight: float
    marginal: float
    component: float
    fraction: float


@dataclass(frozen=True, slots=True, kw_only=True)
class PortfolioRiskReport:
    """What the joint distribution says about the book, or that it says nothing.

    Attributes:
        available: Whether a variance could be computed.
        source: ``observed``, ``configured`` or ``unavailable``.
        observations: How many return observations the estimate rests on.
        variance: Portfolio variance per period.
        volatility: Its square root.
        contributions: One entry per instrument, in symbol order.
        reason: Why it is unavailable, empty otherwise.

    Example:
        >>> PortfolioRiskReport(available=False, reason="no return data").volatility
        0.0
    """

    available: bool = False
    source: str = "unavailable"
    observations: int = 0
    variance: float = 0.0
    volatility: float = 0.0
    contributions: tuple[RiskContribution, ...] = ()
    reason: str = ""

    def contribution_for(self, symbol: str) -> RiskContribution | None:
        """Return one instrument's contribution, or ``None`` when absent.

        Args:
            symbol: The instrument.

        Returns:
            The contribution.
        """
        for entry in self.contributions:
            if entry.symbol == symbol:
                return entry
        return None

    def to_dict(self) -> dict[str, object]:
        """Return the report as a JSON-serialisable mapping."""
        return {
            "available": self.available,
            "source": self.source,
            "observations": self.observations,
            "variance": self.variance,
            "volatility": self.volatility,
            "reason": self.reason,
            "contributions": [
                {
                    "symbol": entry.symbol,
                    "weight": entry.weight,
                    "marginal": entry.marginal,
                    "component": entry.component,
                    "fraction": entry.fraction,
                }
                for entry in self.contributions
            ],
        }


def portfolio_risk(
    *, weights: Mapping[str, float], source: CorrelationSource | None
) -> PortfolioRiskReport:
    """Decompose a book's volatility across its instruments.

    Args:
        weights: Signed notional over equity, per symbol. A short's weight is
            negative, which is what makes a hedge reduce the variance instead of
            adding to it.
        source: Where the covariance comes from, ``None`` for a portfolio that
            declared none.

    Returns:
        The report, or an unavailable one naming what is missing. Never a report
        with a fabricated matrix: a portfolio risk figure that assumed
        independence would understate a book of correlated positions by exactly
        the amount the measure exists to reveal.

    Example:
        >>> source = StaticCorrelation(
        ...     symbols=("A", "B"),
        ...     volatilities=(0.02, 0.02),
        ...     correlations=((1.0, 1.0), (1.0, 1.0)),
        ... )
        >>> report = portfolio_risk(weights={"A": 0.5, "B": 0.5}, source=source)
        >>> round(report.volatility, 6)
        0.02
        >>> round(sum(entry.component for entry in report.contributions), 6)
        0.02
    """
    if source is None:
        return PortfolioRiskReport(reason="no correlation source is configured")
    symbols = tuple(sorted(weights))
    if not symbols:
        return PortfolioRiskReport(available=True, source=source.name, variance=0.0, volatility=0.0)

    estimate = source.estimate(symbols)
    if not estimate.available:
        return PortfolioRiskReport(source="unavailable", reason=estimate.reason)

    vector = np.array([weights[symbol] for symbol in symbols], dtype=np.float64)
    product = estimate.covariance @ vector
    variance = float(vector @ product)
    if not math.isfinite(variance) or variance < 0:
        return PortfolioRiskReport(
            reason="the covariance produced a negative or non-finite variance"
        )
    volatility = math.sqrt(variance)

    contributions = tuple(
        RiskContribution(
            symbol=symbol,
            weight=float(vector[index]),
            marginal=float(product[index]) / volatility if volatility > 0 else 0.0,
            component=(
                float(vector[index]) * float(product[index]) / volatility if volatility > 0 else 0.0
            ),
            fraction=(
                float(vector[index]) * float(product[index]) / variance if variance > 0 else 0.0
            ),
        )
        for index, symbol in enumerate(symbols)
    )
    return PortfolioRiskReport(
        available=True,
        source=estimate.source,
        observations=estimate.observations,
        variance=variance,
        volatility=volatility,
        contributions=contributions,
    )
