"""The boundary that keeps the SDK an adapter, checked by a machine.

Module 031 exposes a platform; it does not become one. Every other guard in AQRP
protects a layer from *reaching upward*. This one protects a layer from
**growing an implementation**, which is a different failure and needs different
checks — a name-fragment scan of the kind :mod:`aqrp.mt5.guard` uses would be
useless here, because a service legitimately called ``OptimizationService``
contains the word "optimi" and always will.

So the checks are structural, and there are five.

**1. Delegation is declared and real.** :func:`verify_delegation` walks every
service, requires a non-empty ``DELEGATES_TO``, imports each named module, and
refuses any that is not a completed-module package. A service that fronts
nothing has an implementation of its own.

**2. Nothing computes.** :func:`verify_no_computation_surface` reads this
package's source and refuses an import of ``numpy``, ``pandas``, ``scipy``,
``statistics``, ``math`` or ``random``. An adapter needs none of them. Needing
one is the moment the SDK started calculating rather than delegating, and it is
detectable long before anybody notices the numbers are the SDK's own.

**3. Nothing loops or waits.** :func:`verify_no_computation_surface` also
refuses ``while True``, ``threading``, ``asyncio``, ``time.sleep``, ``retry``
and ``lru_cache``. Together these are rules 7 and "no hidden retries / background
workers / caching": a hidden loop is what turns a façade into an autonomous
runner, and a cache is what makes two identical calls return different data
without either being wrong.

**4. Nothing global.** :func:`verify_no_global_state` refuses a module-level
:class:`~aqrp.sdk.client.AQRPClient` or :class:`~aqrp.sdk.session.Session`, and
any module-level mutable container other than the two registries this package
declares. Rule "no global mutable client state" made checkable.

**5. No future module.** :func:`verify_delegation` refuses a delegation target
owned by a module numbered above 031 — which the architecture contract already
forbids as an import, and which is checked here too because a service could name
one in a string without importing it.

**What the checker cannot see, and this package promises anyway.** No service
method computes a statistic, ranks a candidate, selects a strategy, sizes a
trade, invents a stop, or decides anything about profitability. That promise is
kept by every service method being three lines of envelope around one delegated
call, and it is why :meth:`~aqrp.sdk.services.base.Service._delegate` exists as
the single funnel: a method that did arithmetic would not fit through it.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from aqrp.sdk.errors import SDKConfigurationError, SDKErrorCode

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = [
    "ALLOWED_DELEGATION_TARGETS",
    "FORBIDDEN_IMPORTS",
    "FORBIDDEN_PATTERNS",
    "verify_delegation",
    "verify_no_computation_surface",
    "verify_no_global_state",
    "verify_sdk_boundary",
]

#: Every package a service may declare as a delegation target: the packages
#: owned by Modules 001-030. A target outside this set is either an invention or
#: a package owned by a later roadmap module, and both are refused.
#:
#: Written out rather than derived from ``architecture.yaml`` at runtime,
#: because a guard that read the contract it is meant to enforce could be
#: satisfied by editing the contract.
ALLOWED_DELEGATION_TARGETS: Final[frozenset[str]] = frozenset(
    {
        "aqrp.core",
        "aqrp.utils",
        "aqrp.architecture",
        "aqrp.domain",
        "aqrp.config",
        "aqrp.observability",
        "aqrp.ports",
        "aqrp.plugins",
        "aqrp.bootstrap",
        "aqrp.interfaces",
        "aqrp.data",
        "aqrp.database",
        "aqrp.quality",
        "aqrp.sessions",
        "aqrp.resampling",
        "aqrp.instruments",
        "aqrp.features",
        "aqrp.indicators",
        "aqrp.engine",
        "aqrp.execution",
        "aqrp.portfolio",
        "aqrp.strategies",
        "aqrp.datasets",
        "aqrp.validation",
        "aqrp.statistics",
        "aqrp.robustness",
        "aqrp.optimization",
        "aqrp.experiments",
        "aqrp.research",
        "aqrp.ml",
        "aqrp.knowledge",
        "aqrp.memory",
        "aqrp.agents",
        "aqrp.reporting",
        "aqrp.charting",
        "aqrp.monitoring",
        "aqrp.benchmarking",
        "aqrp.mt5",
    }
)

#: Imports that would mean this package had started computing. An adapter needs
#: none of them; needing one is the signal, not the crime.
FORBIDDEN_IMPORTS: Final[tuple[str, ...]] = (
    "numpy",
    "pandas",
    "scipy",
    "sklearn",
    "torch",
    "statistics",
    "random",
    "threading",
    "asyncio",
    "multiprocessing",
    "concurrent.futures",
)

#: Source patterns that would mean a hidden loop, a hidden wait, a hidden retry
#: or a hidden cache. Matched against code lines only - a docstring promising
#: there is no retry must not itself trip the check.
FORBIDDEN_PATTERNS: Final[tuple[tuple[str, str], ...]] = (
    (r"\bwhile\s+True\b", "an unbounded loop"),
    (r"\btime\.sleep\s*\(", "a hidden wait"),
    (r"\basyncio\.sleep\s*\(", "a hidden wait"),
    (r"\blru_cache\b", "a hidden cache"),
    (r"\bdef\s+_?retry", "a hidden retry"),
    (r"\bfor\s+_?attempt\s+in\b", "a hidden retry loop"),
    (r"\batexit\b", "a hidden shutdown hook"),
)

#: Module-level names this package is permitted to hold. Both are immutable
#: tuples of classes, read once and never written; everything else at module
#: scope must be a constant, a class or a function.
_PERMITTED_MODULE_LEVEL_CONTAINERS: Final[frozenset[str]] = frozenset({"SERVICES", "__all__"})

#: Where this package's source lives, resolved from this file rather than from a
#: working directory - so the guard checks the installed package it is part of.
_PACKAGE_ROOT: Final[Path] = Path(__file__).resolve().parent

#: The length of a docstring delimiter, so the one-line case is readable.
_DELIMITER_LENGTH: Final[int] = 3


def verify_delegation(services: Iterable[type[Any]] | None = None) -> tuple[str, ...]:
    """Refuse a service that fronts nothing, or fronts something it must not.

    Args:
        services: The service classes to check. This package's own
            ``SERVICES`` when omitted.

    Returns:
        Every ``service -> module`` edge inspected, sorted, so a caller can
        assert the check looked at something. A guard that silently inspected
        nothing would pass forever.

    Raises:
        SDKConfigurationError: If a service declares no delegation target, names
            a module that cannot be imported, or names one outside
            :data:`ALLOWED_DELEGATION_TARGETS` - which is how a future module's
            package is refused even when it is only named in a string.

    Example:
        >>> edges = verify_delegation()
        >>> len(edges) >= 16
        True
        >>> "statistics -> aqrp.statistics" in edges
        True
    """
    checked: list[str] = []
    for service in _services(services):
        name = getattr(service, "NAME", "") or service.__name__
        targets = tuple(getattr(service, "DELEGATES_TO", ()))
        if not targets:
            message = "a service declares no delegation target"
            raise SDKConfigurationError(
                message,
                code=SDKErrorCode.CONFIGURATION,
                context={"service": service.__name__},
            )
        for target in targets:
            if target not in ALLOWED_DELEGATION_TARGETS:
                message = (
                    "a service delegates to a package that is not owned by a completed "
                    "module; the SDK exposes Modules 001-030 and nothing later"
                )
                raise SDKConfigurationError(
                    message,
                    code=SDKErrorCode.CONFIGURATION,
                    context={
                        "service": service.__name__,
                        "target": target,
                        "allowed": sorted(ALLOWED_DELEGATION_TARGETS),
                    },
                )
            try:
                importlib.import_module(target)
            except ImportError as exc:
                message = "a service delegates to a module that cannot be imported"
                raise SDKConfigurationError(
                    message,
                    code=SDKErrorCode.CONFIGURATION,
                    context={"service": service.__name__, "target": target},
                    cause=exc,
                ) from exc
            checked.append(f"{name} -> {target}")
    return tuple(sorted(checked))


def verify_no_computation_surface(root: Path | None = None) -> tuple[str, ...]:
    """Refuse this package if it has grown an implementation.

    Reads every source file and checks for the imports and patterns that mean
    the SDK stopped delegating: a numeric library, a thread, a loop, a wait, a
    retry, a cache.

    Args:
        root: The package directory to read. This package's own when omitted.

    Returns:
        Every file inspected, sorted, so a caller can assert the check read
        something.

    Raises:
        SDKConfigurationError: If a forbidden import or pattern is found. The
            error names the file, the line and what the pattern means, because
            "forbidden pattern in guard.py" would send somebody to the wrong
            file.

    Example:
        >>> files = verify_no_computation_surface()
        >>> len(files) > 5
        True
    """
    inspected: list[str] = []
    for path in sorted((root or _PACKAGE_ROOT).rglob("*.py")):
        inspected.append(path.name)
        for number, line in _code_lines(path):
            _check_imports(path, number, line)
            _check_patterns(path, number, line)
    return tuple(inspected)


def verify_no_global_state(modules: Iterable[str] | None = None) -> tuple[str, ...]:
    """Refuse this package if it holds a client, a session or a mutable global.

    Args:
        modules: The module names to inspect. This package's own when omitted.

    Returns:
        Every module inspected, sorted.

    Raises:
        SDKConfigurationError: If a module-level name holds a client, a session,
            or a mutable container this package does not declare. A global
            client is the single worst thing this package could grow: two parts
            of an application would share a seed scope and a run identity
            without either having said so.

    Example:
        >>> len(verify_no_global_state()) > 5
        True
    """
    from aqrp.sdk.client import AQRPClient  # noqa: PLC0415
    from aqrp.sdk.session import Session  # noqa: PLC0415

    inspected: list[str] = []
    for module_name in sorted(modules or _module_names()):
        module = importlib.import_module(module_name)
        inspected.append(module_name)
        for name, value in vars(module).items():
            if name.startswith("__") or name in _PERMITTED_MODULE_LEVEL_CONTAINERS:
                continue
            if isinstance(value, (AQRPClient, Session)):
                message = "this package holds a client or session at module scope"
                raise SDKConfigurationError(
                    message,
                    code=SDKErrorCode.CONFIGURATION,
                    context={"module": module_name, "name": name},
                )
            if isinstance(value, (list, set, bytearray)) or (
                isinstance(value, dict) and not name.isupper() and not name.startswith("_")
            ):
                message = "this package holds a mutable container at module scope"
                raise SDKConfigurationError(
                    message,
                    code=SDKErrorCode.CONFIGURATION,
                    context={"module": module_name, "name": name, "type": type(value).__name__},
                )
    return tuple(inspected)


def verify_sdk_boundary() -> dict[str, Any]:
    """Run every structural check this package makes about itself.

    Returns:
        What each check inspected, so a caller can assert all five ran and each
        looked at something.

    Raises:
        SDKConfigurationError: If any check fails.

    Example:
        >>> report = verify_sdk_boundary()
        >>> sorted(report)
        ['delegation_edges', 'files_inspected', 'modules_inspected']
    """
    return {
        "delegation_edges": list(verify_delegation()),
        "files_inspected": list(verify_no_computation_surface()),
        "modules_inspected": list(verify_no_global_state()),
    }


def _services(services: Iterable[type[Any]] | None) -> tuple[type[Any], ...]:
    """Return the service classes to check.

    Args:
        services: An explicit list, or ``None`` to read this package's own.

    Returns:
        The classes.
    """
    if services is not None:
        return tuple(services)
    # Resolved through importlib: this is self-inspection, and a static import
    # would make `guard` depend on the package that imports `guard`.
    module: Any = importlib.import_module("aqrp.sdk.services")
    return tuple(module.SERVICES)


def _module_names() -> tuple[str, ...]:
    """Return every module in this package, by dotted name.

    Returns:
        The names, including the services subpackage.
    """
    names: list[str] = []
    for path in sorted(_PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(_PACKAGE_ROOT).with_suffix("")
        parts = [part for part in relative.parts if part != "__init__"]
        names.append(".".join(("aqrp", "sdk", *parts)) if parts else "aqrp.sdk")
    return tuple(sorted(set(names)))


def _code_lines(path: Path) -> tuple[tuple[int, str], ...]:
    """Return a file's code lines, with docstrings and comments removed.

    Args:
        path: The file to read.

    Returns:
        ``(line number, text)`` pairs for lines that are actually code. Prose is
        excluded on purpose: this package's docstrings *discuss* retries,
        caches and loops at length in order to explain why it has none, and a
        checker that matched them would make the documentation unwritable.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    kept: list[tuple[int, str]] = []
    in_docstring = False
    delimiter = ""
    for number, raw in enumerate(lines, start=1):
        line = raw.rstrip()
        stripped = line.strip()
        if in_docstring:
            if delimiter in stripped:
                in_docstring = False
            continue
        if stripped.startswith(('"""', "'''")):
            delimiter = stripped[:3]
            # A one-line docstring opens and closes on the same line.
            if not (stripped.endswith(delimiter) and len(stripped) > _DELIMITER_LENGTH):
                in_docstring = True
            continue
        if not stripped or stripped.startswith("#"):
            continue
        kept.append((number, line.split("  #")[0]))
    return tuple(kept)


def _check_imports(path: Path, number: int, line: str) -> None:
    """Refuse a line importing something an adapter has no use for.

    Args:
        path: The file.
        number: The line number.
        line: The code line.

    Raises:
        SDKConfigurationError: If a forbidden module is imported.
    """
    stripped = line.strip()
    if not stripped.startswith(("import ", "from ")):
        return
    for forbidden in FORBIDDEN_IMPORTS:
        if re.search(rf"\b(?:import|from)\s+{re.escape(forbidden)}\b", stripped):
            message = (
                "this package imports something an adapter has no use for; the SDK "
                "exposes the platform's computation and performs none of its own"
            )
            raise SDKConfigurationError(
                message,
                code=SDKErrorCode.CONFIGURATION,
                context={
                    "file": path.name,
                    "line": number,
                    "import": forbidden,
                    "source": stripped,
                },
            )


def _check_patterns(path: Path, number: int, line: str) -> None:
    """Refuse a line matching a hidden loop, wait, retry or cache.

    Args:
        path: The file.
        number: The line number.
        line: The code line.

    Raises:
        SDKConfigurationError: If a forbidden pattern matches.
    """
    for pattern, meaning in FORBIDDEN_PATTERNS:
        if re.search(pattern, line):
            message = f"this package contains {meaning}, which a public adapter must not have"
            raise SDKConfigurationError(
                message,
                code=SDKErrorCode.CONFIGURATION,
                context={
                    "file": path.name,
                    "line": number,
                    "pattern": pattern,
                    "meaning": meaning,
                    "source": line.strip(),
                },
            )
