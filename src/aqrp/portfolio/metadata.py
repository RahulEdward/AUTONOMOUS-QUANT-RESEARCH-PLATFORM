"""What the portfolio knows about the instruments it holds.

Module 013's :class:`~aqrp.engine.specs.TradingSpec` says what one contract is
worth and what the venue will accept. A portfolio needs two more things it does
not carry: what *group* an instrument belongs to, so exposure can be aggregated
above the level of a symbol, and confirmation that the instrument is one the
portfolio was told about at all.

**Nothing here is inferred.** A symbol with no declared group reports
:data:`UNKNOWN`, and every aggregate that would have used it says so. The
alternative - guessing a sector from a ticker, or an asset class from a symbol's
length - produces a classification that is right often enough to be trusted and
wrong often enough to matter, and there is no way to tell which from the output.

**An unknown instrument is refused, not defaulted.** Module 013 falls back to a
generic specification for an undeclared symbol, and warns; that is right for an
engine whose job is to replay whatever it is handed. It is wrong here, because
the generic specification has a contract size of one, and a position sized
against that is wrong by five orders of magnitude for spot FX while looking
entirely plausible in the output.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from aqrp.portfolio.errors import PortfolioIntegrityError, RiskConfigurationError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from aqrp.engine.specs import TradingSpec

__all__ = ["UNKNOWN", "InstrumentMetadata", "InstrumentRegistry"]

#: What an unavailable classification reports. A string rather than ``None`` so
#: it survives into a grouped exposure report as a visible bucket: a book that
#: is 40% unclassified should look like one.
UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True, kw_only=True)
class InstrumentMetadata:
    """One instrument's trading terms and its classification.

    Attributes:
        spec: The venue and contract terms, from Module 013.
        group: Sector, bucket or theme this instrument belongs to, for grouped
            exposure limits. :data:`UNKNOWN` when the caller declared none.
        tags: Free-form labels, excluded from equality so annotating a registry
            does not change a run's identity.

    Example:
        >>> from aqrp.engine.specs import TradingSpec
        >>> meta = InstrumentMetadata(spec=TradingSpec.equity("AAPL"), group="technology")
        >>> meta.symbol
        'AAPL'
        >>> meta.currency
        'USD'
        >>> meta.asset_class
        'equity'
        >>> InstrumentMetadata(spec=TradingSpec.equity("XYZ")).group
        'unknown'
    """

    spec: TradingSpec
    group: str = UNKNOWN
    tags: dict[str, str] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Normalise the group label.

        Raises:
            RiskConfigurationError: If the group is blank. An empty string and
                the word ``unknown`` mean different things to a reader of a
                grouped exposure report - one says nothing was declared, the
                other says a bucket exists with no name - and only one of them
                is true here.
        """
        cleaned = self.group.strip().lower()
        if not cleaned:
            message = "an instrument group must be a non-empty label, or omitted entirely"
            raise RiskConfigurationError(message, context={"symbol": self.spec.symbol})
        object.__setattr__(self, "group", cleaned)

    @property
    def symbol(self) -> str:
        """Return the instrument's canonical symbol."""
        return self.spec.symbol

    @property
    def currency(self) -> str:
        """Return the currency profit and loss accrues in."""
        return self.spec.instrument.quote_currency

    @property
    def asset_class(self) -> str:
        """Return the instrument family, as declared on the contract."""
        return str(self.spec.instrument.asset_class)

    @property
    def is_classified(self) -> bool:
        """Return whether a group was declared."""
        return self.group != UNKNOWN

    def fingerprint(self) -> dict[str, object]:
        """Return the metadata's identity, for a run's record."""
        return {
            "symbol": self.symbol,
            "group": self.group,
            "asset_class": self.asset_class,
            "currency": self.currency,
            "spec": self.spec.fingerprint(),
        }


class InstrumentRegistry:
    """Every instrument the portfolio is permitted to hold.

    Example:
        >>> from aqrp.engine.specs import TradingSpec
        >>> registry = InstrumentRegistry.of(
        ...     InstrumentMetadata(spec=TradingSpec.equity("AAPL"), group="technology"),
        ...     InstrumentMetadata(spec=TradingSpec.equity("MSFT"), group="technology"),
        ... )
        >>> registry.symbols
        ('AAPL', 'MSFT')
        >>> registry.require("AAPL").group
        'technology'
        >>> registry.groups()
        ('technology',)
    """

    __slots__ = ("_entries",)

    def __init__(self, entries: Mapping[str, InstrumentMetadata] | None = None) -> None:
        """Build a registry.

        Args:
            entries: Metadata keyed by symbol. The key is ignored in favour of
                the metadata's own symbol, so a mapping cannot disagree with
                itself.
        """
        self._entries: dict[str, InstrumentMetadata] = {}
        for entry in (entries or {}).values():
            self._entries[entry.symbol] = entry

    @classmethod
    def of(cls, *entries: InstrumentMetadata) -> InstrumentRegistry:
        """Build a registry from metadata values.

        Args:
            *entries: The instruments.

        Returns:
            The registry.

        Raises:
            RiskConfigurationError: If a symbol appears twice with different
                terms. Two specifications for one instrument means every figure
                computed from it depends on which one was reached first.
        """
        registry = cls()
        for entry in entries:
            existing = registry._entries.get(entry.symbol)
            if existing is not None and existing != entry:
                message = "an instrument is declared twice with different terms"
                raise RiskConfigurationError(message, context={"symbol": entry.symbol})
            registry._entries[entry.symbol] = entry
        return registry

    @classmethod
    def from_specs(
        cls, specs: Mapping[str, TradingSpec], *, groups: Mapping[str, str] | None = None
    ) -> InstrumentRegistry:
        """Build a registry from Module 013 trading terms.

        Args:
            specs: The trading terms, keyed by symbol.
            groups: Group label per symbol. A symbol absent from this mapping
                reports :data:`UNKNOWN` rather than being assigned one.

        Returns:
            The registry.
        """
        labels = groups or {}
        return cls.of(
            *(
                InstrumentMetadata(spec=spec, group=labels.get(symbol, UNKNOWN))
                for symbol, spec in sorted(specs.items())
            )
        )

    def __len__(self) -> int:
        """Return how many instruments are declared."""
        return len(self._entries)

    def __contains__(self, symbol: object) -> bool:
        """Return whether an instrument is declared."""
        return symbol in self._entries

    def __iter__(self) -> Iterator[InstrumentMetadata]:
        """Iterate the instruments in symbol order, for determinism."""
        return iter(self._entries[symbol] for symbol in sorted(self._entries))

    @property
    def symbols(self) -> tuple[str, ...]:
        """Return the declared symbols, sorted."""
        return tuple(sorted(self._entries))

    def get(self, symbol: str) -> InstrumentMetadata | None:
        """Return one instrument's metadata, or ``None`` when undeclared.

        Args:
            symbol: The instrument.

        Returns:
            The metadata, or ``None``.
        """
        return self._entries.get(symbol)

    def require(self, symbol: str) -> InstrumentMetadata:
        """Return one instrument's metadata, refusing an undeclared symbol.

        Args:
            symbol: The instrument.

        Returns:
            The metadata.

        Raises:
            PortfolioIntegrityError: If the instrument was never declared. A
                portfolio that accepted a fill in an unknown instrument would
                have to guess its contract size, and every figure it derived
                from that guess would look exactly as authoritative as the rest.
        """
        entry = self._entries.get(symbol)
        if entry is None:
            message = "the portfolio holds no metadata for this instrument"
            raise PortfolioIntegrityError(
                message, context={"symbol": symbol, "declared": list(self.symbols)}
            )
        return entry

    def groups(self) -> tuple[str, ...]:
        """Return every declared group, sorted, including :data:`UNKNOWN`."""
        return tuple(sorted({entry.group for entry in self._entries.values()}))

    def currencies(self) -> tuple[str, ...]:
        """Return every currency the declared instruments settle in, sorted."""
        return tuple(sorted({entry.currency for entry in self._entries.values()}))

    def fingerprint(self) -> list[dict[str, object]]:
        """Return every instrument's identity, in symbol order."""
        return [self._entries[symbol].fingerprint() for symbol in sorted(self._entries)]

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"InstrumentRegistry(symbols={list(self.symbols)})"
