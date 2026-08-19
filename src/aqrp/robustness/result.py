"""The robustness result: every scenario, every comparison, and what it does not say.

This is the artefact that travels into an experiment record and out of a report.
Six properties matter more than what it contains.

**Every scenario remains independently inspectable.** The result is a list of
:class:`~aqrp.robustness.scenario.ScenarioResult` rows, each carrying its own
perturbation in full, its provenance, its execution path, its values, its
degradations, its threshold evaluations and its warnings. Nothing is aggregated
away, and no row is dropped for being skipped, undefined or failed.

**The baseline is on the result, once, and every scenario points at it.** A report
whose rows were compared against different fixed points is a table whose rows
cannot be compared with each other, and nothing in the table would say so.

**Failing scenarios are never hidden.** They appear in the rows, they are counted
separately in the fragility summary, and :meth:`RobustnessResult.failures` returns
them directly. A robustness report that quietly omitted the scenarios that broke
would be worse than no report.

**There is no verdict unless the caller supplied thresholds.** No pass mark, no
score, no grade, no recommendation. :attr:`RobustnessResult.has_verdict` says which
kind of report this is, and a report with no verdict is the expected output rather
than an incomplete one.

**Two limitations are stated on the result itself, not buried in prose.**

*Multiple testing.* The result reports how many scenarios, checks and comparisons
it holds, and applies **no** correction for any of them. Ninety scenarios evaluated
against a threshold will produce failures by chance; nothing here adjusts for that,
nothing here computes a deflated statistic, and nothing here makes a significance
claim of any kind. A layer that wants one has the trial count recorded honestly,
per question, which is the precondition rather than the correction.

*Data snooping.* Every scenario records where its configuration came from, and the
result surfaces the counts. A scenario marked ``DATA_DEPENDENT`` was chosen after
somebody looked at the performance and is **not** independent evidence about that
performance; one marked ``UNDECLARED`` might be either, and the result says how
many of those there are rather than assuming the flattering answer.

**It is reproducible.** The identity, the ordering and the contents of two results
over one baseline under one configuration with one set of experiments are
identical. The creation timestamp and the elapsed time are execution metadata,
excluded from every fingerprint, and are the only fields that differ between two
such runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aqrp.robustness.enums import Provenance, ScenarioStatus
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from aqrp.robustness.baseline import Baseline
    from aqrp.robustness.config import RobustnessConfig
    from aqrp.robustness.enums import CheckFamily
    from aqrp.robustness.experiment import RobustnessExperiment
    from aqrp.robustness.fragility import FragilitySummary
    from aqrp.robustness.identity import RobustnessIdentity
    from aqrp.robustness.scenario import ScenarioResult
    from aqrp.robustness.thresholds import ThresholdEvaluation

__all__ = ["ExecutionMetadata", "RobustnessResult"]

#: What this module does not do about multiple comparisons, stated on every
#: result rather than left to a reader's assumption.
MULTIPLE_TESTING_NOTE = (
    "this analysis applies NO multiple-testing correction. It reports how many "
    "scenarios, checks and comparisons it holds and nothing more: no deflated "
    "statistic, no adjusted threshold and no significance claim of any kind. A set "
    "of scenarios evaluated against a threshold will produce failures by chance, "
    "and the trial count is recorded so that a layer which corrects for it can, not "
    "because anything here has"
)

#: What a data-dependent scenario is and is not, stated wherever one appears.
DATA_SNOOPING_NOTE = (
    "a scenario recorded as data_dependent was chosen after inspecting performance "
    "and is not independent evidence about that performance; one recorded as "
    "undeclared may be either, and this result does not assume the flattering answer"
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionMetadata:
    """When and how the run happened, and nothing the numbers depend on.

    Held separately from the result's substance and excluded from every
    fingerprint. A reader wants to know a result is four months old; a cache and a
    comparison must not.

    Attributes:
        created_at: When the run finished, UTC.
        duration_ms: How long it took, in milliseconds.
        scenarios_evaluated: How many scenarios ran.
        views_measured: How many distinct views were measured. Lower than the
            scenario count wherever two scenarios derived the same view, which is
            what the context's memo is for.
        engine_version: The robustness engine's version.
        statistics_engine_version: Module 019's version, since every number in the
            result came through it.
        platform_version: The platform's version.

    Example:
        >>> ExecutionMetadata(scenarios_evaluated=40).scenarios_evaluated
        40
    """

    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    duration_ms: float = 0.0
    scenarios_evaluated: int = 0
    views_measured: int = 0
    engine_version: str = ""
    statistics_engine_version: str = ""
    platform_version: str = ""

    def describe(self) -> dict[str, Any]:
        """Return the metadata as a JSON-ready mapping.

        Returns:
            Every field, with the instant as an ISO string.
        """
        return {
            "created_at": self.created_at.isoformat(),
            "duration_ms": round(self.duration_ms, 3),
            "scenarios_evaluated": self.scenarios_evaluated,
            "views_measured": self.views_measured,
            "engine_version": self.engine_version,
            "statistics_engine_version": self.statistics_engine_version,
            "platform_version": self.platform_version,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class RobustnessResult:
    """Everything one robustness analysis tested, and everything it could not.

    Attributes:
        identity: Which analysis this was.
        baseline: The one immutable fixed point every scenario was compared
            against.
        config: The policy the numbers were produced under.
        experiments: The questions that were asked, in identifier order.
        scenarios: Every scenario, in scenario-identifier order and never in an
            order derived from what they produced.
        baseline_values: What the baseline measured, by metric identifier.
        baseline_reasons: Why a baseline metric had no value, where it had none.
        fragility: Deterministic counts over the scenarios. Not a score.
        warnings: What the run had to assume or could not do.
        registry_fingerprint: A digest over every registered check's definition, so
            a result produced under an older definition is recognisable.
        execution: When and how the run happened. Excluded from every fingerprint.

    Example:
        >>> from aqrp.robustness.baseline import Baseline
        >>> from aqrp.robustness.config import RobustnessConfig
        >>> from aqrp.robustness.fragility import summarise
        >>> from aqrp.robustness.identity import RobustnessIdentity
        >>> from aqrp.statistics.observations import SourceRef
        >>> result = RobustnessResult(
        ...     identity=RobustnessIdentity(
        ...         result_id="rr-1", config_id="rc-1", baseline_id="bl-1", source_id="run-1"
        ...     ),
        ...     baseline=Baseline(source=SourceRef(source_id="run-1")),
        ...     config=RobustnessConfig(),
        ...     fragility=summarise((), metrics=()),
        ... )
        >>> result.scenario_count
        0
        >>> result.has_verdict
        False
    """

    identity: RobustnessIdentity
    baseline: Baseline
    config: RobustnessConfig
    experiments: tuple[RobustnessExperiment, ...] = ()
    scenarios: tuple[ScenarioResult, ...] = ()
    baseline_values: dict[str, float | None] = field(default_factory=dict)
    baseline_reasons: dict[str, str] = field(default_factory=dict)
    fragility: FragilitySummary
    warnings: tuple[str, ...] = ()
    registry_fingerprint: str = ""
    execution: ExecutionMetadata = field(default_factory=ExecutionMetadata)

    @property
    def result_id(self) -> str:
        """Return the deterministic identifier of this analysis."""
        return self.identity.result_id

    @property
    def scenario_count(self) -> int:
        """Return how many scenarios the result holds."""
        return len(self.scenarios)

    @property
    def has_verdict(self) -> bool:
        """Return whether any explicit threshold was applied.

        Returns:
            ``False`` when the caller supplied none, which is the default and the
            expected case. This module publishes no universal pass mark, so a
            result with no verdict is complete rather than unfinished.
        """
        return self.fragility.has_verdict

    def scenario(self, scenario_id: str) -> ScenarioResult | None:
        """Return one scenario by identifier.

        Args:
            scenario_id: The identifier.

        Returns:
            The scenario, or ``None`` when the result does not hold it.
        """
        for row in self.scenarios:
            if row.scenario_id == scenario_id:
                return row
        return None

    def named(self, name: str) -> ScenarioResult | None:
        """Return one scenario by its human label.

        Args:
            name: The label.

        Returns:
            The scenario, or ``None``. Names are unique within an experiment and
            not necessarily across a result, so this returns the first match in
            scenario order; a caller who needs certainty uses the identifier.
        """
        for row in self.scenarios:
            if row.name == name:
                return row
        return None

    def of_status(self, status: ScenarioStatus) -> tuple[ScenarioResult, ...]:
        """Return every scenario with one status, in result order.

        Args:
            status: The status.

        Returns:
            The scenarios.
        """
        return tuple(row for row in self.scenarios if row.status is status)

    def of_family(self, family: CheckFamily) -> tuple[ScenarioResult, ...]:
        """Return every scenario answering one robustness question.

        Args:
            family: The family.

        Returns:
            The scenarios, in result order.
        """
        return tuple(row for row in self.scenarios if row.family is family)

    def of_experiment(self, experiment_id: str) -> tuple[ScenarioResult, ...]:
        """Return every scenario from one experiment.

        Args:
            experiment_id: The experiment's identifier.

        Returns:
            The scenarios, in result order.
        """
        return tuple(row for row in self.scenarios if row.experiment_id == experiment_id)

    @property
    def evaluated(self) -> tuple[ScenarioResult, ...]:
        """Return every scenario that produced measurements."""
        return self.of_status(ScenarioStatus.EVALUATED)

    @property
    def skipped(self) -> tuple[ScenarioResult, ...]:
        """Return every scenario that stood down because an input was absent."""
        return self.of_status(ScenarioStatus.SKIPPED)

    @property
    def undefined(self) -> tuple[ScenarioResult, ...]:
        """Return every scenario that applied and left too little to measure."""
        return self.of_status(ScenarioStatus.UNDEFINED)

    @property
    def failures(self) -> tuple[ScenarioResult, ...]:
        """Return every scenario that raised while being applied.

        Returns:
            The scenarios, each carrying the reason. Exposed directly rather than
            left to be filtered out of the rows, because a robustness report that
            made its broken scenarios hard to find would be a report whose broken
            scenarios nobody found.
        """
        return self.of_status(ScenarioStatus.FAILED)

    def threshold_failures(self) -> tuple[ThresholdEvaluation, ...]:
        """Return every violated rule across every scenario.

        Returns:
            The evaluations, in scenario order then rule order. Never filtered and
            never summarised away: a threshold this analysis violated is the one
            thing in the report a reader must not be able to miss.
        """
        return tuple(item for row in self.scenarios for item in row.failed_thresholds)

    def undefined_thresholds(self) -> tuple[ThresholdEvaluation, ...]:
        """Return every rule that could not be evaluated, across every scenario.

        Returns:
            The evaluations. Separate from the failures, and never counted as
            passes: a scenario that destroyed the trade ledger is exactly the one
            whose profit factor cannot be computed.
        """
        return tuple(item for row in self.scenarios for item in row.undefined_thresholds)

    def data_dependent(self) -> tuple[ScenarioResult, ...]:
        """Return every scenario chosen after somebody inspected performance.

        Returns:
            The scenarios. These are recorded, reported and never counted as
            independent evidence about the result they were chosen against.
        """
        return tuple(row for row in self.scenarios if row.provenance is Provenance.DATA_DEPENDENT)

    def counts(self) -> dict[str, int]:
        """Return how many scenarios fell into each status.

        Returns:
            A mapping with every status present, so a reader never has to infer a
            zero from an absent key.
        """
        tally = {status.value: 0 for status in ScenarioStatus}
        for row in self.scenarios:
            tally[row.status.value] += 1
        return tally

    def fingerprint(self) -> str:
        """Return a content digest over everything the result says.

        Returns:
            A hex digest over the identity, the baseline, the configuration, every
            scenario and every warning. The execution metadata is excluded, so two
            runs over one baseline under one configuration produce the same digest
            however long apart they ran.
        """
        return hash_value(
            {
                "identity": self.identity.describe(),
                "baseline": self.baseline.describe(),
                "config": self.config.describe(),
                "baseline_values": dict(sorted(self.baseline_values.items())),
                "scenarios": [row.describe() for row in self.scenarios],
                "warnings": list(self.warnings),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the result as a JSON-ready mapping.

        Returns:
            The identity, the baseline, the policy, every experiment, every
            scenario, the fragility counts, the warnings and the two standing
            limitations. The limitations are in the document rather than in the
            documentation, because a stored result read five years from now will
            be read without the documentation.
        """
        return {
            "identity": self.identity.describe(),
            "fingerprint": self.fingerprint(),
            "baseline": self.baseline.describe(),
            "config": self.config.describe(),
            "registry_fingerprint": self.registry_fingerprint,
            "counts": self.counts(),
            "baseline_values": dict(sorted(self.baseline_values.items())),
            "baseline_reasons": dict(sorted(self.baseline_reasons.items())),
            "experiments": [item.describe() for item in self.experiments],
            "scenarios": [row.describe() for row in self.scenarios],
            "fragility": self.fragility.describe(),
            "has_verdict": self.has_verdict,
            "warnings": list(self.warnings),
            "limitations": {
                "multiple_testing": MULTIPLE_TESTING_NOTE,
                "data_snooping": DATA_SNOOPING_NOTE,
            },
            "execution": self.execution.describe(),
        }

    def to_json(self) -> str:
        """Return the result as indented JSON.

        Returns:
            The document. Bounded by :meth:`describe`, so no per-observation column
            is in it - those belong in a columnar artefact, not a JSON record.
        """
        return dump_json(self.describe(), indent=2)

    def lines(self, *, limit: int = 40) -> tuple[str, ...]:
        """Return the result as human-readable lines.

        Args:
            limit: How many scenarios to render.

        Returns:
            The identity, the baseline, the policy, the fragility counts, the
            scenarios and every warning. The warnings and the threshold failures
            are always included whatever the limit: a rendering that dropped them
            would be the one people quote.
        """
        rendered = [f"{self.identity}"]
        rendered.extend(f"  {line}" for line in self.baseline.lines())
        rendered.extend(f"  {line}" for line in self.config.lines())
        rendered.extend(f"  {line}" for line in self.fragility.lines())
        rendered.extend(f"  {row}" for row in self.scenarios[:limit])
        rendered.extend(f"  FAILED    {item}" for item in self.threshold_failures())
        rendered.extend(f"  warning   {warning}" for warning in self.warnings)
        return tuple(rendered)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        tally = self.counts()
        return (
            f"{self.identity.result_id}: {tally['evaluated']} evaluated, "
            f"{tally['skipped']} skipped, {tally['undefined']} undefined, "
            f"{tally['failed']} failed"
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"RobustnessResult(result_id={self.identity.result_id!r}, "
            f"scenarios={self.scenario_count}, verdict={self.has_verdict})"
        )
