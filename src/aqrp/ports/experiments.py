"""Experiment-recording boundary.

Everything the platform learns is a recorded experiment. This protocol is how
the research layers write that record without knowing where it lands, and it
encodes the platform's central discipline: **a result that is not recorded with
enough information to reproduce it does not count**.

The record therefore carries, at minimum, the configuration fingerprint, the
root seed, the code version and the dataset fingerprint. An implementation is
free to store more; it may not store less.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from datetime import datetime

    from aqrp.core.identifiers import ExperimentId, RunId
    from aqrp.domain.enums import ExperimentStatus

__all__ = ["ExperimentRecord", "ExperimentStore", "RunStatus"]


@dataclass(frozen=True, slots=True)
class RunStatus:
    """Terminal state of a run, with the reason it reached it.

    Attributes:
        state: The terminal status. Typed as
            :class:`~aqrp.domain.enums.ExperimentStatus` since Module 002, which
            removed a duplicated vocabulary. ``ExperimentStatus`` is a
            :class:`enum.StrEnum`, so a caller passing the plain string
            ``"completed"`` still works and still compares equal.
        detail: Human-readable explanation, required for anything but
            ``completed`` - an unexplained failure in a research archive is
            indistinguishable from a lost result.
    """

    state: ExperimentStatus
    detail: str = ""


@dataclass(frozen=True, slots=True)
class ExperimentRecord:
    """The reproducibility envelope stored with every result.

    Attributes:
        experiment_id: The research question this run belongs to.
        run_id: This specific execution.
        started_at: When the run began, in UTC.
        config_fingerprint: Digest of the reproducibility-relevant
            configuration.
        seed: The run's root seed.
        code_version: Platform version, plus a source revision when available.
        dataset_fingerprint: Digest of the input data.
        parameters: The study's own parameters.
        metrics: Headline results, kept flat so they can be tabulated across
            runs without knowing each study's shape.
        tags: Free-form labels for retrieval.
    """

    experiment_id: ExperimentId
    run_id: RunId
    started_at: datetime
    config_fingerprint: str
    seed: int
    code_version: str
    dataset_fingerprint: str = ""
    parameters: Mapping[str, Any] = field(default_factory=dict)
    metrics: Mapping[str, float] = field(default_factory=dict)
    tags: tuple[str, ...] = ()


@runtime_checkable
class ExperimentStore(Protocol):
    """Durable record of experiments and their runs."""

    def begin_run(self, record: ExperimentRecord) -> None:
        """Record the start of a run.

        Called *before* any work happens, so that a run which crashes without
        completing still leaves evidence that it was attempted - the absence of
        which is how silent survivorship bias enters a research archive.

        Args:
            record: The reproducibility envelope.

        Raises:
            DuplicateRegistrationError: If the run identifier already exists.
        """
        ...

    def complete_run(
        self,
        run_id: RunId,
        status: RunStatus,
        metrics: Mapping[str, float],
        finished_at: datetime,
    ) -> None:
        """Record the end of a run.

        Args:
            run_id: The run being closed.
            status: Terminal state and explanation.
            metrics: Final headline results.
            finished_at: Completion time, in UTC.

        Raises:
            NotFoundError: If the run was never begun.
        """
        ...

    def get_run(self, run_id: RunId) -> ExperimentRecord:
        """Retrieve a run's record.

        Args:
            run_id: The run to retrieve.

        Returns:
            The stored record.

        Raises:
            NotFoundError: If the run is unknown.
        """
        ...

    def iter_runs(self, experiment_id: ExperimentId | None = None) -> Iterator[ExperimentRecord]:
        """Enumerate stored runs.

        Args:
            experiment_id: Restrict to one experiment; ``None`` enumerates all.

        Yields:
            Records ordered by start time, oldest first.
        """
        ...
