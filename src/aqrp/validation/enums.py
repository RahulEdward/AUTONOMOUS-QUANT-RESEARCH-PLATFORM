"""The closed vocabularies a validation finding is described with.

Six enumerations, and each exists because the alternative is a free string in a
report that a scheduler has to pattern-match on. A finding whose severity is
``"bad"`` and whose category is ``"prices look odd"`` cannot be filtered, cannot
be counted and cannot be gated on.

Two of them carry behaviour, and it is the behaviour that makes them worth being
types rather than strings.

:attr:`Severity.blocks_consumption` is the single place the platform decides
whether a finding stops a dataset being used. A gate that re-derived that
question from a string comparison at each call site would eventually disagree
with itself, and the disagreement would be a dataset consumed after a fatal
finding.

:attr:`MissingKind.is_defect` separates a hole the market produced from a hole
the pipeline produced. A weekend in an equity series and a missing hour inside a
trading session are both "no bar", and treating them alike is how ten thousand
weekends drown the one gap that mattered.
"""

from __future__ import annotations

import enum

__all__ = [
    "FindingCategory",
    "MissingKind",
    "ProfileName",
    "RuleScope",
    "Severity",
    "ValidationStatus",
]


class Severity(enum.StrEnum):
    """How much a validation finding matters.

    Four levels, ordered. The ordering is what lets a report be filtered by "at
    least this bad" and a profile promote a whole category without a lookup
    table at every call site.
    """

    PASS = "pass"  # noqa: S105 - a severity level, not a credential
    """The rule ran and the condition held. Recorded rather than discarded: a
    report listing only failures cannot distinguish a clean dataset from a
    dataset nobody checked."""

    WARNING = "warning"
    """Usable, and something a reader must be told. A gap where a session should
    be continuous, a return of forty standard deviations, a source with no
    revision. A study may proceed and must record that it did."""

    ERROR = "error"
    """The dataset violates a condition the profile requires. Research and
    backtest profiles refuse it; a permissive profile reports it and continues.
    The level at which the answer depends on what the data is *for*."""

    FATAL = "fatal"
    """The data is wrong, whatever it is for. A high below its low, a duplicate
    timestamp, a label exposed as a feature. No profile permits consumption, and
    no threshold makes it acceptable."""

    @property
    def rank(self) -> int:
        """Return the severity's position in the order, least serious first.

        Returns:
            ``0`` for :attr:`PASS` through ``3`` for :attr:`FATAL`.
        """
        return _SEVERITY_ORDER[self]

    @property
    def is_failure(self) -> bool:
        """Return whether the finding records a violated condition.

        Returns:
            ``True`` for :attr:`ERROR` and :attr:`FATAL`. What makes a report's
            overall status ``INVALID``.
        """
        return self in (Severity.ERROR, Severity.FATAL)

    @property
    def blocks_consumption(self) -> bool:
        """Return whether the finding stops the dataset being used at all.

        Returns:
            ``True`` only for :attr:`FATAL`. An :attr:`ERROR` blocks under a
            strict profile and is reported under a permissive one, which is a
            decision the profile makes; a fatal is not negotiable, and this is
            the one place that is written down.
        """
        return self is Severity.FATAL

    def __lt__(self, other: Severity) -> bool:  # type: ignore[override]
        """Return whether this severity is less serious than another.

        Args:
            other: The severity to compare against.

        Returns:
            ``True`` when this one ranks lower.
        """
        return self.rank < other.rank

    def __le__(self, other: Severity) -> bool:  # type: ignore[override]
        """Return whether this severity is no more serious than another.

        Args:
            other: The severity to compare against.

        Returns:
            ``True`` when this one ranks lower or equal.
        """
        return self.rank <= other.rank

    def __gt__(self, other: Severity) -> bool:  # type: ignore[override]
        """Return whether this severity is more serious than another.

        Args:
            other: The severity to compare against.

        Returns:
            ``True`` when this one ranks higher.
        """
        return self.rank > other.rank

    def __ge__(self, other: Severity) -> bool:  # type: ignore[override]
        """Return whether this severity is at least as serious as another.

        All four comparisons are defined rather than two, because
        :class:`enum.StrEnum` inherits :class:`str`'s ordering and a partially
        overridden set would silently fall back to comparing the *words*: the
        string ``"warning"`` sorts above the string ``"fatal"``, and a gate
        written as ``severity >= blocking`` would then block on everything.

        Args:
            other: The severity to compare against.

        Returns:
            ``True`` when this one ranks higher or equal.
        """
        return self.rank >= other.rank


_SEVERITY_ORDER: dict[Severity, int] = {
    Severity.PASS: 0,
    Severity.WARNING: 1,
    Severity.ERROR: 2,
    Severity.FATAL: 3,
}


class FindingCategory(enum.StrEnum):
    """What kind of problem a finding describes.

    The axis a reader filters on that is orthogonal to severity. "Show me every
    leakage finding whatever its severity" and "show me every fatal whatever its
    kind" are both questions a report must answer, and one field cannot answer
    both.
    """

    SCHEMA = "schema"
    """A column is missing, undeclared, wrongly typed or wrongly roled."""

    TIMESTAMP = "timestamp"
    """An instant is out of order, duplicated, impossible or outside the
    declared coverage."""

    MISSING_DATA = "missing_data"
    """A value the source did not supply, classified by whether the market or
    the pipeline produced the hole."""

    OHLC = "ohlc"
    """A bar whose four prices cannot all be true at once."""

    PRICE = "price"
    """A price that is negative, zero where zero is impossible, or not finite."""

    VOLUME = "volume"
    """A volume that is negative, not finite, or outside a declared constraint."""

    INSTRUMENT = "instrument"
    """An instrument identity, mapping or coverage problem across the panel."""

    SESSION = "session"
    """A bar that disagrees with the declared calendar or session rules."""

    ADJUSTMENT = "adjustment"
    """A corporate action or contract roll that is unapplied, applied twice, or
    undocumented."""

    FEATURE = "feature"
    """A declared feature that is absent, degenerate, or does not match the
    metadata that produced it."""

    INDICATOR = "indicator"
    """A declared indicator convention that is absent or unversioned."""

    WARMUP = "warmup"
    """A dataset whose warm-up consumes the sample, or a segment that begins
    inside it."""

    LABEL = "label"
    """A forward-looking column that is undeclared, unhorizoned, or holding a
    value where it cannot have one."""

    DATA_LEAKAGE = "data_leakage"
    """Information from one side of a boundary reaching the other. A category of
    its own because a study whose leakage findings are buried among four
    thousand weekend gaps has not been told."""

    SPLIT = "split"
    """A chronological split whose segments do not partition time in order."""

    ANOMALY = "anomaly"
    """Behaviour far outside the series' own distribution. **Not** a claim that
    the data is wrong: a twelve-sigma return is what an index does when a war
    starts, and a validator that rejected it would reject the days that matter
    most."""

    PROVENANCE = "provenance"
    """Metadata that does not describe the dataset it travels with."""

    REPRODUCIBILITY = "reproducibility"
    """A dataset that could not be rebuilt identically from what was recorded."""


class MissingKind(enum.StrEnum):
    """Why a value or a bar is absent.

    The distinction the whole missing-data surface is organised around. Every
    dataset has holes; only some of them are defects, and a validator that could
    not say which produces a report nobody reads twice.
    """

    EXPECTED = "expected"
    """The market was closed. A weekend for an exchange that does not trade one,
    a declared holiday, an instant outside the declared session."""

    SUSPICIOUS = "suspicious"
    """No rule explains it and no rule forbids it. An intraday hole inside a
    session, an instrument absent for a fortnight. Reported for a human to
    judge."""

    INVALID = "invalid"
    """A value the declared policy requires and the dataset does not hold. The
    only kind that is a defect by definition rather than by judgement."""

    @property
    def is_defect(self) -> bool:
        """Return whether the absence is a fault rather than a market fact.

        Returns:
            ``True`` only for :attr:`INVALID`.
        """
        return self is MissingKind.INVALID


class RuleScope(enum.StrEnum):
    """What part of a dataset a rule reads.

    Recorded on every rule so that a caller can select a subset without knowing
    the rules by name - ``aqrp validate schema`` runs the schema and metadata
    scopes and touches no array, which is what makes it cheap enough to run
    before anybody waits on a hundred million bars.
    """

    SCHEMA = "schema"
    """The declared columns, their roles and their types."""

    TIMELINE = "timeline"
    """The timestamps, their ordering, their spacing and their coverage."""

    VALUES = "values"
    """The numbers in the columns."""

    INSTRUMENT = "instrument"
    """The panel across instruments."""

    SPLIT = "split"
    """The chronological segments and what was removed at their seams."""

    METADATA = "metadata"
    """The identity, the manifest and the research snapshot."""


class ValidationStatus(enum.StrEnum):
    """The overall verdict on one dataset.

    Three outcomes rather than a boolean, because "usable" and "usable, and you
    were told about six thousand absent bars" are different answers and a
    boolean collapses them into the reassuring one.
    """

    VALID = "valid"
    """Every enabled rule passed."""

    VALID_WITH_WARNINGS = "valid_with_warnings"
    """No error and no fatal, and at least one warning. Consumption is permitted
    and the warnings are part of the record."""

    INVALID = "invalid"
    """At least one error or fatal finding."""

    @property
    def is_usable(self) -> bool:
        """Return whether a consumer may proceed on this verdict.

        Returns:
            ``True`` for :attr:`VALID` and :attr:`VALID_WITH_WARNINGS`.
        """
        return self is not ValidationStatus.INVALID


class ProfileName(enum.StrEnum):
    """The named validation policies the platform ships.

    A profile is *what the dataset is for*, and it is the only thing that
    decides which rules run and how hard they bite. There is deliberately no
    single global policy: a chart wants a different answer from a walk-forward
    study, and a validator with one answer is a validator that is wrong for one
    of them.
    """

    MINIMAL = "minimal"
    """Structural integrity only. What a viewer needs before drawing a chart."""

    STANDARD = "standard"
    """Structure, prices, volume, timestamps and missing data. The default for
    exploratory work."""

    RESEARCH = "research"
    """Everything ``STANDARD`` checks, plus features, labels, splits, leakage,
    warm-up and provenance. Errors block."""

    BACKTEST = "backtest"
    """``RESEARCH`` without the label surface - a backtest dataset has no labels
    - and with session and adjustment consistency required, because a simulated
    fill at a price outside the session is a fill that never happened."""

    STRICT = "strict"
    """Every rule, with warnings promoted to errors. What a published result's
    dataset is held to."""
