"""Repositories recording the research process itself.

These five tables are what make the platform *autonomous* rather than merely
automated. An engine that runs backtests needs trades and metrics; an engine
that decides what to try next needs to know what it already tried, what it
learned, and what went wrong - which is what sessions, experiments, memory,
knowledge and failure history hold.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.database.query import Direction, Operator, Query
from aqrp.database.records import utc_now
from aqrp.database.repository import Repository
from aqrp.database.schema import (
    EXPERIMENTS_TABLE,
    FAILURE_HISTORY_TABLE,
    KNOWLEDGE_TABLE,
    MEMORY_TABLE,
    RESEARCH_SESSIONS_TABLE,
)

if TYPE_CHECKING:
    from aqrp.database.repository import Record

__all__ = [
    "ExperimentRepository",
    "FailureHistoryRepository",
    "KnowledgeRepository",
    "MemoryRepository",
    "ResearchSessionRepository",
]


class ResearchSessionRepository(Repository):
    """Research sessions: a period of work with an objective.

    A session groups the experiments run in pursuit of one question. It is the
    unit a human reviews - "what were we trying to find out in March, and did
    we?" - which is why it carries an objective rather than only a name.
    """

    table = RESEARCH_SESSIONS_TABLE
    identifier = "session_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "research sessions: a period of work with a stated objective"

    def active(self) -> list[Record]:
        """Return sessions that have started and not finished.

        Returns:
            The open sessions, newest first. More than one open session usually
            means a previous run died without closing its own.
        """
        query = Query().where("ended_at", Operator.IS_NULL).order_by("started_at", Direction.DESC)
        return self.select(query)

    def by_status(self, status: str, *, limit: int = 100) -> list[Record]:
        """Return sessions in one status.

        Args:
            status: The status value.
            limit: Maximum rows.

        Returns:
            The sessions, newest first.
        """
        query = Query.by("status", status).order_by("started_at", Direction.DESC).paginate(1, limit)
        return self.select(query)

    def close(self, session_id: str, *, status: str = "completed") -> Record:
        """Mark a session finished.

        Args:
            session_id: Which session.
            status: The terminal status.

        Returns:
            The updated record.

        Raises:
            NotFoundError: If the session does not exist.
        """
        return self.update(session_id, {"status": status, "ended_at": utc_now()})


class ExperimentRepository(Repository):
    """Experiments: one execution of a configured study.

    The centre of the schema. Almost every other table refers to an experiment
    by ``run_id``, and the config fingerprint recorded here is what makes a run
    reproducible - it identifies the exact configuration that produced it.
    """

    table = EXPERIMENTS_TABLE
    identifier = "run_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "experiments: one execution of a configured study, keyed by run id"

    def for_session(self, session_id: str) -> list[Record]:
        """Return every experiment in a session.

        Args:
            session_id: The session.

        Returns:
            The experiments, oldest first - the order they were run in, which
            is the order the narrative reads in.
        """
        return self.select(Query.by("session_id", session_id).order_by("created_at"))

    def by_name(self, name: str, *, limit: int = 20) -> list[Record]:
        """Return the most recent runs of one named experiment.

        Args:
            name: The experiment name.
            limit: Maximum rows.

        Returns:
            The runs, newest first. Served by ``ix_experiments_name_created``,
            which covers both the filter and the sort.
        """
        query = Query.by("name", name).order_by("created_at", Direction.DESC).paginate(1, limit)
        return self.select(query)

    def by_status(self, status: str, *, limit: int = 100) -> list[Record]:
        """Return experiments in one status.

        Args:
            status: The status value.
            limit: Maximum rows.

        Returns:
            The experiments, newest first.
        """
        query = Query.by("status", status).order_by("created_at", Direction.DESC).paginate(1, limit)
        return self.select(query)

    def by_fingerprint(self, fingerprint: str) -> list[Record]:
        """Return every run of one exact configuration.

        Args:
            fingerprint: The configuration fingerprint.

        Returns:
            The runs, oldest first.

        This is the reproducibility query: two runs sharing a fingerprint were
        configured identically, so any difference in their results came from
        somewhere the configuration does not describe - which is a finding in
        itself.
        """
        return self.select(Query.by("config_fingerprint", fingerprint).order_by("created_at"))

    def unfinished(self) -> list[Record]:
        """Return experiments that started and never finished.

        Returns:
            The runs, oldest first. On start-up these are the runs a previous
            process was executing when it died, and they need either resuming
            or marking failed - leaving them 'running' forever makes every
            status count wrong.
        """
        query = (
            Query()
            .where("started_at", Operator.IS_NOT_NULL)
            .where("finished_at", Operator.IS_NULL)
            .order_by("started_at")
        )
        return self.select(query)

    def finish(self, run_id: str, *, status: str = "completed") -> Record:
        """Mark an experiment finished.

        Args:
            run_id: Which run.
            status: The terminal status.

        Returns:
            The updated record.

        Raises:
            NotFoundError: If the run does not exist.
        """
        return self.update(run_id, {"status": status, "finished_at": utc_now()})


class KnowledgeRepository(Repository):
    """The knowledge base: durable conclusions.

    What the platform believes, as opposed to what it observed. An entry
    carries a confidence because research conclusions are not binary, and a
    source because a conclusion whose provenance is unknown cannot be revised
    when its basis changes.
    """

    table = KNOWLEDGE_TABLE
    identifier = "entry_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "knowledge base: durable conclusions with provenance and confidence"

    def by_topic(self, topic: str, *, limit: int = 100) -> list[Record]:
        """Return entries on one topic.

        Args:
            topic: The topic.
            limit: Maximum rows.

        Returns:
            The entries, newest first.
        """
        query = Query.by("topic", topic).order_by("created_at", Direction.DESC).paginate(1, limit)
        return self.select(query)

    def confident(self, minimum: float = 0.8, *, limit: int = 100) -> list[Record]:
        """Return entries at or above a confidence threshold.

        Args:
            minimum: The threshold.
            limit: Maximum rows.

        Returns:
            The entries, most confident first.
        """
        query = (
            Query()
            .where("confidence", Operator.GE, value=minimum)
            .order_by("confidence", Direction.DESC)
            .paginate(1, limit)
        )
        return self.select(query)

    def topics(self) -> list[str]:
        """Return every distinct topic.

        Returns:
            The topics in alphabetical order.
        """
        rows = self._unit.fetch_all(
            'SELECT DISTINCT "topic" FROM "knowledge_entries" ORDER BY "topic"'
        )
        return [row[0] for row in rows]


class MemoryRepository(Repository):
    """Working memory: short-lived context for an autonomous run.

    Distinct from the knowledge base by lifetime rather than by content.
    Knowledge is durable; memory expires. Without the distinction, either
    everything is kept forever - and the platform reasons over stale context -
    or nothing is, and it forgets what it decided ten minutes ago.
    """

    table = MEMORY_TABLE
    identifier = "memory_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "working memory: expiring context for an autonomous research run"

    def for_session(self, session_id: str, *, limit: int = 200) -> list[Record]:
        """Return a session's memory, most important first.

        Args:
            session_id: The session.
            limit: Maximum rows.

        Returns:
            The entries.
        """
        query = (
            Query.by("session_id", session_id)
            .order_by("importance", Direction.DESC)
            .order_by("created_at", Direction.DESC)
            .paginate(1, limit)
        )
        return self.select(query)

    def live(self, *, now: object = None) -> list[Record]:
        """Return entries that have not expired.

        Args:
            now: The instant to compare against; defaults to the current time.
                Injectable so a test does not have to sleep.

        Returns:
            The live entries. An entry with no expiry never expires, which is
            why the filter is a disjunction rather than a simple comparison -
            and why it is written here once rather than at every call site.
        """
        moment = now if now is not None else utc_now()
        never_expires = self.select(Query().where("expires_at", Operator.IS_NULL))
        still_valid = self.select(Query().where("expires_at", Operator.GT, value=moment))
        seen: set[str] = set()
        merged: list[Record] = []
        for record in (*never_expires, *still_valid):
            key = str(record[self.identifier])
            if key not in seen:
                seen.add(key)
                merged.append(record)
        return merged

    def purge_expired(self, *, now: object = None) -> int:
        """Delete entries whose expiry has passed.

        Args:
            now: The instant to compare against.

        Returns:
            Rows deleted.
        """
        moment = now if now is not None else utc_now()
        return self.remove_where(Query().where("expires_at", Operator.LE, value=moment))


class FailureHistoryRepository(Repository):
    """Failure history: what went wrong, where and how often.

    An autonomous platform that cannot see its own failure patterns will repeat
    them. Recording failures as data - component, error code, timestamp -
    rather than only as log lines is what lets the platform notice that a
    particular data source fails every Monday, and route around it.
    """

    table = FAILURE_HISTORY_TABLE
    identifier = "failure_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "failure history: recurring failures by component and error code"

    def for_component(self, component: str, *, limit: int = 100) -> list[Record]:
        """Return one component's failures.

        Args:
            component: The component name.
            limit: Maximum rows.

        Returns:
            The failures, most recent first.
        """
        query = (
            Query.by("component", component)
            .order_by("occurred_at", Direction.DESC)
            .paginate(1, limit)
        )
        return self.select(query)

    def unresolved(self, *, limit: int = 100) -> list[Record]:
        """Return failures nobody has marked resolved.

        Args:
            limit: Maximum rows.

        Returns:
            The failures, oldest first - the ones that have been outstanding
            longest are the ones worth looking at.
        """
        query = Query.by("resolved", value=False).order_by("occurred_at").paginate(1, limit)
        return self.select(query)

    def frequency(self, *, limit: int = 20) -> list[Record]:
        """Return the most frequent failure signatures.

        Args:
            limit: Maximum groups.

        Returns:
            One entry per ``(component, error_code)`` pair with a count,
            most frequent first. The query the platform runs to decide what to
            fix, which is not the same question as what failed most recently.
        """
        statement = (
            'SELECT "component", "error_code", COUNT(*) AS occurrences '
            'FROM "failure_history" GROUP BY "component", "error_code" '
            f"ORDER BY occurrences DESC{self.dialect.limit_offset(limit, 0)}"
        )
        rows = self._unit.fetch_all(statement)
        return [
            {
                "component": row["component"],
                "error_code": row["error_code"],
                "occurrences": int(row["occurrences"]),
            }
            for row in rows
        ]

    def resolve(self, failure_id: str) -> Record:
        """Mark a failure resolved.

        Args:
            failure_id: Which failure.

        Returns:
            The updated record.

        Raises:
            NotFoundError: If the failure does not exist.
        """
        return self.update(failure_id, {"resolved": True})
