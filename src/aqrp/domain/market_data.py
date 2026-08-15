"""Market data: bars, ticks, quotes and spreads.

Four observations of the same market, at decreasing levels of aggregation:

:class:`Bar`
    Price aggregated over an interval. The atom of the platform's historical
    data and the input to almost every study.
:class:`Tick`
    A single trade print: price and size at an instant.
:class:`Quote`
    The best bid and offer at an instant - what an order would actually meet.
:class:`Spread`
    The measured cost of crossing, derived from a quote and expressed in the
    three units the platform reasons in: price, instrument points, and basis
    points of the mid.

All four validate their invariants at construction, which is a deliberate
trade: validating once at ingestion is cheap, whereas corrupt data reaching an
optimiser produces a plausible-looking result that is wrong and that nothing
downstream can detect.

Invariants enforced here:

* every timestamp is timezone-aware UTC;
* ``low <= open, close <= high`` - a bar whose open lies outside its range is a
  vendor error, not a rare market condition;
* sizes and volumes are non-negative;
* a quote's ask is not below its bid - a crossed book is a feed defect, and
  treating one as tradable manufactures free money in a backtest;
* a series is strictly increasing in time, with no duplicates. Duplicated
  timestamps silently double-count returns.

Bars carry no indicator state and no derived fields. Derived values belong to
the feature layer so they can be recomputed and versioned independently.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar, Self, assert_never, overload

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import DataIntegrityError, SerializationError, ValidationError
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import PriceField, Side
from aqrp.domain.instrument import Instrument
from aqrp.domain.timeframe import Timeframe

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

__all__ = ["Bar", "BarSeries", "Candle", "Quote", "Spread", "Tick"]

#: Basis points in one whole unit, used for relative spread arithmetic.
_BASIS_POINTS = 10_000.0


@dataclass(frozen=True, slots=True)
class Bar(DomainModel):
    """One aggregated price interval.

    Attributes:
        timestamp: The bar's **opening** time in UTC. Opening time is used
            throughout rather than closing time because it is the instant at
            which the bar becomes addressable; a rule referencing a bar by its
            close time is one off-by-one away from look-ahead bias.
        open: First traded price in the interval.
        high: Highest traded price.
        low: Lowest traded price.
        close: Last traded price.
        volume: Traded volume; ``0.0`` when the venue reports none.

    Example:
        >>> from datetime import UTC, datetime
        >>> bar = Bar(
        ...     timestamp=datetime(2026, 8, 3, tzinfo=UTC),
        ...     open=1.0850,
        ...     high=1.0875,
        ...     low=1.0840,
        ...     close=1.0860,
        ...     volume=1200.0,
        ... )
        >>> round(bar.range, 5)
        0.0035
        >>> bar.is_bullish
        True
        >>> Bar.from_dict(bar.to_dict()) == bar
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    def _normalise(self) -> None:
        """Convert the timestamp to UTC.

        Raises:
            ValidationError: If the timestamp is naive.
        """
        object.__setattr__(self, "timestamp", ensure_utc(self.timestamp))

    def _validate(self) -> None:
        """Enforce the OHLC invariants.

        Raises:
            DataIntegrityError: If the OHLC relationships are violated or the
                volume is negative.
        """
        if self.high < self.low:
            message = "bar high is below its low"
            raise DataIntegrityError(
                message,
                context={
                    "timestamp": self.timestamp.isoformat(),
                    "high": self.high,
                    "low": self.low,
                },
            )
        if not (self.low <= self.open <= self.high):
            message = "bar open lies outside the high/low range"
            raise DataIntegrityError(
                message,
                context={
                    "timestamp": self.timestamp.isoformat(),
                    "open": self.open,
                    "high": self.high,
                    "low": self.low,
                },
            )
        if not (self.low <= self.close <= self.high):
            message = "bar close lies outside the high/low range"
            raise DataIntegrityError(
                message,
                context={
                    "timestamp": self.timestamp.isoformat(),
                    "close": self.close,
                    "high": self.high,
                    "low": self.low,
                },
            )
        if self.volume < 0:
            message = "bar volume is negative"
            raise DataIntegrityError(
                message,
                context={"timestamp": self.timestamp.isoformat(), "volume": self.volume},
            )

    @property
    def range(self) -> float:
        """Return ``high - low``, the bar's full traded range."""
        return self.high - self.low

    @property
    def body(self) -> float:
        """Return ``close - open``, signed by direction."""
        return self.close - self.open

    @property
    def is_bullish(self) -> bool:
        """Return whether the bar closed above its open."""
        return self.close > self.open

    def price(self, field: PriceField) -> float:  # noqa: PLR0911 - one arm per closed enum member
        """Return one of the bar's price fields, including derived ones.

        Args:
            field: Which price to read.

        Returns:
            The requested price.

        Raises:
            AssertionError: If a new :class:`PriceField` member is ever added
                without a corresponding arm here. The type checker rejects that
                at build time via :func:`typing.assert_never`; this is the
                runtime backstop for a value that bypassed type checking.
        """
        match field:
            case PriceField.OPEN:
                return self.open
            case PriceField.HIGH:
                return self.high
            case PriceField.LOW:
                return self.low
            case PriceField.CLOSE:
                return self.close
            case PriceField.TYPICAL:
                return (self.high + self.low + self.close) / 3.0
            case PriceField.MEDIAN:
                return (self.high + self.low) / 2.0
            case PriceField.WEIGHTED:
                return (self.high + self.low + 2.0 * self.close) / 4.0
            case _:  # pragma: no cover - unreachable while the enum stays closed
                assert_never(field)


#: The vendor-facing synonym for :class:`Bar`.
#:
#: ``docs/CODING_STANDARDS.md`` fixes *bar* as the platform's term, and a second
#: class would be duplication with two sets of invariants to keep in step. This
#: alias exists so that code written against a vendor's "candle" vocabulary
#: reads naturally without any conversion ever being needed - it is the same
#: object, not a parallel type.
#: A plain assignment rather than a ``type`` alias, deliberately: ``Candle`` must
#: remain *callable*, so ``Candle(timestamp=..., open=...)`` constructs a
#: :class:`Bar`. A PEP 695 alias would be a lazily-evaluated alias object and
#: could only be used in annotations.
Candle = Bar


@dataclass(frozen=True, slots=True)
class Tick(DomainModel):
    """A single trade print.

    Attributes:
        timestamp: When the trade occurred, UTC.
        price: The traded price.
        size: The traded quantity.
        aggressor: Which side initiated the trade, when the venue reports it.
            Order-flow features depend on this; ``None`` means the feed did not
            say, which is different from the trade being passive.

    Example:
        >>> from datetime import UTC, datetime
        >>> tick = Tick(timestamp=datetime(2026, 8, 3, tzinfo=UTC), price=1.0850, size=10.0)
        >>> tick.notional
        10.85
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    timestamp: datetime
    price: float
    size: float = 0.0
    aggressor: Side | None = None

    def _normalise(self) -> None:
        """Convert the timestamp to UTC.

        Raises:
            ValidationError: If the timestamp is naive.
        """
        object.__setattr__(self, "timestamp", ensure_utc(self.timestamp))

    def _validate(self) -> None:
        """Reject a non-positive price or a negative size.

        Raises:
            DataIntegrityError: If the print is not a possible trade.
        """
        if self.price <= 0:
            message = "tick price must be positive"
            raise DataIntegrityError(
                message,
                context={"timestamp": self.timestamp.isoformat(), "price": self.price},
            )
        if self.size < 0:
            message = "tick size is negative"
            raise DataIntegrityError(
                message,
                context={"timestamp": self.timestamp.isoformat(), "size": self.size},
            )

    @property
    def notional(self) -> float:
        """Return ``price * size``, the traded value in quote currency."""
        return self.price * self.size


@dataclass(frozen=True, slots=True)
class Quote(DomainModel):
    """The best bid and offer at an instant.

    A quote is what an order actually meets, and it is the only honest basis
    for an execution model: filling a backtest at the last traded price assumes
    a spread of zero, which is the single most common way a backtest overstates
    a strategy.

    Attributes:
        timestamp: When the quote was observed, UTC.
        bid: Best price a buyer is offering.
        ask: Best price a seller is asking.
        bid_size: Quantity available at the bid.
        ask_size: Quantity available at the ask.

    Example:
        >>> from datetime import UTC, datetime
        >>> quote = Quote(timestamp=datetime(2026, 8, 3, tzinfo=UTC), bid=1.0849, ask=1.0851)
        >>> round(quote.mid, 5)
        1.085
        >>> round(quote.spread, 5)
        0.0002
        >>> round(quote.spread_bps, 3)
        1.843
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    timestamp: datetime
    bid: float
    ask: float
    bid_size: float = 0.0
    ask_size: float = 0.0

    def _normalise(self) -> None:
        """Convert the timestamp to UTC.

        Raises:
            ValidationError: If the timestamp is naive.
        """
        object.__setattr__(self, "timestamp", ensure_utc(self.timestamp))

    def _validate(self) -> None:
        """Reject non-positive prices, negative sizes and a crossed book.

        Raises:
            DataIntegrityError: If the quote is not a possible market state. A
                crossed book (``ask < bid``) is a feed defect; accepting one
                would let a backtest buy below the price it simultaneously
                sells at.
        """
        if self.bid <= 0 or self.ask <= 0:
            message = "quote prices must be positive"
            raise DataIntegrityError(
                message,
                context={
                    "timestamp": self.timestamp.isoformat(),
                    "bid": self.bid,
                    "ask": self.ask,
                },
            )
        if self.ask < self.bid:
            message = "quote is crossed: ask is below bid"
            raise DataIntegrityError(
                message,
                context={
                    "timestamp": self.timestamp.isoformat(),
                    "bid": self.bid,
                    "ask": self.ask,
                },
            )
        if self.bid_size < 0 or self.ask_size < 0:
            message = "quote sizes are negative"
            raise DataIntegrityError(
                message,
                context={
                    "timestamp": self.timestamp.isoformat(),
                    "bid_size": self.bid_size,
                    "ask_size": self.ask_size,
                },
            )

    @property
    def mid(self) -> float:
        """Return the midpoint between bid and ask."""
        return (self.bid + self.ask) / 2.0

    @property
    def spread(self) -> float:
        """Return the absolute spread in price units."""
        return self.ask - self.bid

    @property
    def spread_bps(self) -> float:
        """Return the spread in basis points of the mid.

        Basis points make spreads comparable across instruments whose price
        levels differ by orders of magnitude - which absolute spread does not.
        """
        return (self.spread / self.mid) * _BASIS_POINTS

    @property
    def imbalance(self) -> float:
        """Return the size imbalance in ``[-1, 1]``.

        Positive means more size on the bid. Returns ``0.0`` when the feed
        reports no sizes, which is the neutral reading rather than a division
        by zero.
        """
        total = self.bid_size + self.ask_size
        if total <= 0:
            return 0.0
        return (self.bid_size - self.ask_size) / total

    def price_for(self, side: Side) -> float:
        """Return the price an aggressive order of this side would meet.

        Args:
            side: The order side.

        Returns:
            The ask for a buy, the bid for a sell. This is the calculation an
            execution model performs, written once here so no caller has to
            remember which way round it goes.
        """
        return self.ask if side is Side.BUY else self.bid


@dataclass(frozen=True, slots=True)
class Spread(DomainModel):
    """A measured cost of crossing, in every unit the platform reasons in.

    Held as its own model rather than computed ad hoc because the three units
    are not interchangeable and mixing them is a real error: an execution model
    is calibrated in points, a report is written in basis points, and the
    engine settles in price units.

    Attributes:
        timestamp: When the measurement was taken, UTC.
        absolute: Spread in price units.
        points: Spread in instrument ticks.
        basis_points: Spread in basis points of the mid.
        symbol: The instrument measured.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import AssetClass
        >>> eurusd = Instrument("EURUSD", AssetClass.FX, tick_size=0.00001)
        >>> quote = Quote(datetime(2026, 8, 3, tzinfo=UTC), bid=1.0849, ask=1.0851)
        >>> spread = Spread.from_quote(quote, eurusd)
        >>> round(spread.points)
        20
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    timestamp: datetime
    absolute: float
    points: float
    basis_points: float
    symbol: str = ""

    def _normalise(self) -> None:
        """Convert the timestamp to UTC.

        Raises:
            ValidationError: If the timestamp is naive.
        """
        object.__setattr__(self, "timestamp", ensure_utc(self.timestamp))

    def _validate(self) -> None:
        """Reject a negative spread.

        Raises:
            DataIntegrityError: If any measure is negative. A negative spread
                means the quote it came from was crossed.
        """
        if self.absolute < 0 or self.points < 0 or self.basis_points < 0:
            message = "spread measures cannot be negative"
            raise DataIntegrityError(
                message,
                context={
                    "timestamp": self.timestamp.isoformat(),
                    "absolute": self.absolute,
                    "points": self.points,
                    "basis_points": self.basis_points,
                },
            )

    @classmethod
    def from_quote(cls, quote: Quote, instrument: Instrument) -> Self:
        """Measure the spread implied by a quote.

        Args:
            quote: The observed quote.
            instrument: The instrument, for its tick size.

        Returns:
            The spread in all three units.
        """
        return cls(
            timestamp=quote.timestamp,
            absolute=quote.spread,
            points=quote.spread / instrument.tick_size,
            basis_points=quote.spread_bps,
            symbol=instrument.symbol,
        )


class BarSeries:
    """An ordered, immutable sequence of bars for one instrument and timeframe.

    The series owns its instrument and timeframe so that no downstream function
    needs a second argument to know what it is looking at - and so that mixing
    two instruments in one calculation is impossible rather than merely
    discouraged.

    Example:
        >>> from datetime import UTC, datetime, timedelta
        >>> from aqrp.domain.enums import AssetClass
        >>> instrument = Instrument("EURUSD", AssetClass.FX, tick_size=0.00001)
        >>> start = datetime(2026, 8, 3, tzinfo=UTC)
        >>> bars = [
        ...     Bar(timestamp=start + timedelta(hours=i), open=1.0, high=1.1, low=0.9, close=1.05)
        ...     for i in range(3)
        ... ]
        >>> series = BarSeries(instrument, Timeframe.parse("1h"), bars)
        >>> len(series)
        3
        >>> series.start == start
        True
        >>> BarSeries.from_dict(series.to_dict()) == series
        True
    """

    __slots__ = ("_bars", "_instrument", "_timeframe")

    #: Serialised shape version, mirroring :attr:`DomainModel.SCHEMA_VERSION`.
    SCHEMA_VERSION: ClassVar[int] = 1

    def __init__(
        self,
        instrument: Instrument,
        timeframe: Timeframe,
        bars: Sequence[Bar],
        *,
        validate: bool = True,
    ) -> None:
        """Build a series.

        Args:
            instrument: The instrument the bars belong to.
            timeframe: The bar interval.
            bars: The bars, in ascending time order.
            validate: Check ordering. Only set to ``False`` for a series that
                was produced by this class from an already-validated one - for
                example by :meth:`slice_between` - where re-checking is pure
                overhead on a hot path.

        Raises:
            DataIntegrityError: If the bars are not strictly increasing in time.
        """
        self._instrument = instrument
        self._timeframe = timeframe
        self._bars: tuple[Bar, ...] = tuple(bars)
        if validate:
            self._validate_ordering()

    @property
    def instrument(self) -> Instrument:
        """Return the instrument these bars describe."""
        return self._instrument

    @property
    def timeframe(self) -> Timeframe:
        """Return the bar interval."""
        return self._timeframe

    @property
    def bars(self) -> tuple[Bar, ...]:
        """Return the bars as an immutable tuple."""
        return self._bars

    @property
    def start(self) -> datetime | None:
        """Return the first bar's timestamp, or ``None`` when empty."""
        return self._bars[0].timestamp if self._bars else None

    @property
    def end(self) -> datetime | None:
        """Return the last bar's timestamp, or ``None`` when empty."""
        return self._bars[-1].timestamp if self._bars else None

    def closes(self) -> tuple[float, ...]:
        """Return every closing price, in order.

        Returns:
            A tuple of closes - the input to most indicator calculations.
        """
        return tuple(bar.close for bar in self._bars)

    def prices(self, field: PriceField = PriceField.CLOSE) -> tuple[float, ...]:
        """Return one price field across the series.

        Args:
            field: Which price to extract.

        Returns:
            A tuple of prices, in order.
        """
        return tuple(bar.price(field) for bar in self._bars)

    def slice_between(self, start: datetime, end: datetime) -> BarSeries:
        """Return the sub-series within a half-open interval.

        Args:
            start: Inclusive lower bound.
            end: Exclusive upper bound. The interval is half-open so that
                consecutive slices tile the series exactly once - the property
                that walk-forward splitting depends on to avoid leaking one bar
                between train and test.

        Returns:
            A new series over the same instrument and timeframe.

        Raises:
            ValidationError: If either bound is naive, or ``end`` precedes
                ``start``.
        """
        lower = ensure_utc(start)
        upper = ensure_utc(end)
        if upper < lower:
            message = "slice end precedes its start"
            raise ValidationError(
                message, context={"start": lower.isoformat(), "end": upper.isoformat()}
            )
        selected = [bar for bar in self._bars if lower <= bar.timestamp < upper]
        return BarSeries(self._instrument, self._timeframe, selected, validate=False)

    def to_dict(self) -> dict[str, Any]:
        """Render the series as a JSON-ready mapping.

        Returns:
            A mapping carrying the instrument, the timeframe and every bar.
            Bars are the bulk of the payload, so they are stored as a list of
            objects rather than a columnar form; columnar storage is Module
            004's concern, where the volumes justify it.
        """
        return {
            "instrument": self._instrument.to_dict(),
            "timeframe": self._timeframe.to_dict(),
            "bars": [bar.to_dict() for bar in self._bars],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> Self:
        """Reconstruct a series from a mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed series, revalidated.

        Raises:
            SerializationError: If a required key is missing or malformed.
            DataIntegrityError: If the stored bars are not strictly increasing.
        """
        missing = {"instrument", "timeframe", "bars"} - set(payload)
        if missing:
            message = "bar series payload is missing required keys"
            raise SerializationError(
                message, context={"missing": sorted(missing), "found": sorted(payload)}
            )
        return cls(
            Instrument.from_dict(payload["instrument"]),
            Timeframe.from_dict(payload["timeframe"]),
            [Bar.from_dict(item) for item in payload["bars"]],
        )

    def fingerprint(self) -> str:
        """Return a stable content digest of the whole series.

        Returns:
            A lowercase hex digest. Recorded with a result so a re-run against
            changed data is detected rather than silently producing a different
            number.
        """
        from aqrp.utils.hashing import hash_value  # noqa: PLC0415 - avoids an import-time cost

        return hash_value(self.to_dict())

    def _validate_ordering(self) -> None:
        """Verify strictly increasing timestamps.

        Raises:
            DataIntegrityError: On the first out-of-order or duplicated
                timestamp, naming the offending index so the source row can be
                found without re-running the ingestion.
        """
        previous: datetime | None = None
        for index, bar in enumerate(self._bars):
            if previous is not None and bar.timestamp <= previous:
                message = "bar series is not strictly increasing in time"
                raise DataIntegrityError(
                    message,
                    context={
                        "symbol": self._instrument.symbol,
                        "timeframe": self._timeframe.canonical,
                        "index": index,
                        "previous": previous.isoformat(),
                        "current": bar.timestamp.isoformat(),
                    },
                )
            previous = bar.timestamp

    @overload
    def __getitem__(self, index: int) -> Bar: ...

    @overload
    def __getitem__(self, index: slice) -> BarSeries: ...

    def __getitem__(self, index: int | slice) -> Bar | BarSeries:
        """Index a bar, or slice into a new series."""
        if isinstance(index, slice):
            return BarSeries(self._instrument, self._timeframe, self._bars[index], validate=False)
        return self._bars[index]

    def __iter__(self) -> Iterator[Bar]:
        """Iterate bars in time order."""
        return iter(self._bars)

    def __len__(self) -> int:
        """Return the number of bars."""
        return len(self._bars)

    def __eq__(self, other: object) -> bool:
        """Compare instrument, timeframe and every bar."""
        if not isinstance(other, BarSeries):
            return NotImplemented
        return (
            self._instrument == other._instrument
            and self._timeframe == other._timeframe
            and self._bars == other._bars
        )

    def __hash__(self) -> int:
        """Hash the instrument, timeframe and bars.

        A series is immutable, so hashing it is safe and lets one be used as a
        cache key for a derived computation.
        """
        return hash((self._instrument, self._timeframe, self._bars))

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        start, end = self.start, self.end
        span = f"{start.isoformat()}..{end.isoformat()}" if start and end else "empty"
        return (
            f"BarSeries(symbol={self._instrument.symbol!r}, "
            f"timeframe={self._timeframe.canonical!r}, bars={len(self._bars)}, span={span})"
        )
