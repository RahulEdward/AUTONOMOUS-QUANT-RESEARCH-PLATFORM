"""Which robustness analysis this was, derived from its inputs alone.

A robustness result is worth storing only if two runs that tested the same result
in the same way can be recognised as the same answer, and only if a run that
tested something *different* can never be mistaken for it. That needs identities,
and every one of them has to come from the inputs rather than from the outputs or
from the clock.

**Four identifiers, each answering a question a caller actually asks.**

``robustness_config_id`` - "under which policy?" The metric set, the degradation
forms, the thresholds, the mask and reconstruction policies. Asked without
reference to any particular result, when invalidating a cache after a policy
changed.

``experiment_id`` - "which experiment?" A family, a name, a provenance and the
ordered scenarios inside it. Two experiments with the same scenarios in a
different order are the same experiment, because the module does not order
scenarios by anything a result could influence.

``scenario_id`` - "which perturbation, against which baseline?" The perturbation's
whole specification, the baseline's identity and version, and the engine version.
The baseline is in it deliberately: "+50% spread" is not an identity, because the
same perturbation over two different results is two different scenarios and a
cache that confused them would report one strategy's fragility for another.

``robustness_result_id`` - "which analysis?" Every experiment, the configuration,
the baseline and the engine version.

**Time is not in any of them.** A result records when it was produced; that
timestamp is excluded from every identity and every fingerprint. An identity that
moved on each regeneration could not be cached, could not be compared, and could
not show that a strategy's measured fragility had not changed - which is most of
what a stored robustness record is for.

**The measured values are not in any of them either.** Two runs over the same
inputs produce the same values, so including them would add nothing; and an
identity that depended on its own contents could not be looked up *before* the
run, which is exactly when a cache needs it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.robustness.baseline import Baseline
    from aqrp.robustness.config import RobustnessConfig
    from aqrp.robustness.experiment import RobustnessExperiment
    from aqrp.robustness.spec import PerturbationSpec

__all__ = [
    "CONFIG_ID_PREFIX",
    "EXPERIMENT_ID_PREFIX",
    "RESULT_ID_PREFIX",
    "ROBUSTNESS_ENGINE_VERSION",
    "SCENARIO_ID_PREFIX",
    "RobustnessIdentity",
    "derive_identity",
    "experiment_id",
    "scenario_id",
]

#: The robustness engine's own version. Bumped when a change to this package could
#: alter what a run reports for an unchanged baseline under an unchanged
#: configuration: a change to how a derived view is built, how a degradation is
#: decided, or how a threshold is evaluated. It is in every identity and in every
#: cache key, so a result produced by a different engine is never mistaken for one
#: produced by this.
ROBUSTNESS_ENGINE_VERSION: Final[str] = "1.0.0"

#: Prefix on every robustness configuration identifier.
CONFIG_ID_PREFIX: Final[str] = "rc-"

#: Prefix on every experiment identifier.
EXPERIMENT_ID_PREFIX: Final[str] = "rx-"

#: Prefix on every scenario identifier.
SCENARIO_ID_PREFIX: Final[str] = "sc"

#: Prefix on every robustness result identifier.
RESULT_ID_PREFIX: Final[str] = "rr-"


def scenario_id(
    spec: PerturbationSpec,
    baseline: Baseline,
    *,
    engine_version: str = ROBUSTNESS_ENGINE_VERSION,
) -> str:
    """Return the deterministic identifier of one scenario.

    Args:
        spec: The perturbation, fully specified.
        baseline: The immutable baseline it is applied to.
        engine_version: This package's version, overridable so a caller can prove
            the version reaches the identity.

    Returns:
        The fingerprint under the ``sc`` prefix, joined by a dash.

        The baseline is part of it because a perturbation alone is not an
        identity: "slippage x 2" over one result and over another are two
        different scenarios, and a cache keyed on the perturbation alone would
        serve one strategy's number for the other.

    Example:
        >>> from aqrp.robustness.baseline import Baseline
        >>> from aqrp.robustness.enums import PerturbationKind
        >>> from aqrp.robustness.spec import PerturbationSpec
        >>> from aqrp.statistics.observations import SourceRef
        >>> base = Baseline(source=SourceRef(source_id="run-1", source_version="1"))
        >>> spec = PerturbationSpec(kind=PerturbationKind.IDENTITY, name="baseline")
        >>> first = scenario_id(spec, base)
        >>> first == scenario_id(spec, base)
        True
        >>> first.startswith("sc-")
        True
    """
    digest = hash_value(
        {
            "engine": engine_version,
            "perturbation": spec.fingerprint(),
            "baseline": baseline.fingerprint(),
        }
    )
    return f"{SCENARIO_ID_PREFIX}-{digest}"


def experiment_id(
    experiment: RobustnessExperiment,
    baseline: Baseline,
    *,
    engine_version: str = ROBUSTNESS_ENGINE_VERSION,
) -> str:
    """Return the deterministic identifier of one experiment.

    Args:
        experiment: The experiment, with its scenarios.
        baseline: The immutable baseline.
        engine_version: This package's version.

    Returns:
        The fingerprint under the ``rx-`` prefix. Two experiments naming the same
        family, the same provenance and the same scenarios share it, whatever
        order the scenarios were declared in.
    """
    digest = hash_value(
        {
            "engine": engine_version,
            "experiment": experiment.fingerprint(),
            "baseline": baseline.fingerprint(),
        }
    )
    return f"{EXPERIMENT_ID_PREFIX}{digest}"


@dataclass(frozen=True, slots=True, kw_only=True)
class RobustnessIdentity:
    """What a robustness analysis was, as identifiers a record can be keyed on.

    Attributes:
        result_id: The deterministic identifier of this analysis, prefixed
            ``rr-``. Two runs over one baseline under one configuration with one
            set of experiments share it.
        config_id: The configuration's own identifier.
        baseline_id: Which baseline was tested.
        source_id: Which result the baseline came from.
        source_version: Which version of it.
        source_digest: A digest over the measured columns, so that two results
            claiming one identifier but holding different numbers cannot be
            confused.
        strategy_fingerprint: The strategy configuration's digest, empty when the
            caller did not supply one.
        dataset_id: The dataset the source was produced over, empty when unknown.
        dataset_version: Which build of it.
        statistics_config_id: The Module 019 configuration every metric was
            measured under.
        experiment_ids: The identifiers of the experiments that ran, sorted.
        engine_version: This package's version.

    Example:
        >>> identity = RobustnessIdentity(
        ...     result_id="rr-abc",
        ...     config_id="rc-def",
        ...     baseline_id="bl-ghi",
        ...     source_id="run-1",
        ...     source_version="1.0.0",
        ... )
        >>> str(identity)
        'rr-abc over run-1 @ 1.0.0'
        >>> identity.is_same_analysis(identity)
        True
    """

    result_id: str
    config_id: str
    baseline_id: str
    source_id: str
    source_version: str = ""
    source_digest: str = ""
    strategy_fingerprint: str = ""
    dataset_id: str = ""
    dataset_version: str = ""
    statistics_config_id: str = ""
    experiment_ids: tuple[str, ...] = ()
    engine_version: str = ROBUSTNESS_ENGINE_VERSION

    def is_same_analysis(self, other: RobustnessIdentity) -> bool:
        """Return whether two identities describe one analysis.

        Args:
            other: The identity to compare against.

        Returns:
            ``True`` when the result identifiers match, which means the same
            baseline was tested under the same configuration by the same
            experiments.
        """
        return self.result_id == other.result_id

    def describe(self) -> dict[str, Any]:
        """Return the identity as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "result_id": self.result_id,
            "config_id": self.config_id,
            "baseline_id": self.baseline_id,
            "source_id": self.source_id,
            "source_version": self.source_version,
            "source_digest": self.source_digest,
            "strategy_fingerprint": self.strategy_fingerprint,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "statistics_config_id": self.statistics_config_id,
            "experiment_ids": list(self.experiment_ids),
            "engine_version": self.engine_version,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        version = self.source_version or "unversioned"
        return f"{self.result_id} over {self.source_id} @ {version}"


def derive_identity(
    baseline: Baseline,
    config: RobustnessConfig,
    experiments: Iterable[RobustnessExperiment],
    *,
    engine_version: str = ROBUSTNESS_ENGINE_VERSION,
) -> RobustnessIdentity:
    """Derive a robustness result's identity from what the run was asked to do.

    Args:
        baseline: The immutable baseline.
        config: The policy the run was asked for.
        experiments: The experiments to run, in any order.
        engine_version: This package's version, overridable so a caller can prove
            the version reaches the identity.

    Returns:
        The identity. No clock is read, and no measured value reaches it.

    Example:
        >>> from aqrp.robustness.baseline import Baseline
        >>> from aqrp.robustness.config import RobustnessConfig
        >>> from aqrp.statistics.observations import SourceRef
        >>> base = Baseline(source=SourceRef(source_id="run-1", source_version="1"))
        >>> config = RobustnessConfig()
        >>> first = derive_identity(base, config, ())
        >>> first.result_id == derive_identity(base, config, ()).result_id
        True
        >>> first.result_id.startswith("rr-")
        True
    """
    ordered = tuple(experiments)
    identifiers = tuple(
        sorted(experiment_id(item, baseline, engine_version=engine_version) for item in ordered)
    )
    digest = hash_value(
        {
            "engine": engine_version,
            "baseline": baseline.fingerprint(),
            "config": config.fingerprint(),
            "experiments": list(identifiers),
        }
    )
    return RobustnessIdentity(
        result_id=f"{RESULT_ID_PREFIX}{digest}",
        config_id=config.config_id,
        baseline_id=baseline.baseline_id,
        source_id=baseline.source.source_id,
        source_version=baseline.source.source_version,
        source_digest=baseline.source_digest,
        strategy_fingerprint=baseline.strategy_fingerprint,
        dataset_id=baseline.dataset_id,
        dataset_version=baseline.dataset_version,
        statistics_config_id=config.statistics.config_id,
        experiment_ids=identifiers,
        engine_version=engine_version,
    )
