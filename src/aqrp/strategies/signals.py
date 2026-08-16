"""What a rule concluded, recorded before anything is asked of a venue.

A signal is a *statement about the market*: at this instant, for this
instrument, this rule's view is long. An order intent is a *request of a venue*:
buy this much, with this stop, on these terms. Keeping them apart is not
bookkeeping - it is what lets two rules with identical signals and different
sizing be compared, what lets a signal be recorded when the translation produced
no order at all, and what stops "the rule was right" and "the order filled" from
being the same claim.

**A signal has no size, no price limit and no order type.** Everything a venue
would need is in the intent; everything a rule concluded is here. A signal that
carried a quantity would be an order intent under a friendlier name, and the
first thing anybody would do with it is bypass sizing.

**Identifiers are derived, never allocated.** :meth:`StrategySignal.create`
computes the identifier from the signal's own content, so the same rule replayed
over the same bars produces the same identifiers - on another machine, in
another process, and in a run that started from a snapshot. A counter would give
identifiers that depend on how much of the run had already happened, which is
exactly the property a reproducible record must not have.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.strategies.enums import Signal
from aqrp.strategies.errors import StrategyDefinitionError
from aqrp.utils.hashing import hash_value
from aqrp.utils.timeutils import to_utc

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

__all__ = ["StrategySignal", "normalise_metadata"]

#: How many hex characters a derived identifier carries after its prefix.
_DIGEST_LENGTH = 16


def normalise_metadata(metadata: Mapping[str, str] | None) -> tuple[tuple[str, str], ...]:
    """Return free-form annotations in an immutable, order-stable form.

    Args:
        metadata: The annotations, or ``None``.

    Returns:
        The pairs, string-valued and sorted by key. A tuple rather than a
        mapping because a signal and an intent are frozen values that go into a
        content-derived identifier: a mutable dictionary inside one would make
        the identifier a claim about the object at the moment it was hashed
        rather than about the object.

    Example:
        >>> normalise_metadata({"regime": "trend", "bar": 4})
        (('bar', '4'), ('regime', 'trend'))
        >>> normalise_metadata(None)
        ()
    """
    if not metadata:
        return ()
    return tuple(sorted((str(key), str(value)) for key, value in metadata.items()))


@dataclass(frozen=True, slots=True, kw_only=True)
class StrategySignal:
    """One rule's conclusion about one instrument at one instant.

    Attributes:
        signal_id: Content-derived identifier, stable across replays.
        strategy_id: Which rule concluded it.
        strategy_version: Which revision of that rule.
        timestamp: The bar the conclusion was drawn on, UTC. This is the bar the
            rule has *seen*; what the conclusion can execute against is the next
            one, under Module 013's default timing.
        instrument: The symbol the conclusion is about.
        signal: The conclusion.
        reference_price: The price the rule saw when it concluded, for the
            record. Not an instruction: a market order does not trade here, and
            an intent that wants a price limit states one.
        reason: One short phrase saying why, carried to the ledger.
        metadata: Free-form annotations, immutable and sorted.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.strategies.enums import Signal
        >>> signal = StrategySignal.create(
        ...     strategy_id="ma_crossover",
        ...     strategy_version="1.0.0",
        ...     timestamp=datetime(2026, 1, 5, tzinfo=UTC),
        ...     instrument="EURUSD",
        ...     signal=Signal.LONG,
        ...     reference_price=1.1,
        ...     reason="fast crossed above slow",
        ... )
        >>> signal.signal_id.startswith("sig-")
        True
        >>> signal.is_actionable
        True
        >>> signal.signal_id == StrategySignal.create(
        ...     strategy_id="ma_crossover",
        ...     strategy_version="1.0.0",
        ...     timestamp=datetime(2026, 1, 5, tzinfo=UTC),
        ...     instrument="EURUSD",
        ...     signal=Signal.LONG,
        ...     reference_price=1.1,
        ...     reason="fast crossed above slow",
        ... ).signal_id
        True
    """

    signal_id: str
    strategy_id: str
    strategy_version: str
    timestamp: datetime
    instrument: str
    signal: Signal
    reference_price: float | None = None
    reason: str = ""
    metadata: tuple[tuple[str, str], ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        """Validate the signal.

        Raises:
            StrategyDefinitionError: If the conclusion is not a member of
                :class:`~aqrp.strategies.enums.Signal`, the instrument is empty,
                the timestamp is not timezone-aware, or the reference price is
                not a positive, finite number.

                The first check is the one that catches a rule returning
                arithmetic instead of a conclusion - a comparison against a
                ``nan`` indicator, a bare ``bool``, ``None`` from a branch that
                forgot to return. Every one of those would flow into the
                translator and be read as "no target", so a rule that had
                silently stopped concluding anything would look exactly like a
                rule that was holding.

                A naive timestamp is refused rather than assumed to be UTC,
                because a signal an hour out of phase is a signal attributed to
                the wrong bar.
        """
        # Annotated as `object` so the guard survives type narrowing: the whole
        # point of it is a rule that did *not* type-check, and mypy would
        # otherwise prove the branch unreachable and stop compiling it.
        drawn: object = self.signal
        if not isinstance(drawn, Signal):
            message = "a signal must be a member of the Signal enumeration"
            raise StrategyDefinitionError(
                message,
                context={
                    "instrument": self.instrument,
                    "found": type(drawn).__name__,
                    "value": repr(drawn),
                    "permitted": [str(member) for member in Signal],
                },
            )
        if not self.instrument:
            message = "a signal must name an instrument"
            raise StrategyDefinitionError(message, context={"strategy_id": self.strategy_id})
        if self.timestamp.tzinfo is None:
            message = "a signal timestamp must be timezone-aware"
            raise StrategyDefinitionError(
                message,
                context={"instrument": self.instrument, "timestamp": repr(self.timestamp)},
            )
        if self.reference_price is not None and (
            not math.isfinite(self.reference_price) or self.reference_price <= 0
        ):
            message = "a signal reference price must be a positive, finite number"
            raise StrategyDefinitionError(
                message,
                context={"instrument": self.instrument, "price": repr(self.reference_price)},
            )

    @classmethod
    def create(  # noqa: PLR0913 - each argument is one independent field of the record
        cls,
        *,
        strategy_id: str,
        strategy_version: str,
        timestamp: datetime,
        instrument: str,
        signal: Signal,
        reference_price: float | None = None,
        reason: str = "",
        metadata: Mapping[str, str] | None = None,
        sequence: int = 0,
    ) -> StrategySignal:
        """Build a signal, deriving its identifier from its content.

        Args:
            strategy_id: Which rule concluded it.
            strategy_version: Which revision of that rule.
            timestamp: The bar the conclusion was drawn on.
            instrument: The symbol.
            signal: The conclusion.
            reference_price: The price the rule saw.
            reason: One short phrase saying why.
            metadata: Free-form annotations.
            sequence: Distinguishes two signals a rule emitted for the same
                instrument at the same instant. Almost always zero; it exists so
                that the identifier stays unique without becoming a counter over
                the whole run.

        Returns:
            The signal.

        Raises:
            StrategyDefinitionError: If the record is not valid.
        """
        moment = to_utc(timestamp) if timestamp.tzinfo is not None else timestamp
        symbol = instrument.strip().upper()
        pairs = normalise_metadata(metadata)
        digest = hash_value(
            {
                "strategy_id": strategy_id,
                "strategy_version": strategy_version,
                "timestamp": moment.isoformat() if moment.tzinfo is not None else str(moment),
                "instrument": symbol,
                "signal": str(signal),
                "sequence": sequence,
            }
        )
        return cls(
            signal_id=f"sig-{digest[:_DIGEST_LENGTH]}",
            strategy_id=strategy_id,
            strategy_version=strategy_version,
            timestamp=moment,
            instrument=symbol,
            signal=signal,
            reference_price=reference_price,
            reason=reason,
            metadata=pairs,
        )

    @property
    def is_actionable(self) -> bool:
        """Return whether the conclusion can produce an order intent."""
        return self.signal.is_actionable

    def describe(self) -> dict[str, Any]:
        """Return the signal as a JSON-ready mapping.

        Returns:
            Every field, with the timestamp in ISO-8601 and the metadata as a
            mapping - the form a ledger, a report and a stored record all want.
        """
        return {
            "signal_id": self.signal_id,
            "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version,
            "timestamp": self.timestamp.isoformat(),
            "instrument": self.instrument,
            "signal": str(self.signal),
            "reference_price": self.reference_price,
            "reason": self.reason,
            "metadata": dict(self.metadata),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.timestamp.isoformat()} {self.instrument} {self.signal}"
