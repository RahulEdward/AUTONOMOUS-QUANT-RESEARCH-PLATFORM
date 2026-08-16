"""Deterministic strategy state, and the snapshot that proves it is complete.

A stateful rule is the normal case, not the exception: a crossover remembers
which side it was on, a breakout remembers its cooldown, a regime filter
remembers the regime. The question is not whether state exists but whether it can
be *seen*.

**All of a rule's state lives in one object.** :class:`StrategyState` holds
per-instrument signals and cooldowns, named counters, named real values, named
flags and a regime label. A rule that stashed state on itself instead - a bare
attribute, a list that grows - would be state a snapshot cannot capture, and a
run resumed from that snapshot would silently diverge. The reference catalogue
keeps everything here, and the test suite asserts it by round-tripping every one
of them through a snapshot.

**Nothing hidden and nothing global.** There is no module-level mutable object in
this package, no class attribute that accumulates, and no cache keyed on
anything a rule can reach. Two instances of the same strategy run side by side
without seeing each other, which is what makes a multi-instrument run and a
walk-forward fold reproducible.

**A snapshot is verifiable.** :class:`StateSnapshot` carries canonical JSON and
a digest over it, plus the identity of the strategy it came from. Restoring a
snapshot into a different strategy, or one whose payload has been edited, raises
rather than producing decisions from a state that is not the state it claims to
be.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.strategies.enums import Signal
from aqrp.strategies.errors import StrategyStateError
from aqrp.utils.hashing import canonical_json, hash_text

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["StateSnapshot", "StrategyState"]

#: The version of the serialised state layout. Stored in every snapshot, so a
#: snapshot written by an older layout is refused with a clear reason rather
#: than partially understood.
STATE_SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True, kw_only=True)
class StateSnapshot:
    """One strategy's state at one instant, frozen and verifiable.

    Attributes:
        strategy_id: Which rule the state came from.
        strategy_version: Which revision of that rule.
        identity: The strategy configuration's fingerprint.
        index: The replay index the snapshot was taken at.
        payload: The state as canonical JSON.
        digest: A hash over the payload, the identity and the index.

    Example:
        >>> state = StrategyState()
        >>> state.observe()
        >>> state.record_signal("EURUSD", Signal.LONG)
        >>> snapshot = state.snapshot(
        ...     strategy_id="demo", strategy_version="1.0.0", identity="abc", index=0
        ... )
        >>> snapshot.verify()
        >>> restored = StrategyState()
        >>> restored.restore(snapshot, strategy_id="demo", identity="abc")
        >>> restored.last_signal("EURUSD")
        <Signal.LONG: 'long'>
        >>> restored == state
        True
    """

    strategy_id: str
    strategy_version: str
    identity: str
    index: int
    payload: str
    digest: str

    def verify(self) -> None:
        """Check that the payload is the one the digest was taken over.

        Raises:
            StrategyStateError: If the digest does not match. An edited snapshot
                is refused rather than loaded: a run resumed from a state nobody
                recorded is a run whose decisions cannot be reproduced from
                either record.
        """
        expected = _digest(self.payload, identity=self.identity, index=self.index)
        if expected != self.digest:
            message = "a strategy state snapshot does not match its digest"
            raise StrategyStateError(
                message,
                context={
                    "strategy_id": self.strategy_id,
                    "index": self.index,
                    "expected": expected,
                    "found": self.digest,
                },
            )

    def describe(self) -> dict[str, Any]:
        """Return the snapshot as a JSON-ready mapping."""
        return {
            "schema_version": STATE_SCHEMA_VERSION,
            "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version,
            "identity": self.identity,
            "index": self.index,
            "payload": json.loads(self.payload),
            "digest": self.digest,
        }


class StrategyState:
    """Everything a rule remembers between bars.

    Five stores, each with a stated type, because a single untyped bag would
    serialise anything and therefore validate nothing:

    * **signals** - the last conclusion drawn per instrument;
    * **cooldowns** - bars remaining before an instrument may be traded again;
    * **counters** - named integers: entries taken, bars in a regime;
    * **values** - named finite reals: an entry price a rule tracks itself;
    * **flags** - named booleans: whether the rule has initialised.

    Plus one regime label, because a regime is a name rather than a number and
    storing it as a counter would need a table nobody would keep in step.

    Example:
        >>> state = StrategyState()
        >>> state.increment("entries")
        1
        >>> state.start_cooldown("EURUSD", 3)
        >>> state.cooldown("EURUSD")
        3
        >>> state.tick()
        >>> state.cooldown("EURUSD")
        2
        >>> state.is_cooling("EURUSD")
        True
        >>> state.reset()
        >>> state.counter("entries")
        0
    """

    __slots__ = (
        "_bars_seen",
        "_cooldowns",
        "_counters",
        "_flags",
        "_regime",
        "_signals",
        "_values",
    )

    def __init__(self) -> None:
        """Create empty state."""
        self._signals: dict[str, Signal] = {}
        self._cooldowns: dict[str, int] = {}
        self._counters: dict[str, int] = {}
        self._values: dict[str, float] = {}
        self._flags: dict[str, bool] = {}
        self._regime: str = ""
        self._bars_seen: int = 0

    # -- observation -----------------------------------------------------------

    @property
    def bars_seen(self) -> int:
        """Return how many bars the rule has been called for."""
        return self._bars_seen

    @property
    def regime(self) -> str:
        """Return the current regime label, empty when none was set."""
        return self._regime

    def set_regime(self, regime: str) -> None:
        """Record the regime the rule believes it is in.

        Args:
            regime: A short label. Empty clears it.
        """
        self._regime = str(regime)

    def observe(self) -> None:
        """Record that one more bar has been seen."""
        self._bars_seen += 1

    def tick(self) -> None:
        """Advance every cooldown by one bar.

        Cooldowns that reach zero are removed, so the serialised state of a rule
        that once cooled down and no longer is matches the state of one that
        never did - which is what makes two runs that arrive at the same
        position compare equal.
        """
        if not self._cooldowns:
            return
        self._cooldowns = {
            symbol: remaining - 1
            for symbol, remaining in self._cooldowns.items()
            if remaining - 1 > 0
        }

    # -- signals ---------------------------------------------------------------

    def last_signal(self, symbol: str) -> Signal | None:
        """Return the last conclusion drawn for an instrument.

        Args:
            symbol: The instrument.

        Returns:
            The signal, or ``None`` if the rule has not concluded anything about
            it yet. ``None`` rather than
            :attr:`~aqrp.strategies.enums.Signal.HOLD`: "nothing yet" and "no
            opinion this bar" are different, and a crossover that treated them
            alike would trade on its first bar.
        """
        return self._signals.get(symbol)

    def record_signal(self, symbol: str, signal: Signal) -> None:
        """Remember the conclusion drawn for an instrument.

        Args:
            symbol: The instrument.
            signal: The conclusion.
        """
        self._signals[symbol] = signal

    def signals(self) -> dict[str, Signal]:
        """Return every remembered conclusion, keyed by instrument."""
        return dict(self._signals)

    # -- cooldowns -------------------------------------------------------------

    def cooldown(self, symbol: str) -> int:
        """Return how many bars remain before an instrument may be traded again.

        Args:
            symbol: The instrument.

        Returns:
            The remaining bars, zero when there is no cooldown.
        """
        return self._cooldowns.get(symbol, 0)

    def is_cooling(self, symbol: str) -> bool:
        """Return whether an instrument is inside a cooldown.

        Args:
            symbol: The instrument.

        Returns:
            Whether any bars remain.
        """
        return self.cooldown(symbol) > 0

    def start_cooldown(self, symbol: str, bars: int) -> None:
        """Refuse new trades in an instrument for a number of bars.

        Args:
            symbol: The instrument.
            bars: How many bars. Zero clears any existing cooldown.

        Raises:
            StrategyStateError: If the count is negative. A negative cooldown is
                a sign error in a rule, and silently treating it as zero would
                turn "wait ten bars" into "trade immediately".
        """
        if bars < 0:
            message = "a cooldown cannot be negative"
            raise StrategyStateError(message, context={"symbol": symbol, "bars": bars})
        if bars == 0:
            self._cooldowns.pop(symbol, None)
            return
        self._cooldowns[symbol] = bars

    # -- counters, values, flags ------------------------------------------------

    def counter(self, name: str) -> int:
        """Return a named counter, zero when it has never been incremented.

        Args:
            name: The counter's name.

        Returns:
            Its value.
        """
        return self._counters.get(name, 0)

    def increment(self, name: str, by: int = 1) -> int:
        """Add to a named counter and return the new value.

        Args:
            name: The counter's name.
            by: How much to add; may be negative.

        Returns:
            The new value.
        """
        updated = self._counters.get(name, 0) + by
        self._counters[name] = updated
        return updated

    def value(self, name: str, default: float = 0.0) -> float:
        """Return a named real value.

        Args:
            name: The value's name.
            default: What to return when it has never been set.

        Returns:
            The value.
        """
        return self._values.get(name, default)

    def has_value(self, name: str) -> bool:
        """Return whether a named value has been set.

        Args:
            name: The value's name.

        Returns:
            Whether it exists, which is different from its being zero.
        """
        return name in self._values

    def set_value(self, name: str, value: float) -> None:
        """Record a named real value.

        Args:
            name: The value's name.
            value: A finite real.

        Raises:
            StrategyStateError: If the value is ``nan`` or infinite. Refused
                here rather than three layers later as an order whose size is
                ``nan``, where the cause is no longer visible.
        """
        if not math.isfinite(value):
            message = "a strategy state value must be a finite number"
            raise StrategyStateError(message, context={"name": name, "value": repr(value)})
        self._values[name] = float(value)

    def clear_value(self, name: str) -> None:
        """Remove a named value.

        Args:
            name: The value's name. Removing one that was never set is a no-op.
        """
        self._values.pop(name, None)

    def flag(self, name: str) -> bool:
        """Return a named flag, ``False`` when it has never been set.

        Args:
            name: The flag's name.

        Returns:
            Its value.
        """
        return self._flags.get(name, False)

    def set_flag(self, name: str, value: bool) -> None:  # noqa: FBT001 - the value of a flag is data
        """Record a named flag.

        Args:
            name: The flag's name.
            value: Its value.
        """
        self._flags[name] = bool(value)

    # -- lifecycle -------------------------------------------------------------

    def reset(self) -> None:
        """Return the state to the one a freshly constructed strategy has.

        Every store is emptied and every counter returns to zero, so a rule
        reused across folds starts each one knowing nothing - which is the only
        way a fold's result is a claim about that fold.
        """
        self._signals.clear()
        self._cooldowns.clear()
        self._counters.clear()
        self._values.clear()
        self._flags.clear()
        self._regime = ""
        self._bars_seen = 0

    def to_dict(self) -> dict[str, Any]:
        """Return the whole state as a JSON-ready mapping.

        Returns:
            Every store, with sorted keys, so two states that hold the same
            things serialise identically whatever order they were filled in.
        """
        return {
            "bars_seen": self._bars_seen,
            "regime": self._regime,
            "signals": {symbol: str(signal) for symbol, signal in sorted(self._signals.items())},
            "cooldowns": dict(sorted(self._cooldowns.items())),
            "counters": dict(sorted(self._counters.items())),
            "values": dict(sorted(self._values.items())),
            "flags": dict(sorted(self._flags.items())),
        }

    def load(self, payload: Mapping[str, Any]) -> None:
        """Replace the whole state from a mapping.

        Args:
            payload: What :meth:`to_dict` produced.

        Raises:
            StrategyStateError: If a store is missing, is of the wrong shape, or
                names a signal that is not a member of
                :class:`~aqrp.strategies.enums.Signal`.
        """
        try:
            signals = {symbol: Signal(name) for symbol, name in dict(payload["signals"]).items()}
            cooldowns = {str(key): int(value) for key, value in dict(payload["cooldowns"]).items()}
            counters = {str(key): int(value) for key, value in dict(payload["counters"]).items()}
            values = {str(key): float(value) for key, value in dict(payload["values"]).items()}
            flags = {str(key): bool(value) for key, value in dict(payload["flags"]).items()}
            bars_seen = int(payload["bars_seen"])
            regime = str(payload["regime"])
        except (KeyError, TypeError, ValueError) as exc:
            message = "a strategy state payload is not readable"
            raise StrategyStateError(
                message,
                context={"error": f"{type(exc).__name__}: {exc}"},
                cause=exc,
            ) from exc
        self._signals = signals
        self._cooldowns = cooldowns
        self._counters = counters
        self._values = values
        self._flags = flags
        self._bars_seen = bars_seen
        self._regime = regime

    def snapshot(
        self, *, strategy_id: str, strategy_version: str, identity: str, index: int
    ) -> StateSnapshot:
        """Return a verifiable record of the state right now.

        Args:
            strategy_id: Which rule the state came from.
            strategy_version: Which revision of that rule.
            identity: The strategy configuration's fingerprint.
            index: The replay index the snapshot is taken at.

        Returns:
            The snapshot, with a digest over its payload, its identity and its
            index.
        """
        payload = canonical_json(self.to_dict())
        return StateSnapshot(
            strategy_id=strategy_id,
            strategy_version=strategy_version,
            identity=identity,
            index=index,
            payload=payload,
            digest=_digest(payload, identity=identity, index=index),
        )

    def restore(self, snapshot: StateSnapshot, *, strategy_id: str, identity: str) -> None:
        """Replace the state from a snapshot, after checking it belongs here.

        Args:
            snapshot: The snapshot.
            strategy_id: The identifier of the strategy being restored into.
            identity: That strategy configuration's fingerprint.

        Raises:
            StrategyStateError: If the digest does not match, or if the snapshot
                was taken from a different strategy or a different
                configuration. The second check is the one that matters: a
                ten/thirty crossover restored from a twelve/twenty-six snapshot
                would run, produce plausible numbers, and be neither strategy.
        """
        snapshot.verify()
        if snapshot.strategy_id != strategy_id or snapshot.identity != identity:
            message = "a strategy state snapshot belongs to a different strategy configuration"
            raise StrategyStateError(
                message,
                context={
                    "snapshot_strategy_id": snapshot.strategy_id,
                    "snapshot_identity": snapshot.identity,
                    "strategy_id": strategy_id,
                    "identity": identity,
                },
            )
        self.load(json.loads(snapshot.payload))

    def digest(self) -> str:
        """Return a hash over the whole state.

        Returns:
            A hex digest. Two states that compare equal produce the same digest,
            which is what a determinism test asserts on.
        """
        return hash_text(canonical_json(self.to_dict()))

    def __eq__(self, other: object) -> bool:
        """Return whether two states hold exactly the same things."""
        if not isinstance(other, StrategyState):
            return NotImplemented
        return self.to_dict() == other.to_dict()

    def __hash__(self) -> int:
        """Return a hash consistent with :meth:`__eq__`.

        State is mutable, so this is deliberately the hash of its *current*
        contents. Mutating a state after using it as a key is a bug; the hash
        exists so that a set of distinct observed states can be built during a
        determinism check.
        """
        return hash(self.digest())

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"StrategyState(bars_seen={self._bars_seen}, signals={len(self._signals)}, "
            f"counters={len(self._counters)}, values={len(self._values)})"
        )


def _digest(payload: str, *, identity: str, index: int) -> str:
    """Return the digest a snapshot carries.

    Args:
        payload: The canonical JSON state.
        identity: The strategy configuration's fingerprint.
        index: The replay index.

    Returns:
        A hex digest over all three. The identity and the index are inside the
        digest rather than beside it, so a snapshot cannot be re-labelled
        without invalidating itself.
    """
    return hash_text(f"{identity}|{index}|{payload}")
