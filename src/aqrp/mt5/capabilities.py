"""What a particular terminal, broker and transport can actually do.

Guarantee 18: *the adapter exposes capabilities instead of assuming every
broker/terminal supports every feature.*

That guarantee is not defensive programming, it is a statement about the market.
Brokers genuinely differ, in ways that are invisible until the call returns
nothing:

* Most retail forex feeds carry **no real volume**. ``real_volume`` on their bars
  is ``0`` for every bar of every symbol, forever, and a study that reads it as a
  volume reads a constant.
* Many brokers carry **no tick history**, or carry it only for recent months.
  ``copy_ticks_range`` returns an empty array, which looks exactly like a quiet
  market.
* Some terminals are configured with **algorithmic trading disabled**, in which
  case every order send fails with the same retcode regardless of what was sent.
* ``CLOSE_ALL`` is not a MetaTrader operation at all. It is a loop somebody
  writes, and whether a transport implements one is a property of the transport.

A connector that assumed all of these produces its worst failures silently. So
capabilities are **declared** - by whoever built the transport, from what they
know about that terminal - and checked before use. An undeclared capability
raises :class:`~aqrp.mt5.errors.MT5CapabilityError` rather than returning an
empty answer that a caller will mistake for a fact about the market.

**Declared, never probed.** There is deliberately no ``discover()`` here. Probing
a broker's capabilities means sending real calls - and, for the trading ones,
real orders - which is not something a library may do on its own initiative. A
caller who wants to find out sends the call and reads what comes back.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.mt5.enums import MT5Capability
from aqrp.mt5.errors import MT5CapabilityError, MT5SpecError
from aqrp.mt5.serialization import field_str, field_tuple, read_schema_version, stamp

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = ["MT5Capabilities"]


@dataclass(frozen=True, slots=True)
class MT5Capabilities:
    """The set of operations one transport, terminal and broker support.

    Attributes:
        supported: The capabilities that are available. Immutable and sorted, so
            two declarations of the same set compare and serialise identically.
        broker_label: The caller's name for the broker or feed these apply to.
            Recorded because capabilities are a property of a broker rather than
            of MetaTrader, and a declaration with no broker on it is a claim
            nobody can check.
        note: Anything the declarer wants on the record - where they learned
            that ticks are unavailable, when they last confirmed it.

    Raises:
        MT5SpecError: If a member of ``supported`` is not an
            :class:`~aqrp.mt5.enums.MT5Capability`.

    Example:
        >>> caps = MT5Capabilities.of(
        ...     MT5Capability.HISTORICAL_BARS,
        ...     MT5Capability.SYMBOL_INFO,
        ...     broker_label="demo",
        ... )
        >>> caps.has(MT5Capability.HISTORICAL_BARS)
        True
        >>> caps.has(MT5Capability.HISTORICAL_TICKS)
        False
        >>> caps.require(MT5Capability.HISTORICAL_TICKS)
        Traceback (most recent call last):
        ...
        aqrp.mt5.errors.MT5CapabilityError: this MT5 adapter does not declare...
    """

    supported: frozenset[MT5Capability] = frozenset()
    broker_label: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        """Normalise the declaration and refuse an unknown capability.

        Raises:
            MT5SpecError: If any member is not a known capability. Refused rather
                than dropped: a typo silently discarded becomes a capability the
                caller believes they declared.
        """
        # Normalised through the enum's own constructor rather than an isinstance
        # check. It accepts a member unchanged and refuses anything else, so a
        # declaration assembled from stored text is validated by the same path as
        # one written in code - and there is one definition of "known capability".
        object.__setattr__(self, "supported", frozenset(_parse_capabilities(self.supported)))
        object.__setattr__(self, "broker_label", self.broker_label.strip())
        object.__setattr__(self, "note", self.note.strip())

    @classmethod
    def of(
        cls,
        *capabilities: MT5Capability,
        broker_label: str = "",
        note: str = "",
    ) -> MT5Capabilities:
        """Build a declaration from capabilities named positionally.

        Args:
            *capabilities: The capabilities available.
            broker_label: The caller's name for the broker or feed.
            note: Anything worth recording about how this was established.

        Returns:
            The declaration.

        Raises:
            MT5SpecError: If any argument is not a known capability.
        """
        return cls(frozenset(capabilities), broker_label, note)

    @property
    def names(self) -> tuple[str, ...]:
        """Return the declared capabilities as sorted text.

        Returns:
            The capability values, sorted, so the tuple is stable across runs.
        """
        return tuple(sorted(str(item) for item in self.supported))

    def has(self, capability: MT5Capability) -> bool:
        """Return whether a capability is declared.

        Args:
            capability: The capability to test.

        Returns:
            ``True`` when it is declared. A caller who wants to branch rather
            than fail uses this; a caller who cannot proceed without it uses
            :meth:`require`.
        """
        return capability in self.supported

    def require(self, capability: MT5Capability, *, operation: str = "") -> MT5Capability:
        """Refuse to proceed without a declared capability.

        Args:
            capability: The capability the caller is about to use.
            operation: What was being attempted, for the error message.

        Returns:
            The capability, so a caller can use this inline.

        Raises:
            MT5CapabilityError: If it is not declared. Raised rather than
                returning nothing, because an empty tick array from a feed that
                has no ticks is indistinguishable from a market that had none.
        """
        if capability not in self.supported:
            message = "this MT5 adapter does not declare the capability the call requires"
            raise MT5CapabilityError(
                message,
                context={
                    "capability": str(capability),
                    "operation": operation,
                    "broker_label": self.broker_label,
                    "declared": list(self.names),
                },
            )
        return capability

    def with_capability(self, capability: MT5Capability) -> MT5Capabilities:
        """Return a new declaration with one more capability.

        Args:
            capability: The capability to add.

        Returns:
            A new declaration. This value is immutable, so a transport that
            learns something is available produces a new declaration rather than
            mutating one somebody else is holding.

        Raises:
            MT5SpecError: If the argument is not a known capability.
        """
        return MT5Capabilities(self.supported | {capability}, self.broker_label, self.note)

    def without_capability(self, capability: MT5Capability) -> MT5Capabilities:
        """Return a new declaration with one capability removed.

        Args:
            capability: The capability to withdraw.

        Returns:
            A new declaration.
        """
        return MT5Capabilities(self.supported - {capability}, self.broker_label, self.note)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this declaration.

        Returns:
            The declaration, schema-stamped, with capabilities sorted so two
            equal declarations serialise to identical bytes.
        """
        return stamp(
            {
                "supported": list(self.names),
                "broker_label": self.broker_label,
                "note": self.note,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5Capabilities:
        """Rebuild a declaration from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The declaration.

        Raises:
            MT5SpecError: If the schema version is unsupported, or a stored
                capability is not one this build knows. Refused rather than
                skipped: a capability this build cannot name is one it cannot
                check, and silently dropping it turns a refusal into an
                empty answer.
        """
        read_schema_version(payload, record="mt5 capabilities")
        return cls(
            frozenset(_parse_capabilities(field_tuple(payload, "supported"))),
            field_str(payload, "broker_label"),
            field_str(payload, "note"),
        )


def _parse_capabilities(values: Iterable[object]) -> list[MT5Capability]:
    """Parse capability names or members, refusing any this build does not know.

    Args:
        values: Capability members, or the names of some.

    Returns:
        The capabilities.

    Raises:
        MT5SpecError: If a value is unknown to this build. Refused rather than
            dropped: a capability silently discarded is one the caller believes
            they declared, and the first they hear of it is an empty answer.
    """
    parsed: list[MT5Capability] = []
    for value in values:
        try:
            parsed.append(MT5Capability(str(value)))
        except ValueError as exc:
            message = "an MT5 capability is not known to this build"
            raise MT5SpecError(
                message,
                context={"found": str(value), "known": sorted(str(item) for item in MT5Capability)},
            ) from exc
    return parsed
