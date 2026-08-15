"""Repositories for generated output.

Reports and charts. Both store a *path* rather than the artefact itself: a
rendered PDF or a PNG belongs on a filesystem or in object storage, and putting
megabytes of binary into rows makes every table scan slower and every backup
larger for no benefit. What the database holds is the index - what exists, for
which run, and where to find it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.database.query import Direction, Operator, Query
from aqrp.database.repository import Repository
from aqrp.database.schema import CHARTS_TABLE, REPORTS_TABLE

if TYPE_CHECKING:
    from pathlib import Path

    from aqrp.database.repository import Record

__all__ = ["ChartRepository", "ReportRepository"]


class ReportRepository(Repository):
    """Generated reports.

    Stores where a report lives and what produced it, not the report. See the
    module docstring.
    """

    table = REPORTS_TABLE
    identifier = "report_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "reports: an index of generated reports and where they live"

    def for_run(self, run_id: str) -> list[Record]:
        """Return the reports generated for a run.

        Args:
            run_id: The run.

        Returns:
            The reports, newest first.
        """
        query = Query.by("run_id", run_id).order_by("created_at", Direction.DESC)
        return self.select(query)

    def by_format(self, report_format: str, *, limit: int = 100) -> list[Record]:
        """Return reports in one format.

        Args:
            report_format: The format - html, pdf, markdown.
            limit: Maximum rows.

        Returns:
            The reports, newest first.
        """
        query = (
            Query.by("format", report_format)
            .order_by("created_at", Direction.DESC)
            .paginate(1, limit)
        )
        return self.select(query)

    def total_size(self) -> int:
        """Return the total recorded size of every report, in bytes.

        Returns:
            The total, or ``0`` when nothing has a recorded size. Used by the
            maintenance sweep to decide whether old output is worth pruning.
        """
        value = self._unit.fetch_value('SELECT SUM("size_bytes") FROM "reports"')
        return int(value or 0)

    def missing_files(self, root: Path) -> list[Record]:
        """Return reports whose file is no longer on disk.

        Args:
            root: Directory relative paths are resolved against.

        Returns:
            The orphaned records.

        The database and the filesystem drift: a directory gets cleaned, a
        volume is remounted, a run is deleted by hand. An index that points at
        files which are gone is worse than no index, because a report link that
        404s reads as a platform bug.
        """
        orphans: list[Record] = []
        for record in self.select(Query().where("path", Operator.IS_NOT_NULL)):
            path = root / str(record["path"])
            if not path.exists():
                orphans.append(record)
        return orphans


class ChartRepository(Repository):
    """Generated charts.

    A chart usually belongs to a report and always to a run, so it carries both
    identifiers. Either may be null: an exploratory chart produced outside a
    report is still worth indexing.
    """

    table = CHARTS_TABLE
    identifier = "chart_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "charts: an index of generated charts and where they live"

    def for_run(self, run_id: str) -> list[Record]:
        """Return the charts generated for a run.

        Args:
            run_id: The run.

        Returns:
            The charts, oldest first - the order they were produced, which is
            the order a report lays them out in.
        """
        return self.select(Query.by("run_id", run_id).order_by("created_at"))

    def for_report(self, report_id: str) -> list[Record]:
        """Return the charts belonging to a report.

        Args:
            report_id: The report.

        Returns:
            The charts, oldest first.
        """
        return self.select(Query.by("report_id", report_id).order_by("created_at"))

    def by_kind(self, kind: str, *, limit: int = 100) -> list[Record]:
        """Return charts of one kind.

        Args:
            kind: The chart kind - equity curve, drawdown, distribution.
            limit: Maximum rows.

        Returns:
            The charts, newest first.
        """
        query = Query.by("kind", kind).order_by("created_at", Direction.DESC).paginate(1, limit)
        return self.select(query)

    def orphaned(self) -> list[Record]:
        """Return charts that belong to no report and no run.

        Returns:
            The orphans, oldest first. These accumulate from abandoned
            exploratory work and are what the maintenance sweep prunes first,
            because nothing references them.
        """
        query = (
            Query()
            .where("report_id", Operator.IS_NULL)
            .where("run_id", Operator.IS_NULL)
            .order_by("created_at")
        )
        return self.select(query)
