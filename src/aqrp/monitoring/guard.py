"""The boundary, enforced by a machine rather than promised by a docstring.

Module 029's monitoring half observes; it never acts and never decides. Every
other file in this package is written to honour that. This one checks it, at two
moments.

**At observation time.** :func:`check_observation_is_not_invented` refuses a
metric whose reading and status disagree. It is called from
:class:`~aqrp.monitoring.metrics.MonitorMetric`'s constructor, so an unavailable
probe cannot acquire a zero anywhere in the package - which is the one failure
that would be invisible on a dashboard.

**At import time, on demand.** :func:`verify_no_action_surface` walks this
package's public names - every export, and every public member of every exported
class - and refuses any that claims a capability it must not have. It is what
makes the guarantee testable rather than aspirational: it fails if somebody adds
``restart_component`` or ``autoscale`` here in two years' time.

**Why this package has its own guard rather than sharing one.**
:mod:`aqrp.benchmarking` has a guard too, and the two are separate on purpose.
`monitoring` is in the **infrastructure** layer and `benchmarking` is in the
**application** layer, and the architecture forbids either from importing the
other. A shared guard would have to reach across that boundary at runtime -
through ``importlib``, invisibly to the static checker - which is exactly the
kind of quiet edge the contract exists to prevent. Two guards, each walking its
own package, is the honest arrangement.

**What is forbidden, and why each one.**

*Restarting, throttling, scaling, killing, draining, failing over.* An observer
that intervenes has stopped observing, and worse: the intervention is attributed
to nobody. Something has to act on a failure, and it must be a layer that can be
asked why it acted.

*Alerting, paging, notifying.* The same argument one step removed. Deciding that
a reading is worth waking somebody for is a threshold judgement, and a threshold
this package chose would apply to every deployment forever.

*Inferring a state from a metric.* Turning "latency was 4 seconds" into
"degraded" needs a line, and the line has to belong to whoever drew it.

*Averaging, smoothing, resampling, interpolating, forecasting, predicting.* Each
replaces observations with something that looks like observations. A smoothed
series and a real one are indistinguishable in a chart.

*Ranking, scoring, selecting a best or a winner.* The platform-wide prohibition,
which applies here too: a "healthiest worker" is a selection, and a "system
score" is a verdict.
"""

from __future__ import annotations

import importlib
import inspect
from typing import TYPE_CHECKING, Any, Final

from aqrp.monitoring.enums import HealthState, ObservationStatus
from aqrp.monitoring.errors import ForbiddenCapabilityError, UnobservedValueError

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = [
    "ACTION_LAYER",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "check_health_is_reported_not_computed",
    "check_observation_is_not_invented",
    "verify_no_action_surface",
]

#: Where acting on an observation belongs, named as a constant so that every
#: refusal can point somewhere rather than merely saying no.
ACTION_LAYER: Final[str] = "the operator, or a layer that can be asked why it acted"

#: Every capability this package refuses to have, as an operator sees them.
FORBIDDEN_CAPABILITIES: Final[tuple[str, ...]] = (
    "restarting, throttling, scaling, draining or killing anything",
    "alerting, paging or notifying on a threshold this layer chose",
    "inferring a health state from a metric",
    "averaging, smoothing, resampling or interpolating observations",
    "forecasting or predicting a future value",
    "ranking or scoring components, workers or results",
    "selecting a best, healthiest or winning anything",
    "reading the hostname, process id or environment into an identity",
    "polling the system under observation",
    "substituting zero for a reading that could not be taken",
)

#: Name fragments that claim a forbidden capability. Checked against this
#: package's own public surface by :func:`verify_no_action_surface`.
#:
#: Deliberately blunt, and chosen not to collide with the vocabulary this package
#: legitimately uses. ``worst_reported`` is a lookup over declared operational
#: states and is not matched; ``rank_workers`` would be. ``reset`` is a buffer
#: operation that returns what it dropped and is not matched; ``autoscale`` is.
FORBIDDEN_NAME_FRAGMENTS: Final[tuple[str, ...]] = (
    "alert_",
    "autoscale",
    "best_",
    "_best",
    "drain_",
    "escalate",
    "forecast",
    "healthiest",
    "infer_health",
    "infer_state",
    "interpolate",
    "kill_",
    "leaderboard",
    "notify",
    "page_on",
    "pick_best",
    "poll_",
    "predict",
    "rank_",
    "_rank_",
    "recommend",
    "remediate",
    "resample",
    "restart_",
    "scale_down",
    "scale_up",
    "score_",
    "_score",
    "select_best",
    "smooth",
    "throttle",
    "winner",
)


def check_observation_is_not_invented(
    *,
    status: ObservationStatus,
    value: float | None,
    text: str,
    reason: str,
    name: str,
) -> ObservationStatus:
    """Refuse an observation that disagrees with its own status.

    The machine-readable form of Module 029's rule that an unavailable
    measurement is never substituted with a value. Called from
    :class:`~aqrp.monitoring.metrics.MonitorMetric`'s constructor, so the
    sentence is enforced rather than asserted.

    Args:
        status: What the observation claims about itself.
        value: The reading, if any.
        text: The reading, for a ``STATE`` metric.
        reason: Why there is no reading.
        name: What the metric is called, for the error message.

    Returns:
        The status, unchanged, so a caller can use this inline.

    Raises:
        UnobservedValueError: If an absent observation carries a reading, a
            present one carries none, or an absence has no reason.

    Example:
        >>> check_observation_is_not_invented(
        ...     status=ObservationStatus.OBSERVED, value=1.0, text="", reason="", name="x"
        ... )
        <ObservationStatus.OBSERVED: 'observed'>
        >>> check_observation_is_not_invented(
        ...     status=ObservationStatus.UNAVAILABLE,
        ...     value=0.0,
        ...     text="",
        ...     reason="probe failed",
        ...     name="rss",
        ... )
        Traceback (most recent call last):
        ...
        aqrp.monitoring.errors.UnobservedValueError: a monitor metric carries a reading...
    """
    if not status.is_observed:
        if value is not None:
            message = "a monitor metric carries a reading its status says it has not"
            raise UnobservedValueError(
                message,
                context={
                    "name": name,
                    "status": status.value,
                    "value": value,
                    "forbidden": list(FORBIDDEN_CAPABILITIES),
                },
            )
        if text:
            message = "a monitor metric carries text its status says it has not"
            raise UnobservedValueError(
                message, context={"name": name, "status": status.value, "text": text}
            )
        if not reason.strip():
            message = "a monitor metric is absent and states no reason"
            raise UnobservedValueError(message, context={"name": name, "status": status.value})
    elif value is None and not text:
        message = "a monitor metric is declared observed and carries no reading"
        raise UnobservedValueError(message, context={"name": name, "status": status.value})
    return status


def check_health_is_reported_not_computed() -> tuple[str, ...]:
    """Refuse this package if the health vocabulary has grown a computed member.

    :class:`~aqrp.monitoring.enums.HealthState` has four members and every one is
    something a component can *say about itself*. The check guards against a
    member being added that only a threshold could produce - ``SLOW``,
    ``ANOMALOUS``, ``OVERLOADED`` - because such a member could not be reported,
    only inferred, and inferring it would mean this layer chose the line.

    Returns:
        The members inspected, sorted, so a caller can assert the check looked at
        something rather than passing vacuously.

    Raises:
        ForbiddenCapabilityError: If the vocabulary no longer has exactly four
            members, or has grown one whose name implies a computed judgement.

    Example:
        >>> check_health_is_reported_not_computed()
        ('degraded', 'failing', 'healthy', 'unknown')
    """
    expected = 4
    inferred = {"slow", "anomalous", "overloaded", "critical", "unhealthy", "stalled"}
    found = sorted(member.value for member in HealthState)
    if len(found) != expected:
        message = (
            "the health vocabulary no longer has four members; every state must be one "
            "a component can report about itself"
        )
        raise ForbiddenCapabilityError(
            message,
            context={
                "found": found,
                "expected_members": expected,
                "action_belongs_to": ACTION_LAYER,
            },
        )
    computed = sorted(set(found) & inferred)
    if computed:
        message = "a health state names a condition only a threshold could produce"
        raise ForbiddenCapabilityError(
            message,
            context={
                "members": computed,
                "action_belongs_to": ACTION_LAYER,
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )
    return tuple(found)


def verify_no_action_surface(names: Iterable[str] | None = None) -> tuple[str, ...]:
    """Refuse this package if it has grown a name that claims to act.

    Walks :mod:`aqrp.monitoring`'s public surface and checks every exported name -
    and every public member of every exported class - against
    :data:`FORBIDDEN_NAME_FRAGMENTS`.

    Args:
        names: The names to check. This package's ``__all__`` when omitted, which
            is what a caller wants; supplied explicitly by anything proving the
            check can fail.

    Returns:
        Every name inspected, sorted, so a caller can assert the check actually
        looked at something. A guard that silently inspected nothing would pass
        forever.

    Raises:
        ForbiddenCapabilityError: If any inspected name claims a forbidden
            capability.

    Example:
        >>> inspected = verify_no_action_surface()
        >>> len(inspected) > 50
        True
        >>> verify_no_action_surface(["restart_worker"])
        Traceback (most recent call last):
        ...
        aqrp.monitoring.errors.ForbiddenCapabilityError: this package exposes a name...
    """
    inspected: list[str] = []
    for name in sorted(_surface(names)):
        inspected.append(name)
        lowered = name.lower()
        for fragment in FORBIDDEN_NAME_FRAGMENTS:
            if fragment in lowered:
                message = (
                    "this package exposes a name that claims a capability Module 029 "
                    "does not have; observing a system is not running it"
                )
                raise ForbiddenCapabilityError(
                    message,
                    context={
                        "name": name,
                        "fragment": fragment,
                        "action_belongs_to": ACTION_LAYER,
                        "forbidden": list(FORBIDDEN_CAPABILITIES),
                    },
                )
    return tuple(inspected)


def _surface(names: Iterable[str] | None) -> set[str]:
    """Return every public name this package exposes, members included.

    Args:
        names: An explicit list, or ``None`` to read the package's own ``__all__``.

    Returns:
        The names. When reading the package, each exported class contributes its
        public members too, because a forbidden capability is at least as likely
        to arrive as ``MonitorAggregator.rank_workers`` as it is as a bare
        function.
    """
    if names is not None:
        return set(names)
    # Resolved through importlib rather than a static import. This is
    # self-inspection - the package reading its own public surface - and a static
    # `import aqrp.monitoring` here would make `guard` depend on the package
    # `__init__` that imports `guard`, which is a real cycle.
    package: Any = importlib.import_module("aqrp.monitoring")
    found: set[str] = set()
    for name in getattr(package, "__all__", ()):
        found.add(name)
        value = getattr(package, name, None)
        if inspect.isclass(value):
            found.update(
                f"{name}.{member}"
                for member, _ in inspect.getmembers(value)
                if not member.startswith("_")
            )
    return found
