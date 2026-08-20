"""Speaking the platform's older, coarser vocabulary without adopting it.

``aqrp.ports.experiments`` was declared in Module 001, long before this module
existed. It defines :class:`~aqrp.ports.experiments.ExperimentRecord` - a flat
reproducibility envelope - and :class:`~aqrp.ports.experiments.ExperimentStore`,
whose four methods assume caller-assigned identifiers and the five-member
:class:`~aqrp.domain.enums.ExperimentStatus` vocabulary.

Module 022 does not implement that protocol, and the reasons are worth stating
where somebody looking for the implementation will find them.

**Identifiers here are derived, not assigned.** ``begin_run`` takes a record whose
``run_id`` the caller chose. Accepting one would mean storing a run under an
identifier that is not a digest of its content, which would break the single
property the archive rests on - that identical inputs produce identical
identifiers, on any machine, in any process.

**The status vocabulary is coarser than the lifecycle.** ``ExperimentStatus`` has
no ``INVALID`` and no ``PARTIAL``. A run refused for bad inputs and a run that
crashed would arrive at the same value, and a run that produced half its outputs
would have to be recorded as something it was not. Widening the enumeration would
mean editing a completed module's public vocabulary, which the platform's change
control does not permit without an ADR - and the right answer is not to widen it
but to leave it alone, because it is the *port's* vocabulary and the port is
narrower on purpose.

What this module does provide is a **projection**: any run recorded here can be
rendered *as* the port's envelope, for a consumer that speaks it. The projection
is lossy in exactly one direction and says so - :func:`to_experiment_status` maps
``INVALID`` to ``FAILED`` and ``PARTIAL`` to ``ABANDONED``, and neither maps to
``COMPLETED``. That is the property that matters: no state this module can record
becomes "it worked" on the way through the narrower type.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, cast

from aqrp.domain.enums import ExperimentStatus
from aqrp.experiments.enums import RunState
from aqrp.ports.experiments import ExperimentRecord, RunStatus

if TYPE_CHECKING:
    from aqrp.core.identifiers import ExperimentId, RunId
    from aqrp.experiments.run import RunRecord
    from aqrp.experiments.spec import ExperimentSpec

__all__ = ["STATUS_MAP", "as_port_record", "to_experiment_status", "to_run_status"]

#: How this module's seven lifecycle states are rendered in the platform's
#: five-member vocabulary. Written as data so the one property that matters can be
#: read off it: ``COMPLETED`` appears on exactly one row, and that row's key is
#: ``RunState.COMPLETED``.
STATUS_MAP: Final[dict[RunState, ExperimentStatus]] = {
    RunState.CREATED: ExperimentStatus.CREATED,
    RunState.RUNNING: ExperimentStatus.RUNNING,
    RunState.COMPLETED: ExperimentStatus.COMPLETED,
    RunState.FAILED: ExperimentStatus.FAILED,
    RunState.CANCELLED: ExperimentStatus.CANCELLED,
    RunState.INVALID: ExperimentStatus.FAILED,
    RunState.PARTIAL: ExperimentStatus.ABANDONED,
}


def to_experiment_status(state: RunState) -> ExperimentStatus:
    """Render a lifecycle state in the platform's vocabulary.

    Args:
        state: The lifecycle state.

    Returns:
        The nearest platform status. ``INVALID`` becomes ``FAILED`` and ``PARTIAL``
        becomes ``ABANDONED``; the precise state is preserved in the accompanying
        :class:`~aqrp.ports.experiments.RunStatus` detail, so the information is
        narrowed rather than lost.

    Example:
        >>> to_experiment_status(RunState.PARTIAL)
        <ExperimentStatus.ABANDONED: 'abandoned'>
        >>> to_experiment_status(RunState.INVALID) is ExperimentStatus.COMPLETED
        False
    """
    return STATUS_MAP[state]


def to_run_status(run: RunRecord) -> RunStatus:
    """Render a run's ending in the port's status type.

    Args:
        run: The run.

    Returns:
        The status, with the precise lifecycle state and the reason from the last
        transition in its detail - because the port requires an explanation for
        anything but ``completed``, and a narrowed status without one would be an
        unexplained failure in the archive.
    """
    last = run.lifecycle.history[-1] if run.lifecycle.history else None
    reason = last.reason if last is not None else ""
    detail = f"{run.state.value}: {reason}" if reason else run.state.value
    return RunStatus(
        state=to_experiment_status(run.state),
        detail="" if run.state.is_complete else detail,
    )


def as_port_record(spec: ExperimentSpec, run: RunRecord) -> ExperimentRecord:
    """Render a recorded run as the platform's flat reproducibility envelope.

    Args:
        spec: The specification the run executed.
        run: The run.

    Returns:
        The envelope, for a consumer that speaks
        :mod:`aqrp.ports.experiments`. ``started_at`` is taken from the run's first
        recorded transition when there is one - the port requires a timestamp,
        and inventing "now" for a run recorded last year would be worse than the
        constraint.

        A seed of ``0`` is used when the study declared none, because the port's
        field is not optional. That substitution is why the projection is one-way:
        reading this envelope back would not tell you whether the seed was declared,
        and :class:`~aqrp.experiments.reproducibility.RunManifest` is where that
        distinction lives.
    """
    started = (
        run.lifecycle.history[0].occurred_at
        if run.lifecycle.history
        else datetime(1970, 1, 1, tzinfo=UTC)
    )
    return ExperimentRecord(
        experiment_id=cast("ExperimentId", spec.experiment_id),
        run_id=cast("RunId", run.run_id),
        started_at=started,
        config_fingerprint=spec.experiment_version,
        seed=spec.seed if spec.seed is not None else 0,
        code_version=str(spec.code_version),
        dataset_fingerprint=spec.dataset_version or spec.dataset_id,
        parameters=dict(spec.parameters),
        metrics=dict(run.metrics),
        tags=run.tags,
    )
