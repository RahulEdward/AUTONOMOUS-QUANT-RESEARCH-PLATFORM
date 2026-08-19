"""The analyser: apply, measure, compare, judge - and produce one reproducible result.

Everything difficult about this package is in the perturbation families and in the
view derivation. The analyser is deliberately small, and what it does is exactly
six things.

**Measure the baseline, once.** Before any scenario runs. It is the fixed point,
its numbers appear on the result in their own right, and every comparison is
against it or against a view derived from it the same way the scenario was.

**Apply, without trusting.** A perturbation that raises becomes a ``FAILED``
scenario naming the perturbation and the exception rather than aborting the run -
because one scenario meeting a shape it did not expect must not suppress the other
eighty-nine, and the scenarios where that happens are precisely the interesting
ones. A perturbation that raises :class:`~aqrp.robustness.perturbations.base.Skip`
becomes a ``SKIPPED`` scenario carrying the reason. A caller who would rather fail
than under-report sets ``raise_on_scenario_error``.

**Measure each view through Module 019, and only through Module 019.** No metric is
computed here. The analyser hands a derived view to
:meth:`~aqrp.robustness.context.RobustnessContext.measure` and reads the values
back; the definitions, the conventions, the annualisation and the three statuses
are all Module 019's, unchanged. That is what makes a robustness table comparable
with the performance report it sits beside.

**Compare against the right reference.** The baseline for most scenarios; the
baseline reconstructed the same way for a scenario that rebuilt its curve. Which
one was used is recorded on the row, because a comparison against a reconstruction
and one against the recorded curve are different claims.

**Judge only where the caller supplied a rule.** No threshold is invented, and a
rule that cannot be evaluated produces ``UNDEFINED`` rather than a pass.

**Produce an identity that does not depend on when it ran.** Two analyses of one
baseline under one configuration with one set of experiments produce the same
identifier, the same scenarios in the same order and the same fingerprint. The
creation time and the elapsed milliseconds are execution metadata and reach
neither.

There is nothing here that searches, ranks, selects or optimises. No method returns
a best scenario, a best parameter or a best anything; no scenario is ordered by
what it produced; and no code path lets a perturbation see a measurement before
deciding what to do. That boundary is declared in ``architecture.yaml`` and
enforced by the architecture checker.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from aqrp.__about__ import __version__
from aqrp.robustness.cache import cache_key
from aqrp.robustness.config import RobustnessConfig
from aqrp.robustness.degradation import compare
from aqrp.robustness.enums import ExecutionPath, Provenance, ScenarioStatus
from aqrp.robustness.errors import PerturbationError
from aqrp.robustness.fragility import summarise
from aqrp.robustness.identity import (
    ROBUSTNESS_ENGINE_VERSION,
    derive_identity,
    experiment_id as derive_experiment_id,
    scenario_id as derive_scenario_id,
)
from aqrp.robustness.perturbations import PerturbationResult, Skip, default_registry
from aqrp.robustness.request import RobustnessRequest
from aqrp.robustness.result import (
    DATA_SNOOPING_NOTE,
    MULTIPLE_TESTING_NOTE,
    ExecutionMetadata,
    RobustnessResult,
)
from aqrp.robustness.scenario import ScenarioResult
from aqrp.robustness.spec import PerturbationSpec
from aqrp.robustness.thresholds import value_for
from aqrp.statistics.identity import STATISTICS_ENGINE_VERSION

if TYPE_CHECKING:
    from aqrp.robustness.cache import RobustnessCache
    from aqrp.robustness.context import RobustnessContext
    from aqrp.robustness.experiment import RobustnessExperiment
    from aqrp.robustness.perturbations import PerturbationRegistry
    from aqrp.robustness.spec import RobustnessSpec
    from aqrp.robustness.views import DerivedView
    from aqrp.statistics.result import PerformanceResult

__all__ = ["RobustnessAnalyzer"]


class RobustnessAnalyzer:
    """Evaluates explicitly supplied scenarios against one immutable baseline.

    Example:
        >>> analyzer = RobustnessAnalyzer()
        >>> len(analyzer.available_checks())
        21
        >>> len(analyzer.available_perturbations())
        11
    """

    def __init__(
        self,
        config: RobustnessConfig | None = None,
        *,
        registry: PerturbationRegistry | None = None,
        cache: RobustnessCache | None = None,
    ) -> None:
        """Build an analyser.

        Args:
            config: The policy to test under; the defaults when omitted, which
                measure nine metrics, compute two degradation forms and apply no
                threshold at all.
            registry: The checks to draw on; every check the catalogue declares
                when omitted. Passed in rather than discovered, so that a caller's
                own check cannot change what another caller in the same process
                evaluates.
            cache: An optional result cache. Not global and not created by
                default: a cache a caller did not ask for is a cache whose
                contents depend on execution order.
        """
        self.config: RobustnessConfig = config if config is not None else RobustnessConfig()
        self.registry: PerturbationRegistry = (
            registry if registry is not None else default_registry()
        )
        self.cache = cache

    # ------------------------------------------------------------- what exists

    def available_checks(self) -> tuple[RobustnessSpec, ...]:
        """Return the specification of every check this analyser can run.

        Returns:
            The specifications, in identifier order - each with its family, its
            declared inputs, its definition and its limitations. What
            ``aqrp robustness list`` renders, and what a caller reads before
            writing a scenario.
        """
        return self.registry.checks()

    def available_perturbations(self) -> tuple[str, ...]:
        """Return every perturbation kind a registered check can apply.

        Returns:
            The kind names, in value order.
        """
        return tuple(kind.value for kind in self.registry.kinds())

    # ------------------------------------------------------------------- run it

    def analyze(
        self,
        request: RobustnessRequest | RobustnessContext,
        experiments: tuple[RobustnessExperiment, ...] = (),
    ) -> RobustnessResult:
        """Evaluate every scenario in every experiment against one baseline.

        Args:
            request: A fully specified request, or a context the experiments are
                run against.
            experiments: The experiments, when a context was passed rather than a
                request.

        Returns:
            The result. Served from the cache when one was supplied and the
            baseline, the configuration, the experiments and the check definitions
            are all unchanged.

        Raises:
            PerturbationError: If a perturbation raises and
                ``raise_on_scenario_error`` is set on the configuration.
        """
        asked = (
            request
            if isinstance(request, RobustnessRequest)
            else RobustnessRequest.of(request, experiments, config=self.config)
        )
        key = cache_key(
            asked.context.baseline,
            asked.config,
            asked.experiments,
            registry_fingerprint=self.registry.fingerprint(),
        )
        if self.cache is not None:
            cached = self.cache.get(key)
            if cached is not None:
                return cached
        result = self._run(asked)
        if self.cache is not None:
            self.cache.put(key, result)
        return result

    def evaluate(
        self,
        spec: PerturbationSpec,
        context: RobustnessContext,
    ) -> PerturbationResult:
        """Apply one perturbation and return what it produced, unmeasured.

        Args:
            spec: The perturbation, fully specified.
            context: The baseline's data and the caller's registered inputs.

        Returns:
            The outcome - the derived view, or the reason there is not one. Useful
            for inspecting a single scenario's derivation without running a whole
            analysis, and it is the same code path :meth:`analyze` takes.

        Raises:
            PerturbationError: If the perturbation raises and
                ``raise_on_scenario_error`` is set.
        """
        try:
            applier = self.registry.applier_for(spec.kind)
            view = applier(spec, context)
        except Skip as skipped:
            return PerturbationResult.skipped(spec, skipped.reason, **skipped.detail)
        except Exception as error:
            if self.config.raise_on_scenario_error:
                message = "a perturbation raised while deriving its view"
                raise PerturbationError(
                    message,
                    context={"scenario": spec.name, "kind": spec.kind.value, "error": repr(error)},
                ) from error
            return PerturbationResult.failed(
                spec, f"the perturbation raised {type(error).__name__}: {error}"
            )
        return PerturbationResult.evaluated(spec, view)

    # ------------------------------------------------------------------ private

    def _run(self, request: RobustnessRequest) -> RobustnessResult:
        """Evaluate everything the request asked for.

        Args:
            request: What was asked for.

        Returns:
            The result.
        """
        started = time.perf_counter()
        context = request.context
        config = request.config
        baseline_result = context.measure(context.observations)
        baseline_values, baseline_reasons = _values(baseline_result, config.metric_set)

        experiments = request.experiments
        if config.include_baseline_scenario:
            experiments = (_baseline_experiment(), *experiments)

        rows: list[ScenarioResult] = [
            self._scenario(spec, experiment, identifier, context, baseline_values, baseline_reasons)
            for experiment in experiments
            for identifier in (derive_experiment_id(experiment, context.baseline),)
            for spec in experiment
        ]
        rows.sort(key=lambda row: (row.experiment_id, row.scenario_id))

        identity = derive_identity(context.baseline, config, experiments)
        return RobustnessResult(
            identity=identity,
            baseline=context.baseline,
            config=config,
            experiments=experiments,
            scenarios=tuple(rows),
            baseline_values=baseline_values,
            baseline_reasons=baseline_reasons,
            fragility=summarise(rows, metrics=config.metric_set, experiments=len(experiments)),
            warnings=_warnings(request, rows, baseline_result),
            registry_fingerprint=self.registry.fingerprint(),
            execution=ExecutionMetadata(
                duration_ms=(time.perf_counter() - started) * 1000.0,
                scenarios_evaluated=len(rows),
                views_measured=context.measured_views(),
                engine_version=ROBUSTNESS_ENGINE_VERSION,
                statistics_engine_version=STATISTICS_ENGINE_VERSION,
                platform_version=__version__,
            ),
        )

    def _scenario(
        self,
        spec: PerturbationSpec,
        experiment: RobustnessExperiment,
        experiment_id: str,
        context: RobustnessContext,
        baseline_values: dict[str, float | None],
        baseline_reasons: dict[str, str],
    ) -> ScenarioResult:
        """Apply, measure, compare and judge one scenario.

        Args:
            spec: The perturbation.
            experiment: The experiment it belongs to.
            experiment_id: That experiment's identifier.
            context: The baseline's data.
            baseline_values: What the baseline measured.
            baseline_reasons: Why a baseline metric had no value.

        Returns:
            The scenario row. A skipped or failed perturbation produces a row with
            its reason and no values - never a row that reads as a pass.
        """
        identifier = derive_scenario_id(spec, context.baseline)
        outcome = self.evaluate(spec, context)
        common: dict[str, Any] = {
            "scenario_id": identifier,
            "experiment_id": experiment_id,
            "perturbation": spec,
            "family": experiment.family,
            "check_id": experiment.check_id,
        }
        if not outcome.measurable or outcome.view is None:
            return ScenarioResult(
                status=outcome.status,
                reason=outcome.reason,
                detail=outcome.detail,
                execution_path=(
                    outcome.view.path if outcome.view is not None else ExecutionPath.BASELINE
                ),
                **common,
            )

        view = outcome.view
        measured = context.measure(view.observations)
        values, reasons = _values(measured, self.config.metric_set)
        reference_values, reference_reasons = self._reference(
            view, context, baseline_values, baseline_reasons
        )
        degradations = {
            metric_id: compare(
                metric_id,
                scenario=values.get(metric_id),
                reference=reference_values.get(metric_id),
                forms=self.config.degradation_forms,
                scenario_reason=reasons.get(metric_id, ""),
                reference_reason=reference_reasons.get(metric_id, ""),
            )
            for metric_id in self.config.metric_set
        }
        thresholds = tuple(
            rule.evaluate(identifier, value=number, reason=why)
            for rule in self.config.thresholds
            if rule.applies_to(identifier)
            for number, why in (
                value_for(
                    rule,
                    value=values.get(rule.metric_id),
                    degradation=degradations.get(rule.metric_id),
                ),
            )
        )
        return ScenarioResult(
            status=ScenarioStatus.EVALUATED,
            execution_path=view.path,
            values=values,
            reasons=reasons,
            degradations=degradations,
            thresholds=thresholds,
            reference_id=(
                view.reference.identity.source_id
                if view.has_reference and view.reference is not None
                else context.baseline.baseline_id
            ),
            reference_is_baseline=not view.has_reference,
            observations=len(view.observations),
            trades=len(view.observations.trades),
            warnings=view.warnings,
            detail=view.detail,
            **common,
        )

    def _reference(
        self,
        view: DerivedView,
        context: RobustnessContext,
        baseline_values: dict[str, float | None],
        baseline_reasons: dict[str, str],
    ) -> tuple[dict[str, float | None], dict[str, str]]:
        """Return the values a scenario's degradation is computed against.

        Args:
            view: The derived view, which may declare its own reference.
            context: The baseline's data.
            baseline_values: What the baseline measured.
            baseline_reasons: Why a baseline metric had no value.

        Returns:
            The reference values and their reasons. The baseline's own numbers for
            an ordinary scenario; a view derived the same way for one that rebuilt
            its curve - because comparing a reconstruction against the source's
            recorded curve reports the reconstruction as though it were the
            perturbation, and on a strategy holding positions for weeks the
            reconstruction is by far the larger of the two.
        """
        if not view.has_reference or view.reference is None:
            return baseline_values, baseline_reasons
        measured = context.measure(view.reference)
        return _values(measured, self.config.metric_set)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"RobustnessAnalyzer(checks={len(self.registry)}, config={self.config.config_id!r})"


def _values(
    result: PerformanceResult,
    metrics: tuple[str, ...],
) -> tuple[dict[str, float | None], dict[str, str]]:
    """Return one measurement's numbers and its absences, side by side.

    Args:
        result: The Module 019 result.
        metrics: The identifiers the run measures.

    Returns:
        Metric identifier to number-or-``None``, and metric identifier to the
        reason there is no number. Both mappings hold an entry for every requested
        metric, so a reader never has to infer an absence from a missing key -
        which is the same rule Module 019 follows and the reason its three statuses
        survive into this layer rather than being flattened to a nullable float.
    """
    values: dict[str, float | None] = {}
    reasons: dict[str, str] = {}
    for metric_id in metrics:
        found = result.get(metric_id)
        if found is None:
            values[metric_id] = None
            reasons[metric_id] = "the metric was not computed on this view"
            continue
        values[metric_id] = found.value if found.is_defined else None
        if not found.is_defined:
            reasons[metric_id] = f"{found.status.value}: {found.reason}"
    return values, reasons


def _baseline_experiment() -> RobustnessExperiment:
    """Return the one-scenario experiment that measures the baseline unaltered.

    Returns:
        The experiment. Present on every result by default so a reader sees the
        unperturbed numbers in the same table, under the same conventions and
        through the same code path as every row they are compared with.
    """
    from aqrp.robustness.enums import CheckFamily  # noqa: PLC0415 - keeps the import graph flat
    from aqrp.robustness.experiment import RobustnessExperiment  # noqa: PLC0415

    return RobustnessExperiment(
        name="baseline",
        family=CheckFamily.SAMPLE_STABILITY,
        scenarios=(PerturbationSpec.identity(),),
        provenance=Provenance.PREDEFINED,
        check_id="check.baseline.identity",
        description="The source's own observations, measured unaltered.",
    )


def _warnings(
    request: RobustnessRequest,
    rows: list[ScenarioResult],
    baseline: PerformanceResult,
) -> tuple[str, ...]:
    """Return everything the run had to assume or could not do.

    Args:
        request: What was asked for.
        rows: The scenarios that ran.
        baseline: The baseline's own measurement.

    Returns:
        The standing limitations, the baseline measurement's own warnings, and one
        line for each thing about *this* run a reader must not miss: how many
        scenarios could not be evaluated, how many were chosen after seeing the
        performance, and how many did not say. The two standing notes are first
        because they apply to every robustness result ever produced here and a
        reader who stops after one line should have read them.
    """
    found = [MULTIPLE_TESTING_NOTE, DATA_SNOOPING_NOTE]
    if not request.config.has_thresholds:
        found.append(
            "no threshold was supplied, so this analysis reports numbers and no verdict; "
            "this module publishes no universal pass mark"
        )
    unusable = [row for row in rows if row.status is not ScenarioStatus.EVALUATED]
    if unusable:
        found.append(
            f"{len(unusable)} of {len(rows)} scenario(s) produced no measurement and are "
            f"reported with their reasons; none of them is a pass"
        )
    snooped = [row for row in rows if row.provenance is Provenance.DATA_DEPENDENT]
    if snooped:
        found.append(
            f"{len(snooped)} scenario(s) are recorded as chosen after inspecting "
            f"performance and are not independent evidence about it"
        )
    if request.config.warn_on_undeclared_provenance:
        undeclared = [row for row in rows if row.provenance is Provenance.UNDECLARED]
        if undeclared:
            found.append(
                f"{len(undeclared)} scenario(s) did not declare where their configuration "
                f"came from; they are treated as unknown rather than as predefined"
            )
    found.extend(f"baseline measurement: {item}" for item in baseline.warnings)
    return tuple(found)
