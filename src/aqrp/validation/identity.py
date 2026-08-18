"""Which validation this was, and which run of it.

A validation report is worth storing only if two runs that checked the same
dataset in the same way can be recognised as the same answer. That needs an
identity, and the identity has to be derived from the *inputs* rather than from
the outputs or from the clock.

**The identity covers four things.** The dataset - both which dataset and which
build of it - the profile, the whole configuration, and the versions of every
rule that ran. Change any of them and the report is a different answer to a
different question; change none and it is the same answer, whoever ran it and
whenever.

**Time is not one of them.** A report records when it was produced, and that
timestamp is excluded from the identity and from every fingerprint. A report
whose identity moved every time it was regenerated could not be cached, could not
be compared, and could not be used to show that a dataset had not changed - which
is most of what a validation record is for.

**The findings are not one of them either.** Two runs over the same inputs
produce the same findings, so including them would add nothing; and a report
whose identity depended on its own contents could not be looked up *before* the
run, which is exactly when a cache needs to look it up.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from aqrp.datasets.identity import DatasetIdentity
    from aqrp.validation.config import ValidationConfig

__all__ = [
    "REPORT_ID_PREFIX",
    "VALIDATION_ENGINE_VERSION",
    "ValidationIdentity",
    "derive_identity",
]

#: The validation engine's own version. Bumped when a change to this package
#: could alter what a run reports for an unchanged dataset under an unchanged
#: configuration: a change to how findings are ordered, how severities are
#: promoted, or how a rule set is selected. It is in every report identity and in
#: every cache key, so a report produced by a different engine is never mistaken
#: for one produced by this.
VALIDATION_ENGINE_VERSION: Final[str] = "1.0.0"

#: Prefix on every validation report identifier.
REPORT_ID_PREFIX: Final[str] = "vr-"


@dataclass(frozen=True, slots=True, kw_only=True)
class ValidationIdentity:
    """What a validation run was, as identifiers a record can be keyed on.

    Attributes:
        report_id: The deterministic identifier of this validation, prefixed
            ``vr-``. Two runs over one dataset build with one configuration and
            one rule set share it.
        config_id: The configuration's own identifier.
        dataset_id: Which dataset was checked.
        dataset_version: Which build of it.
        profile: The profile's name.
        ruleset_fingerprint: A digest over every rule's definition and version.
        engine_version: This package's version.

    Example:
        >>> identity = ValidationIdentity(
        ...     report_id="vr-abc",
        ...     config_id="vc-def",
        ...     dataset_id="ds-1",
        ...     dataset_version="1.0.0+aaaa",
        ...     profile="research",
        ...     ruleset_fingerprint="rrr",
        ... )
        >>> str(identity)
        'vr-abc (research) over ds-1 @ 1.0.0+aaaa'
    """

    report_id: str
    config_id: str
    dataset_id: str
    dataset_version: str
    profile: str
    ruleset_fingerprint: str
    engine_version: str = VALIDATION_ENGINE_VERSION

    def is_same_validation(self, other: ValidationIdentity) -> bool:
        """Return whether two identities describe one validation.

        Args:
            other: The identity to compare against.

        Returns:
            ``True`` when the report identifiers match, which means the same
            dataset build was checked under the same configuration by the same
            rules.
        """
        return self.report_id == other.report_id

    def describe(self) -> dict[str, Any]:
        """Return the identity as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "report_id": self.report_id,
            "config_id": self.config_id,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "profile": self.profile,
            "ruleset_fingerprint": self.ruleset_fingerprint,
            "engine_version": self.engine_version,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.report_id} ({self.profile}) over {self.dataset_id} @ {self.dataset_version}"


def derive_identity(
    dataset: DatasetIdentity,
    config: ValidationConfig,
    ruleset_fingerprint: str,
    *,
    engine_version: str = VALIDATION_ENGINE_VERSION,
    scope: str = "",
) -> ValidationIdentity:
    """Derive a validation report's identity from what the run was asked to do.

    Args:
        dataset: The identity of the dataset under validation.
        config: The configuration the run was asked for.
        ruleset_fingerprint: A digest over every rule's definition and version,
            from :meth:`~aqrp.validation.rules.RuleRegistry.fingerprint`.
        engine_version: This package's version, overridable so that a caller can
            prove the version reaches the identity.
        scope: A description of the row window, for a partial validation. Empty
            for a whole-dataset run. Part of the identity because a run over a
            range has not checked what a run over the whole dataset checked, and
            two reports claiming one identifier must mean one thing.

    Returns:
        The identity.

    Example:
        >>> from aqrp.datasets.identity import DatasetIdentity
        >>> from aqrp.validation.config import ValidationConfig
        >>> dataset = DatasetIdentity(
        ...     dataset_id="ds-1",
        ...     dataset_version="1.0.0+aaaa",
        ...     spec_fingerprint="s",
        ...     schema_fingerprint="c",
        ...     source_fingerprint="o",
        ...     content_fingerprint="d",
        ... )
        >>> config = ValidationConfig.of("standard")
        >>> first = derive_identity(dataset, config, "rules")
        >>> second = derive_identity(dataset, config, "rules")
        >>> first.report_id == second.report_id
        True
        >>> derive_identity(dataset, config, "other").report_id == first.report_id
        False
    """
    digest = hash_value(
        {
            "engine": engine_version,
            "dataset_id": dataset.dataset_id,
            "dataset_version": dataset.dataset_version,
            "config": config.fingerprint(),
            "profile": config.profile.name,
            "rules": ruleset_fingerprint,
            "scope": scope,
        }
    )
    return ValidationIdentity(
        report_id=f"{REPORT_ID_PREFIX}{digest}",
        config_id=config.config_id,
        dataset_id=dataset.dataset_id,
        dataset_version=dataset.dataset_version,
        profile=config.profile.name,
        ruleset_fingerprint=ruleset_fingerprint,
        engine_version=engine_version,
    )
