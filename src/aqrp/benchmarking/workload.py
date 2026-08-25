"""What is being measured, and how the measuring is set up.

Two records. A :class:`BenchmarkWorkload` names a piece of work and holds the
callable that performs it; a :class:`BenchmarkConfig` says how many times to run
it and what to collect.

**A workload is declared, never generated.** There is no function here that
enumerates workloads, sweeps a parameter, expands a grid or discovers what is
worth measuring. Module 029's contract forbids all of it, and the reason is the
one the platform applies everywhere: a benchmark suite that generated its own
workloads would be searching a space, and the space it searched would be one
nobody wrote down. A caller who wants to measure three input sizes declares three
workloads.

**The callable is opaque and its version is declared.** This package cannot see
what a callable does, so it cannot fingerprint it - and hashing the bytecode
would produce an identifier that moved with the Python version rather than with
the work. So :attr:`BenchmarkWorkload.version` is a string the caller bumps when
the work changes. The limitation is real, it is recorded in ``docs/MONITORING.md``,
and it is preferable to an identity that appears content-derived and is not.

**A workload reports its own counters.** Cache hits, records processed, a result
fingerprint - these come back from the callable in a
:class:`WorkloadOutcome`, because the only thing that can count a cache hit is
the thing with the cache. Nothing here inspects, instruments or wraps the work to
extract them.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.benchmarking.errors import BenchmarkSpecError
from aqrp.benchmarking.identity import (
    canonical_payload,
    config_identity,
    content_digest,
    workload_identity,
)
from aqrp.benchmarking.serialization import (
    field_mapping,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ["BenchmarkConfig", "BenchmarkWorkload", "WorkloadOutcome"]


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkloadOutcome:
    """What a workload reports about itself after one repetition.

    Everything here is **the workload's own account**. Nothing in this package
    inspects a cache, counts records or fingerprints a result: the only thing
    that can do those correctly is the code that did the work.

    Attributes:
        records_processed: How many units it actually handled. ``None`` when it
            did not say - which stays distinct from zero, because "processed
            nothing" and "did not count" are different reports.
        cache_hits: Hits it observed, or ``None``.
        cache_misses: Misses it observed, or ``None``.
        result_fingerprint: A digest of whatever it produced, for the
            reproducibility check. ``None`` when it did not supply one, and the
            run is then ``NOT_CHECKED`` rather than assumed reproducible.
        detail: Anything else the workload wants on the record.

    Example:
        >>> outcome = WorkloadOutcome(records_processed=1000, cache_hits=940, cache_misses=60)
        >>> outcome.cache_hit_ratio
        0.94
        >>> WorkloadOutcome().cache_hit_ratio is None
        True
    """

    records_processed: int | None = None
    cache_hits: int | None = None
    cache_misses: int | None = None
    result_fingerprint: str | None = None
    detail: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse counters that cannot be true.

        Raises:
            BenchmarkSpecError: If any count is negative, or the detail is not
                canonically serialisable.
        """
        for name in ("records_processed", "cache_hits", "cache_misses"):
            value = getattr(self, name)
            if value is not None and value < 0:
                message = "a workload outcome count must not be negative"
                raise BenchmarkSpecError(message, context={"field": name, "found": value})
        canonical_payload(dict(self.detail), field="outcome.detail")

    @property
    def cache_hit_ratio(self) -> float | None:
        """Return hits over hits plus misses, or ``None``.

        Returns:
            The ratio, or ``None`` when neither counter was reported or both are
            zero. **``None``, not zero**: a workload with no cache and one whose
            cache never hit are different situations, and a benchmark board
            showing ``0.00`` for both loses the difference.

        Example:
            >>> WorkloadOutcome(cache_hits=0, cache_misses=0).cache_hit_ratio is None
            True
            >>> WorkloadOutcome(cache_hits=1, cache_misses=1).cache_hit_ratio
            0.5
        """
        if self.cache_hits is None and self.cache_misses is None:
            return None
        hits = self.cache_hits or 0
        misses = self.cache_misses or 0
        total = hits + misses
        if total == 0:
            return None
        return hits / total

    def to_dict(self) -> dict[str, Any]:
        """Return the outcome as a canonical JSON-ready mapping."""
        return stamp(
            {
                "records_processed": self.records_processed,
                "cache_hits": self.cache_hits,
                "cache_misses": self.cache_misses,
                "result_fingerprint": self.result_fingerprint,
                "detail": sorted_mapping(dict(self.detail)),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> WorkloadOutcome:
        """Rebuild an outcome from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The outcome, absences preserved.
        """
        fingerprint = payload.get("result_fingerprint")
        return cls(
            records_processed=_optional_int(payload, "records_processed"),
            cache_hits=_optional_int(payload, "cache_hits"),
            cache_misses=_optional_int(payload, "cache_misses"),
            result_fingerprint=None if fingerprint is None else str(fingerprint),
            detail=field_mapping(payload, "detail"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkWorkload:
    """One named, declared, repeatable piece of work.

    Attributes:
        name: What it is called. Required, and stable - it is half the identity.
        run: The callable. Takes no arguments and returns either ``None`` or a
            :class:`WorkloadOutcome`. **Opaque to this package**: never
            inspected, never wrapped, never introspected for source.
        version: The caller's version for the work. Bumped when what the callable
            does changes. **Declared, because a callable cannot be fingerprinted
            honestly** - see the module docstring.
        description: What it measures, in the caller's words.
        parameters: The declared inputs - sizes, flags, paths. Part of the
            identity, so two workloads differing only in a parameter are two
            workloads.
        size: How many units the work will process, where the caller knows.
            ``None`` when unknown, and throughput is then undefined rather than
            computed against an assumed one.
        size_unit: What the size counts - ``bars``, ``orders``, ``rows``.
        metadata: Structured metadata. Not in the identity.

    Raises:
        BenchmarkSpecError: If the name is blank, the size is negative, or the
            parameters or metadata are not canonically serialisable.

    Example:
        >>> workload = BenchmarkWorkload(
        ...     name="engine-replay",
        ...     run=lambda: None,
        ...     version="1",
        ...     parameters={"bars": 100_000},
        ...     size=100_000,
        ...     size_unit="bars",
        ... )
        >>> workload.workload_id.startswith("bw-")
        True
    """

    name: str
    run: Callable[[], WorkloadOutcome | None]
    version: str = "1"
    description: str = ""
    parameters: Mapping[str, Any] = field(default_factory=dict)
    size: int | None = None
    size_unit: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a workload that cannot be identified or reproduced.

        Raises:
            BenchmarkSpecError: If the name is blank, the workload is not
                callable or needs arguments, the size is negative, or the
                parameters or metadata cannot be canonically serialised.
        """
        object.__setattr__(
            self, "name", require_text(self.name, field="name", subject="a benchmark workload")
        )
        object.__setattr__(
            self,
            "version",
            require_text(self.version, field="version", subject="a benchmark workload"),
        )
        self._check_runnable()
        if self.size is not None and self.size < 0:
            message = "a benchmark workload size must not be negative"
            raise BenchmarkSpecError(message, context={"name": self.name, "size": self.size})
        canonical_payload(dict(self.parameters), field="workload.parameters")
        canonical_payload(dict(self.metadata), field="workload.metadata")

    def _check_runnable(self) -> None:
        """Refuse a workload the runner could not call with no arguments.

        The runner invokes ``run()`` with nothing, so a callable needing
        arguments would fail on the first repetition - deep inside the harness,
        after the warm-ups, with a ``TypeError`` that reads like a bug in the
        benchmark framework. Catching it here says which workload is wrong.

        Checking the signature rather than ``callable()`` is deliberate: the
        field is annotated ``Callable``, so a ``callable()`` test is dead code
        for anyone respecting the annotation, whereas ``signature`` catches both
        a non-callable *and* the far commoner mistake of a workload that takes
        parameters.

        Raises:
            BenchmarkSpecError: If the workload is not callable, or requires an
                argument the runner cannot supply.
        """
        try:
            parameters = inspect.signature(self.run).parameters
        except TypeError as error:
            message = "a benchmark workload's run must be callable"
            raise BenchmarkSpecError(
                message, context={"name": self.name, "found": type(self.run).__name__}
            ) from error
        except ValueError:  # pragma: no cover - some builtins expose no signature
            return
        required = [
            name
            for name, parameter in parameters.items()
            if parameter.default is inspect.Parameter.empty
            and parameter.kind
            in {inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD}
        ]
        if required:
            message = "a benchmark workload must be callable with no arguments"
            raise BenchmarkSpecError(
                message,
                context={
                    "name": self.name,
                    "required": required,
                    "remedy": "bind the arguments with functools.partial or a closure",
                },
            )

    @property
    def workload_id(self) -> str:
        """Return this workload's deterministic identifier.

        Returns:
            The identifier under the ``bw-`` prefix, over the name, the declared
            version and the declared parameters. **The callable itself is not in
            it**, and cannot be: see the module docstring.
        """
        return workload_identity(
            name=self.name,
            version=self.version,
            parameter_digest=content_digest(
                sorted_mapping(dict(self.parameters)), field="workload.parameters"
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the workload as a canonical JSON-ready mapping.

        Returns:
            Everything **except the callable**, which cannot be serialised. A
            workload read back from a document is a description of one, not a
            runnable one - which is why
            :class:`~aqrp.benchmarking.registry.BenchmarkRegistry` exists, to
            re-attach a callable to a name a document names.
        """
        return stamp(
            {
                "name": self.name,
                "version": self.version,
                "description": self.description,
                "parameters": sorted_mapping(dict(self.parameters)),
                "size": self.size,
                "size_unit": self.size_unit,
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the workload as a JSON-ready mapping, identifier included."""
        return {**self.to_dict(), "workload_id": self.workload_id}

    def __str__(self) -> str:
        """Return a compact human rendering."""
        size = f", {self.size} {self.size_unit or 'units'}" if self.size is not None else ""
        return f"{self.name}@{self.version}{size}"


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkConfig:
    """How a workload is to be measured.

    Attributes:
        repeats: How many measured repetitions. Must be positive. More
            repetitions do not make a timing exact; they make its spread
            visible, which is the honest thing a benchmark can offer.
        warmups: How many unmeasured repetitions to run first. **Part of the
            identity**: a benchmark run cold and one run warm are different
            benchmarks, and conflating them is how a cache effect gets read as a
            speed-up. Defaults to zero, so a caller who wants warm numbers has to
            say so.
        collect_memory: Whether to trace allocations. Off by default, because
            ``tracemalloc`` slows the workload it is measuring - which makes the
            timings from a memory-traced run incomparable with untraced ones, and
            the configuration identity records which kind this was.
        collect_cpu: Whether to record processor time alongside the wall clock.
        check_reproducibility: Whether to compare result fingerprints across
            repetitions.
        options: Further declared options.
        metadata: Structured metadata. Not in the identity.

    Raises:
        BenchmarkSpecError: If the repeat count is not positive, the warm-up
            count is negative, or the options or metadata are not canonically
            serialisable.

    Example:
        >>> config = BenchmarkConfig(repeats=5, warmups=1, collect_memory=True)
        >>> config.config_id.startswith("bg-")
        True
        >>> config.total_executions
        6
    """

    repeats: int = 3
    warmups: int = 0
    collect_memory: bool = False
    collect_cpu: bool = True
    check_reproducibility: bool = True
    options: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a configuration that cannot produce a measurement.

        Raises:
            BenchmarkSpecError: If ``repeats`` is not positive, ``warmups`` is
                negative, or the options or metadata cannot be canonically
                serialised.
        """
        if self.repeats <= 0:
            message = "a benchmark configuration must ask for at least one repetition"
            raise BenchmarkSpecError(message, context={"repeats": self.repeats})
        if self.warmups < 0:
            message = "a benchmark warm-up count must not be negative"
            raise BenchmarkSpecError(message, context={"warmups": self.warmups})
        canonical_payload(dict(self.options), field="config.options")
        canonical_payload(dict(self.metadata), field="config.metadata")

    @property
    def config_id(self) -> str:
        """Return this configuration's deterministic identifier.

        Returns:
            The identifier under the ``bg-`` prefix, over the repeat and warm-up
            counts, the collection flags and the declared options.
        """
        return config_identity(
            repeats=self.repeats,
            warmups=self.warmups,
            collect_memory=self.collect_memory,
            collect_cpu=self.collect_cpu,
            option_digest=content_digest(
                sorted_mapping(dict(self.options)), field="config.options"
            ),
        )

    @property
    def total_executions(self) -> int:
        """Return how many times the workload will run in total.

        Returns:
            Warm-ups plus repeats. Surfaced because a caller sizing a suite needs
            it, and because it makes the cost of a warm-up visible.
        """
        return self.warmups + self.repeats

    def to_dict(self) -> dict[str, Any]:
        """Return the configuration as a canonical JSON-ready mapping."""
        return stamp(
            {
                "repeats": self.repeats,
                "warmups": self.warmups,
                "collect_memory": self.collect_memory,
                "collect_cpu": self.collect_cpu,
                "check_reproducibility": self.check_reproducibility,
                "options": sorted_mapping(dict(self.options)),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the configuration as a JSON-ready mapping, identifier included."""
        return {
            **self.to_dict(),
            "config_id": self.config_id,
            "total_executions": self.total_executions,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> BenchmarkConfig:
        """Rebuild a configuration from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The configuration, with the same ``bg-`` identifier it had.

        Example:
            >>> original = BenchmarkConfig(repeats=7, warmups=2)
            >>> BenchmarkConfig.from_dict(original.to_dict()) == original
            True
        """
        return cls(
            repeats=int(payload.get("repeats", 3)),
            warmups=int(payload.get("warmups", 0)),
            collect_memory=bool(payload.get("collect_memory", False)),
            collect_cpu=bool(payload.get("collect_cpu", True)),
            check_reproducibility=bool(payload.get("check_reproducibility", True)),
            options=field_mapping(payload, "options"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.repeats}x (+{self.warmups} warm-up)"


def _optional_int(payload: Mapping[str, Any], key: str) -> int | None:
    """Read an optional integer field, preserving absence.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The integer, or ``None`` when absent. Never zero for an absent key.

    Raises:
        BenchmarkSpecError: If the value is present and is not an integer.
    """
    raw = payload.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        message = "a workload outcome count must be a number"
        raise BenchmarkSpecError(message, context={"field": key, "found": type(raw).__name__})
    return int(raw)
