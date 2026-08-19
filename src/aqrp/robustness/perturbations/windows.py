"""Windows: sample stability, temporal segments, rolling series, start and end dates.

Four robustness dimensions share one mechanism. A date window, an index window, a
rolling window and a train/validation/test segment are all *a contiguous run of
observations the caller named*, and all four reduce to a boolean mask handed to
:func:`~aqrp.robustness.views.mask_view`. They differ in what the caller is asking,
which is why they are four :class:`~aqrp.robustness.enums.CheckFamily` members and
one implementation.

**Chronological order is preserved and never restored.** A window is a slice of the
source's own timeline in the source's own order. Nothing here sorts, re-bases or
re-indexes: the derived curve's returns inside the window are exactly the source's
returns inside the window, and its initial equity is the source's equity where the
window opens.

**The caller specifies every window.** There is no ``split()`` that returns three
segments, no ``rolling()`` that returns twelve windows and no ``expanding()`` that
returns a series. A caller who wants twelve rolling windows writes twelve
specifications, and all twelve appear individually in the result with their own
identifiers. That is not an inconvenience the module has failed to remove; it is
the mechanism. A window the engine generated is a window nobody wrote down, and
the whole point of a start-date sensitivity test is that the start dates were
chosen before anybody saw what they produced.

**The start-date test is the sharpest anti-overfitting boundary in the module, so
it gets the strictest treatment.** ``PerturbationSpec.date_window`` refuses a naive
datetime and refuses a window whose end precedes its start; there is no helper
anywhere that returns "the best start date", and no code path that could compute
one, because no applier here can reach a measurement.

**A window that selects nothing is undefined, not empty-and-fine.** A date range
outside the source's span produces a view with no observations, which the analyser
records as :attr:`~aqrp.robustness.enums.ScenarioStatus.UNDEFINED` with its reason.
A robustness table that reported such a scenario as a silent row of dashes would
hide a mis-specified test among ninety valid ones.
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
    from aqrp.robustness.context import RobustnessContext
    from aqrp.robustness.spec import PerturbationSpec
    from aqrp.robustness.views import DerivedView

__all__ = ["CHECKS", "apply_date_window", "apply_index_window", "apply_rolling_window"]


def _instant(value: str | None) -> np.datetime64 | None:
    """Return a recorded ISO instant as a numpy instant.

    Args:
        value: The ISO string the specification recorded, or ``None``.

    Returns:
        The instant with its timezone removed - every column in the platform is
        UTC and ``datetime64`` carries no zone - or ``None``.
    """
    if value is None:
        return None
    return np.datetime64(datetime.fromisoformat(value).replace(tzinfo=None), "ns")


def apply_date_window(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Keep the observations inside an explicit half-open instant range.

    Args:
        spec: Carrying ``start`` and ``end`` as ISO strings, either of which may be
            ``None`` to run to the source's own bound.
        context: The baseline.

    Returns:
        The derived view. Half-open - ``start <= t < end`` - so two adjacent
        windows partition the timeline without sharing an observation, which is
        what a train/validation/test declaration needs to be able to claim that no
        observation is in two segments.
    """
    instants = context.instants()
    keep = np.ones(instants.shape[0], dtype=bool)
    start = _instant(spec.parameter("start"))
    end = _instant(spec.parameter("end"))
    if start is not None:
        keep &= instants >= start
    if end is not None:
        keep &= instants < end
    return mask_view(
        context.observations,
        keep,
        policy=context.config.mask_policy,
        suffix=f"date:{spec.fingerprint()[:12]}",
    )


def apply_index_window(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Keep the observations inside an explicit half-open index range.

    Args:
        spec: Carrying ``start`` and ``end`` as observation indices.
        context: The baseline.

    Returns:
        The derived view.

    Raises:
        Skip: If the range begins beyond the last observation. Reported rather
            than clamped: a window silently clamped to the end of the series is a
            window measuring something the caller did not ask for.
    """
    rows = len(context.observations)
    start = int(spec.parameter("start", 0))
    end = int(spec.parameter("end", rows))
    if start >= rows:
        message = "the window begins beyond the last observation"
        raise Skip(message, start=start, observations=rows)
    keep = np.zeros(rows, dtype=bool)
    keep[start : min(end, rows)] = True
    return mask_view(
        context.observations,
        keep,
        policy=context.config.mask_policy,
        suffix=f"index:{start}-{end}",
    )


def apply_rolling_window(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Keep one window of an explicitly sized, explicitly stepped series.

    Args:
        spec: Carrying ``length``, ``step`` and this window's ``offset``.
        context: The baseline.

    Returns:
        The derived view for that one window. The step is recorded rather than
        used to generate siblings: this applier produces one window, because a
        function that returned twelve would be a function generating scenarios
        nobody specified.

    Raises:
        Skip: If the window begins beyond the last observation, or the source
            holds fewer observations than the window's length. A window shorter
            than it was declared to be is not the window the caller asked for, and
            reporting it as one would mean two rows in a table measuring different
            spans under one heading.
    """
    rows = len(context.observations)
    length = int(spec.parameter("length", 0))
    step = int(spec.parameter("step", length))
    offset = int(spec.parameter("offset", 0))
    start = offset * step
    if length > rows:
        message = "the source holds fewer observations than the declared window length"
        raise Skip(message, length=length, observations=rows)
    if start + length > rows:
        message = "the window falls beyond the end of the source"
        raise Skip(message, start=start, length=length, observations=rows)
    keep = np.zeros(rows, dtype=bool)
    keep[start : start + length] = True
    return mask_view(
        context.observations,
        keep,
        policy=context.config.mask_policy,
        suffix=f"roll:{length}@{offset}",
    )


#: The checks this module registers, as specification and applier pairs.
CHECKS = (
    (
        RobustnessSpec(
            check_id="check.sample.date_window",
            name="Date window",
            family=CheckFamily.SAMPLE_STABILITY,
            kinds=(PerturbationKind.DATE_WINDOW,),
            definition=(
                "Keeps the observations in the half-open instant range the caller named, "
                "in the source's own order, and measures that sub-sample."
            ),
            limitations=(
                "The window is the caller's; nothing here chooses one. A sub-sample's "
                "statistics rest on fewer observations than the whole, and the sample "
                "size is reported beside every value for that reason."
            ),
        ),
        apply_date_window,
    ),
    (
        RobustnessSpec(
            check_id="check.sample.index_window",
            name="Index window",
            family=CheckFamily.SAMPLE_STABILITY,
            kinds=(PerturbationKind.INDEX_WINDOW,),
            definition=("Keeps the observations in the half-open index range the caller named."),
            limitations=(
                "An index window is only meaningful against the source's own timeline; "
                "it does not survive a change to the observation frequency."
            ),
        ),
        apply_index_window,
    ),
    (
        RobustnessSpec(
            check_id="check.sample.rolling_window",
            name="Rolling window",
            family=CheckFamily.SAMPLE_STABILITY,
            kinds=(PerturbationKind.ROLLING_WINDOW,),
            definition=(
                "Keeps one window of an explicitly sized, explicitly stepped series. "
                "One specification is one window; a caller who wants twelve writes twelve."
            ),
            limitations=(
                "Overlapping windows are not independent samples, and this module makes "
                "no significance claim about a set of them."
            ),
        ),
        apply_rolling_window,
    ),
    (
        RobustnessSpec(
            check_id="check.temporal.segment",
            name="Chronological segment",
            family=CheckFamily.TEMPORAL_STABILITY,
            kinds=(PerturbationKind.DATE_WINDOW,),
            definition=(
                "Measures one chronological segment the caller declared - a train, "
                "validation or test span - as a half-open instant range."
            ),
            limitations=(
                "The segments are the caller's. This module creates no split, and it "
                "reports stability only: nothing here tunes anything against a test "
                "segment, and a segment measured after a parameter was chosen on it is "
                "not out-of-sample however it is labelled."
            ),
        ),
        apply_date_window,
    ),
    (
        RobustnessSpec(
            check_id="check.dates.start_end",
            name="Start and end date",
            family=CheckFamily.DATE_WINDOW_SENSITIVITY,
            kinds=(PerturbationKind.DATE_WINDOW,),
            definition=(
                "Moves the start date, the end date, or both, to the instants the caller "
                "named, and measures what the shifted span produced."
            ),
            limitations=(
                "Nothing here searches for a start date. This is the sharpest "
                "anti-overfitting boundary in the module: a start date chosen because it "
                "produced the best curve is indistinguishable in every artefact from one "
                "somebody wrote down, and only the recorded provenance separates them."
            ),
        ),
        apply_date_window,
    ),
)
