"""What this deployment can actually do, asked rather than assumed.

An SDK that offered every method regardless of what was installed would make its
worst failures late and confusing: a call that works on the developer's machine
and returns an empty list in production because an optional dependency is
missing.

So capability is **discoverable**. :class:`CapabilitySet` says which services are
available and, for each unavailable one, *why*. A caller branches on
:meth:`CapabilitySet.has` before calling, or calls
:meth:`CapabilitySet.require` and gets an
:class:`~aqrp.sdk.errors.SDKCapabilityError` naming the missing piece.

**Availability is established by import, not by running anything.** Discovery
imports the module a service delegates to and reports whether that succeeded. It
does not open a connection, does not send a request, does not touch a broker and
does not probe a filesystem. Probing would mean *doing* work in order to answer
whether work is possible, which is both slow and, for the trading services,
unsafe.

**The MT5 capability has two levels, and the distinction matters.**
``MT5`` is available whenever :mod:`aqrp.mt5` imports — which is always, since
Module 030 is optional by construction. ``MT5_TERMINAL`` is available only when
the vendor ``MetaTrader5`` package is installed. A caller who wants to *build*
requests and inspect records needs the first; a caller who wants to *reach a
terminal* needs the second. Reporting one number for both would tell somebody
their integration works when it cannot connect.
"""

from __future__ import annotations

import enum
import importlib
import importlib.util
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.sdk.errors import SDKCapabilityError, SDKErrorCode

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["Capability", "CapabilitySet"]


class Capability(enum.StrEnum):
    """One thing this deployment can do, named for discovery.

    One member per public service, plus ``MT5_TERMINAL`` for the vendor package
    that only the live-connection half of Module 030 needs.
    """

    DATASETS = "datasets"
    VALIDATION = "validation"
    BACKTEST = "backtest"
    EXECUTION = "execution"
    PORTFOLIO = "portfolio"
    STRATEGIES = "strategies"
    STATISTICS = "statistics"
    ROBUSTNESS = "robustness"
    OPTIMIZATION = "optimization"
    RESEARCH = "research"
    KNOWLEDGE = "knowledge"
    MEMORY = "memory"
    AGENTS = "agents"
    REPORTING = "reporting"
    MONITORING = "monitoring"
    MT5 = "mt5"
    #: The vendor ``MetaTrader5`` wheel, which only a live terminal connection
    #: needs. Separate from ``MT5`` on purpose: Module 030's record types work
    #: without it, and conflating the two would report a working integration to
    #: somebody who cannot connect.
    MT5_TERMINAL = "mt5_terminal"


#: Which module each capability's availability is established from. Reading this
#: table is how a caller learns the delegation map without reading the source:
#: it is the same set of modules the services actually call into.
_CAPABILITY_MODULES: Final[dict[Capability, str]] = {
    Capability.DATASETS: "aqrp.datasets",
    Capability.VALIDATION: "aqrp.validation",
    Capability.BACKTEST: "aqrp.engine",
    Capability.EXECUTION: "aqrp.execution",
    Capability.PORTFOLIO: "aqrp.portfolio",
    Capability.STRATEGIES: "aqrp.strategies",
    Capability.STATISTICS: "aqrp.statistics",
    Capability.ROBUSTNESS: "aqrp.robustness",
    Capability.OPTIMIZATION: "aqrp.optimization",
    Capability.RESEARCH: "aqrp.research",
    Capability.KNOWLEDGE: "aqrp.knowledge",
    Capability.MEMORY: "aqrp.memory",
    Capability.AGENTS: "aqrp.agents",
    Capability.REPORTING: "aqrp.reporting",
    Capability.MONITORING: "aqrp.monitoring",
    Capability.MT5: "aqrp.mt5",
}

#: The vendor package the live-terminal capability needs. Named as a constant so
#: the one place it is spelled is greppable.
_MT5_VENDOR_PACKAGE: Final[str] = "MetaTrader5"


@dataclass(frozen=True, slots=True)
class CapabilitySet:
    """What is available here, and why anything absent is absent.

    Attributes:
        available: The capabilities this deployment has, as an immutable set.
        unavailable: Why each missing capability is missing, keyed by its name.
            **Required for every absence** — a capability reported as missing
            with no reason is indistinguishable from one somebody forgot to
            register.

    Example:
        >>> caps = CapabilitySet.discover()
        >>> caps.has(Capability.DATASETS)
        True
        >>> isinstance(caps.has(Capability.MT5_TERMINAL), bool)
        True
        >>> sorted(caps.names)[:2]
        ['agents', 'backtest']
    """

    available: frozenset[Capability] = frozenset()
    unavailable: Mapping[str, str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        """Normalise the declaration into immutable, sorted form."""
        object.__setattr__(self, "available", frozenset(self.available))
        reasons = dict(self.unavailable or {})
        object.__setattr__(self, "unavailable", {key: reasons[key] for key in sorted(reasons)})

    @classmethod
    def discover(cls) -> CapabilitySet:
        """Establish what is available by importing, and nothing more.

        Returns:
            The capability set. Every service module that imports is available;
            every one that does not is recorded with the import failure as its
            reason. ``MT5_TERMINAL`` is established by asking
            :mod:`importlib.util` for a module spec — which does not import the
            vendor package and therefore does not touch its process-global
            state.

        Note:
            Nothing here opens a connection, sends a request or reads a file.
            Establishing whether work is possible by doing some of it would be
            slow at best and, for the trading services, unsafe.
        """
        available: set[Capability] = set()
        unavailable: dict[str, str] = {}
        for capability, module_name in _CAPABILITY_MODULES.items():
            try:
                importlib.import_module(module_name)
            except ImportError as exc:
                unavailable[str(capability)] = f"{module_name} could not be imported: {exc}"
            else:
                available.add(capability)
        if _vendor_present():
            available.add(Capability.MT5_TERMINAL)
        else:
            unavailable[str(Capability.MT5_TERMINAL)] = (
                f"the {_MT5_VENDOR_PACKAGE} package is not installed; Module 030's record "
                "types work without it, but no terminal can be reached"
            )
        return cls(frozenset(available), unavailable)

    @property
    def names(self) -> tuple[str, ...]:
        """Return the available capabilities as sorted text.

        Returns:
            The capability values, sorted, so the tuple is stable across runs.
        """
        return tuple(sorted(str(item) for item in self.available))

    def has(self, capability: Capability) -> bool:
        """Return whether a capability is available.

        Args:
            capability: The capability to test.

        Returns:
            ``True`` when available. A caller who wants to branch uses this; one
            who cannot proceed uses :meth:`require`.
        """
        return capability in self.available

    def require(self, capability: Capability, *, operation: str = "") -> Capability:
        """Refuse to proceed without an available capability.

        Args:
            capability: The capability the caller is about to use.
            operation: What was being attempted, for the error message.

        Returns:
            The capability, so a caller can use this inline.

        Raises:
            SDKCapabilityError: If it is unavailable. The error carries the
                recorded reason, so the caller learns *why* rather than only
                *that*.
        """
        if capability in self.available:
            return capability
        message = "this deployment does not provide the capability the call requires"
        raise SDKCapabilityError(
            message,
            code=SDKErrorCode.CAPABILITY,
            context={
                "capability": str(capability),
                "operation": operation,
                "reason": self.unavailable.get(str(capability), "not registered"),
                "available": list(self.names),
            },
        )

    def module_for(self, capability: Capability) -> str:
        """Return the module a capability delegates to.

        Args:
            capability: The capability to look up.

        Returns:
            The dotted module name, or ``""`` for ``MT5_TERMINAL``, which names
            a vendor package rather than an AQRP module. Published so that the
            delegation map is inspectable at runtime rather than only readable
            in the source.
        """
        return _CAPABILITY_MODULES.get(capability, "")

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this capability set.

        Returns:
            A JSON-ready mapping listing what is available, what is not and why,
            and which module each available capability delegates to.
        """
        return {
            "available": list(self.names),
            "unavailable": dict(self.unavailable),
            "delegates_to": {
                str(capability): module
                for capability, module in sorted(
                    _CAPABILITY_MODULES.items(), key=lambda pair: str(pair[0])
                )
            },
        }

    @classmethod
    def of(
        cls, *capabilities: Capability, unavailable: Mapping[str, str] | None = None
    ) -> CapabilitySet:
        """Build a capability set explicitly, for a caller restricting a client.

        Args:
            *capabilities: The capabilities to permit.
            unavailable: Why anything else is absent.

        Returns:
            The set. Used by :class:`~aqrp.sdk.config.ClientConfig` when a
            deployment wants to expose less than it could - an integration that
            must not reach a broker declares no ``MT5`` capability, and the
            refusal is then structural rather than a matter of discipline.
        """
        return cls(frozenset(capabilities), dict(unavailable or {}))


def _vendor_present() -> bool:
    """Return whether the vendor MetaTrader package is installed.

    Returns:
        ``True`` when a module spec exists. Asked rather than imported, so this
        check has no effect on the vendor package's process-global state.
    """
    try:
        return importlib.util.find_spec(_MT5_VENDOR_PACKAGE) is not None
    except (ImportError, ValueError):
        return False
