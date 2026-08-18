"""Named validation policies: what the dataset is for decides what is checked.

There is no global validation policy in this package, and the absence is the
design. "Is this dataset valid?" has no answer until somebody says what it is
for: a chart needs prices that are not inverted, a walk-forward study needs a
split whose purge covers its label horizon, and a validator that applied the
second rule to the first case would refuse every dataset that has no labels.

**A profile selects rules by category, not by name.** A profile that listed
sixty rule identifiers would silently stop covering a category the day a rule
was added to it, and nobody would notice - the report would simply have fewer
findings. Selecting categories means a new rule is active in every profile whose
category it belongs to, from the moment it is registered.

**A profile may promote severities, never demote them below fatal.** ``STRICT``
raises every warning to an error, because a published result's dataset should
not carry unexplained warnings. No profile can lower a fatal: a high below its
low is wrong whatever the dataset is for, and a policy that could declare it
acceptable would be a policy for producing wrong results quietly.

**Profiles are values, not code.** Each one fingerprints and reaches the report
identity, so two runs claiming the same profile can be checked rather than
trusted, and a caller can build a profile of its own without editing this
module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.utils.hashing import hash_value
from aqrp.validation.enums import FindingCategory, ProfileName, Severity
from aqrp.validation.errors import ValidationConfigError
from aqrp.validation.settings import MissingDataExpectation, Thresholds

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "PROFILES",
    "ValidationProfile",
    "get_profile",
    "profile_names",
]

#: The structural categories every profile checks. A dataset whose schema,
#: timestamps or OHLC relationships are wrong is wrong for every purpose, so
#: these are not a policy choice and no profile omits them.
_STRUCTURAL: Final[frozenset[FindingCategory]] = frozenset(
    {
        FindingCategory.SCHEMA,
        FindingCategory.TIMESTAMP,
        FindingCategory.OHLC,
        FindingCategory.PRICE,
    }
)

#: What ``STANDARD`` adds: the categories that describe whether the *series* is
#: sound, as opposed to whether the *table* is well-formed.
_SERIES: Final[frozenset[FindingCategory]] = frozenset(
    {
        FindingCategory.VOLUME,
        FindingCategory.MISSING_DATA,
        FindingCategory.INSTRUMENT,
        FindingCategory.ANOMALY,
    }
)

#: What ``RESEARCH`` adds: the categories that only matter once a dataset is
#: being fitted on rather than looked at.
_RESEARCH: Final[frozenset[FindingCategory]] = frozenset(
    {
        FindingCategory.FEATURE,
        FindingCategory.INDICATOR,
        FindingCategory.WARMUP,
        FindingCategory.LABEL,
        FindingCategory.DATA_LEAKAGE,
        FindingCategory.SPLIT,
        FindingCategory.PROVENANCE,
        FindingCategory.REPRODUCIBILITY,
    }
)

#: What ``BACKTEST`` adds on top of the research set minus labels: a simulated
#: fill outside a session or on an unadjusted price is a trade that never
#: happened, and neither shows up anywhere in the resulting equity curve.
_MARKET_TRUTH: Final[frozenset[FindingCategory]] = frozenset(
    {
        FindingCategory.SESSION,
        FindingCategory.ADJUSTMENT,
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ValidationProfile:
    """One named validation policy.

    Attributes:
        name: The profile's name. One of :class:`~aqrp.validation.enums.ProfileName`
            for a built-in profile, or any string for a caller's own.
        description: One sentence saying what the profile is for, rendered in
            every report that used it.
        categories: The finding categories whose rules run.
        include_rules: Rule identifiers that run whatever their category. The
            escape hatch for "this profile plus that one check".
        exclude_rules: Rule identifiers that never run under this profile, even
            when their category is active. Applied after ``include_rules``, so a
            rule named in both does not run.
        promotions: Severity floors by category: a finding in the category is
            raised to at least this severity. Never applied downward - a
            promotion that lowered a severity would be a demotion, and this
            field cannot express one.
        thresholds: The numbers the profile's rules judge against.
        missing: What the profile expects of missing data.
        blocking_severity: The severity at which
            :meth:`~aqrp.validation.report.ValidationReport.require_valid`
            refuses. ``FATAL`` for a permissive profile, ``ERROR`` for research,
            backtest and strict.

    Example:
        >>> profile = get_profile(ProfileName.RESEARCH)
        >>> profile.covers(FindingCategory.DATA_LEAKAGE)
        True
        >>> get_profile(ProfileName.MINIMAL).covers(FindingCategory.DATA_LEAKAGE)
        False
        >>> get_profile(ProfileName.STRICT).severity_for(FindingCategory.ANOMALY, Severity.WARNING)
        <Severity.ERROR: 'error'>
    """

    name: str
    description: str = ""
    categories: frozenset[FindingCategory] = field(default_factory=frozenset)
    include_rules: frozenset[str] = field(default_factory=frozenset)
    exclude_rules: frozenset[str] = field(default_factory=frozenset)
    promotions: tuple[tuple[FindingCategory, Severity], ...] = ()
    thresholds: Thresholds = field(default_factory=Thresholds)
    missing: MissingDataExpectation = field(default_factory=MissingDataExpectation)
    blocking_severity: Severity = Severity.FATAL

    def __post_init__(self) -> None:
        """Validate the profile.

        Raises:
            ValidationConfigError: If the name is empty, if the blocking
                severity is :attr:`~aqrp.validation.enums.Severity.PASS` - a
                gate that refuses on a passing check refuses everything - or if
                a promotion names a severity below a warning, which would be a
                demotion wearing a promotion's name.
        """
        if not self.name.strip():
            message = "a validation profile needs a name"
            raise ValidationConfigError(message, context={})
        if self.blocking_severity is Severity.PASS:
            message = "a validation gate cannot block on a passing check"
            raise ValidationConfigError(message, context={"profile": self.name})
        for category, severity in self.promotions:
            if severity < Severity.WARNING:
                message = "a profile promotion must raise a severity, not lower it"
                raise ValidationConfigError(
                    message,
                    context={
                        "profile": self.name,
                        "category": category.value,
                        "severity": severity.value,
                    },
                )

    def covers(self, category: FindingCategory) -> bool:
        """Return whether the profile's rules include a category.

        Args:
            category: The category to test.

        Returns:
            ``True`` when a rule of that category runs under this profile.
        """
        return category in self.categories

    def selects(self, rule_id: str, category: FindingCategory) -> bool:
        """Return whether one rule runs under this profile.

        Args:
            rule_id: The rule's stable identifier.
            category: The rule's category.

        Returns:
            ``True`` when the rule's category is covered or the rule is named in
            ``include_rules``, and it is not named in ``exclude_rules``.
            Exclusion wins, so that "this profile except that check" is always
            expressible.
        """
        if rule_id in self.exclude_rules:
            return False
        return rule_id in self.include_rules or self.covers(category)

    def severity_for(self, category: FindingCategory, declared: Severity) -> Severity:
        """Return the severity a finding carries under this profile.

        Args:
            category: The finding's category.
            declared: The severity the rule produced.

        Returns:
            The declared severity, raised to the category's floor where the
            profile declares one. Never lowered: a profile can decide that an
            anomaly is serious here and cannot decide that an inverted bar is
            not.
        """
        floor = next(
            (severity for promoted, severity in self.promotions if promoted is category),
            None,
        )
        if floor is None or declared >= floor or declared is Severity.PASS:
            return declared
        return floor

    def describe(self) -> dict[str, Any]:
        """Return the profile as a JSON-ready mapping.

        Returns:
            Every field, with categories and severities sorted so the rendering
            is stable across processes.
        """
        return {
            "name": self.name,
            "description": self.description,
            "categories": sorted(category.value for category in self.categories),
            "include_rules": sorted(self.include_rules),
            "exclude_rules": sorted(self.exclude_rules),
            "promotions": sorted(
                [category.value, severity.value] for category, severity in self.promotions
            ),
            "thresholds": self.thresholds.describe(),
            "missing": self.missing.describe(),
            "blocking_severity": self.blocking_severity.value,
        }

    def fingerprint(self) -> str:
        """Return a content digest of the profile.

        Returns:
            A hex digest over every field. Part of the validation configuration's
            identity, so that two reports claiming the same profile name can be
            checked rather than trusted - a caller may have built a profile of
            its own and called it ``research``.
        """
        return hash_value(self.describe())

    def with_categories(self, categories: Iterable[FindingCategory]) -> ValidationProfile:
        """Return a copy covering a different set of categories.

        Args:
            categories: The categories the copy checks.

        Returns:
            A new profile.
        """
        return ValidationProfile(
            name=self.name,
            description=self.description,
            categories=frozenset(categories),
            include_rules=self.include_rules,
            exclude_rules=self.exclude_rules,
            promotions=self.promotions,
            thresholds=self.thresholds,
            missing=self.missing,
            blocking_severity=self.blocking_severity,
        )


def _profiles() -> dict[str, ValidationProfile]:
    """Build the built-in profile table.

    Returns:
        Profile name to profile. Built by a function rather than written as a
        literal so that each profile is expressed as a set operation over the
        category groups above - which is what keeps ``BACKTEST`` from silently
        diverging from ``RESEARCH`` when a category is added.
    """
    minimal = ValidationProfile(
        name=ProfileName.MINIMAL.value,
        description="Structural integrity only: schema, timestamps, OHLC and price validity.",
        categories=frozenset(_STRUCTURAL),
        blocking_severity=Severity.FATAL,
    )
    standard = ValidationProfile(
        name=ProfileName.STANDARD.value,
        description="Structure plus series soundness: volume, missing data, panel and anomalies.",
        categories=_STRUCTURAL | _SERIES,
        blocking_severity=Severity.FATAL,
    )
    research = ValidationProfile(
        name=ProfileName.RESEARCH.value,
        description=(
            "Everything a dataset that will be fitted on must satisfy: features, labels, "
            "warm-up, splits, leakage and provenance. Errors block."
        ),
        categories=_STRUCTURAL | _SERIES | _RESEARCH,
        blocking_severity=Severity.ERROR,
    )
    backtest = ValidationProfile(
        name=ProfileName.BACKTEST.value,
        description=(
            "What a simulation must be able to trust: sessions and adjustment consistency "
            "required, the label surface omitted because a backtest dataset has none."
        ),
        categories=(_STRUCTURAL | _SERIES | _RESEARCH | _MARKET_TRUTH) - {FindingCategory.LABEL},
        blocking_severity=Severity.ERROR,
    )
    strict = ValidationProfile(
        name=ProfileName.STRICT.value,
        description="Every rule, with warnings promoted to errors.",
        categories=_STRUCTURAL | _SERIES | _RESEARCH | _MARKET_TRUTH,
        promotions=tuple(
            (category, Severity.ERROR)
            for category in sorted(FindingCategory, key=lambda item: item.value)
        ),
        blocking_severity=Severity.ERROR,
    )
    return {profile.name: profile for profile in (minimal, standard, research, backtest, strict)}


#: The built-in profiles, by name.
PROFILES: Final[Mapping[str, ValidationProfile]] = _profiles()


def profile_names() -> tuple[str, ...]:
    """Return the names of every built-in profile, in escalating order.

    Returns:
        The names, ordered from the most permissive to the strictest, which is
        the order a person reads a list of policies in.
    """
    order = [name.value for name in ProfileName]
    return tuple(name for name in order if name in PROFILES)


def get_profile(name: str | ProfileName) -> ValidationProfile:
    """Return a built-in profile by name.

    Args:
        name: The profile name, as a string or a
            :class:`~aqrp.validation.enums.ProfileName`.

    Returns:
        The profile.

    Raises:
        ValidationConfigError: If no built-in profile has that name. The
            available names are in the error, because a validation run
            misconfigured by a typo would otherwise fall back to some default
            and report a dataset as checked when it was checked differently.

    Example:
        >>> get_profile("standard").name
        'standard'
    """
    key = str(name.value if isinstance(name, ProfileName) else name).strip().lower()
    profile = PROFILES.get(key)
    if profile is None:
        message = "no such validation profile"
        raise ValidationConfigError(
            message, context={"profile": key, "available": list(profile_names())}
        )
    return profile
