"""The rule contract: what a validation rule is, and what it is given.

A rule looks at one dataset and produces findings. That is all it does. It does
not repair anything, does not decide whether the dataset is usable, does not
know what any other rule found, and does not know which profile it is running
under - the engine applies the profile's promotions and the caller's overrides
afterwards, in one place, so that fifty rules do not each contain a copy of the
severity policy.

**Rules are composable, and there is no giant validator function.** Each rule is
a small class with a stable identifier, a category, a scope and a version. The
engine selects them, runs them, and collects what they return. Adding a check
means adding a class; it does not mean editing a dispatch table, and it does not
mean a function growing its eleventh branch.

**Identifiers are stable and versions are honest.** A rule identifier is what a
downstream consumer branches on and what a severity override names, so it is
never renamed. A rule *version* changes whenever the condition the rule checks
changes, and it reaches the report identity - which is what stops a report
produced by an older definition of a check from comparing equal to one produced
by a newer one.

**A rule is given a context, not a dataset.** :class:`RuleContext` resolves the
things every rule would otherwise re-derive: the column for one instrument's
high whether or not the panel is namespaced, the observed bar interval, the
session labels, the row window when only part of a dataset is being validated.
Each is computed once per run and cached, so thirty rules asking for the returns
of one series compute them once.

**Rules never mutate.** Nothing accumulates inside a rule instance, so one
instance may be reused across datasets and across processes, and a rule's output
depends on its input and on nothing else. That is what makes a report
reproducible.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC
from typing import TYPE_CHECKING, Any, ClassVar, Final

import numpy as np

from aqrp.utils.hashing import hash_value
from aqrp.validation.checks.support import MIN_ROWS_FOR_INTERVAL, MIN_ROWS_FOR_STEP
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.errors import RuleRegistrationError
from aqrp.validation.findings import ValidationFinding

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from datetime import datetime

    from numpy.typing import NDArray

    from aqrp.datasets.dataset import Dataset
    from aqrp.sessions.calendars import TradingCalendar
    from aqrp.sessions.metadata import SessionLabels
    from aqrp.validation.config import ValidationConfig

__all__ = [
    "RULESET_VERSION",
    "RuleContext",
    "RuleRegistry",
    "RuleSpec",
    "ValidationRule",
]

#: The version of the rule *contract* - what a rule is handed and what it must
#: return. Distinct from any individual rule's version, and bumped only when the
#: shape of a rule changes rather than when a check does.
RULESET_VERSION: Final[str] = "1.0.0"

#: Characters a symbol may contribute to a column name. Mirrors Module 017's
#: sanitisation exactly, because a rule that resolved ``BRENT-F`` to a different
#: column name than the builder used would report every column of that
#: instrument as missing.
_PERMITTED: Final[frozenset[str]] = frozenset(
    set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
)


@dataclass(frozen=True, slots=True, kw_only=True)
class RuleSpec:
    """What a rule is, as a value the report can carry.

    Attributes:
        rule_id: The stable identifier. Never renamed: a severity override, a
            database row and a scheduler's branch all name it.
        name: A short human name.
        description: One sentence saying what condition the rule requires and
            why the condition matters.
        category: What kind of problem the rule reports.
        severity: The severity the rule produces before any profile promotion or
            caller override.
        scope: Which part of the dataset the rule reads.
        version: The rule's own version, bumped when the condition changes.

    Example:
        >>> spec = RuleSpec(
        ...     rule_id="OHLC.HIGH_BELOW_LOW",
        ...     name="high below low",
        ...     description="A bar's high must not be below its low.",
        ...     category=FindingCategory.OHLC,
        ...     severity=Severity.FATAL,
        ...     scope=RuleScope.VALUES,
        ... )
        >>> spec.fingerprint() == spec.fingerprint()
        True
    """

    rule_id: str
    name: str
    description: str
    category: FindingCategory
    severity: Severity
    scope: RuleScope
    version: str = "1.0.0"

    def describe(self) -> dict[str, Any]:
        """Return the specification as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "description": self.description,
            "category": self.category.value,
            "severity": self.severity.value,
            "scope": self.scope.value,
            "version": self.version,
        }

    def fingerprint(self) -> str:
        """Return a content digest of the specification.

        Returns:
            A hex digest over every field. Summed across the registry, this is
            what "rule versions" means in a report's identity.
        """
        return hash_value(self.describe())


@dataclass(slots=True)
class RuleContext:
    """Everything a rule is given, with the derived values computed once.

    Attributes:
        dataset: The dataset under validation.
        config: The configuration the run was asked for.
        row_start: First row of the window, inclusive. Non-zero only when a
            caller validated a range.
        row_stop: Last row of the window, exclusive.

    Example:
        >>> from aqrp.validation.config import ValidationConfig
        >>> # A context is built by the engine; a rule only ever receives one.
        >>> RuleContext.__doc__.startswith("Everything a rule is given")
        True
    """

    dataset: Dataset
    config: ValidationConfig
    row_start: int = 0
    row_stop: int = -1
    _cache: dict[str, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        """Clamp the window to the dataset's own bounds."""
        rows = len(self.dataset)
        start = max(0, min(int(self.row_start), rows))
        stop = rows if self.row_stop < 0 else max(start, min(int(self.row_stop), rows))
        self.row_start = start
        self.row_stop = stop

    @property
    def rows(self) -> int:
        """Return how many rows the window holds."""
        return self.row_stop - self.row_start

    @property
    def is_full_range(self) -> bool:
        """Return whether the window is the whole dataset.

        Returns:
            ``True`` when no range was requested. Rules that can only be
            answered over a whole dataset - a split's boundaries, a warm-up
            account - check this and stand down rather than reporting a partial
            answer as a full one.
        """
        return self.row_start == 0 and self.row_stop == len(self.dataset)

    @property
    def timestamps(self) -> NDArray[np.datetime64]:
        """Return the window's instants."""
        return self.dataset.timestamps[self.row_start : self.row_stop]

    def has_column(self, name: str) -> bool:
        """Return whether the dataset holds a column.

        Args:
            name: The column name.

        Returns:
            ``True`` when the dataset holds it.
        """
        return name in self.dataset.columns

    def column(self, name: str) -> NDArray[np.float64] | None:
        """Return one column over the window.

        Args:
            name: The column name.

        Returns:
            The values, or ``None`` when the dataset does not hold the column.
            ``None`` rather than an exception because a rule asking for a column
            that may not exist is the normal case - a volume rule on a dataset
            built without volume is not a failure of anything.
        """
        values = self.dataset.columns.get(name)
        return None if values is None else values[self.row_start : self.row_stop]

    def instruments(self) -> tuple[str, ...]:
        """Return the declared universe, in declaration order.

        Returns:
            The symbols the specification named.
        """
        return tuple(self.dataset.spec.universe)

    def prefix(self, symbol: str) -> str:
        """Return the column-name prefix Module 017 gave one instrument.

        Args:
            symbol: The instrument.

        Returns:
            An empty string for a single-instrument dataset and a sanitised
            ``SYMBOL_`` otherwise, resolved exactly as the builder resolves it.
        """
        if not self.dataset.spec.is_multi_instrument:
            return ""
        cleaned = "".join(character if character in _PERMITTED else "_" for character in symbol)
        return f"{cleaned}_"

    def bar(self, symbol: str, field_name: str) -> NDArray[np.float64] | None:
        """Return one instrument's bar column over the window.

        Args:
            symbol: The instrument.
            field_name: The bar field - ``open``, ``high``, ``low``, ``close``
                or ``volume``.

        Returns:
            The values, or ``None`` when the dataset does not hold that field
            for that instrument.
        """
        return self.column(f"{self.prefix(symbol)}{field_name}")

    def present(self, symbol: str) -> NDArray[np.bool_] | None:
        """Return whether the source held a bar for one instrument, per row.

        Args:
            symbol: The instrument.

        Returns:
            A boolean mask over the window, or ``None`` when the dataset carries
            no provenance column for the instrument. The column that makes a
            ``nan`` readable: an absent bar and a bar whose price was genuinely
            ``nan`` are different facts, and only this separates them.
        """
        values = self.column(f"{self.prefix(symbol)}present")
        return None if values is None else values.astype(bool)

    def instant(self, row: int) -> datetime | None:
        """Return the instant of one dataset row.

        Args:
            row: A dataset-absolute row index.

        Returns:
            The instant as a timezone-aware UTC datetime, or ``None`` when the
            row is outside the dataset.
        """
        stamps = self.dataset.timestamps
        if row < 0 or row >= int(stamps.shape[0]):
            return None
        moment = stamps[row].astype("datetime64[us]").astype(object)
        return None if moment is None else moment.replace(tzinfo=UTC)

    def span(self, rows: Sequence[int]) -> tuple[datetime | None, datetime | None]:
        """Return the first and last instants of a set of rows.

        Args:
            rows: Dataset-absolute row indices, in any order.

        Returns:
            The earliest and latest instants, or ``(None, None)`` for an empty
            set.
        """
        if not rows:
            return (None, None)
        return (self.instant(min(rows)), self.instant(max(rows)))

    def observed_interval(self) -> np.timedelta64 | None:
        """Return the dataset's own median bar interval.

        Returns:
            The median positive spacing between consecutive instants, or
            ``None`` when the window holds fewer than three rows. The median
            rather than the mode or the minimum: a series with a weekend in it
            has three spacings and only the median describes the bar.
        """
        if "interval" in self._cache:
            return self._cache["interval"]  # type: ignore[no-any-return]
        stamps = self.timestamps
        interval: np.timedelta64 | None = None
        if int(stamps.shape[0]) >= MIN_ROWS_FOR_INTERVAL:
            deltas = np.diff(stamps.astype("datetime64[ns]").astype("int64"))
            positive = deltas[deltas > 0]
            if positive.size:
                interval = np.timedelta64(int(np.median(positive)), "ns")
        self._cache["interval"] = interval
        return interval

    def expected_interval(self) -> np.timedelta64 | None:
        """Return the bar interval the dataset was declared to hold.

        Returns:
            The declared timeframe as a duration, or ``None`` when neither the
            configuration nor the specification names one that parses. Declared
            rather than observed on purpose: comparing the observed spacing with
            itself would find nothing, and the whole point is to notice a file
            whose bars are not the timeframe it claims.
        """
        if "expected_interval" in self._cache:
            return self._cache["expected_interval"]  # type: ignore[no-any-return]
        from aqrp.domain.timeframe import Timeframe  # noqa: PLC0415 - one import per run

        text = self.config.expected_frequency or self.dataset.spec.timeframe
        interval: np.timedelta64 | None = None
        try:
            interval = np.timedelta64(int(Timeframe.parse(text).seconds), "s")
        except Exception:  # noqa: BLE001 - an unparseable timeframe is a finding, not a crash
            interval = None
        self._cache["expected_interval"] = interval
        return interval

    def calendar(self) -> TradingCalendar | None:
        """Return the trading calendar the dataset declared, if any.

        Returns:
            Module 008's calendar for the declared exchange or asset class, or
            ``None`` when the specification names no market. ``None`` is the
            honest answer: a validator that invented a calendar would produce
            confident findings about a venue nobody named.
        """
        if "calendar" in self._cache:
            return self._cache["calendar"]  # type: ignore[no-any-return]
        calendar: TradingCalendar | None = None
        try:
            calendar = self.dataset.spec.sessions.calendar()
        except Exception:  # noqa: BLE001 - an unresolvable calendar is a finding, not a crash
            calendar = None
        self._cache["calendar"] = calendar
        return calendar

    def session_labels(self) -> SessionLabels | None:
        """Return Module 008's per-bar session metadata, if it can be resolved.

        Returns:
            The labels over the window, or ``None`` when the specification names
            no market or the engine cannot label the instants. Computed once per
            run and cached: it is the most expensive derived value in the
            context and several rules want it.
        """
        if "session_labels" in self._cache:
            return self._cache["session_labels"]  # type: ignore[no-any-return]
        labels: SessionLabels | None = None
        try:
            engine = self.dataset.spec.sessions.engine()
            if engine is not None:
                from aqrp.sessions.metadata import session_labels  # noqa: PLC0415 - optional path

                labels = session_labels(self.timestamps, engine)
        except Exception:  # noqa: BLE001 - an unlabellable series is a finding, not a crash
            labels = None
        self._cache["session_labels"] = labels
        return labels

    def returns(self, symbol: str) -> NDArray[np.float64] | None:
        """Return one instrument's bar-to-bar simple returns over the window.

        Args:
            symbol: The instrument.

        Returns:
            An array one shorter than the window, or ``None`` when the dataset
            holds no close for the instrument. Cached, because six rules
            threshold against these and computing them six times over a hundred
            million bars is five wasted passes.
        """
        key = f"returns:{symbol}"
        if key in self._cache:
            return self._cache[key]  # type: ignore[no-any-return]
        close = self.bar(symbol, "close")
        result: NDArray[np.float64] | None = None
        if close is not None and close.shape[0] >= MIN_ROWS_FOR_STEP:
            previous = close[:-1]
            with np.errstate(divide="ignore", invalid="ignore"):
                result = np.where(previous != 0.0, (close[1:] - previous) / previous, np.nan)
        self._cache[key] = result
        return result

    def statistics_permitted(self) -> bool:
        """Return whether the distribution-based rules may run.

        Returns:
            ``True`` when the window holds at least the configured minimum. A
            standard deviation from thirty observations is not a distribution,
            and thresholding against one produces confident nonsense.
        """
        return self.rows >= self.config.thresholds.min_rows_for_statistics


class ValidationRule(ABC):
    """One composable data-quality check.

    A subclass declares its identity as class attributes and implements
    :meth:`check`. It must not hold state between calls: the engine may run one
    instance over several datasets, and a rule that remembered the last one
    would produce a report that depended on what else the process had done.

    Attributes:
        rule_id: The stable identifier.
        name: A short human name.
        description: What condition the rule requires, and why it matters.
        category: What kind of problem it reports.
        severity: The severity it produces before promotion or override.
        scope: Which part of the dataset it reads.
        version: The rule's own version.
    """

    rule_id: ClassVar[str] = ""
    name: ClassVar[str] = ""
    description: ClassVar[str] = ""
    category: ClassVar[FindingCategory] = FindingCategory.SCHEMA
    severity: ClassVar[Severity] = Severity.WARNING
    scope: ClassVar[RuleScope] = RuleScope.SCHEMA
    version: ClassVar[str] = "1.0.0"

    @classmethod
    def spec(cls) -> RuleSpec:
        """Return the rule's specification.

        Returns:
            The identity, category, severity, scope and version as one value.
        """
        return RuleSpec(
            rule_id=cls.rule_id,
            name=cls.name or cls.rule_id,
            description=cls.description or (cls.__doc__ or "").strip().split("\n")[0],
            category=cls.category,
            severity=cls.severity,
            scope=cls.scope,
            version=cls.version,
        )

    def applies(self, context: RuleContext) -> bool:  # noqa: ARG002 - overridden by subclasses
        """Return whether the rule can say anything about this dataset.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` by default. A rule returning ``False`` is *skipped* rather
            than *passed*, and the report records the difference - a session
            rule that could not run because no market was declared has not
            confirmed that the sessions are sound.
        """
        return True

    @abstractmethod
    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Return everything the rule found.

        Args:
            context: The dataset, the configuration and the derived values.

        Returns:
            The findings, in any order; the report sorts them. An empty list
            means the condition held.
        """

    def finding(
        self,
        context: RuleContext,
        *,
        message: str,
        expected: str = "",
        observed: Any = None,
        severity: Severity | None = None,
        **detail: Any,
    ) -> ValidationFinding:
        """Build a finding carrying this rule's identity.

        Args:
            context: The context the rule is running under, used for the dataset
                identity.
            message: One sentence a person can act on.
            expected: The condition the rule required.
            observed: The value that failed it.
            severity: An override for this particular finding, where one rule
                reports at two levels - a missing value that is invalid under a
                declaration and merely suspicious without one. Defaults to the
                rule's own severity.
            **detail: Any other :class:`~aqrp.validation.findings.ValidationFinding`
                field: ``instrument``, ``column``, ``rows``, ``occurrences``,
                ``start``, ``end``, ``missing_kind``, ``confidence``,
                ``metadata``.

        Returns:
            The finding, already stamped with the rule identifier, the category
            and the dataset's identity - so no rule has to remember to do it and
            no finding can be traced to the wrong dataset.
        """
        return ValidationFinding(
            rule_id=self.rule_id,
            severity=severity or self.severity,
            category=self.category,
            message=message,
            dataset_id=context.dataset.identity.dataset_id,
            dataset_version=context.dataset.identity.dataset_version,
            expected=expected,
            observed=observed,
            **detail,
        )

    def __repr__(self) -> str:
        """Return a debugging rendering naming the rule."""
        return f"{type(self).__name__}({self.rule_id!r})"


class RuleRegistry:
    """The set of rules a validation run may draw on.

    Not a global. A registry is constructed and handed to a validator, for the
    same reason Module 017's dataset cache is not global: a rule set that
    depended on what else the process happened to import would make a report's
    contents depend on execution order.

    Example:
        >>> registry = RuleRegistry()
        >>> len(registry)
        0
    """

    def __init__(self, rules: Iterable[ValidationRule] = ()) -> None:
        """Build a registry.

        Args:
            rules: The rules to register, in any order.

        Raises:
            RuleRegistrationError: If a rule declares no identifier, or if two
                rules claim one.
        """
        self._rules: dict[str, ValidationRule] = {}
        for rule in rules:
            self.register(rule)

    def register(self, rule: ValidationRule) -> None:
        """Add one rule.

        Args:
            rule: The rule to add.

        Raises:
            RuleRegistrationError: If the rule declares no identifier, or if
                another rule already claims it. Refused rather than resolved by
                order: a finding's identifier is how a consumer decides what to
                do about it, and two meanings for one identifier makes that
                decision unsound.
        """
        rule_id = rule.rule_id
        if not rule_id:
            message = "a validation rule must declare a stable identifier"
            raise RuleRegistrationError(message, context={"rule": type(rule).__name__})
        existing = self._rules.get(rule_id)
        if existing is not None:
            message = "two validation rules claim the same identifier"
            raise RuleRegistrationError(
                message,
                context={
                    "rule_id": rule_id,
                    "registered": type(existing).__name__,
                    "offered": type(rule).__name__,
                },
            )
        self._rules[rule_id] = rule

    def __len__(self) -> int:
        """Return how many rules the registry holds."""
        return len(self._rules)

    def __contains__(self, rule_id: str) -> bool:
        """Return whether the registry holds a rule."""
        return rule_id in self._rules

    def __iter__(self) -> Iterator[ValidationRule]:
        """Iterate the rules in identifier order.

        Returns:
            An iterator in sorted identifier order rather than registration
            order, so that the set of rules a run executed is a property of the
            registry's contents and not of the order somebody imported them.
        """
        return iter(self.ordered())

    def ordered(self) -> tuple[ValidationRule, ...]:
        """Return every rule, in identifier order.

        Returns:
            The rules, sorted by identifier.
        """
        return tuple(self._rules[key] for key in sorted(self._rules))

    def ids(self) -> tuple[str, ...]:
        """Return every registered rule identifier, sorted."""
        return tuple(sorted(self._rules))

    def get(self, rule_id: str) -> ValidationRule | None:
        """Return one rule by identifier.

        Args:
            rule_id: The identifier.

        Returns:
            The rule, or ``None`` when nothing registers it.
        """
        return self._rules.get(rule_id)

    def selected(self, config: ValidationConfig) -> tuple[ValidationRule, ...]:
        """Return the rules one configuration runs, in execution order.

        Args:
            config: The configuration.

        Returns:
            The enabled rules, in identifier order. Deterministic by
            construction, which is half of why two runs of the same
            configuration produce the same report.
        """
        return tuple(
            rule for rule in self.ordered() if config.is_enabled(rule.rule_id, rule.category)
        )

    def specs(self) -> tuple[RuleSpec, ...]:
        """Return every rule's specification, in identifier order."""
        return tuple(rule.spec() for rule in self.ordered())

    def fingerprint(self) -> str:
        """Return a digest over every registered rule's definition.

        Returns:
            A hex digest over every rule's identifier, category, severity, scope
            and version. This is what "rule versions" means in a report's
            identity and in a cache key: a rule whose condition changed changes
            its version, which changes this digest, which invalidates every
            cached report produced under the old definition.
        """
        return hash_value(
            {
                "contract": RULESET_VERSION,
                "rules": [spec.describe() for spec in self.specs()],
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the registry as a JSON-ready mapping.

        Returns:
            The contract version, the digest and every rule's specification.
        """
        return {
            "contract_version": RULESET_VERSION,
            "fingerprint": self.fingerprint(),
            "rules": [spec.describe() for spec in self.specs()],
        }
