"""Which benchmark this is, derived from what was declared rather than what happened.

Module 029's contract asks for two things that pull in opposite directions:
*benchmark identities are content-derived*, and *the same workload and
configuration produce the same benchmark identity*. Reconciling them takes one
distinction, and it is the design of this module.

**A specification is what you declared; a run is what happened.**

``BenchmarkSpecId`` covers the workload, the configuration, the metrics requested
and the declared workload size - and nothing else. Two people benchmarking the
same thing the same way on opposite sides of the world derive the same ``bs-``,
which is what makes "is this the benchmark we ran last quarter?" answerable, and
what lets a baseline store be keyed on something meaningful.

``BenchmarkRunId`` covers the specification, the **measurements it produced**,
and the caller-declared environment. So two runs of one specification on two
machines are two runs, as they must be - and the thing that distinguishes them is
their measured content plus a label the caller chose, never a hostname this
package went and read.

**The environment is declared, never detected.** ``"ci-linux-x64"``,
``"dev-laptop"``, ``"bench-rig-2"`` - a string a caller picks and can reproduce.
Nothing here calls :func:`socket.gethostname`, reads ``platform.machine()``, or
looks at an environment variable, because the moment it did, a benchmark record
would stop being reproducible off the machine that made it.

**Nine registers.** ``bs-`` specification, ``bw-`` workload, ``bg-``
configuration, ``bm-`` measurement, ``br-`` run, ``bo-`` result, ``bl-``
baseline, ``bc-`` comparison, ``bp-`` report.

**No clock in any of them.** Every run carries a ``started_at`` because a reader
wants to know when it happened, and no digest reads it. Re-running an unchanged
benchmark that produces identical measurements produces the identical ``br-``,
which is the strongest reproducibility statement this module can make and the one
its whole design is arranged to permit.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.benchmarking.errors import BenchmarkSpecError
from aqrp.core.errors import SerializationError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "BASELINE_ID_PREFIX",
    "BENCHMARKING_ENGINE_VERSION",
    "COMPARISON_ID_PREFIX",
    "CONFIG_ID_PREFIX",
    "MEASUREMENT_ID_PREFIX",
    "REPORT_ID_PREFIX",
    "RESULT_ID_PREFIX",
    "RUN_ID_PREFIX",
    "SPEC_ID_PREFIX",
    "WORKLOAD_ID_PREFIX",
    "baseline_identity",
    "canonical_payload",
    "comparison_identity",
    "config_identity",
    "content_digest",
    "measurement_identity",
    "report_identity",
    "result_identity",
    "run_identity",
    "spec_identity",
    "workload_identity",
]

#: The benchmarking layer's own version. Bumped when a change here could alter
#: the identifier an unchanged specification derives.
BENCHMARKING_ENGINE_VERSION: Final[str] = "1.0.0"

#: Prefix on every specification identifier.
SPEC_ID_PREFIX: Final[str] = "bs-"

#: Prefix on every workload identifier.
WORKLOAD_ID_PREFIX: Final[str] = "bw-"

#: Prefix on every configuration identifier.
CONFIG_ID_PREFIX: Final[str] = "bg-"

#: Prefix on every measurement identifier.
MEASUREMENT_ID_PREFIX: Final[str] = "bm-"

#: Prefix on every run identifier.
RUN_ID_PREFIX: Final[str] = "br-"

#: Prefix on every result identifier.
RESULT_ID_PREFIX: Final[str] = "bo-"

#: Prefix on every baseline identifier.
BASELINE_ID_PREFIX: Final[str] = "bl-"

#: Prefix on every comparison identifier.
COMPARISON_ID_PREFIX: Final[str] = "bc-"

#: Prefix on every benchmark-report identifier.
REPORT_ID_PREFIX: Final[str] = "bp-"


def canonical_payload(value: Any, *, field: str = "payload") -> Any:
    """Return a value proven to be canonically serialisable.

    Every payload this package fingerprints passes through here first. The check
    is a real serialisation rather than a type inspection, because the failure it
    prevents is subtle: an object JSON cannot represent would otherwise be
    rendered by its ``repr``, which frequently embeds a memory address, which
    would make the identifier depend on where the object happened to live in RAM.
    That benchmark would look perfectly normal and would never reproduce - which
    is the one property a benchmark exists to have.

    Args:
        value: The candidate payload.
        field: Name used in the error message.

    Returns:
        The value, unchanged. Nothing is coerced.

    Raises:
        BenchmarkSpecError: If the value cannot be canonically serialised.

    Example:
        >>> canonical_payload({"rows": 1000})
        {'rows': 1000}
    """
    try:
        canonical_json(value)
    except (SerializationError, TypeError, ValueError) as error:
        message = "a benchmark field must be canonically serialisable data"
        raise BenchmarkSpecError(
            message, context={"field": field, "found": type(value).__name__}
        ) from error
    return value


def content_digest(payload: Any, *, field: str = "content") -> str:
    """Return the digest of a canonical payload.

    Args:
        payload: The value to fingerprint.
        field: Name used in the error message.

    Returns:
        The digest, unprefixed.

    Raises:
        BenchmarkSpecError: If the payload cannot be canonically serialised.

    Example:
        >>> content_digest([1.0, 2.0]) == content_digest([1.0, 2.0])
        True
    """
    return hash_value(canonical_payload(payload, field=field))


def _digest(prefix: str, payload: Mapping[str, Any]) -> str:
    """Return a prefixed digest over a payload, engine version included.

    Args:
        prefix: The register's prefix.
        payload: The identity-bearing mapping.

    Returns:
        The identifier.
    """
    return f"{prefix}{hash_value({'engine': BENCHMARKING_ENGINE_VERSION, **payload})}"


def workload_identity(*, name: str, version: str, parameter_digest: str) -> str:
    """Return the identifier of one declared workload.

    Args:
        name: What the workload is called.
        version: The caller's version for it, bumped when what it does changes.
            **Declared, not detected**: this package cannot see the callable's
            source, so a workload whose body changed without its version moving
            keeps its identifier, and the limitation is recorded rather than
            worked around.
        parameter_digest: A digest of the declared parameters.

    Returns:
        The identifier under the ``bw-`` prefix.

    Example:
        >>> workload_identity(name="replay", version="1", parameter_digest="d").startswith("bw-")
        True
    """
    return _digest(
        WORKLOAD_ID_PREFIX,
        {"name": name, "version": version, "parameters": parameter_digest},
    )


def config_identity(
    *,
    repeats: int,
    warmups: int,
    collect_memory: bool,
    collect_cpu: bool,
    option_digest: str = "",
) -> str:
    """Return the identifier of one benchmark configuration.

    Args:
        repeats: How many measured repetitions.
        warmups: How many unmeasured repetitions first.
        collect_memory: Whether allocation tracing was requested.
        collect_cpu: Whether processor time was requested.
        option_digest: A digest of any further declared options.

    Returns:
        The identifier under the ``bg-`` prefix. The warm-up count is inside it
        because a benchmark run cold and one run warm are different benchmarks,
        and treating them as one is how a cache effect gets mistaken for a
        speed-up.

    Example:
        >>> config_identity(repeats=5, warmups=1, collect_memory=True, collect_cpu=True).startswith(
        ...     "bg-"
        ... )
        True
    """
    return _digest(
        CONFIG_ID_PREFIX,
        {
            "repeats": repeats,
            "warmups": warmups,
            "memory": collect_memory,
            "cpu": collect_cpu,
            "options": option_digest,
        },
    )


def spec_identity(
    *,
    workload_id: str,
    config_id: str,
    metrics: Sequence[str],
    workload_size: int | None,
    label: str = "",
) -> str:
    """Return the identifier of one benchmark specification.

    Args:
        workload_id: The ``bw-`` workload.
        config_id: The ``bg-`` configuration.
        metrics: The metrics requested, as values. **Sorted** into the digest,
            unlike every other sequence in this package: the set of metrics
            requested is a set, and asking for time-then-memory is the same
            benchmark as asking for memory-then-time.
        workload_size: The declared size, or ``None`` when none was declared.
        label: A caller's name for this specification.

    Returns:
        The identifier under the ``bs-`` prefix.

        **This is the identity that satisfies the contract's second guarantee.**
        It covers what was declared and nothing that was observed, so the same
        workload and configuration produce the same ``bs-`` on any machine, in
        any year.

    Example:
        >>> spec_identity(
        ...     workload_id="bw-1",
        ...     config_id="bg-1",
        ...     metrics=["elapsed_seconds"],
        ...     workload_size=1000,
        ... ).startswith("bs-")
        True
    """
    return _digest(
        SPEC_ID_PREFIX,
        {
            "workload": workload_id,
            "config": config_id,
            "metrics": sorted(metrics),
            "size": workload_size,
            "label": label,
        },
    )


def measurement_identity(*, metric: str, status: str, samples_digest: str, unit: str) -> str:
    """Return the identifier of one measured metric.

    Args:
        metric: The member of
            :class:`~aqrp.benchmarking.enums.BenchmarkMetric`, as a value.
        status: The member of
            :class:`~aqrp.benchmarking.enums.MeasurementStatus`, as a value.
        samples_digest: A digest of the samples, in the order taken.
        unit: The unit, as a value.

    Returns:
        The identifier under the ``bm-`` prefix. The samples are fingerprinted
        rather than embedded, and **in order**: repetition order is part of what
        was measured, because the first repetition is the cold one.

    Example:
        >>> measurement_identity(
        ...     metric="elapsed_seconds",
        ...     status="measured",
        ...     samples_digest="d",
        ...     unit="seconds",
        ... ).startswith("bm-")
        True
    """
    return _digest(
        MEASUREMENT_ID_PREFIX,
        {"metric": metric, "status": status, "samples": samples_digest, "unit": unit},
    )


def run_identity(
    *, spec_id: str, environment: str, measurement_ids: Sequence[str], reproducibility: str
) -> str:
    """Return the identifier of one benchmark run.

    Args:
        spec_id: The ``bs-`` specification that was run.
        environment: The **caller-declared** environment label. Never detected.
        measurement_ids: The ``bm-`` measurements produced, in order.
        reproducibility: The member of
            :class:`~aqrp.benchmarking.enums.ReproducibilityStatus`, as a value.

    Returns:
        The identifier under the ``br-`` prefix.

        Content-derived, and therefore machine-*distinguishing* without being
        machine-*dependent*: two runs differ because their measurements differ,
        not because this package looked up where it was running. Re-running an
        unchanged benchmark that produces identical measurements produces an
        identical ``br-``.

    Example:
        >>> run_identity(
        ...     spec_id="bs-1",
        ...     environment="ci",
        ...     measurement_ids=["bm-1"],
        ...     reproducibility="not_checked",
        ... ).startswith("br-")
        True
    """
    return _digest(
        RUN_ID_PREFIX,
        {
            "spec": spec_id,
            "environment": environment,
            "measurements": list(measurement_ids),
            "reproducibility": reproducibility,
        },
    )


def result_identity(*, run_ids: Sequence[str], label: str) -> str:
    """Return the identifier of one collected result.

    Args:
        run_ids: The ``br-`` runs it holds, **in the order they were run**.
        label: What the result is called.

    Returns:
        The identifier under the ``bo-`` prefix.

    Example:
        >>> result_identity(run_ids=["br-1"], label="nightly").startswith("bo-")
        True
    """
    return _digest(RESULT_ID_PREFIX, {"runs": list(run_ids), "label": label})


def baseline_identity(
    *, spec_id: str, environment: str, revision: str, measurement_ids: Sequence[str]
) -> str:
    """Return the identifier of one recorded baseline.

    Args:
        spec_id: The ``bs-`` specification the baseline is for.
        environment: The caller-declared environment it was recorded in.
        revision: The caller-declared code revision - a commit, a tag, a build
            number. **Declared**: nothing here shells out to ``git``.
        measurement_ids: The ``bm-`` measurements it holds, in order.

    Returns:
        The identifier under the ``bl-`` prefix. The specification, the
        environment and the revision are all inside it, which is what makes
        "same benchmark, same machine class, different commit" a distinct
        baseline rather than an overwrite.

    Example:
        >>> baseline_identity(
        ...     spec_id="bs-1",
        ...     environment="ci",
        ...     revision="abc123",
        ...     measurement_ids=["bm-1"],
        ... ).startswith("bl-")
        True
    """
    return _digest(
        BASELINE_ID_PREFIX,
        {
            "spec": spec_id,
            "environment": environment,
            "revision": revision,
            "measurements": list(measurement_ids),
        },
    )


def comparison_identity(*, baseline_id: str, run_id: str, tolerance_digest: str) -> str:
    """Return the identifier of one comparison.

    Args:
        baseline_id: The ``bl-`` baseline compared against.
        run_id: The ``br-`` run compared.
        tolerance_digest: A digest of the declared tolerances.

    Returns:
        The identifier under the ``bc-`` prefix. The tolerances are inside it
        because the same two runs compared under different tolerances are two
        different comparisons, and one of them may say "regressed" while the
        other says "within tolerance".

    Example:
        >>> comparison_identity(baseline_id="bl-1", run_id="br-1", tolerance_digest="d").startswith(
        ...     "bc-"
        ... )
        True
    """
    return _digest(
        COMPARISON_ID_PREFIX,
        {"baseline": baseline_id, "run": run_id, "tolerances": tolerance_digest},
    )


def report_identity(*, title: str, run_ids: Sequence[str], comparison_ids: Sequence[str]) -> str:
    """Return the identifier of one benchmark report.

    Args:
        title: What the report is called.
        run_ids: The ``br-`` runs it presents, in order.
        comparison_ids: The ``bc-`` comparisons it presents, in order.

    Returns:
        The identifier under the ``bp-`` prefix.

    Example:
        >>> report_identity(title="Nightly", run_ids=["br-1"], comparison_ids=[]).startswith("bp-")
        True
    """
    return _digest(
        REPORT_ID_PREFIX,
        {"title": title, "runs": list(run_ids), "comparisons": list(comparison_ids)},
    )
