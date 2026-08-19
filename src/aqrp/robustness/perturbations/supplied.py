"""Parameter sensitivity, and the identity scenario.

This is the family where the module's central prohibition is load-bearing, so the
mechanism is worth stating before the code.

**Module 020 does not run strategies.** It cannot vary a parameter, cannot
enumerate a parameter space, cannot call Module 013 and has no access to a
strategy runner. A parameter-sensitivity scenario is therefore a *completed result
the caller produced*, registered on the context by name, and labelled with the
parameter values it was produced under. The caller ran ``period = 10``, ``20`` and
``30``; this module measures the three results they hand it, records which
configuration produced which row, and reports all three.

That design is not a limitation working around a missing feature. It is the
feature. A robustness engine that could run a strategy under a parameter it chose
would be one step from a grid search, and a grid search whose evaluations are not
all recorded is precisely the machine for producing overfit strategies that Module
021 exists to build *with* recording and this module exists to sit underneath.

**Every evaluated configuration is recorded, and none is selected.** The three rows
come back in scenario-identifier order. There is no best, no rank, no argmax and
no "recommended" flag anywhere in the result, and a caller who wants to know which
parameter produced the largest Sharpe ratio has to decide that themselves, in
their own code, with their own eyes on the trial count this module reports.

**A supplied result must be comparable to the baseline, and the module checks what
it can.** Two results measured over different spans or in different currencies are
not a parameter sensitivity; they are two unrelated numbers in one table. The
currency is checked and a mismatch is refused. The span is compared and a material
difference is warned about rather than refused, because a rule with a longer warm-up
legitimately starts later, and refusing that would refuse the commonest honest case.

**The identity scenario is here too**, because it belongs with the others: it is
the perturbation that changes nothing, present so that a report shows the
unperturbed numbers in the same table, under the same conventions and through the
same code path as everything they are compared with.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.robustness.enums import CheckFamily, ExecutionPath, PerturbationKind
from aqrp.robustness.perturbations.base import Skip
from aqrp.robustness.spec import RobustnessSpec
from aqrp.robustness.views import DerivedView

if TYPE_CHECKING:
    from aqrp.robustness.context import RobustnessContext
    from aqrp.robustness.spec import PerturbationSpec

__all__ = ["CHECKS", "apply_identity", "apply_supplied_result"]

#: How far two spans may differ before the scenario says so. A tenth: a rule with
#: a longer warm-up legitimately starts later, and a result covering half the
#: baseline's period is not a parameter variation of it.
_SPAN_TOLERANCE = 0.10


def apply_identity(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Return the baseline unaltered.

    Args:
        spec: The identity perturbation. Read for nothing; it carries no
            parameters by construction.
        context: The baseline.

    Returns:
        The baseline's own observations, on the baseline path. Not a copy and not
        a slice: the same object, because the scenario that changes nothing must
        measure exactly what the baseline measures, and any derivation at all
        would put a second code path between the two numbers a reader compares
        every other row against.
    """
    del spec
    return DerivedView(
        observations=context.observations,
        path=ExecutionPath.BASELINE,
        detail={"observations": len(context.observations)},
    )


def apply_supplied_result(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Measure a completed result the caller produced and registered.

    Args:
        spec: Carrying ``source_key`` - the name the result was registered under -
            and ``configuration``, the parameter values that produced it.
        context: The baseline, with the registered results.

    Returns:
        The derived view on the supplied path, carrying the configuration verbatim
        so a parameter-sensitivity table says which values produced which row.

        The comparison reference is the baseline itself: a supplied result is a
        whole separate run measured the same way, so it is compared with the
        baseline's own recorded numbers rather than with any reconstruction.

    Raises:
        Skip: If nothing is registered under the key, or the result is quoted in a
            different currency from the baseline. The currency check is a refusal
            rather than a warning because two curves in different currencies
            placed in one degradation table produce a percentage change that means
            nothing and looks like it means something.
    """
    key = str(spec.parameter("source_key", ""))
    if key not in context.supplied:
        message = "no completed result was registered under the name this scenario names"
        raise Skip(
            message,
            source_key=key,
            available=sorted(context.supplied),
            remedy=(
                "run the configuration yourself and register its result; "
                "this module runs no strategy"
            ),
        )
    supplied = context.supplied_result(key)
    if not len(supplied):
        message = "the supplied result holds no observation"
        raise Skip(message, source_key=key)

    baseline_currency = context.observations.identity.currency
    if supplied.identity.currency != baseline_currency:
        message = "the supplied result is quoted in a different currency from the baseline"
        raise Skip(
            message,
            source_key=key,
            baseline=baseline_currency,
            supplied=supplied.identity.currency,
        )

    warnings: list[str] = []
    baseline_span = context.observations.elapsed_seconds()
    span = supplied.elapsed_seconds()
    if baseline_span and abs(span - baseline_span) / baseline_span > _SPAN_TOLERANCE:
        warnings.append(
            f"the supplied result covers {span:,.0f} s against the baseline's "
            f"{baseline_span:,.0f} s; the two are not measured over the same period and "
            f"the degradation reflects that as well as the configuration"
        )

    return DerivedView(
        observations=supplied,
        path=ExecutionPath.SUPPLIED,
        warnings=tuple(warnings),
        detail={
            "source_key": key,
            "configuration": spec.parameter("configuration", {}),
            "source_id": supplied.identity.source_id,
            "source_version": supplied.identity.source_version,
            "observations": len(supplied),
            "trades": len(supplied.trades),
        },
        reference=context.observations,
    )


#: The checks this module registers, as specification and applier pairs.
CHECKS = (
    (
        RobustnessSpec(
            check_id="check.baseline.identity",
            name="Baseline",
            family=CheckFamily.SAMPLE_STABILITY,
            kinds=(PerturbationKind.IDENTITY,),
            definition=(
                "Measures the baseline unaltered, so a report shows the unperturbed "
                "numbers in the same table and under the same conventions as every row "
                "they are compared with."
            ),
            limitations="It perturbs nothing, and its degradation is zero by construction.",
        ),
        apply_identity,
    ),
    (
        RobustnessSpec(
            check_id="check.parameters.supplied",
            name="Parameter sensitivity",
            family=CheckFamily.PARAMETER_SENSITIVITY,
            kinds=(PerturbationKind.SUPPLIED_RESULT,),
            requires=("supplied_result",),
            definition=(
                "Measures a completed result the caller produced under an explicitly "
                "supplied parameter configuration, and records which values produced it."
            ),
            limitations=(
                "This module runs no strategy. It cannot vary a parameter, enumerate a "
                "range, or call the backtest engine: the caller runs each configuration "
                "and registers its result. Every configuration evaluated is recorded and "
                "none is selected - there is no best, no rank and no argmax in the "
                "result. Two results measured over materially different spans are "
                "reported with a warning, because the degradation then reflects the span "
                "as well as the parameter."
            ),
        ),
        apply_supplied_result,
    ),
)
