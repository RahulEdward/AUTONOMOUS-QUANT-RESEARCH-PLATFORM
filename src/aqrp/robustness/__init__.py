"""Module 020 - Strategy validation and robustness.

The validation layer above the measurement layer. It answers one question, and
refuses the rest::

    from aqrp.robustness import (
        Baseline,
        CheckFamily,
        PerturbationSpec,
        Provenance,
        RobustnessAnalyzer,
        RobustnessConfig,
        RobustnessContext,
        RobustnessExperiment,
    )

    baseline, series = Baseline.from_backtest(result, strategy=spec)
    context = RobustnessContext.of(series, config=RobustnessConfig(), baseline=baseline)

    costs = RobustnessExperiment.of(
        name="slippage",
        family=CheckFamily.SLIPPAGE_SENSITIVITY,
        scenarios=[
            PerturbationSpec.slippage(1.25, name="slippage x1.25"),
            PerturbationSpec.slippage(1.50, name="slippage x1.50"),
            PerturbationSpec.slippage(2.00, name="slippage x2.00"),
        ],
        provenance=Provenance.USER_SPECIFIED,
    )

    report = RobustnessAnalyzer().analyze(context, (costs,))

    report.scenarios  # every scenario, independently inspectable
    report.failures  # the ones that raised, never hidden
    report.fragility  # deterministic counts; not a score
    report.threshold_failures()  # empty unless the caller supplied thresholds

**Does this result's performance remain credible when the assumptions, the sample,
the costs, the execution conditions and the regime are varied as the caller
specified?** That is the whole scope. This package does not generate, mutate,
rank, score, select or optimise a strategy; does not search a parameter space;
does not run a strategy at all; does not choose which perturbations to apply; and
does not alter the result it is handed.

Eight properties hold everywhere in the package.

**Every perturbation is explicitly specified.** There is no ``sweep``, no ``grid``,
no ``range`` and no ``sample`` anywhere in the API. A caller who wants nine
slippage multipliers writes nine :class:`~aqrp.robustness.spec.PerturbationSpec`
values, and all nine appear individually in the result under their own identifiers.
A scenario the caller did not write down cannot exist, which is the whole
anti-optimisation mechanism at the specification layer.

**No applier can see a measurement.** A perturbation reads its parameters and
derives a view; it has no path to a number and therefore no way to choose the
window, the count or the multiplier that produced the best one. A perturbation
chosen from an outcome is indistinguishable in every artefact from one somebody
wrote down in advance, and the only defence is that the code cannot do it.

**Provenance is recorded, and an undeclared one is not assumed innocent.**
``PREDEFINED``, ``USER_SPECIFIED``, ``DATA_DEPENDENT`` or ``UNDECLARED``, on every
scenario, in every identity and in every report. A data-dependent scenario is
never counted as independent evidence, and an undeclared one is counted as
unknown.

**One immutable baseline, and every scenario points at it.** The source
:class:`~aqrp.engine.result.BacktestResult`, the source
:class:`~aqrp.statistics.result.PerformanceResult`, the
:class:`~aqrp.strategies.spec.StrategySpec` and the dataset are read and never
written. Every perturbation produces a *derived view*.

**A comparison is against the right reference.** A scenario that rebuilt its curve
from trade records is compared against the baseline rebuilt the same way, because
comparing a reconstruction against the recorded curve reports the reconstruction as
though it were the perturbation.

**Nothing is re-modelled.** Every number comes from Module 019 under one
configuration; every cost comes from what the source recorded or from Module 014's
re-costing path. There is no second metric definition and no second cost model
here.

**A scenario that could not run is never a pass.** ``SKIPPED``, ``UNDEFINED`` and
``FAILED`` are separate statuses, each carrying its reason, each counted separately
and none of them hidden. A threshold on a metric a scenario could not measure is
``UNDEFINED`` too - the convenient alternative makes the most fragile scenarios the
ones that pass.

**There is no robustness score and no default threshold.** No weighted index, no
grade, no pass mark. A score can be sorted, and a layer that sorts strategies is a
selection mechanism. The module counts; the reader judges.

Two limitations are stated on every result rather than left in documentation.
**No multiple-testing correction is applied** - the trial count is recorded, per
question, and nothing is adjusted on the strength of it. **No significance claim is
made** anywhere, in any form.

Boundary
    Layer: **application**. Depends on the kernel, utilities, the domain,
    configuration, observability, and - inside its own layer - on
    :mod:`aqrp.statistics` for every number, :mod:`aqrp.execution` for re-costing,
    :mod:`aqrp.engine` for the source result, :mod:`aqrp.strategies` for the
    strategy identity, :mod:`aqrp.datasets` for the dataset identity and
    :mod:`aqrp.validation` for the data-quality findings. It may not import any
    research module above it: ``optimization``, ``ml``, ``experiments``,
    ``research``, ``knowledge``, ``memory`` or ``agents``, nor any package owned by
    a roadmap module numbered after 020. Declared in ``architecture.yaml`` under
    ``boundaries:`` and recorded in
    `ADR-0028 <../../../docs/adr/0028-robustness-validates-and-does-not-search.md>`_.

Submodules:
    analyzer: Apply, measure, compare, judge - and the public entry point.
    baseline: The one immutable fixed point every scenario is compared against.
    cache: Results, keyed so one baseline's fragility never serves another.
    config: Every policy, as one recordable value.
    context: What a perturbation is given, with each view measured once.
    degradation: How far a value moved, in three forms, none of them a verdict.
    enums: The closed vocabularies a scenario is described with.
    errors: The typed failures.
    experiment: A named group of scenarios answering one question.
    fragility: Deterministic counts over a set of scenarios. Not a score.
    identity: Which analysis this was, derived from its inputs alone.
    perturbations: The check families, one module per thing a perturbation reads.
    request: What a caller asked to have tested.
    result: Every scenario, every comparison, and what the analysis does not say.
    scenario: One scenario's whole record, independently inspectable.
    spec: What a perturbation is, and what a check is, as values.
    thresholds: Explicit pass/fail rules, and what happened when applied.
    views: Deriving a perturbed view without touching what it came from.

See ``docs/ROBUSTNESS.md`` for the scenario model, the perturbation model, the
degradation model, the data-snooping policy and the limitations.
"""

from __future__ import annotations

from aqrp.robustness.analyzer import RobustnessAnalyzer
from aqrp.robustness.baseline import BASELINE_ID_PREFIX, Baseline
from aqrp.robustness.cache import (
    DEFAULT_CACHE_ENTRIES,
    CacheStatistics,
    RobustnessCache,
    cache_key,
)
from aqrp.robustness.config import (
    DEFAULT_DEGRADATION_FORMS,
    DEFAULT_ROBUSTNESS_METRICS,
    RobustnessConfig,
)
from aqrp.robustness.context import RobustnessContext
from aqrp.robustness.degradation import Degradation, compare
from aqrp.robustness.enums import (
    CheckFamily,
    DegradationForm,
    ExecutionPath,
    MaskPolicy,
    PerturbationKind,
    Provenance,
    ScenarioStatus,
    ThresholdOperator,
    TradeReconstruction,
    TradeSelection,
)
from aqrp.robustness.errors import (
    BaselineError,
    CheckNotFoundError,
    PerturbationError,
    PerturbationSpecError,
    RobustnessConfigError,
    RobustnessError,
)
from aqrp.robustness.experiment import RobustnessExperiment
from aqrp.robustness.fragility import FragilitySummary, MetricSpread, summarise
from aqrp.robustness.identity import (
    ROBUSTNESS_ENGINE_VERSION,
    RobustnessIdentity,
    derive_identity,
    experiment_id,
    scenario_id,
)
from aqrp.robustness.perturbations import (
    PerturbationRegistry,
    PerturbationResult,
    Skip,
    all_checks,
    default_registry,
)
from aqrp.robustness.request import RobustnessRequest
from aqrp.robustness.result import (
    DATA_SNOOPING_NOTE,
    MULTIPLE_TESTING_NOTE,
    ExecutionMetadata,
    RobustnessResult,
)
from aqrp.robustness.scenario import ScenarioResult
from aqrp.robustness.spec import PerturbationSpec, RobustnessSpec
from aqrp.robustness.thresholds import ThresholdEvaluation, ThresholdOutcome, ThresholdRule
from aqrp.robustness.views import DerivedView, cost_adjusted_view, mask_view, trade_view

__all__ = [
    "BASELINE_ID_PREFIX",
    "DATA_SNOOPING_NOTE",
    "DEFAULT_CACHE_ENTRIES",
    "DEFAULT_DEGRADATION_FORMS",
    "DEFAULT_ROBUSTNESS_METRICS",
    "MULTIPLE_TESTING_NOTE",
    "ROBUSTNESS_ENGINE_VERSION",
    "Baseline",
    "BaselineError",
    "CacheStatistics",
    "CheckFamily",
    "CheckNotFoundError",
    "Degradation",
    "DegradationForm",
    "DerivedView",
    "ExecutionMetadata",
    "ExecutionPath",
    "FragilitySummary",
    "MaskPolicy",
    "MetricSpread",
    "PerturbationError",
    "PerturbationKind",
    "PerturbationRegistry",
    "PerturbationResult",
    "PerturbationSpec",
    "PerturbationSpecError",
    "Provenance",
    "RobustnessAnalyzer",
    "RobustnessCache",
    "RobustnessConfig",
    "RobustnessConfigError",
    "RobustnessContext",
    "RobustnessError",
    "RobustnessExperiment",
    "RobustnessIdentity",
    "RobustnessRequest",
    "RobustnessResult",
    "RobustnessSpec",
    "ScenarioResult",
    "ScenarioStatus",
    "Skip",
    "ThresholdEvaluation",
    "ThresholdOperator",
    "ThresholdOutcome",
    "ThresholdRule",
    "TradeReconstruction",
    "TradeSelection",
    "all_checks",
    "cache_key",
    "compare",
    "cost_adjusted_view",
    "default_registry",
    "derive_identity",
    "experiment_id",
    "mask_view",
    "scenario_id",
    "summarise",
    "trade_view",
]
