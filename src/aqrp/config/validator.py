"""Semantic configuration validation.

Pydantic validates *shape*: types, ranges, required fields, and the per-section
rules declared on the models. What it cannot express well is the class of
problem that only appears when several settings are read together, or when a
setting is compared against the machine it will run on:

* eight workers configured on a two-core host;
* caching enabled in a profile that promises determinism;
* file logging enabled with every sink disabled, so a run produces no record;
* an API bound to every interface while authentication does not yet exist.

None of those is a type error, and every one of them has produced a wasted run
somewhere. :class:`ConfigValidator` collects them as a graded report rather than
raising on the first: an operator fixing a deployment wants the whole list.

The distinction the report draws:

``ERROR``
    The configuration is wrong. Start-up refuses.
``WARNING``
    The configuration is legal but probably not what was meant. Start-up
    proceeds and says so.
``INFO``
    Worth knowing when reading a run's log afterwards.
"""

from __future__ import annotations

import enum
import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from aqrp.config.profiles import Profile
from aqrp.core.errors import ConfigurationError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.config.environment import EnvironmentInfo
    from aqrp.config.models import PlatformConfig

__all__ = ["ConfigValidator", "Severity", "ValidationIssue", "ValidationReport"]

#: Workers beyond this multiple of the host's cores are treated as a mistake:
#: oversubscription past it slows a CPU-bound sweep rather than speeding it.
_OVERSUBSCRIPTION_FACTOR = 2

#: A slow-operation threshold above this is unlikely to fire at all, which makes
#: the promotion-to-WARNING mechanism inert.
_MAX_USEFUL_SLOW_SECONDS = 300.0


class Severity(enum.StrEnum):
    """How seriously to take a configuration finding."""

    ERROR = "error"
    """The configuration is wrong; start-up refuses."""

    WARNING = "warning"
    """Legal, but probably not intended."""

    INFO = "info"
    """Worth recording, no action needed."""


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """One finding about a configuration.

    Attributes:
        severity: How seriously to take it.
        setting: Dotted path of the setting concerned.
        message: What is wrong, in one sentence.
        remedy: What to do about it. Required for errors and warnings - a
            finding an operator cannot act on is noise.
    """

    severity: Severity
    setting: str
    message: str
    remedy: str = ""

    def __str__(self) -> str:
        """Render as ``SEVERITY setting: message (remedy)``."""
        suffix = f" ({self.remedy})" if self.remedy else ""
        return f"{self.severity.upper()} {self.setting}: {self.message}{suffix}"


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """Every finding about one configuration.

    Attributes:
        issues: The findings, in discovery order.
        profile: The profile that was validated.
    """

    issues: tuple[ValidationIssue, ...] = ()
    profile: str = ""
    checks_run: int = 0
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        """Return the findings that refuse start-up."""
        return tuple(issue for issue in self.issues if issue.severity is Severity.ERROR)

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        """Return the findings that permit start-up but deserve attention."""
        return tuple(issue for issue in self.issues if issue.severity is Severity.WARNING)

    @property
    def ok(self) -> bool:
        """Return whether the configuration may be used."""
        return not self.errors

    def raise_if_invalid(self) -> None:
        """Refuse the configuration if any finding is an error.

        Raises:
            ConfigurationError: If the report holds errors. Every error is
                listed at once, because fixing a deployment one message per
                start-up attempt is intolerable.
        """
        if self.ok:
            return
        message = "configuration failed semantic validation"
        raise ConfigurationError(
            message,
            context={
                "profile": self.profile,
                "errors": [str(issue) for issue in self.errors],
                "warnings": [str(issue) for issue in self.warnings],
            },
        )

    def summary(self) -> str:
        """Return a one-line summary for a log record or the CLI.

        Returns:
            A sentence stating what was checked and what was found.
        """
        if self.ok and not self.warnings:
            return f"configuration OK: {self.checks_run} checks, 0 findings"
        return (
            f"configuration: {len(self.errors)} error(s), "
            f"{len(self.warnings)} warning(s) across {self.checks_run} checks"
        )


class ConfigValidator:
    """Checks a configuration for problems that are not type errors.

    Example:
        >>> from pathlib import Path
        >>> from aqrp.config.models import PathsConfig, PlatformConfig
        >>> # An absolute root, as the loader always produces: a relative one is
        >>> # itself a finding, since it makes output location depend on the
        >>> # process working directory.
        >>> config = PlatformConfig(paths=PathsConfig(root=Path.cwd()))
        >>> report = ConfigValidator().validate(config)
        >>> report.ok
        True
        >>> report.summary()
        'configuration OK: 6 checks, 0 findings'
    """

    def __init__(self, *, environment: EnvironmentInfo | None = None) -> None:
        """Initialise the validator.

        Args:
            environment: What is known about the surroundings, used for the
                checks that compare a setting against the host. Omitting it
                skips those checks rather than guessing.
        """
        self._environment = environment

    def validate(self, config: PlatformConfig) -> ValidationReport:
        """Check a configuration and return every finding.

        Args:
            config: The validated configuration tree.

        Returns:
            The graded report.
        """
        issues: list[ValidationIssue] = []
        checks = 0

        for check in (
            self._check_workers,
            self._check_determinism,
            self._check_logging,
            self._check_api,
            self._check_telemetry,
            self._check_paths,
        ):
            checks += 1
            issues.extend(check(config))

        return ValidationReport(
            issues=tuple(issues), profile=config.profile.value, checks_run=checks
        )

    def _check_workers(self, config: PlatformConfig) -> Sequence[ValidationIssue]:
        """Check the worker count against the host and the profile."""
        issues: list[ValidationIssue] = []
        workers = config.research.max_workers

        if config.profile.is_deterministic and workers > 1:
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    setting="research.max_workers",
                    message=(
                        f"the {config.profile.value} profile promises deterministic "
                        f"execution, which {workers} workers cannot provide"
                    ),
                    remedy="set research.max_workers to 1",
                )
            )

        cores = (self._environment.cpu_count if self._environment else os.cpu_count()) or 1
        if workers > cores * _OVERSUBSCRIPTION_FACTOR:
            issues.append(
                ValidationIssue(
                    severity=Severity.WARNING,
                    setting="research.max_workers",
                    message=(
                        f"{workers} workers on a {cores}-core host will contend, not parallelise"
                    ),
                    remedy=f"reduce to at most {cores}",
                )
            )
        return issues

    def _check_determinism(self, config: PlatformConfig) -> Sequence[ValidationIssue]:
        """Check that a profile promising determinism is configured for it."""
        if not config.profile.is_deterministic:
            return ()
        if not config.research.cache_enabled:
            return ()
        return (
            ValidationIssue(
                severity=Severity.ERROR,
                setting="research.cache_enabled",
                message=(
                    f"cached artefacts from a previous run make the "
                    f"{config.profile.value} profile non-reproducible"
                ),
                remedy="set research.cache_enabled to false",
            ),
        )

    def _check_logging(self, config: PlatformConfig) -> Sequence[ValidationIssue]:
        """Check that a run will leave some record of itself."""
        issues: list[ValidationIssue] = []
        logging = config.logging
        sinks = (
            logging.console,
            logging.application_file,
            logging.error_file,
            logging.research_file,
            logging.experiment_file,
            logging.performance_file,
        )
        if not any(sink.enabled for sink in sinks):
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    setting="logging",
                    message="every logging sink is disabled, so a run would leave no record",
                    remedy="enable at least logging.console or logging.error_file",
                )
            )
        elif not logging.error_file.enabled and config.profile.keeps_output:
            issues.append(
                ValidationIssue(
                    severity=Severity.WARNING,
                    setting="logging.error_file",
                    message="errors will not be collected into their own file",
                    remedy="enable logging.error_file so an incident review has one file to read",
                )
            )

        if logging.level == "DEBUG" and config.profile.is_production:
            issues.append(
                ValidationIssue(
                    severity=Severity.WARNING,
                    setting="logging.level",
                    message="DEBUG volume in production costs disk and buries incident records",
                    remedy="set logging.level to INFO",
                )
            )
        return issues

    def _check_api(self, config: PlatformConfig) -> Sequence[ValidationIssue]:
        """Check the API exposure settings."""
        if not config.api.enabled:
            return ()
        issues: list[ValidationIssue] = []
        if config.api.host not in {"127.0.0.1", "localhost", "::1"}:
            issues.append(
                ValidationIssue(
                    severity=Severity.WARNING,
                    setting="api.host",
                    message=(
                        "the research API exposes unpublished results and is bound beyond loopback"
                    ),
                    remedy="bind to 127.0.0.1 and put a reverse proxy with authentication in front",
                )
            )
        if config.api.cors_origins and not config.profile.is_production:
            issues.append(
                ValidationIssue(
                    severity=Severity.INFO,
                    setting="api.cors_origins",
                    message=f"{len(config.api.cors_origins)} cross-origin caller(s) permitted",
                )
            )
        return issues

    def _check_telemetry(self, config: PlatformConfig) -> Sequence[ValidationIssue]:
        """Check that the instrumentation settings are coherent."""
        issues: list[ValidationIssue] = []
        telemetry = config.telemetry

        if telemetry.performance_logging and not telemetry.metrics_enabled:
            issues.append(
                ValidationIssue(
                    severity=Severity.WARNING,
                    setting="telemetry.metrics_enabled",
                    message=(
                        "performance records will be written but never aggregated, "
                        "because metrics collection is off"
                    ),
                    remedy="enable telemetry.metrics_enabled",
                )
            )
        if telemetry.slow_operation_seconds > _MAX_USEFUL_SLOW_SECONDS:
            issues.append(
                ValidationIssue(
                    severity=Severity.WARNING,
                    setting="telemetry.slow_operation_seconds",
                    message="the threshold is so high that no operation will be flagged as slow",
                    remedy=f"set it below {_MAX_USEFUL_SLOW_SECONDS:g} seconds",
                )
            )
        if config.profile is Profile.BENCHMARK and not telemetry.metrics_enabled:
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    setting="telemetry.metrics_enabled",
                    message="the benchmark profile exists to measure, and measurement is disabled",
                    remedy="enable telemetry.metrics_enabled",
                )
            )
        return issues

    def _check_paths(self, config: PlatformConfig) -> Sequence[ValidationIssue]:
        """Check that the configured paths are usable."""
        issues: list[ValidationIssue] = []
        paths = config.paths

        if not paths.root.is_absolute():
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    setting="paths.root",
                    message="the project root is relative, so output location depends on the "
                    "process working directory",
                    remedy="the loader resolves this; a relative value here means it was bypassed",
                )
            )
        if paths.var_dir == paths.datasets_dir:
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    setting="paths.datasets_dir",
                    message="datasets share the runtime output directory, which is safe to delete",
                    remedy="point paths.datasets_dir outside paths.var_dir",
                )
            )
        return issues
