"""Indicator caching: the same key discipline, with the parts an indicator adds.

A parameter sweep over one instrument computes the same average true range for
every candidate that mentions it, and the expensive indicators are exactly the
ones several candidates share. Module 011 already solves the storage half of
that - :class:`~aqrp.features.cache.FeatureCache` is a byte-bounded,
least-recently-used store of read-only columns - so nothing here re-implements
eviction, accounting or statistics.

What an indicator adds is the **key**. Module 011 keys on the specification's
fingerprint and the input's, which covers the factory, the parameters, the
inputs and the shape of the data. Three things it does not cover matter here:

**The version.** Two versions of one convention produce different numbers under
the same name. A key without the version serves the first study's values to the
second, and the second is the one that changed the definition on purpose.

**The instrument and the timeframe.** A :class:`~aqrp.features.context.FeatureContext`
carries bars and not a symbol, and its derived digest is over the row count and
the span. Two instruments loaded over the same span with the same number of bars
have the same derived digest - which is a real case for two currency pairs at
one-minute resolution, and it is the case in which serving one's average true
range for the other is undetectable. So the symbol and the timeframe are named
parts of the key, supplied by the caller who knows them.

**The execution configuration.** The output dtype changes the stored bytes. It
does not change the values, so it is not in the *fingerprint* of a
parameterisation, but it does change what is safe to hand back from a store.

The result::

    cache = IndicatorCache()
    values = cache.compute(bound, context, symbol="EURUSD", timeframe="1m")

A miss computes and stores; a hit returns the stored columns. Multi-output
indicators are stored output by output under the same key, so a Bollinger band's
five columns are five entries and the byte accounting is honest about all five.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.features.cache import DEFAULT_CACHE_BYTES, FeatureCache
from aqrp.features.spec import normalise_params
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    from aqrp.features.cache import CacheStatistics
    from aqrp.features.context import FeatureContext
    from aqrp.indicators.contract import BoundIndicator, IndicatorValues

__all__ = [
    "IndicatorCache",
    "IndicatorCacheKey",
    "indicator_cache_key",
]


@dataclass(frozen=True, slots=True)
class IndicatorCacheKey:
    """Everything that must agree before a cached indicator may be reused.

    Attributes:
        indicator: The indicator's registry name.
        version: The version of the convention that computed it.
        parameters: The complete, validated parameters as sorted pairs.
        inputs: The columns it was computed from, when it read one.
        symbol: The instrument. Supplied by the caller, because a feature
            context carries bars and not a name.
        timeframe: The bar interval, for the same reason.
        dataset: A digest of the input series -
            :meth:`~aqrp.features.context.FeatureContext.fingerprint`.
        execution: A digest of the execution configuration that changes the
            stored bytes rather than the values.

    Example:
        >>> key = IndicatorCacheKey(
        ...     indicator="atr",
        ...     version="1.0.0",
        ...     parameters=(("period", 14),),
        ...     inputs=(),
        ...     symbol="EURUSD",
        ...     timeframe="1m",
        ...     dataset="abc",
        ...     execution="float64",
        ... )
        >>> other = IndicatorCacheKey(**{**key.describe(), "symbol": "GBPUSD"})
        >>> key.digest() != other.digest()
        True
    """

    indicator: str
    version: str
    parameters: tuple[tuple[str, Any], ...]
    inputs: tuple[str, ...]
    symbol: str
    timeframe: str
    dataset: str
    execution: str

    def __post_init__(self) -> None:
        """Normalise the parameters so that two orderings key the same entry."""
        object.__setattr__(self, "parameters", normalise_params(self.parameters))
        object.__setattr__(self, "inputs", tuple(self.inputs))

    def digest(self) -> str:
        """Return the key as a hex digest.

        Returns:
            A digest over every field. Any difference in any of them is a
            different entry, which is the property that makes a stale result
            impossible rather than unlikely.
        """
        return hash_value(self.describe())

    def for_output(self, suffix: str) -> str:
        """Return the storage key of one of an indicator's outputs.

        Args:
            suffix: The output suffix, empty for the primary.

        Returns:
            The digest with the suffix appended, so that a multi-output
            indicator's columns are separate entries under one identity.
        """
        return f"{self.digest()}/{suffix or 'primary'}"

    def describe(self) -> dict[str, Any]:
        """Return the key as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "indicator": self.indicator,
            "version": self.version,
            "parameters": dict(self.parameters),
            "inputs": list(self.inputs),
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "dataset": self.dataset,
            "execution": self.execution,
        }


def indicator_cache_key(
    bound: BoundIndicator,
    context: FeatureContext,
    *,
    symbol: str = "",
    timeframe: str = "",
    execution: str = "float64",
) -> IndicatorCacheKey:
    """Return the key a computed indicator is stored under.

    Args:
        bound: The bound indicator.
        context: The input it was computed from.
        symbol: The instrument. Empty is legitimate for a caller working with
            one series, and dangerous for one working with several - two
            instruments over the same span with the same bar count share a
            derived context digest.
        timeframe: The bar interval.
        execution: A digest of the execution configuration.

    Returns:
        The key.
    """
    return IndicatorCacheKey(
        indicator=bound.name,
        version=bound.version,
        parameters=bound.parameters,
        inputs=bound.inputs,
        symbol=symbol,
        timeframe=timeframe,
        dataset=context.fingerprint(),
        execution=execution,
    )


class IndicatorCache:
    """A byte-bounded store of computed indicator columns.

    Args:
        max_bytes: The ceiling on what the cache holds.

    Storage, eviction and accounting are Module 011's
    :class:`~aqrp.features.cache.FeatureCache`; this adds the key and the
    multi-output handling. A second eviction policy would have been a second
    place for the byte accounting to be wrong.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.features.context import FeatureContext
        >>> from aqrp.indicators import INDICATORS
        >>> stamps = np.arange(
        ...     np.datetime64("2026-01-01T00:00", "ns"),
        ...     np.datetime64("2026-01-01T01:00", "ns"),
        ...     np.timedelta64(1, "m"),
        ... )
        >>> close = np.linspace(100.0, 101.0, len(stamps))
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, close, close + 0.1, close - 0.1, close, np.full(len(stamps), 10.0)
        ... )
        >>> context = FeatureContext(chunk=chunk)
        >>> cache = IndicatorCache(max_bytes=1024 * 1024)
        >>> bound = INDICATORS.bind("sma", period=5)
        >>> cold = cache.compute(bound, context, symbol="EURUSD", timeframe="1m")
        >>> warm = cache.compute(bound, context, symbol="EURUSD", timeframe="1m")
        >>> bool(np.allclose(cold[""], warm[""], equal_nan=True))
        True
        >>> cache.statistics().hits
        1
    """

    __slots__ = ("_store",)

    def __init__(self, max_bytes: int = DEFAULT_CACHE_BYTES) -> None:
        """Initialise an empty cache.

        Raises:
            ValidationError: If the ceiling is not positive.
        """
        self._store = FeatureCache(max_bytes=max_bytes)

    def __len__(self) -> int:
        """Return how many columns the cache holds."""
        return len(self._store)

    @property
    def nbytes(self) -> int:
        """Return how much the held columns occupy."""
        return self._store.nbytes

    def get(self, key: IndicatorCacheKey, suffixes: tuple[str, ...]) -> IndicatorValues | None:
        """Return a cached indicator, or ``None``.

        Args:
            key: The key.
            suffixes: Every output the indicator declares.

        Returns:
            All of the outputs, or ``None`` unless *every* one of them is held.
            A partial hit is treated as a miss: returning some columns and
            recomputing the rest would leave a Bollinger band whose upper band
            came from one build and whose middle line came from another, which
            is a set of columns that never coexisted.
        """
        found: dict[str, NDArray[np.float64]] = {}
        for suffix in suffixes:
            column = self._store.get(key.for_output(suffix))
            if column is None:
                return None
            found[suffix] = column
        return found

    def put(self, key: IndicatorCacheKey, values: IndicatorValues) -> None:
        """Store an indicator's outputs.

        Args:
            key: The key.
            values: Output suffix to values.
        """
        for suffix, column in values.items():
            self._store.put(key.for_output(suffix), column)

    def compute(
        self,
        bound: BoundIndicator,
        context: FeatureContext,
        *,
        symbol: str = "",
        timeframe: str = "",
        execution: str = "float64",
    ) -> IndicatorValues:
        """Return an indicator's values, computing them only on a miss.

        Args:
            bound: The bound indicator.
            context: What it reads.
            symbol: The instrument, for the key.
            timeframe: The bar interval, for the key.
            execution: A digest of the execution configuration, for the key.

        Returns:
            Output suffix to values.

        Raises:
            ValidationError: If the indicator returns an output it did not
                declare, or one of the wrong length.
        """
        key = indicator_cache_key(
            bound, context, symbol=symbol, timeframe=timeframe, execution=execution
        )
        cached = self.get(key, bound.definition.suffixes())
        if cached is not None:
            return cached
        values = bound.compute(context)
        self.put(key, values)
        return values

    def clear(self) -> None:
        """Drop every entry, keeping the counters."""
        self._store.clear()

    def statistics(self) -> CacheStatistics:
        """Return how the cache has behaved.

        Returns:
            The statistics, counted per *column* rather than per indicator - a
            five-output Bollinger band is five lookups, which is what the byte
            ceiling is spent on.
        """
        return self._store.statistics()

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"IndicatorCache({self._store.statistics().summary()})"
