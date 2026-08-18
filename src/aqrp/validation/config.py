"""What a validation run was asked to do, as one recordable value.

A :class:`ValidationConfig` is to a validation report what a
:class:`~aqrp.datasets.spec.DatasetSpec` is to a dataset: the thing that is
recorded, compared and rebuilt from. A report that said "the dataset is valid"
without saying what was checked, at what thresholds, and which rules were turned
off, would be a claim nobody could audit and everybody would repeat.

**A configuration is a profile plus explicit deviations from it.** The profile
carries the policy; the configuration records every place a caller departed from
it - a rule disabled, a severity overridden, a threshold moved. Both reach the
identity, so "we ran the research profile" is checkable rather than assertable.

**Deviations are named, never implied.** There is no "relaxed" flag that turns
off an unspecified set of rules. Disabling a check means naming it, which means
the report says which check was not run and a reviewer can ask why.

**It is deterministic and serialisable.** Every field is a value; sets are held
as sorted tuples so two configurations built in different orders fingerprint
identically; nothing is a callable, a live engine or a clock. That is what lets
a report identity be derived from configuration alone, and what lets a cache key
be trusted.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final

from aqrp.utils.hashing import hash_value
from aqrp.validation.enums import FindingCategory, ProfileName, Severity
from aqrp.validation.errors import ValidationConfigError
from aqrp.validation.findings import MAX_OCCURRENCES
from aqrp.validation.profiles import ValidationProfile, get_profile
from aqrp.validation.settings import MissingDataExpectation, Thresholds

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "CONFIG_ID_PREFIX",
    "ValidationConfig",
]

#: Prefix on every validation configuration identifier, so that one appearing in
#: a log line or a database column is recognisable without its column name.
CONFIG_ID_PREFIX: Final[str] = "vc-"


@dataclass(frozen=True, slots=True, kw_only=True)
class ValidationConfig:
    """Everything that decides what a validation run checks and how hard.

    Attributes:
        profile: The policy the run is held to.
        enabled_rules: Rule identifiers to run in addition to the profile's
            selection. Empty means "the profile decides", which is the usual
            case.
        disabled_rules: Rule identifiers never to run, whatever the profile
            says. Recorded in the report, because a check that was turned off is
            part of what the report means.
        severity_overrides: Explicit per-rule severities, applied after the
            profile's promotions and applied whether they raise or lower - this
            is the one place a caller can say "in this deployment that warning is
            an error", and the one place it is written down.
        thresholds: The numbers to judge against, defaulting to the profile's.
        missing: What the run expects of missing data, defaulting to the
            profile's.
        expected_frequency: The bar interval the timeline should hold, as a
            canonical timeframe such as ``1h``. Empty means "take it from the
            dataset's own specification", which is right whenever the caller has
            not deliberately declared something different.
        require_sessions: Refuse to skip the session rules when the dataset
            declares no market. Off by default: a dataset with no declared
            exchange is a dataset the session rules cannot judge, and inventing a
            calendar for it would produce confident findings about a venue nobody
            named.
        max_occurrences: How many individual positions each finding retains.
        raise_on_rule_error: Propagate an exception raised inside a rule instead
            of converting it into a finding. Off by default, because one rule
            meeting an unexpected shape must not suppress the other fifty; on for
            a caller that would rather fail than under-report.

    Example:
        >>> config = ValidationConfig.of("research")
        >>> config.profile.name
        'research'
        >>> config.config_id.startswith("vc-")
        True
        >>> ValidationConfig.of("research").config_id == config.config_id
        True
        >>> ValidationConfig.of("strict").config_id == config.config_id
        False
    """

    profile: ValidationProfile
    enabled_rules: tuple[str, ...] = ()
    disabled_rules: tuple[str, ...] = ()
    severity_overrides: tuple[tuple[str, Severity], ...] = ()
    thresholds: Thresholds = field(default_factory=Thresholds)
    missing: MissingDataExpectation = field(default_factory=MissingDataExpectation)
    expected_frequency: str = ""
    require_sessions: bool = False
    max_occurrences: int = MAX_OCCURRENCES
    raise_on_rule_error: bool = False

    def __post_init__(self) -> None:
        """Normalise the rule lists and validate the configuration.

        Raises:
            ValidationConfigError: If a rule identifier is named as both enabled
                and disabled - a contradiction with no correct resolution - or
                if the occurrence cap is not positive, which would produce
                findings that say something happened and refuse to say where.
        """
        object.__setattr__(self, "enabled_rules", _normalise(self.enabled_rules))
        object.__setattr__(self, "disabled_rules", _normalise(self.disabled_rules))
        object.__setattr__(
            self,
            "severity_overrides",
            tuple(sorted(((str(rule), severity) for rule, severity in self.severity_overrides))),
        )
        clash = sorted(set(self.enabled_rules) & set(self.disabled_rules))
        if clash:
            message = "a rule cannot be both enabled and disabled"
            raise ValidationConfigError(message, context={"rules": clash})
        if self.max_occurrences <= 0:
            message = "a finding must be allowed to retain at least one position"
            raise ValidationConfigError(message, context={"max_occurrences": self.max_occurrences})

    @classmethod
    def of(
        cls,
        profile: str | ProfileName | ValidationProfile = ProfileName.STANDARD,
        **overrides: Any,
    ) -> ValidationConfig:
        """Build a configuration from a profile name and explicit deviations.

        Args:
            profile: The profile, by name or as a value.
            **overrides: Any other field of the configuration.

        Returns:
            The configuration, with the thresholds and missing-data expectation
            taken from the profile unless the caller supplied their own.

        Raises:
            ValidationConfigError: If the profile name is unknown, or if an
                override names a field the configuration does not hold - a typo
                in a field name would otherwise be a setting that silently did
                nothing.

        Example:
            >>> ValidationConfig.of("minimal", require_sessions=True).require_sessions
            True
        """
        resolved = profile if isinstance(profile, ValidationProfile) else get_profile(profile)
        permitted = {
            "enabled_rules",
            "disabled_rules",
            "severity_overrides",
            "thresholds",
            "missing",
            "expected_frequency",
            "require_sessions",
            "max_occurrences",
            "raise_on_rule_error",
        }
        unknown = sorted(set(overrides) - permitted)
        if unknown:
            message = "a validation configuration holds no such setting"
            raise ValidationConfigError(
                message, context={"settings": unknown, "available": sorted(permitted)}
            )
        overrides.setdefault("thresholds", resolved.thresholds)
        overrides.setdefault("missing", resolved.missing)
        return cls(profile=resolved, **overrides)

    def is_enabled(self, rule_id: str, category: FindingCategory) -> bool:
        """Return whether one rule runs under this configuration.

        Args:
            rule_id: The rule's stable identifier.
            category: The rule's category.

        Returns:
            ``False`` when the caller disabled the rule, ``True`` when the caller
            enabled it explicitly, and otherwise whatever the profile decides.
            The caller's disable wins over everything, so "run the strict profile
            without the anomaly rules" needs no new profile.
        """
        if rule_id in self.disabled_rules:
            return False
        if rule_id in self.enabled_rules:
            return True
        return self.profile.selects(rule_id, category)

    def severity_for(self, rule_id: str, category: FindingCategory, declared: Severity) -> Severity:
        """Return the severity a finding carries under this configuration.

        Args:
            rule_id: The rule that produced the finding.
            category: The finding's category.
            declared: The severity the rule produced.

        Returns:
            The caller's explicit override where one names this rule, otherwise
            the profile's promotion of the declared severity. The override is
            consulted last so that a deployment which has decided a particular
            check is advisory can say so, and the report records that it did.
        """
        for rule, severity in self.severity_overrides:
            if rule == rule_id:
                return severity
        return self.profile.severity_for(category, declared)

    def with_overrides(self, **overrides: Any) -> ValidationConfig:
        """Return a copy with fields replaced.

        Args:
            **overrides: The fields to change.

        Returns:
            A new configuration.

        Raises:
            TypeError: If an override names a field the configuration does not
                hold.
        """
        return replace(self, **overrides)

    def describe(self) -> dict[str, Any]:
        """Return the configuration as a JSON-ready mapping.

        Returns:
            Every field, including the resolved profile. What a report renders
            and a record stores, and the input the identity is derived from.
        """
        return {
            "profile": self.profile.describe(),
            "enabled_rules": list(self.enabled_rules),
            "disabled_rules": list(self.disabled_rules),
            "severity_overrides": [
                [rule, severity.value] for rule, severity in self.severity_overrides
            ],
            "thresholds": self.thresholds.describe(),
            "missing": self.missing.describe(),
            "expected_frequency": self.expected_frequency,
            "require_sessions": self.require_sessions,
            "max_occurrences": self.max_occurrences,
            "raise_on_rule_error": self.raise_on_rule_error,
        }

    def fingerprint(self) -> str:
        """Return a content digest of the configuration.

        Returns:
            A hex digest over every field. Two configurations that would check
            the same things in the same way fingerprint identically, whatever
            order their rule lists were built in.
        """
        return hash_value(self.describe())

    @property
    def config_id(self) -> str:
        """Return the deterministic configuration identifier.

        Returns:
            The fingerprint under the :data:`CONFIG_ID_PREFIX`. Stable across
            processes and machines: it is derived from the configuration's
            content and from nothing else, so a scheduler can name a run before
            it has one.
        """
        return f"{CONFIG_ID_PREFIX}{self.fingerprint()}"

    def lines(self) -> list[str]:
        """Return the configuration as human-readable lines.

        Returns:
            A header naming the profile and the identifier, then one line per
            deviation from the profile. A configuration that deviated from its
            profile in no way says so, which is the common case and the one
            worth being able to see at a glance.
        """
        head = [f"{self.config_id} ({self.profile.name})", f"  {self.profile.description}"]
        deviations: list[str] = []
        if self.enabled_rules:
            deviations.append(f"  additionally enabled: {', '.join(self.enabled_rules)}")
        if self.disabled_rules:
            deviations.append(f"  disabled: {', '.join(self.disabled_rules)}")
        for rule, severity in self.severity_overrides:
            deviations.append(f"  severity override: {rule} -> {severity.value}")
        if self.thresholds.fingerprint() != self.profile.thresholds.fingerprint():
            deviations.append("  thresholds differ from the profile's")
        if self.missing.fingerprint() != self.profile.missing.fingerprint():
            deviations.append("  missing-data expectation differs from the profile's")
        if self.expected_frequency:
            deviations.append(f"  expected frequency: {self.expected_frequency}")
        return head + (deviations or ["  no deviation from the profile"])


def _normalise(values: Iterable[str]) -> tuple[str, ...]:
    """Return rule identifiers de-duplicated and sorted.

    Args:
        values: The identifiers, in any order.

    Returns:
        The distinct identifiers, sorted. Sorted rather than order-preserving
        because the order a caller listed two disabled rules in is not part of
        what the run does, and letting it into the fingerprint would give one
        configuration two identities.
    """
    return tuple(sorted({str(value).strip() for value in values if str(value).strip()}))


def resolve_config(
    config: ValidationConfig | str | ProfileName | None,
    *,
    defaults: Mapping[str, Any] | None = None,
) -> ValidationConfig:
    """Return a configuration from whatever a caller supplied.

    Args:
        config: A configuration, a profile name, or ``None`` for the standard
            profile.
        defaults: Overrides applied when a profile name or ``None`` was given,
            and ignored when a full configuration was - a caller that built a
            configuration has already decided, and silently amending it would
            make the recorded identity wrong.

    Returns:
        The configuration.

    Raises:
        ValidationConfigError: If a profile name is unknown or a default names a
            setting the configuration does not hold.

    Example:
        >>> resolve_config(None).profile.name
        'standard'
        >>> resolve_config("strict").profile.name
        'strict'
    """
    if isinstance(config, ValidationConfig):
        return config
    name = config if config is not None else ProfileName.STANDARD
    return ValidationConfig.of(name, **dict(defaults or {}))
