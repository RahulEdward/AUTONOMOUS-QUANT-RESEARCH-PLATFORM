"""What a caller asked to have optimised: one specification, one context.

The request is the pair - the value that says what the run *is*, and the live
objects it runs against - plus the checks that can only be made once both are in
hand.

**The gates are checked before the first candidate, not after the last.** A
``REQUIRED`` Module 018 validation policy over a segment carrying no report, a
report whose blocking findings stand, a ``REQUIRED`` Module 020 robustness policy
with no experiments to run: each is refused here, at the start, with
:class:`~aqrp.optimization.errors.GateUnsatisfiedError`. A run that searched four
hundred configurations and then mentioned that its required gate had not run would
have produced a table indistinguishable from one that passed.

**Missing data is refused too.** Every segment the protocol declares must have data
in the context. The alternative - measuring the validation segment on whatever bars
happened to be first - produces an out-of-sample number that is nothing of the kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.optimization.enums import GatePolicy
from aqrp.optimization.errors import GateUnsatisfiedError
from aqrp.optimization.identity import OPTIMIZATION_ENGINE_VERSION, derive_identity

if TYPE_CHECKING:
    from aqrp.optimization.context import OptimizationContext
    from aqrp.optimization.identity import OptimizationIdentity
    from aqrp.optimization.spec import OptimizationSpec

__all__ = ["OptimizationRequest"]


@dataclass(frozen=True, slots=True, kw_only=True)
class OptimizationRequest:
    """One optimisation, ready to run.

    Attributes:
        spec: What the run was asked to do.
        context: What it runs against.

    Example:
        >>> from aqrp.optimization.context import OptimizationContext, SegmentData
        >>> from aqrp.optimization.evaluation import EvaluationSpec
        >>> from aqrp.optimization.space import ParameterSpec, SearchSpace
        >>> from aqrp.optimization.spec import OptimizationSpec
        >>> spec = OptimizationSpec(
        ...     space=SearchSpace(parameters=(ParameterSpec.integer("n", low=1, high=2, step=1),)),
        ...     evaluation=EvaluationSpec.single(dataset_id="ds-1", segment_id="train"),
        ... )
        >>> request = OptimizationRequest(
        ...     spec=spec,
        ...     context=OptimizationContext(
        ...         strategy_factory=lambda configuration: configuration,
        ...         segments={"train": SegmentData(segment_id="train", bars={})},
        ...     ),
        ... )
        >>> request.identity().result_id.startswith("or-")
        True
    """

    spec: OptimizationSpec
    context: OptimizationContext

    def identity(
        self, *, engine_version: str = OPTIMIZATION_ENGINE_VERSION
    ) -> OptimizationIdentity:
        """Return the run's identity, derived from its inputs alone.

        Args:
            engine_version: This package's version, overridable so a caller can
                prove the version reaches the identity.

        Returns:
            The identity. Known before the first candidate runs, because nothing in
            it comes from a result.
        """
        return derive_identity(
            self.spec,
            strategy_id=self.context.strategy_id,
            strategy_version=self.context.strategy_version,
            context_fingerprint=self.context.fingerprint(),
            engine_version=engine_version,
        )

    def check_gates(self) -> None:
        """Refuse a run whose declared gates cannot be honoured.

        Raises:
            GateUnsatisfiedError: If a segment the protocol declares has no data in
                the context; if the validation policy is ``REQUIRED`` and a segment
                carries no Module 018 report or carries one that does not pass; or if
                the robustness policy is ``REQUIRED`` and no Module 020 experiment
                was supplied. Each is raised before any candidate exists, because a
                gate that quietly became optional is the failure the policy exists to
                prevent.
        """
        evaluation = self.spec.evaluation
        missing = [
            segment.segment_id
            for segment in evaluation.measured_segments()
            if segment.segment_id not in self.context.segments
        ]
        if missing:
            message = "the context carries no data for a segment the protocol declares"
            raise GateUnsatisfiedError(
                message,
                context={"missing": missing, "supplied": sorted(self.context.segments)},
            )
        if evaluation.validation_policy is GatePolicy.REQUIRED:
            self._check_validation()
        if evaluation.robustness_policy is GatePolicy.REQUIRED and not self.context.experiments:
            message = "the robustness gate is required and no Module 020 experiment was supplied"
            raise GateUnsatisfiedError(
                message,
                context={
                    "robustness_policy": str(evaluation.robustness_policy),
                    "hint": (
                        "supply experiments on the context, or set the policy to "
                        "OPTIONAL or DISABLED and accept that the run says so"
                    ),
                },
            )

    def _check_validation(self) -> None:
        """Check the Module 018 gate over every measured segment.

        Raises:
            GateUnsatisfiedError: If a segment carries no report, or carries one
                whose blocking findings stand. The findings are in the exception's
                context, because the caller that catches this is usually the one who
                has to explain the refusal to a person.
        """
        for segment in self.spec.evaluation.measured_segments():
            report = self.context.data_for(segment.segment_id).validation
            if report is None:
                message = "the validation gate is required and this segment carries no report"
                raise GateUnsatisfiedError(
                    message,
                    context={
                        "segment_id": segment.segment_id,
                        "dataset_id": segment.dataset_id,
                        "dataset_version": segment.dataset_version,
                    },
                )
            if not report.is_valid:
                message = "the validation gate is required and this segment did not pass it"
                raise GateUnsatisfiedError(
                    message,
                    context={
                        "segment_id": segment.segment_id,
                        "report_id": report.report_id,
                        "status": str(report.status),
                        "blocking": [item.rule_id for item in report.blocking()],
                    },
                )

    def describe(self) -> dict[str, Any]:
        """Return the request as a JSON-ready mapping, without any market data."""
        return {
            "identity": self.identity().describe(),
            "spec": self.spec.describe(),
            "context": self.context.describe(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.spec} over {len(self.spec.evaluation)} segment(s)"
