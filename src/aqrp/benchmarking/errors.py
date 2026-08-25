"""Typed failures the benchmarking layer raises.

Five kinds, separated because the correct response to each differs.

**A benchmark record cannot be built.** :class:`BenchmarkSpecError`, raised at
construction: a workload with no name, a config whose repeat count is zero, a
measurement whose samples disagree with its status, metadata JSON cannot
represent.

**A measurement claims something it has not got.**
:class:`UnmeasuredValueError`. A measurement declaring itself measured while
carrying no samples, or declaring itself unavailable while carrying some. Its own
type because it is the failure this layer exists to prevent: a memory figure that
could not be read, displayed as ``0``, turns a missing probe into an excellent
result.

**A workload failed while being measured.** :class:`WorkloadFailedError`. The
callable raised. Its own type because the remedy is entirely different from the
others - the benchmark harness is fine and the thing being measured is not - and
because the run is still recorded, with the failure on it, rather than being
discarded. A benchmark suite that silently dropped its failures would report a
green board for a broken system.

**A baseline is missing or does not match.** :class:`BaselineError`. A comparison
asked for against a baseline the store does not hold, or one recorded under a
different specification or environment. Its own type because the temptation it
guards against is specific and strong: when a baseline is missing, the convenient
thing is to treat the current run as the baseline, and that turns a regression
check into a tautology.

**Something asked this layer to choose.** :class:`ForbiddenCapabilityError`.
Raised by :mod:`aqrp.benchmarking.guard` when a public name claims a capability
Module 029 must not have - tuning a threshold, generating a workload, picking the
fastest configuration.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "BaselineError",
    "BenchmarkError",
    "BenchmarkSpecError",
    "ForbiddenCapabilityError",
    "UnmeasuredValueError",
    "WorkloadFailedError",
]


class BenchmarkError(PlatformError):
    """Base class for every failure originating in the benchmarking layer."""


class BenchmarkSpecError(BenchmarkError):
    """A benchmark record cannot be built from what was supplied.

    A blank workload name, a repeat count of zero, a negative workload size, a
    comparison of two runs of different specifications, metadata containing
    something JSON cannot represent. Raised at construction so that a malformed
    record never reaches a digest.
    """


class UnmeasuredValueError(BenchmarkError):
    """A measurement and its status contradict each other.

    An unavailable measurement carrying samples, a measured one carrying none, or
    an absence with no reason. This is the failure the layer exists to prevent:
    on a benchmark board, a missing memory probe rendered as ``0 bytes`` looks
    like the best result on the page.
    """


class WorkloadFailedError(BenchmarkError):
    """The workload raised while it was being measured.

    Carries the workload name and the original exception as the cause. **The run
    is still recorded** - see
    :meth:`~aqrp.benchmarking.runner.BenchmarkRunner.run`, which by default
    captures the failure onto the run rather than propagating it, because a suite
    that dropped its failures would show a green board for a broken system.
    Raised only when a caller asks for strict behaviour.
    """


class BaselineError(BenchmarkError):
    """A baseline is absent, or does not match what it is being compared to.

    Three situations reach here and they share a remedy - record a baseline
    deliberately, or accept that there is nothing to compare against:

    * A comparison requested against a baseline the store does not hold.
    * A baseline recorded under a different specification.
    * A baseline recorded in a different environment than the run.

    **Nothing here invents one.** The convenient thing when a baseline is missing
    is to adopt the current run as the baseline, and a regression check against a
    baseline taken from the run being checked always passes.
    """


class ForbiddenCapabilityError(BenchmarkError):
    """A public name claims a capability Module 029 must not have.

    Tuning a threshold, generating or searching a workload, selecting the fastest
    configuration, ranking runs. An architecture violation rather than a
    programming mistake, which is why it has its own type and why the message
    names where the choice belongs.
    """
