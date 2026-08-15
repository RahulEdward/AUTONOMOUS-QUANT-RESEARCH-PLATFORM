"""Repositories for the things a run is configured *with*.

Strategies and indicators are definitions, not results: they exist before a run
and outlive it. Both are versioned, because a strategy whose parameters changed
is not the same strategy, and a result attributed to the wrong version is worse
than no result at all.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.database.query import Direction, Query
from aqrp.database.repository import Repository
from aqrp.database.schema import INDICATORS_TABLE, STRATEGIES_TABLE

if TYPE_CHECKING:
    from aqrp.database.repository import Record

__all__ = ["IndicatorRepository", "StrategyRepository"]


class StrategyRepository(Repository):
    """Registered strategies and their versions.

    ``(name, version)`` is unique. That constraint is the reason results can be
    trusted across time: a strategy edited in place would silently reattribute
    last month's results to this month's logic, and no query could detect it.
    """

    table = STRATEGIES_TABLE
    identifier = "strategy_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "strategies: versioned strategy definitions and their parameters"

    def by_name(self, name: str) -> list[Record]:
        """Return every version of a named strategy.

        Args:
            name: The strategy name.

        Returns:
            The versions, oldest first.
        """
        return self.select(Query.by("name", name).order_by("created_at"))

    def latest_version(self, name: str) -> Record | None:
        """Return the most recently registered version of a strategy.

        Args:
            name: The strategy name.

        Returns:
            The record, or ``None`` when the strategy is unknown.

        "Most recent" is by registration time rather than by parsing the
        version string: version strings are not reliably ordered, and guessing
        an ordering from them would be wrong exactly when it mattered.
        """
        query = (
            Query.by("name", name)
            .order_by("created_at", Direction.DESC)
            # Tiebreak on the monotonic surrogate key: two versions registered
            # in one batch share a timestamp, and "latest" must still be
            # deterministic.
            .order_by("id", Direction.DESC)
            .paginate(1, 1)
        )
        rows = self.select(query)
        return rows[0] if rows else None

    def enabled(self) -> list[Record]:
        """Return the strategies currently enabled.

        Returns:
            The records, alphabetically by name.
        """
        return self.select(Query.by("enabled", value=True).order_by("name"))

    def by_family(self, family: str) -> list[Record]:
        """Return every strategy in one family.

        Args:
            family: The family name - momentum, mean reversion, and so on.

        Returns:
            The records, alphabetically by name.
        """
        return self.select(Query.by("family", family).order_by("name"))

    def set_enabled(self, strategy_id: str, *, enabled: bool) -> Record:
        """Enable or disable a strategy.

        Args:
            strategy_id: Which strategy.
            enabled: The new state.

        Returns:
            The updated record.

        Raises:
            NotFoundError: If the strategy does not exist.
        """
        return self.update(strategy_id, {"enabled": enabled})


class IndicatorRepository(Repository):
    """Registered indicators and their parameters.

    Versioned for the same reason strategies are: a cached feature computed by
    version 1 of an indicator must not be served to a run using version 2, and
    the parameter fingerprint is what makes that check possible.
    """

    table = INDICATORS_TABLE
    identifier = "indicator_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "indicators: versioned indicator definitions and their parameters"

    def by_name(self, name: str) -> list[Record]:
        """Return every version of a named indicator.

        Args:
            name: The indicator name.

        Returns:
            The versions, oldest first.
        """
        return self.select(Query.by("name", name).order_by("created_at"))

    def by_category(self, category: str) -> list[Record]:
        """Return every indicator in a category.

        Args:
            category: The category - trend, volatility, volume, and so on.

        Returns:
            The records, alphabetically by name.
        """
        return self.select(Query.by("category", category).order_by("name"))

    def categories(self) -> list[str]:
        """Return every distinct category.

        Returns:
            The categories in alphabetical order, excluding indicators that
            declare none.
        """
        rows = self._unit.fetch_all(
            'SELECT DISTINCT "category" FROM "indicators" '
            'WHERE "category" IS NOT NULL ORDER BY "category"'
        )
        return [row[0] for row in rows]

    def find_matching(self, name: str, fingerprint: str) -> Record | None:
        """Return the indicator with this name and parameter fingerprint.

        Args:
            name: The indicator name.
            fingerprint: The parameter fingerprint.

        Returns:
            The record, or ``None``.

        The cache-correctness lookup: a stored feature is reusable only if the
        indicator that produced it had exactly these parameters.
        """
        query = Query.by("name", name).where("parameters_fingerprint", value=fingerprint)
        rows = self.select(query.paginate(1, 1))
        return rows[0] if rows else None
