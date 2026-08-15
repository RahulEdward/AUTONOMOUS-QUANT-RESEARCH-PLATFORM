"""Repositories for what was concluded about a run.

Optimisation jobs, validation results, Monte Carlo simulations, walk-forward
folds and metrics. Together they answer the only question that matters about a
backtest: is this result real, or is it the best of ten thousand random ones?

Each is stored as data rather than as a rendered report, because the platform
re-reads them: a validation result is an input to the next decision, not just
something a human looks at once.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.database.query import Direction, Operator, Query
from aqrp.database.records import utc_now
from aqrp.database.repository import Repository
from aqrp.database.schema import (
    METRICS_TABLE,
    MONTE_CARLO_RESULTS_TABLE,
    OPTIMIZATION_JOBS_TABLE,
    VALIDATION_RESULTS_TABLE,
    WALK_FORWARD_RESULTS_TABLE,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from aqrp.database.repository import Record

__all__ = [
    "MetricRepository",
    "MonteCarloResultRepository",
    "OptimizationJobRepository",
    "ValidationResultRepository",
    "WalkForwardResultRepository",
]


class OptimizationJobRepository(Repository):
    """Parameter searches and their progress.

    A job is long-running - hours or days - so its row is updated as it goes.
    That is what makes an interrupted sweep resumable: the trial count and best
    objective survive the process that was computing them.
    """

    table = OPTIMIZATION_JOBS_TABLE
    identifier = "job_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "optimization jobs: parameter searches, their progress and best result"

    def active(self) -> list[Record]:
        """Return jobs that started and have not finished.

        Returns:
            The jobs, oldest first.
        """
        query = (
            Query()
            .where("started_at", Operator.IS_NOT_NULL)
            .where("finished_at", Operator.IS_NULL)
            .order_by("started_at")
        )
        return self.select(query)

    def for_strategy(self, strategy_id: str, *, limit: int = 50) -> list[Record]:
        """Return jobs that searched one strategy's parameters.

        Args:
            strategy_id: The strategy.
            limit: Maximum rows.

        Returns:
            The jobs, newest first.
        """
        query = (
            Query.by("strategy_id", strategy_id)
            .order_by("created_at", Direction.DESC)
            .paginate(1, limit)
        )
        return self.select(query)

    def best(self, *, limit: int = 10) -> list[Record]:
        """Return the jobs with the best objective values.

        Args:
            limit: Maximum rows.

        Returns:
            The jobs, best first.

        Descending because the platform's convention is that objectives are
        maximised; a minimised objective is negated by the optimiser before it
        is recorded, so that this ordering is always correct.
        """
        query = (
            Query()
            .where("best_objective", Operator.IS_NOT_NULL)
            .order_by("best_objective", Direction.DESC)
            .paginate(1, limit)
        )
        return self.select(query)

    def record_progress(
        self, job_id: str, *, trials_completed: int, best_objective: float | None = None
    ) -> Record:
        """Update a running job's progress.

        Args:
            job_id: Which job.
            trials_completed: Trials finished so far.
            best_objective: The best objective seen, when it improved.

        Returns:
            The updated record.

        Raises:
            NotFoundError: If the job does not exist.
        """
        changes: dict[str, Any] = {"trials_completed": trials_completed}
        if best_objective is not None:
            changes["best_objective"] = best_objective
        return self.update(job_id, changes)

    def finish(self, job_id: str, *, status: str = "completed") -> Record:
        """Mark a job finished.

        Args:
            job_id: Which job.
            status: The terminal status.

        Returns:
            The updated record.

        Raises:
            NotFoundError: If the job does not exist.
        """
        return self.update(job_id, {"status": status, "finished_at": utc_now()})


class ValidationResultRepository(Repository):
    """Robustness checks and whether they passed.

    A run with no validation results is not a finding, it is a hypothesis. This
    table is what lets the platform refuse to promote one.
    """

    table = VALIDATION_RESULTS_TABLE
    identifier = "validation_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "validation results: robustness checks and their outcomes"

    def for_run(self, run_id: str) -> list[Record]:
        """Return every validation result for a run.

        Args:
            run_id: The run.

        Returns:
            The results, in method order so two runs' reports line up.
        """
        return self.select(Query.by("run_id", run_id).order_by("method"))

    def failures(self, run_id: str) -> list[Record]:
        """Return a run's failed validations.

        Args:
            run_id: The run.

        Returns:
            The failures, in method order.
        """
        query = Query.by("run_id", run_id).where("passed", value=False)
        return self.select(query.order_by("method"))

    def all_passed(self, run_id: str) -> bool:
        """Return whether every validation for a run passed.

        Args:
            run_id: The run.

        Returns:
            ``True`` only when at least one validation ran and none failed.
            A run with *no* validations returns ``False``: "nothing failed"
            and "nothing was checked" must not be the same answer, because
            treating them alike is how an unvalidated strategy gets promoted.
        """
        total = self.count(Query.by("run_id", run_id))
        if total == 0:
            return False
        return not self.failures(run_id)

    def by_method(self, method: str, *, limit: int = 100) -> list[Record]:
        """Return results produced by one validation method.

        Args:
            method: The method name.
            limit: Maximum rows.

        Returns:
            The results, newest first.
        """
        query = Query.by("method", method).order_by("created_at", Direction.DESC).paginate(1, limit)
        return self.select(query)


class MonteCarloResultRepository(Repository):
    """Monte Carlo simulation outcomes.

    The seed is stored with the result. Without it the simulation cannot be
    reproduced, and an unreproducible robustness estimate is an opinion.
    """

    table = MONTE_CARLO_RESULTS_TABLE
    identifier = "simulation_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "monte carlo results: simulated outcome distributions and their seeds"

    def for_run(self, run_id: str) -> list[Record]:
        """Return a run's simulations.

        Args:
            run_id: The run.

        Returns:
            The simulations, oldest first.
        """
        return self.select(Query.by("run_id", run_id).order_by("created_at"))

    def by_method(self, run_id: str, method: str) -> list[Record]:
        """Return a run's simulations produced by one method.

        Args:
            run_id: The run.
            method: The resampling method.

        Returns:
            The simulations, oldest first.
        """
        query = Query.by("run_id", run_id).where("method", value=method)
        return self.select(query.order_by("created_at"))


class WalkForwardResultRepository(Repository):
    """Walk-forward folds, one row per fold.

    ``(run_id, fold)`` is unique, so re-running a fold updates it rather than
    appending. Two rows for the same fold would make an out-of-sample average
    silently wrong, and averaging is the only thing this table exists for.
    """

    table = WALK_FORWARD_RESULTS_TABLE
    identifier = "walk_forward_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "walk-forward results: per-fold in-sample and out-of-sample outcomes"

    def for_run(self, run_id: str) -> list[Record]:
        """Return a run's folds in order.

        Args:
            run_id: The run.

        Returns:
            The folds, first to last.
        """
        return self.select(Query.by("run_id", run_id).order_by("fold"))

    def efficiency(self, run_id: str) -> float | None:
        """Return the walk-forward efficiency for a run.

        Args:
            run_id: The run.

        Returns:
            Mean out-of-sample objective divided by mean in-sample objective,
            or ``None`` when either is missing or the in-sample mean is zero.

        The single number that says whether an optimisation found signal or
        found noise. Below roughly 0.5 the strategy is overfitted; ``None``
        rather than a fabricated value when it cannot be computed, because a
        made-up efficiency would be acted on.
        """
        placeholder = self.dialect.placeholder
        row = self._unit.fetch_one(
            'SELECT AVG("in_sample_objective") AS in_sample, '
            'AVG("out_of_sample_objective") AS out_of_sample '
            f'FROM "walk_forward_results" WHERE "run_id" = {placeholder}',
            (run_id,),
        )
        if row is None:
            return None
        in_sample, out_of_sample = row["in_sample"], row["out_of_sample"]
        if in_sample in (None, 0) or out_of_sample is None:
            return None
        return float(out_of_sample) / float(in_sample)

    def record_fold(self, record: Mapping[str, Any]) -> Record:
        """Insert or replace one fold's result.

        Args:
            record: The fold record.

        Returns:
            The stored record. An upsert rather than an insert, so re-running a
            fold corrects it instead of duplicating it.
        """
        return self.upsert(record)


class MetricRepository(Repository):
    """Computed performance metrics.

    Long form - one row per ``(run, metric, scope)`` - rather than a wide table
    with a column per metric. New metrics are added constantly in research; a
    wide table would need a migration for each, and would be mostly null.

    The trade is that reading a run's metrics returns rows rather than a
    record, which :meth:`as_mapping` exists to smooth over.
    """

    table = METRICS_TABLE
    identifier = "metric_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "metrics: computed performance figures, one row per run/name/scope"

    def for_run(self, run_id: str) -> list[Record]:
        """Return a run's metrics.

        Args:
            run_id: The run.

        Returns:
            The metrics, alphabetically by name.
        """
        return self.select(Query.by("run_id", run_id).order_by("name"))

    def as_mapping(self, run_id: str, *, scope: str | None = None) -> dict[str, float | None]:
        """Return a run's metrics as a name-to-value mapping.

        Args:
            run_id: The run.
            scope: Restrict to one scope, such as ``out_of_sample``.

        Returns:
            Metric name to value - the shape a report wants, assembled here so
            that every report does not assemble it slightly differently.
        """
        query = Query.by("run_id", run_id)
        if scope is not None:
            query = query.where("scope", value=scope)
        return {
            str(record["name"]): record["value"] for record in self.select(query.order_by("name"))
        }

    def value(self, run_id: str, name: str, *, scope: str | None = None) -> float | None:
        """Return one metric's value.

        Args:
            run_id: The run.
            name: The metric name.
            scope: The scope, when the metric is scoped.

        Returns:
            The value, or ``None`` when the metric was not recorded.
        """
        query = Query.by("run_id", run_id).where("name", value=name)
        if scope is not None:
            query = query.where("scope", value=scope)
        rows = self.select(query.paginate(1, 1))
        return rows[0]["value"] if rows else None

    def compare(self, run_ids: list[str], name: str) -> dict[str, float | None]:
        """Return one metric across several runs.

        Args:
            run_ids: The runs to compare.
            name: The metric name.

        Returns:
            Run id to value, with runs that lack the metric absent rather than
            present as ``None`` - the caller can tell the difference between
            "not measured" and "measured as zero".
        """
        if not run_ids:
            return {}
        query = Query().where("run_id", Operator.IN, value=list(run_ids)).where("name", value=name)
        return {str(record["run_id"]): record["value"] for record in self.select(query)}

    def record_all(self, records: Iterable[Mapping[str, Any]]) -> int:
        """Insert or update many metrics.

        Args:
            records: The metric records.

        Returns:
            Rows written. An upsert, so recomputing a run's metrics corrects
            them rather than accumulating revisions that later disagree.
        """
        return self.upsert_all(records)

    def names(self, run_id: str) -> list[str]:
        """Return the metric names recorded for a run.

        Args:
            run_id: The run.

        Returns:
            The names in alphabetical order.
        """
        placeholder = self.dialect.placeholder
        rows = self._unit.fetch_all(
            f'SELECT DISTINCT "name" FROM "metrics" WHERE "run_id" = {placeholder} ORDER BY "name"',
            (run_id,),
        )
        return [row[0] for row in rows]
