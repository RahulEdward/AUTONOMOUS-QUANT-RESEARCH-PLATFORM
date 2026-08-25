"""Runs and comparisons arranged for a reader, with nothing added.

:class:`BenchmarkReport` presents runs and comparisons under a title. Like
:class:`~aqrp.monitoring.report.MonitorReport` and Module 028's reports, it is
deliberately thin: a title, the records in the order given, and counts.

**It does not rank and it does not conclude.** No fastest, no slowest, no
leaderboard, no overall verdict, no "performance improved this week". Module
029's ninth guarantee is *no ranking or winner-selection API*, and a benchmark
report is exactly where one would grow: sorting a table of runs by elapsed time
is a single line and produces a page whose top row looks like an answer.

What it adds to a bare list is a title and three counts - how many runs, how many
failed, how many comparisons regressed. Each is a sum over what is already there.

**Every environment-dependent number is marked.** The rendering prints the
declared environment beside any measurement that moves with the machine, because
a board comparing a laptop figure against a CI figure without saying so is the
most common way benchmark numbers mislead.

**Uncertainty is rendered, never hidden.** A measurement prints its median *and*
its spread and its sample count. There is no mode in which this report shows one
number per metric, because there is no single number a timer can support.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.benchmarking.comparison import BenchmarkComparison
from aqrp.benchmarking.identity import canonical_payload, report_identity
from aqrp.benchmarking.run import BenchmarkRun
from aqrp.benchmarking.serialization import (
    field_documents,
    field_mapping,
    field_str,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["BenchmarkReport"]


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkReport:
    """Runs and comparisons, titled and counted.

    Attributes:
        title: What the report is called. Required.
        runs: The runs, **in the order given**. Never reordered by outcome.
        comparisons: The comparisons, in the order given.
        description: What this report is for, in the caller's words. **Never
            generated.**
        environment: The declared environment, where every run shares one.
        revision: The declared revision, where every run shares one.
        metadata: Structured metadata. Not in the identity.

    Raises:
        BenchmarkSpecError: If the title is blank, or the metadata is not
            canonically serialisable.

    Example:
        >>> from aqrp.benchmarking.spec import BenchmarkSpec
        >>> from aqrp.benchmarking.workload import BenchmarkWorkload
        >>> spec = BenchmarkSpec(workload=BenchmarkWorkload(name="w", run=lambda: None))
        >>> report = BenchmarkReport(
        ...     title="Nightly", runs=(BenchmarkRun(spec=spec, environment="ci"),)
        ... )
        >>> report.report_id.startswith("bp-")
        True
        >>> report.run_count, report.failed_count, report.regression_count
        (1, 0, 0)
    """

    title: str
    runs: tuple[BenchmarkRun, ...] = ()
    comparisons: tuple[BenchmarkComparison, ...] = ()
    description: str = ""
    environment: str = ""
    revision: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a report nobody could identify.

        Raises:
            BenchmarkSpecError: If the title is blank, or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self,
            "title",
            require_text(self.title, field="title", subject="a benchmark report"),
        )
        canonical_payload(dict(self.metadata), field="report.metadata")

    @property
    def report_id(self) -> str:
        """Return this report's deterministic identifier.

        Returns:
            The identifier under the ``bp-`` prefix, over the title and every run
            and comparison **in order**.
        """
        return report_identity(
            title=self.title,
            run_ids=[run.run_id for run in self.runs],
            comparison_ids=[entry.comparison_id for entry in self.comparisons],
        )

    @property
    def run_count(self) -> int:
        """Return how many runs the report presents."""
        return len(self.runs)

    @property
    def failed_count(self) -> int:
        """Return how many runs recorded a workload failure."""
        return sum(1 for run in self.runs if run.failed)

    @property
    def regression_count(self) -> int:
        """Return how many metrics regressed across every comparison.

        Returns:
            The count. **A count against declared tolerances, not a verdict**:
            whether three regressions matter is a question for whoever set them.
        """
        return sum(entry.regression_count for entry in self.comparisons)

    @property
    def inconclusive_count(self) -> int:
        """Return how many comparisons could say nothing.

        Returns:
            The count. Reported beside :attr:`regression_count` because a report
            showing zero regressions out of twenty comparisons, fifteen of which
            were indeterminate, is not a clean report.
        """
        return sum(entry.inconclusive_count for entry in self.comparisons)

    @property
    def absent_measurement_count(self) -> int:
        """Return how many requested measurements came out absent."""
        return sum(run.absent_count for run in self.runs)

    def to_dict(self) -> dict[str, Any]:
        """Return the report as a canonical JSON-ready mapping."""
        return stamp(
            {
                "title": self.title,
                "description": self.description,
                "environment": self.environment,
                "revision": self.revision,
                "runs": [run.to_dict() for run in self.runs],
                "comparisons": [entry.to_dict() for entry in self.comparisons],
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping, counts included."""
        return {
            **self.to_dict(),
            "report_id": self.report_id,
            "runs": [run.describe() for run in self.runs],
            "comparisons": [entry.describe() for entry in self.comparisons],
            "run_count": self.run_count,
            "failed_count": self.failed_count,
            "regression_count": self.regression_count,
            "inconclusive_count": self.inconclusive_count,
            "absent_measurement_count": self.absent_measurement_count,
        }

    def render_text(self) -> str:
        """Return a plain-text rendering, deterministic and locale-free.

        Returns:
            The title, then one block per run **in the order given**, then the
            comparisons. Every measurement prints its median, its spread and its
            sample count - never a single number - and an environment-dependent
            metric prints the declared environment beside it.

            Absences print their status and reason. Nothing is sorted, and
            nothing is omitted.

        Example:
            >>> from aqrp.benchmarking.enums import BenchmarkMetric
            >>> from aqrp.benchmarking.measurement import BenchmarkMeasurement
            >>> from aqrp.benchmarking.spec import BenchmarkSpec
            >>> from aqrp.benchmarking.workload import BenchmarkWorkload
            >>> spec = BenchmarkSpec(workload=BenchmarkWorkload(name="w", run=lambda: None))
            >>> run = BenchmarkRun(
            ...     spec=spec,
            ...     environment="ci",
            ...     measurements=(
            ...         BenchmarkMeasurement.unavailable(
            ...             BenchmarkMetric.CPU_SECONDS, reason="not requested"
            ...         ),
            ...     ),
            ... )
            >>> print(BenchmarkReport(title="N", runs=(run,)).render_text())
            N
            =
            <BLANKLINE>
            ## w [ci]
            measured 0 of 1, reproducibility not_checked
            - cpu_seconds: unavailable (not requested) (environment-dependent)
            <BLANKLINE>
        """
        lines = [self.title, "=" * len(self.title)]
        if self.description:
            lines.extend(["", self.description])
        for run in self.runs:
            lines.extend(["", f"## {run.spec.name} [{run.environment or 'no environment'}]"])
            state = " FAILED" if run.failed else ""
            lines.append(
                f"measured {run.measured_count} of {len(run.measurements)}, "
                f"reproducibility {run.reproducibility.value}{state}"
            )
            for measurement in run.measurements:
                marker = " (environment-dependent)" if measurement.is_environment_dependent else ""
                lines.append(f"- {measurement}{marker}")
        for entry in self.comparisons:
            lines.extend(["", f"## comparison {entry.run_id} vs {entry.baseline_id}"])
            lines.append(
                f"{entry.regression_count} regressed, "
                f"{entry.inconclusive_count} inconclusive, "
                f"tolerance {entry.tolerances.default:.1%}"
            )
            lines.extend(f"- {record}" for record in entry.regressions)
        return "\n".join(lines) + "\n"

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> BenchmarkReport:
        """Rebuild a report from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The report, with the same ``bp-`` identifier it had when written.
        """
        return cls(
            title=field_str(payload, "title"),
            description=field_str(payload, "description"),
            environment=field_str(payload, "environment"),
            revision=field_str(payload, "revision"),
            runs=tuple(BenchmarkRun.from_dict(entry) for entry in field_documents(payload, "runs")),
            comparisons=tuple(
                BenchmarkComparison.from_dict(entry)
                for entry in field_documents(payload, "comparisons")
            ),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.title}: {self.run_count} runs, {self.failed_count} failed, "
            f"{self.regression_count} regressed, {self.inconclusive_count} inconclusive"
        )
