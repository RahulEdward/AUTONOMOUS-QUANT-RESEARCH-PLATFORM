"""The boundary, enforced by a machine rather than promised by a docstring.

Module 029's benchmarking half measures declared workloads; it never generates
one, never tunes a threshold, and never picks a winner. Every other file in this
package is written to honour that. This one checks it, at three moments.

**At measurement time.** :func:`check_measurement_is_not_invented` refuses a
measurement whose samples and status disagree. It is called from
:class:`~aqrp.benchmarking.measurement.BenchmarkMeasurement`'s constructor, so a
probe that could not run cannot acquire a zero anywhere in the package - and on a
benchmark board, a missing memory figure rendered as ``0 bytes`` looks like the
best result on the page.

**At comparison time.** :func:`check_tolerance_is_declared` refuses a tolerance
that arrived from anywhere but a caller. It exists because the seventh guarantee
- *no automatic threshold tuning* - is the one a maintainer under pressure is
most likely to breach with the best of intentions: a suite that keeps failing on
a noisy machine is fixed in thirty seconds by widening the threshold from the
observed variance, and from then on the suite can never fail again.

**At import time, on demand.** :func:`verify_no_selection_surface` walks this
package's public names and refuses any that claims a capability it must not have.
It fails if somebody adds ``fastest_run`` or ``tune_thresholds`` here in two
years.

**Why this package has its own guard.** :mod:`aqrp.monitoring` has one too, and
they are separate deliberately: `monitoring` is in the **infrastructure** layer
and this package is in the **application** layer, and the architecture forbids
either from importing the other. One shared guard would have to reach across that
boundary through ``importlib``, invisibly to the static checker, which is exactly
the quiet edge the contract exists to prevent.

**What is forbidden, and why each one.**

*Generating, discovering, sweeping or searching workloads.* A suite that chose
what to measure would be searching a space nobody declared, and the results would
be about the search as much as the code.

*Tuning, adapting or learning a threshold.* See above. A tolerance derived from
observed variance widens every time the system gets slower.

*Ranking runs, selecting a fastest or a best.* The platform-wide prohibition. A
"fastest configuration" is a selection, and once a benchmark suite can make one,
somebody will optimise against it.

*Extrapolating, fitting a complexity class, predicting.* Two measurements support
a ratio. A curve through them is a claim about points nobody measured.

*Substituting a baseline.* Covered by
:class:`~aqrp.benchmarking.baseline.BaselineStore`'s contract, and listed here
because a regression check against a baseline taken from the run being checked
passes forever and silently.
"""

from __future__ import annotations

import importlib
import inspect
from typing import TYPE_CHECKING, Any, Final

from aqrp.benchmarking.enums import BenchmarkMetric, MeasurementStatus
from aqrp.benchmarking.errors import ForbiddenCapabilityError, UnmeasuredValueError

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

__all__ = [
    "CHOICE_LAYER",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "check_measurement_is_not_invented",
    "check_metrics_declare_their_environment_sensitivity",
    "check_tolerance_is_declared",
    "verify_no_selection_surface",
]

#: Where a choice about what to measure, or what counts as acceptable, belongs.
CHOICE_LAYER: Final[str] = "the caller, who declares the workload and the tolerance"

#: Every capability this package refuses to have, as an operator sees them.
FORBIDDEN_CAPABILITIES: Final[tuple[str, ...]] = (
    "generating, discovering or sweeping workloads",
    "searching a parameter space",
    "tuning, adapting or learning a tolerance",
    "ranking runs, configurations or results",
    "selecting a fastest, best or winning anything",
    "fitting a complexity class or extrapolating to an unmeasured size",
    "substituting a missing baseline with the run being checked",
    "presenting a single number as an exact measurement",
    "generating a trading strategy or parameter set",
    "optimising anything",
)

#: Name fragments that claim a forbidden capability. Checked against this
#: package's own public surface by :func:`verify_no_selection_surface`.
#:
#: Deliberately blunt, and chosen not to collide with the vocabulary this package
#: legitimately uses. ``scaling_ratio`` is a two-point ratio and is not matched;
#: ``fit_curve`` would be. ``BenchmarkComparator.compare`` compares two things and
#: is not matched; ``compare_all_and_rank`` would be.
FORBIDDEN_NAME_FRAGMENTS: Final[tuple[str, ...]] = (
    "autotune",
    "auto_tune",
    "best_",
    "_best",
    "discover_",
    "extrapolate",
    "fastest",
    "fit_curve",
    "generate_workload",
    "grid_search",
    "leaderboard",
    "optimise",
    "optimize",
    "pick_best",
    "predict",
    "rank_",
    "_rank",
    "recommend",
    "search_",
    "select_best",
    "slowest",
    "sweep",
    "top_n",
    "tune_",
    "winner",
)


def check_measurement_is_not_invented(
    *,
    status: MeasurementStatus,
    samples: Sequence[float],
    reason: str,
    metric: str,
) -> MeasurementStatus:
    """Refuse a measurement that disagrees with its own status.

    The machine-readable form of Module 029's rule that a missing measurement is
    never silently substituted. Called from
    :class:`~aqrp.benchmarking.measurement.BenchmarkMeasurement`'s constructor.

    Args:
        status: What the measurement claims about itself.
        samples: The readings taken, if any.
        reason: Why there are none.
        metric: What was being measured, for the error message.

    Returns:
        The status, unchanged, so a caller can use this inline.

    Raises:
        UnmeasuredValueError: If an absent measurement carries samples, a
            measured one carries none, or an absence has no reason.

    Example:
        >>> check_measurement_is_not_invented(
        ...     status=MeasurementStatus.MEASURED, samples=[1.0], reason="", metric="x"
        ... )
        <MeasurementStatus.MEASURED: 'measured'>
        >>> check_measurement_is_not_invented(
        ...     status=MeasurementStatus.UNAVAILABLE,
        ...     samples=[0.0],
        ...     reason="no counter",
        ...     metric="rss",
        ... )
        Traceback (most recent call last):
        ...
        aqrp.benchmarking.errors.UnmeasuredValueError: a benchmark measurement carries...
    """
    if not status.is_measured:
        if samples:
            message = "a benchmark measurement carries samples its status says it has not"
            raise UnmeasuredValueError(
                message,
                context={
                    "metric": metric,
                    "status": status.value,
                    "sample_count": len(samples),
                    "forbidden": list(FORBIDDEN_CAPABILITIES),
                },
            )
        if not reason.strip():
            message = "a benchmark measurement is absent and states no reason"
            raise UnmeasuredValueError(message, context={"metric": metric, "status": status.value})
    elif not samples:
        message = "a benchmark measurement is declared measured and carries no samples"
        raise UnmeasuredValueError(message, context={"metric": metric, "status": status.value})
    return status


def check_tolerance_is_declared(*, tolerance: float, source: str) -> float:
    """Refuse a tolerance that did not come from a caller.

    The machine-readable form of the seventh guarantee - *no automatic threshold
    tuning*. A caller passes the tolerance and says where it came from; anything
    describing itself as derived, observed, adaptive or learned is refused.

    It is a small check and it guards a large temptation. A suite that keeps
    failing on a noisy machine is "fixed" in thirty seconds by computing the
    threshold from the observed spread, and from that moment the suite cannot
    fail: every slowdown widens the tolerance that would have caught the next
    one.

    Args:
        tolerance: The relative tolerance.
        source: Where it came from - ``"declared"``, ``"config"``, ``"caller"``,
            or a description a caller writes.

    Returns:
        The tolerance, unchanged.

    Raises:
        ForbiddenCapabilityError: If the tolerance is negative, or the source
            describes it as derived from the measurements.

    Example:
        >>> check_tolerance_is_declared(tolerance=0.05, source="declared in ci.yaml")
        0.05
        >>> check_tolerance_is_declared(tolerance=0.05, source="tuned from observed variance")
        Traceback (most recent call last):
        ...
        aqrp.benchmarking.errors.ForbiddenCapabilityError: a benchmark tolerance must be...
    """
    if tolerance < 0:
        message = "a benchmark tolerance must not be negative"
        raise ForbiddenCapabilityError(message, context={"tolerance": tolerance, "source": source})
    derived = ("tuned", "learned", "adaptive", "derived", "observed", "auto")
    lowered = source.lower()
    for word in derived:
        if word in lowered:
            message = (
                "a benchmark tolerance must be declared by a caller, not derived from "
                "the measurements it is meant to judge"
            )
            raise ForbiddenCapabilityError(
                message,
                context={
                    "source": source,
                    "matched": word,
                    "choice_belongs_to": CHOICE_LAYER,
                    "forbidden": list(FORBIDDEN_CAPABILITIES),
                },
            )
    return tolerance


def check_metrics_declare_their_environment_sensitivity() -> tuple[str, ...]:
    """Refuse this package if any metric has stopped declaring how it behaves.

    Module 029's fourth guarantee is that *machine-dependent measurements are
    explicitly marked as environment-dependent*. Every
    :class:`~aqrp.benchmarking.enums.BenchmarkMetric` answers
    ``is_environment_dependent`` and ``regression_direction``, and the comparator
    relies on both: the first to refuse a silent cross-machine comparison, the
    second to know which way is worse.

    A metric added without either would compare cleanly across two machines and
    report the faster box as a code improvement.

    Returns:
        Every metric inspected, sorted, so a caller can assert the check looked at
        something rather than passing vacuously.

    Raises:
        ForbiddenCapabilityError: If any metric fails to answer either question.

    Example:
        >>> len(check_metrics_declare_their_environment_sensitivity())
        13
    """
    inspected: list[str] = []
    for metric in BenchmarkMetric:
        inspected.append(metric.value)
        for question in ("is_environment_dependent", "regression_direction", "unit"):
            if getattr(metric, question, None) is None:
                message = "a benchmark metric does not declare how it behaves"
                raise ForbiddenCapabilityError(
                    message,
                    context={
                        "metric": metric.value,
                        "missing": question,
                        "choice_belongs_to": CHOICE_LAYER,
                    },
                )
    return tuple(sorted(inspected))


def verify_no_selection_surface(names: Iterable[str] | None = None) -> tuple[str, ...]:
    """Refuse this package if it has grown a name that claims to choose.

    Walks :mod:`aqrp.benchmarking`'s public surface and checks every exported
    name - and every public member of every exported class - against
    :data:`FORBIDDEN_NAME_FRAGMENTS`.

    Args:
        names: The names to check. This package's ``__all__`` when omitted;
            supplied explicitly by anything proving the check can fail.

    Returns:
        Every name inspected, sorted, so a caller can assert the check actually
        looked at something. A guard that silently inspected nothing would pass
        forever.

    Raises:
        ForbiddenCapabilityError: If any inspected name claims a forbidden
            capability.

    Example:
        >>> inspected = verify_no_selection_surface()
        >>> len(inspected) > 50
        True
        >>> verify_no_selection_surface(["fastest_run"])
        Traceback (most recent call last):
        ...
        aqrp.benchmarking.errors.ForbiddenCapabilityError: this package exposes a name...
    """
    inspected: list[str] = []
    for name in sorted(_surface(names)):
        inspected.append(name)
        lowered = name.lower()
        for fragment in FORBIDDEN_NAME_FRAGMENTS:
            if fragment in lowered:
                message = (
                    "this package exposes a name that claims a capability Module 029 "
                    "does not have; measuring a thing is not choosing it"
                )
                raise ForbiddenCapabilityError(
                    message,
                    context={
                        "name": name,
                        "fragment": fragment,
                        "choice_belongs_to": CHOICE_LAYER,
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
        to arrive as ``BenchmarkComparator.rank_runs`` as it is as a bare
        function.
    """
    if names is not None:
        return set(names)
    # Resolved through importlib rather than a static import. This is
    # self-inspection - the package reading its own public surface - and a static
    # `import aqrp.benchmarking` here would make `guard` depend on the package
    # `__init__` that imports `guard`, which is a real cycle.
    package: Any = importlib.import_module("aqrp.benchmarking")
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
