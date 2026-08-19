"""Data-quality and missing-data sensitivity, against Module 018's own findings.

The question is "would this result survive if the observations a validator flagged
were not there?", and it has one property that makes it different from every other
family in the module: the exclusion set can be derived from evidence rather than
asserted. Module 018 already recorded, per finding, a rule identifier, a severity,
a category and the instants it was found at. So a caller names *rules*, and the
excluded observations follow.

**Every exclusion is explicit and every exclusion is recorded.** Either the caller
lists the rows, the instants or the ranges themselves, or they name the Module 018
rules whose findings define the set - and in the second case the resolved instants
and the finding identifiers both reach the scenario record. Nothing is removed
because removing it improved a number, and a reader can see exactly what came out
and on whose authority.

**Nothing is forward-filled and nothing is interpolated.** Two policies exist -
:attr:`~aqrp.robustness.enums.MaskPolicy.DROP_SPANNING`, where the return spanning
an excluded block contributes zero, and
:attr:`~aqrp.robustness.enums.MaskPolicy.HOLD_FLAT`, where equity is held flat
across it - and neither of them invents an observation. A forward fill in a
robustness test manufactures the very data whose absence the test is asking about,
and the strategy then survives on numbers that were made up to let it.

**Module 018 is read, never re-run and never re-tuned.** This module does not
validate a dataset, does not lower a threshold, and does not decide what counts as
an anomaly. It takes a report the validator produced and turns named findings into
an exclusion set. A robustness layer that could adjust a validation threshold could
adjust it until the data that hurt the strategy was classified as bad, which is
the same failure ADR-0026 forbids from the other direction.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

import numpy as np

from aqrp.robustness.enums import CheckFamily, PerturbationKind
from aqrp.robustness.perturbations.base import Skip
from aqrp.robustness.spec import RobustnessSpec
from aqrp.robustness.views import mask_view

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.robustness.context import RobustnessContext
    from aqrp.robustness.spec import PerturbationSpec
    from aqrp.robustness.views import DerivedView

__all__ = ["CHECKS", "apply_exclusion", "exclusion_from_report"]


def exclusion_from_report(
    context: RobustnessContext,
    *,
    rule_ids: frozenset[str],
    categories: frozenset[str],
    severities: frozenset[str],
) -> tuple[NDArray[np.bool_], dict[str, object]]:
    """Return the observations a set of named Module 018 findings covers.

    Args:
        context: The baseline, with the validation report.
        rule_ids: Rule identifiers whose findings define the exclusion.
        categories: Finding categories, likewise.
        severities: Finding severities, likewise.

    Returns:
        A drop-mask over the observations, and the structured record of which
        findings produced it - the identifiers, the counts and the resolved
        instants. Both halves are recorded on the scenario, because "these rows
        were removed" and "this rule said so" are the two things a reader needs to
        disagree with the exclusion.

        A finding's span is read from its ``start`` and ``end`` instants, and any
        observation inside that closed span is excluded. Row indices on a finding
        are deliberately *not* used: they index the dataset the validator checked,
        which is not in general the observation timeline of the result, and
        treating one as the other would remove observations chosen by an
        off-by-a-few-thousand coincidence.

    Raises:
        Skip: If no validation report was registered, or no finding matched.
    """
    report = context.validation
    if report is None:
        message = "no Module 018 validation report was registered on the context"
        raise Skip(
            message,
            remedy="validate the dataset and register the report before running this check",
        )
    matched = [
        finding
        for finding in report.findings
        if (not rule_ids or finding.rule_id in rule_ids)
        and (not categories or str(finding.category) in categories)
        and (not severities or str(finding.severity) in severities)
    ]
    spans = [
        (finding.start, finding.end if finding.end is not None else finding.start)
        for finding in matched
        if finding.start is not None
    ]
    if not matched:
        message = "no finding in the validation report matched this scenario's selection"
        raise Skip(
            message,
            rule_ids=sorted(rule_ids),
            categories=sorted(categories),
            severities=sorted(severities),
            report=report.report_id,
        )
    if not spans:
        message = "the matched findings carry no instants, so no observation can be excluded"
        raise Skip(
            message,
            findings=len(matched),
            rule_ids=sorted({finding.rule_id for finding in matched}),
        )

    instants = context.instants()
    drop = np.zeros(instants.shape[0], dtype=bool)
    for start, end in spans:
        drop |= (instants >= _instant(start)) & (instants <= _instant(end))
    return drop, {
        "report_id": report.report_id,
        "findings_matched": len(matched),
        "rule_ids": sorted({finding.rule_id for finding in matched}),
        "spans": len(spans),
    }


def _instant(moment: datetime) -> np.datetime64:
    """Return an aware instant as the naive ``datetime64`` the columns hold.

    Args:
        moment: The instant. Always UTC by the time it reaches here - Module 018
            normalises every finding's span, as Module 019 does every timestamp.

    Returns:
        The instant with its zone dropped, because ``datetime64`` carries none and
        comparing a zoned value against a column that has none is a silent error
        in whichever direction numpy happens to coerce.
    """
    return np.datetime64(moment.replace(tzinfo=None), "ns")


def _explicit(spec: PerturbationSpec, context: RobustnessContext) -> NDArray[np.bool_]:
    """Return the drop-mask the caller's own row, instant and range lists define.

    Args:
        spec: The perturbation.
        context: The baseline.

    Returns:
        A drop-mask over the observations. Row indices are taken against the
        baseline's own timeline, which is what the specification's documentation
        says they mean; an index beyond the last observation is ignored rather
        than wrapped, because a negative-wrapping index would remove an
        observation from the other end of the series.
    """
    instants = context.instants()
    drop = np.zeros(instants.shape[0], dtype=bool)
    for index in spec.parameter("rows", []):
        if 0 <= int(index) < drop.shape[0]:
            drop[int(index)] = True
    for text in spec.parameter("instants", []):
        drop |= instants == _instant(datetime.fromisoformat(text))
    for start_text, end_text in spec.parameter("ranges", []):
        first = _instant(datetime.fromisoformat(start_text))
        last = _instant(datetime.fromisoformat(end_text))
        drop |= (instants >= first) & (instants < last)
    return drop


def apply_exclusion(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Drop the observations this scenario explicitly excludes.

    Args:
        spec: Carrying either the caller's own ``rows``, ``instants`` and
            ``ranges``, or the Module 018 ``rule_ids``, ``categories`` and
            ``severities`` whose findings define the set.
        context: The baseline.

    Returns:
        The derived view under the run's mask policy, recording how many
        observations were excluded and - where the exclusion came from a
        validation report - which findings said so.

    Raises:
        Skip: If the exclusion set resolves to nothing, or to every observation.
            Both are reported rather than measured: an exclusion that removed
            nothing is a scenario claiming to have tested something it did not,
            and one that removed everything is a mis-specification rather than a
            finding about the strategy.
    """
    detail: dict[str, object] = {}
    rule_ids = frozenset(spec.parameter("rule_ids", []))
    categories = frozenset(spec.parameter("categories", []))
    severities = frozenset(spec.parameter("severities", []))
    if rule_ids or categories or severities:
        drop, detail = exclusion_from_report(
            context, rule_ids=rule_ids, categories=categories, severities=severities
        )
    else:
        drop = _explicit(spec, context)

    excluded = int(np.count_nonzero(drop))
    if excluded == 0:
        message = "the exclusion matched no observation in the baseline"
        raise Skip(message, scenario=spec.name, **detail)
    if excluded == drop.shape[0]:
        message = "the exclusion would remove every observation"
        raise Skip(message, scenario=spec.name, observations=excluded, **detail)

    view = mask_view(
        context.observations,
        ~drop,
        policy=context.config.mask_policy,
        suffix=f"exclude:{spec.fingerprint()[:12]}",
    )
    return view.against(
        context.observations,
        observations_excluded=excluded,
        source=("validation_report" if detail else "caller"),
        **detail,
    )


#: The checks this module registers, as specification and applier pairs.
CHECKS = (
    (
        RobustnessSpec(
            check_id="check.quality.exclude_findings",
            name="Data-quality sensitivity",
            family=CheckFamily.DATA_QUALITY_SENSITIVITY,
            kinds=(PerturbationKind.EXCLUDE_OBSERVATIONS,),
            requires=("validation_report",),
            definition=(
                "Excludes the observations the Module 018 findings the caller named "
                "cover - by rule identifier, category or severity - and measures what is "
                "left, recording which findings defined the set."
            ),
            limitations=(
                "A finding's span is read from its instants; its row indices address the "
                "dataset the validator checked rather than the result's observation "
                "timeline, and are deliberately not used. This module does not re-run the "
                "validator and does not adjust a threshold: a robustness layer that could "
                "would adjust it until the data that hurt the strategy was classified as "
                "bad."
            ),
        ),
        apply_exclusion,
    ),
    (
        RobustnessSpec(
            check_id="check.quality.exclude_explicit",
            name="Explicit observation exclusion",
            family=CheckFamily.DATA_QUALITY_SENSITIVITY,
            kinds=(PerturbationKind.EXCLUDE_OBSERVATIONS,),
            definition=(
                "Excludes the rows, instants or instant ranges the caller listed, and "
                "measures what is left."
            ),
            limitations=(
                "Nothing is removed because removing it improved a number - but nothing "
                "here can tell whether it was. The recorded provenance is what separates "
                "an exclusion somebody specified from one somebody found."
            ),
        ),
        apply_exclusion,
    ),
    (
        RobustnessSpec(
            check_id="check.missing.treatment",
            name="Missing-data sensitivity",
            family=CheckFamily.MISSING_DATA_SENSITIVITY,
            kinds=(PerturbationKind.EXCLUDE_OBSERVATIONS,),
            definition=(
                "Applies the declared missing-data treatment to the intervals the caller "
                "named: the observations are dropped with the spanning return "
                "contributing zero, or equity is held flat across them."
            ),
            limitations=(
                "There is no forward fill and no interpolation, deliberately. Both invent "
                "the very observations whose absence the test is asking about, and a "
                "strategy that survives on manufactured data has not survived anything."
            ),
        ),
        apply_exclusion,
    ),
)
