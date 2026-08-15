"""What a run records about itself, so the same result can be produced again.

The platform's first commitment is that a result which cannot be reproduced is
not a result. For a backtest that means one thing concretely: everything that
could change the numbers is hashed, and the hashes travel with the numbers.

:class:`RunManifest` is built **before** the first bar is processed. That
ordering is not incidental - a manifest assembled at the end could record what
the run turned out to use rather than what it was asked to use, and the
difference between those two is exactly the class of bug the manifest exists to
catch.

What goes in:

* the **dataset**, hashed over its actual bytes - timestamps and prices - not
  over a filename, because two files with the same name are routinely different
  and the same data under two names is routinely the same;
* the **strategy**'s identity, version, class and the hooks it implements;
* the **configuration**: every policy, every limit, every timing rule;
* the **execution model**, the **cost model**, the **sizer** and the **risk
  controls**, each by its own fingerprint;
* the **seed**, and
* the **engine version**.

Two runs whose manifests match must produce identical results. Two runs whose
manifests differ are not comparable, and a report placing them in the same table
is making a claim it cannot support.
"""

from __future__ import annotations

import hashlib
import platform
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.__about__ import __version__
from aqrp.core.identifiers import content_id
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.domain.chunks import BarChunk

__all__ = ["ENGINE_VERSION", "RunManifest", "hash_chunk", "hash_dataset"]

#: The engine's own version, part of every manifest. Bumped when a change to
#: this package could alter a result: a new fill rule, a changed default, a
#: corrected identity. A result produced under a different engine version is not
#: comparable even when everything else matches, and this is what says so.
ENGINE_VERSION = "1.0.0"

#: Digest length kept from each hash. 128 bits is far beyond collision risk for
#: the number of datasets any deployment will hold, and it fits on a line.
_DIGEST_CHARS = 32


def hash_chunk(chunk: BarChunk) -> str:
    """Return a content hash of one instrument's bars.

    Args:
        chunk: The bars.

    Returns:
        A hex digest over the raw bytes of every column.

    Hashing the *bytes* rather than a summary is deliberate. A hash over the row
    count and the first and last timestamps is cheap and would collide with any
    series that had a single price corrected in the middle - which is precisely
    the change a reproducibility check most needs to catch, because it changes
    the result and nothing else about the run looks different.

    Example:
        >>> from aqrp.domain.chunks import BarChunk
        >>> chunk = BarChunk.from_arrays(
        ...     ["2026-01-01", "2026-01-02"],
        ...     [1.0, 2.0],
        ...     [1.5, 2.5],
        ...     [0.5, 1.5],
        ...     [1.2, 2.2],
        ...     [10.0, 20.0],
        ... )
        >>> len(hash_chunk(chunk))
        32
        >>> hash_chunk(chunk) == hash_chunk(chunk)
        True
    """
    digest = hashlib.blake2b(digest_size=_DIGEST_CHARS // 2)
    for column in chunk.columns():
        digest.update(np.ascontiguousarray(column).tobytes())
    return digest.hexdigest()


def hash_dataset(data: Mapping[str, BarChunk]) -> dict[str, str]:
    """Return a content hash per instrument.

    Args:
        data: Bars keyed by symbol.

    Returns:
        Symbol to digest, ordered by symbol so the mapping is deterministic.
    """
    return {symbol: hash_chunk(data[symbol]) for symbol in sorted(data)}


@dataclass(frozen=True, slots=True, kw_only=True)
class RunManifest:
    """Everything needed to reproduce a run, recorded before it starts.

    Attributes:
        engine_version: Version of this package.
        platform_version: Version of the whole platform.
        dataset_hashes: Content digest per instrument.
        dataset_rows: Bar count per instrument.
        dataset_span: First and last instant of the replay, as ISO strings.
        strategy: The strategy's identity, version, class and hooks.
        configuration: Every policy and limit in force.
        execution_model: The execution model's fingerprint.
        cost_model: The cost model's fingerprint.
        sizer: The position sizer's fingerprint.
        risk_controls: Each risk control's fingerprint, in application order.
        instruments: Each instrument's trading terms.
        seed: The run's root seed.
        python_version: Interpreter version, for the rare numerical difference
            that is genuinely the interpreter's.
        numpy_version: NumPy version, for the same reason.

    Example:
        >>> manifest = RunManifest(
        ...     dataset_hashes={"EURUSD": "abc"},
        ...     dataset_rows={"EURUSD": 100},
        ...     strategy={"strategy_id": "demo", "version": "1.0.0"},
        ...     seed=20260812,
        ... )
        >>> manifest.fingerprint().startswith("run-")
        True
        >>> manifest.fingerprint() == manifest.fingerprint()
        True
    """

    engine_version: str = ENGINE_VERSION
    platform_version: str = __version__
    dataset_hashes: dict[str, str] = field(default_factory=dict)
    dataset_rows: dict[str, int] = field(default_factory=dict)
    dataset_span: tuple[str, str] | None = None
    strategy: dict[str, Any] = field(default_factory=dict)
    configuration: dict[str, Any] = field(default_factory=dict)
    execution_model: dict[str, Any] = field(default_factory=dict)
    cost_model: dict[str, Any] = field(default_factory=dict)
    sizer: dict[str, Any] = field(default_factory=dict)
    risk_controls: list[dict[str, Any]] = field(default_factory=list)
    instruments: dict[str, Any] = field(default_factory=dict)
    seed: int = 0
    python_version: str = field(default_factory=platform.python_version)
    numpy_version: str = field(default_factory=lambda: np.__version__)

    def to_dict(self) -> dict[str, Any]:
        """Return the manifest as a JSON-serialisable mapping.

        Returns:
            Every field, with mappings sorted so the rendering is stable.
        """
        return {
            "engine_version": self.engine_version,
            "platform_version": self.platform_version,
            "dataset_hashes": dict(sorted(self.dataset_hashes.items())),
            "dataset_rows": dict(sorted(self.dataset_rows.items())),
            "dataset_span": list(self.dataset_span) if self.dataset_span else None,
            "strategy": _sorted(self.strategy),
            "configuration": _sorted(self.configuration),
            "execution_model": _sorted(self.execution_model),
            "cost_model": _sorted(self.cost_model),
            "sizer": _sorted(self.sizer),
            "risk_controls": [_sorted(control) for control in self.risk_controls],
            "instruments": _sorted(self.instruments),
            "seed": self.seed,
            "python_version": self.python_version,
            "numpy_version": self.numpy_version,
        }

    def fingerprint(self) -> str:
        """Return one identifier for the whole run specification.

        Returns:
            A content-addressed identifier prefixed ``run-``. Two requests
            producing the same fingerprint must produce the same result; two
            producing different fingerprints are different backtests and are
            recorded as such.

        The interpreter and NumPy versions are deliberately **excluded** from
        the fingerprint while remaining in the manifest. Including them would
        make the identity of a backtest change when a machine is upgraded, which
        would break every comparison across an upgrade; recording them means a
        genuine numerical difference between two machines can still be traced.
        """
        payload = self.to_dict()
        payload.pop("python_version")
        payload.pop("numpy_version")
        return content_id(payload, prefix="run")

    def to_json(self) -> str:
        """Return the manifest as indented JSON, for storage beside a result."""
        return dump_json(self.to_dict(), indent=2)

    def differences(self, other: RunManifest) -> tuple[str, ...]:
        """Return the fields in which two manifests disagree.

        Args:
            other: The manifest to compare against.

        Returns:
            The differing field names, sorted. The first thing to look at when
            two runs that should have matched did not - and it answers the
            question directly rather than leaving a reader to diff two JSON
            documents by eye.
        """
        mine = self.to_dict()
        theirs = other.to_dict()
        return tuple(sorted(key for key in mine if mine[key] != theirs.get(key)))


def _sorted(mapping: Mapping[str, Any]) -> dict[str, Any]:
    """Return a mapping with its keys in sorted order.

    Args:
        mapping: The mapping.

    Returns:
        A new dict, ordered - so the manifest renders identically whatever order
        the engine happened to populate it in.
    """
    return dict(sorted(mapping.items()))
