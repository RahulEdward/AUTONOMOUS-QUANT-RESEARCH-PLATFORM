"""One benchmark, fully declared before anything is measured.

:class:`BenchmarkSpec` binds a workload to a configuration and a list of metrics,
and fingerprints to a ``bs-`` derived from all three. It is the record that makes
the module's second guarantee true: *the same workload and configuration produce
the same benchmark identity.*

**Everything about a benchmark is declared before it runs.** Which metrics are
wanted, how many repetitions, how many warm-ups, what size the workload is - all
of it fixed in the specification, all of it in the identity, none of it adjusted
afterwards. Module 029's contract puts it as *no hidden parameter changes during
benchmarking*, and a specification that is immutable and fingerprinted is how
that stops being a promise.

The failure it prevents is the ordinary one: a run that came out noisy, re-run
with more repetitions, and reported without saying so. Those are two
specifications with two identifiers, and a baseline recorded under one will
refuse to compare against the other.

**A specification names no baseline and no threshold.** What counts as a
regression is supplied at comparison time by whoever is doing the comparing, so
that the same measurements can be judged against different tolerances by
different people without the benchmark itself having an opinion.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.benchmarking.enums import BenchmarkMetric
from aqrp.benchmarking.errors import BenchmarkSpecError
from aqrp.benchmarking.identity import canonical_payload, spec_identity
from aqrp.benchmarking.serialization import (
    field_mapping,
    field_str,
    field_tuple,
    sorted_mapping,
    stamp,
)
from aqrp.benchmarking.workload import BenchmarkConfig, BenchmarkWorkload

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["DEFAULT_METRICS", "BenchmarkSpec"]

#: The metrics a specification requests when the caller names none. Wall clock,
#: processor time and throughput - the three that can be taken without slowing
#: the workload. Memory is **not** among them, deliberately: tracing allocations
#: perturbs the timings measured beside it, so a caller who wants memory asks for
#: it and accepts that the timings from that run are not comparable with untraced
#: ones.
DEFAULT_METRICS: tuple[BenchmarkMetric, ...] = (
    BenchmarkMetric.ELAPSED_SECONDS,
    BenchmarkMetric.CPU_SECONDS,
    BenchmarkMetric.THROUGHPUT,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkSpec:
    """A workload, a configuration, and the metrics to take - all declared up front.

    Attributes:
        workload: What to measure.
        config: How to measure it. Defaults to three repetitions, no warm-up, no
            memory tracing.
        metrics: Which metrics to take. Defaults to :data:`DEFAULT_METRICS`.
            Held as declared, and **sorted into the identity**, because the set
            requested is a set.
        label: A caller's name for this benchmark, where the workload's own name
            is not specific enough - ``"replay-100k-cold"``.
        tags: Filing tags. Not in the identity.
        metadata: Structured metadata. Not in the identity.

    Raises:
        BenchmarkSpecError: If no metrics are requested, if memory metrics are
            requested without memory collection enabled, or if the metadata is
            not canonically serialisable.

    Example:
        >>> spec = BenchmarkSpec(
        ...     workload=BenchmarkWorkload(
        ...         name="replay", run=lambda: None, size=1000, size_unit="bars"
        ...     ),
        ... )
        >>> spec.spec_id.startswith("bs-")
        True
        >>> BenchmarkMetric.THROUGHPUT in spec.metrics
        True
    """

    workload: BenchmarkWorkload
    config: BenchmarkConfig = field(default_factory=BenchmarkConfig)
    metrics: tuple[BenchmarkMetric, ...] = DEFAULT_METRICS
    label: str = ""
    tags: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a specification that could not produce what it asks for.

        Raises:
            BenchmarkSpecError: If no metrics are requested; if a memory metric
                is requested while ``collect_memory`` is off, which would produce
                an ``UNAVAILABLE`` measurement for something the caller explicitly
                asked for and almost certainly meant to enable; or if the
                metadata cannot be canonically serialised.
        """
        if not self.metrics:
            message = "a benchmark specification requests no metrics"
            raise BenchmarkSpecError(message, context={"workload": self.workload.name})
        memory_metrics = {
            BenchmarkMetric.PEAK_MEMORY_BYTES,
            BenchmarkMetric.ALLOCATED_BYTES,
            BenchmarkMetric.ALLOCATION_COUNT,
        }
        wanted = memory_metrics & set(self.metrics)
        if wanted and not self.config.collect_memory:
            message = (
                "a benchmark specification requests a memory metric while memory "
                "collection is switched off"
            )
            raise BenchmarkSpecError(
                message,
                context={
                    "workload": self.workload.name,
                    "metrics": sorted(metric.value for metric in wanted),
                    "remedy": "set collect_memory on the configuration",
                },
            )
        canonical_payload(dict(self.metadata), field="spec.metadata")

    @property
    def spec_id(self) -> str:
        """Return this benchmark's deterministic identifier.

        Returns:
            The identifier under the ``bs-`` prefix, over the workload, the
            configuration, the metrics requested, the declared size and the
            label. **Nothing measured is in it**, which is what makes it the same
            on every machine.
        """
        return spec_identity(
            workload_id=self.workload.workload_id,
            config_id=self.config.config_id,
            metrics=[metric.value for metric in self.metrics],
            workload_size=self.workload.size,
            label=self.label,
        )

    @property
    def name(self) -> str:
        """Return the label if there is one, otherwise the workload's name."""
        return self.label or self.workload.name

    @property
    def is_environment_dependent(self) -> bool:
        """Return whether any requested metric moves with the machine.

        Returns:
            Whether any metric is environment-dependent - which, for any
            specification asking for a timing, is ``True``. Surfaced so a report
            can say so beside the numbers rather than leaving a reader to work
            out that two machines were involved.

        Example:
            >>> spec = BenchmarkSpec(
            ...     workload=BenchmarkWorkload(name="w", run=lambda: None),
            ...     metrics=(BenchmarkMetric.RECORDS_PROCESSED,),
            ... )
            >>> spec.is_environment_dependent
            False
        """
        return any(metric.is_environment_dependent for metric in self.metrics)

    def requests(self, metric: BenchmarkMetric) -> bool:
        """Return whether this specification asks for one metric.

        Args:
            metric: The metric.

        Returns:
            Whether it is in the requested set.
        """
        return metric in self.metrics

    def to_dict(self) -> dict[str, Any]:
        """Return the specification as a canonical JSON-ready mapping.

        Returns:
            Everything except the workload's callable, which cannot be
            serialised.
        """
        return stamp(
            {
                "label": self.label,
                "workload": self.workload.to_dict(),
                "config": self.config.to_dict(),
                "metrics": [metric.value for metric in self.metrics],
                "tags": list(self.tags),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the specification as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "spec_id": self.spec_id,
            "workload": self.workload.describe(),
            "config": self.config.describe(),
            "environment_dependent": self.is_environment_dependent,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any], *, run: Any = None) -> BenchmarkSpec:
        """Rebuild a specification from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.
            run: The callable to re-attach. A document cannot carry one, so a
                specification read back without one gets a placeholder that
                raises if called - a **describable** benchmark rather than a
                runnable one, which is the honest reconstruction.

        Returns:
            The specification, with the same ``bs-`` identifier it had when
            written - the callable is not in the identity, so re-attaching a
            different one does not change it. That is a real limitation and it is
            recorded in ``docs/MONITORING.md``.

        Raises:
            BenchmarkSpecError: If a metric names no known member.
        """
        workload_payload = field_mapping(payload, "workload")
        return cls(
            label=field_str(payload, "label"),
            workload=BenchmarkWorkload(
                name=field_str(workload_payload, "name"),
                run=run if run is not None else _unrunnable,
                version=field_str(workload_payload, "version", default="1"),
                description=field_str(workload_payload, "description"),
                parameters=field_mapping(workload_payload, "parameters"),
                size=(
                    None if workload_payload.get("size") is None else int(workload_payload["size"])
                ),
                size_unit=field_str(workload_payload, "size_unit"),
                metadata=field_mapping(workload_payload, "metadata"),
            ),
            config=BenchmarkConfig.from_dict(field_mapping(payload, "config")),
            metrics=tuple(_metric(value) for value in field_tuple(payload, "metrics"))
            or DEFAULT_METRICS,
            tags=field_tuple(payload, "tags"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.name} [{self.config}] {len(self.metrics)} metrics"


def _unrunnable() -> None:
    """Stand in for a callable a document could not carry.

    Raises:
        BenchmarkSpecError: Always. A specification read back from a document
            describes a benchmark; running it needs the callable re-attached,
            through
            :meth:`BenchmarkSpec.from_dict`'s ``run`` argument or through
            :class:`~aqrp.benchmarking.registry.BenchmarkRegistry`.
    """
    message = "this benchmark was read from a document and has no callable attached"
    raise BenchmarkSpecError(
        message,
        context={"remedy": "pass run= to BenchmarkSpec.from_dict, or resolve it from a registry"},
    )


def _metric(value: str) -> BenchmarkMetric:
    """Read one metric out of a serialised specification.

    Args:
        value: The stored value.

    Returns:
        The member.

    Raises:
        BenchmarkSpecError: If it names no member. Refused rather than skipped:
            a specification quietly missing a metric would compare cleanly
            against a baseline that has it, reporting ``INDETERMINATE`` where the
            truth is that the document is from a newer build.
    """
    try:
        return BenchmarkMetric(value)
    except ValueError as error:
        message = "a benchmark specification names a metric this build does not know"
        raise BenchmarkSpecError(
            message,
            context={"found": value, "known": [m.value for m in BenchmarkMetric]},
        ) from error
