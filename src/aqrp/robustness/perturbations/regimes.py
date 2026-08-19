"""Regime stability, and session subsets, over labels the caller supplied.

**This module discovers no regime.** It fits no classifier, thresholds no
volatility series, detects no change point and infers no session boundary. A
regime it discovered would be a regime chosen because a strategy did well in it,
and "the strategy performs strongly in the trending regime" is a claim that means
nothing at all when the trending regime was defined by looking for the periods
where the strategy performed strongly.

So a regime is a label array the caller registered on the
:class:`~aqrp.robustness.context.RobustnessContext`: one label per observation, of
the caller's own devising - ``TREND``, ``RANGE``, ``HIGH_VOLATILITY``,
``SESSION_A``, anything. The scenario names which labels to keep. The engine masks,
measures, and reports; it never decides what a regime is and never checks whether
one paid.

**Sessions are Module 008's, and they are read rather than derived.** Where the
caller labelled the replay, :class:`~aqrp.statistics.observations.Observations`
already carries ``session_ids`` and the context serves them under the name
``session``. Where they did not, the scenario is skipped saying so - this package
will not guess a venue calendar, for the reason Module 019 will not either.

**A regime selection is discontinuous, and the module says what it did about
that.** Regime blocks are scattered through the timeline, so the derived view
crosses gaps, and the return spanning each gap happened *outside* the regime. Under
the default :attr:`~aqrp.robustness.enums.MaskPolicy.DROP_SPANNING` that return
contributes zero rather than appearing as a jump the regime did not produce; the
view records the block count and warns that elapsed calendar time still spans the
gaps, so an annualised metric over a regime view is annualised over the whole
period rather than over the regime's own share of it. That is stated rather than
corrected, because correcting it would mean this module choosing an annualisation,
which is Module 019's to be told and not this module's to infer.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.robustness.enums import CheckFamily, PerturbationKind
from aqrp.robustness.errors import BaselineError
from aqrp.robustness.perturbations.base import Skip
from aqrp.robustness.spec import RobustnessSpec
from aqrp.robustness.views import mask_view

if TYPE_CHECKING:
    from aqrp.robustness.context import RobustnessContext
    from aqrp.robustness.spec import PerturbationSpec
    from aqrp.robustness.views import DerivedView

__all__ = ["CHECKS", "apply_label_subset"]

#: What a regime view says about annualisation, since the module will not correct
#: it and a reader must not assume it was corrected.
_ELAPSED_WARNING = (
    "the retained observations keep their own timestamps, so elapsed calendar time "
    "still spans the periods outside the selection; an annualised metric over this "
    "view is annualised over the whole period rather than over the selection's share "
    "of it"
)


def apply_label_subset(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Keep the observations carrying one of the labels the caller named.

    Args:
        spec: Carrying ``label_set`` - which registered array to read - and
            ``keep``, the label values to retain.
        context: The baseline, with the caller's label arrays.

    Returns:
        The derived view. The trades whose exit instant survived the mask are
        retained, so the trade statistics describe the trades that closed inside
        the selection.

    Raises:
        Skip: If the caller registered no array under that name, or no observation
            carries any of the named labels. The second is reported rather than
            returned as an empty view because a regime nobody's data contains is
            almost always a typo in the label rather than a finding about the
            strategy.
    """
    name = str(spec.parameter("label_set", "regime"))
    try:
        labels = context.label_array(name)
    except BaselineError as error:
        message = "no label array was registered under the name this scenario reads"
        raise Skip(
            message,
            label_set=name,
            available=sorted(context.labels),
            remedy="register one on the context; this module derives no regime and no session",
        ) from error

    wanted = set(spec.parameter("keep", []))
    keep = np.array([label in wanted for label in labels], dtype=bool)
    if not bool(keep.any()):
        message = "no observation carries any of the labels this scenario keeps"
        raise Skip(
            message,
            label_set=name,
            keep=sorted(wanted),
            present=sorted({label for label in labels if label}),
        )
    view = mask_view(
        context.observations,
        keep,
        policy=context.config.mask_policy,
        suffix=f"label:{name}:{spec.fingerprint()[:12]}",
    )
    enriched = view.against(context.observations, label_set=name, labels_kept=sorted(wanted))
    return enriched.with_warning(_ELAPSED_WARNING) if enriched.detail["blocks"] > 1 else enriched


#: The checks this module registers, as specification and applier pairs.
CHECKS = (
    (
        RobustnessSpec(
            check_id="check.regime.labels",
            name="Regime stability",
            family=CheckFamily.REGIME_STABILITY,
            kinds=(PerturbationKind.LABEL_SUBSET,),
            requires=("labels",),
            definition=(
                "Keeps the observations carrying the regime labels the caller supplied, "
                "and measures that selection with Module 019's metrics."
            ),
            limitations=(
                "The labels are the caller's. This module fits no classifier, thresholds "
                "no volatility series and detects no change point - a regime it "
                "discovered would be one chosen because the strategy did well in it. "
                "Regime blocks are discontinuous, so elapsed calendar time still spans "
                "the periods outside the selection and an annualised metric is scaled "
                "over the whole span rather than the regime's share of it. Reporting "
                "each regime separately implies no ranking and no selection."
            ),
        ),
        apply_label_subset,
    ),
    (
        RobustnessSpec(
            check_id="check.sample.session",
            name="Session subset",
            family=CheckFamily.SAMPLE_STABILITY,
            kinds=(PerturbationKind.LABEL_SUBSET,),
            requires=("labels",),
            definition=(
                "Keeps the observations in the trading sessions the caller labelled, "
                "reading the session identifiers the source already carries where it "
                "carries them."
            ),
            limitations=(
                "A session boundary belongs to a venue calendar this package does not "
                "own; where the replay was not labelled, the scenario is skipped rather "
                "than a calendar being guessed."
            ),
        ),
        apply_label_subset,
    ),
)
