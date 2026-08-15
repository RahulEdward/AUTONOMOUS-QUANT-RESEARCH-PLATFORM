"""Shared type vocabulary for the platform.

Two categories live here:

* **Aliases** that give a name to a shape used across layer boundaries
  (``JSONValue``, ``PathLike``). They exist so signatures stay readable and so
  a later change of representation is a one-line edit.
* **Structural protocols** describing capabilities rather than classes. The
  platform prefers ``isinstance``-free duck typing verified statically: a
  component that has a ``name`` satisfies :class:`Named` without inheriting
  from anything, which keeps the kernel free of base-class gravity.

Nothing here has behaviour or state. Anything with behaviour belongs in a
dedicated kernel module.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Hashable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final, Protocol, TypeVar, runtime_checkable

if TYPE_CHECKING:
    from os import PathLike as _OSPathLike

__all__ = [
    "MISSING",
    "Comparable",
    "Disposable",
    "Factory",
    "Identified",
    "JSONArray",
    "JSONObject",
    "JSONValue",
    "K",
    "Named",
    "PathLike",
    "Predicate",
    "Sentinel",
    "SerializableMapping",
    "T",
    "T_co",
    "T_contra",
    "Transform",
    "V",
]

# --- Type variables -----------------------------------------------------------
T = TypeVar("T")
T_co = TypeVar("T_co", covariant=True)
T_contra = TypeVar("T_contra", contravariant=True)
K = TypeVar("K", bound=Hashable)
V = TypeVar("V")

# --- Structural aliases -------------------------------------------------------
# Declared with PEP 695 `type` statements, which are lazily evaluated. That is
# what allows JSONValue to reference JSONArray before it exists, and PathLike to
# reference a name that is only imported for type checking.

type PathLike = str | _OSPathLike[str]
"""Anything acceptable where a filesystem path is expected."""

type JSONArray = Sequence[JSONValue]
"""A JSON array."""

type JSONObject = Mapping[str, JSONValue]
"""A JSON object."""

type JSONValue = str | int | float | bool | JSONArray | JSONObject | None
"""A JSON document, exactly as ``json.loads`` produces it.

The contract for every value that crosses a serialisation boundary.
"""

type SerializableMapping = Mapping[str, JSONValue]
"""A mapping already reduced to serialisable primitives."""

type Factory[T] = Callable[[], T]
"""A zero-argument callable producing a value.

The shape the dependency-injection container uses for lazily built services.
"""

type Predicate[T] = Callable[[T], bool]
"""A boolean test over a value, used by filters and selection rules."""

type Transform[T] = Callable[[T], T]
"""A value-to-value mapping, used by pipeline stages."""


class Sentinel(enum.Enum):
    """Single-valued enum providing a typed "no value supplied" marker.

    ``None`` is a legitimate configuration value throughout the platform, so it
    cannot double as "absent". An enum is used rather than a bare object
    because it narrows correctly under static analysis and survives copying and
    pickling as a singleton.
    """

    MISSING = enum.auto()

    def __repr__(self) -> str:
        """Render as ``MISSING`` so it reads well in signatures and tracebacks."""
        return self.name


#: The canonical "argument not supplied" marker. Compare with ``is MISSING``.
MISSING: Final[Sentinel] = Sentinel.MISSING


@runtime_checkable
class Named(Protocol):
    """Anything that carries a stable, human-meaningful name.

    Registries, plugins, strategies, indicators and report sections all satisfy
    this; the registry machinery relies on it for defaulted keys.
    """

    @property
    def name(self) -> str:
        """Return the stable name of this object."""
        ...


@runtime_checkable
class Identified(Protocol):
    """Anything carrying a globally unique identifier distinct from its name.

    Names are for humans and may repeat across namespaces; identifiers are for
    machines and never repeat. Experiment records, runs and artefacts satisfy
    this protocol.
    """

    @property
    def identifier(self) -> str:
        """Return the globally unique identifier of this object."""
        ...


@runtime_checkable
class Disposable(Protocol):
    """A resource that must be released explicitly.

    Implemented by adapters holding file handles, connections or subprocesses.
    :mod:`aqrp.core.lifecycle` disposes registered components in reverse
    construction order.
    """

    def dispose(self) -> None:
        """Release the underlying resource. Must be idempotent."""
        ...


class Comparable(Protocol):
    """Total-ordering protocol, used to bound generics over sortable values."""

    def __lt__(self, other: Any, /) -> bool:
        """Return whether this value sorts before ``other``."""
        ...
