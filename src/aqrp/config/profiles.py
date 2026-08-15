"""Configuration profiles.

A profile names the *intent* of an environment, not a machine. The set is
closed, because every additional profile multiplies the number of untested
configurations.

Five exist:

===============  ==========================================================
``development``  Aggressive logging, no external side effects, fast failure.
``testing``      Deterministic and hermetic: fixed seed, in-memory stores,
                 no file logging, no plugin discovery.
``research``     Interactive and exploratory: full logging, caching on,
                 parallelism on, durable output. The profile a researcher
                 actually works in, and the reason this set is five rather
                 than three - see ADR-0006.
``benchmark``    Measurement: deterministic, single-threaded, caching off,
                 instrumentation on. Anything that would perturb a timing
                 measurement is disabled.
``production``   Conservative logging, durable output, strict validation.
===============  ==========================================================

The default is ``development``: it is the only profile whose accidental
selection cannot damage anything or silently produce a result someone trusts.
"""

from __future__ import annotations

import enum
import os

from aqrp.core.constants import DEFAULT_PROFILE, ENV_PROFILE
from aqrp.core.errors import ConfigurationError

__all__ = ["Profile", "resolve_profile"]


class Profile(enum.StrEnum):
    """The environment a platform instance is running as."""

    DEVELOPMENT = "development"
    """A developer's machine. Verbose, single-worker, no shared resources."""

    TESTING = "testing"
    """An automated test run. Hermetic and deterministic by construction."""

    RESEARCH = "research"
    """Interactive research. Durable output, caching and parallelism on.

    Distinct from ``development`` because a research run produces results
    someone will act on: its output is kept, its experiments are recorded, and
    its seed is fixed. Distinct from ``production`` because a researcher may
    change settings between runs, which a served deployment may not.
    """

    BENCHMARK = "benchmark"
    """Performance measurement.

    Everything that would perturb a timing measurement is disabled: caching,
    parallelism and file logging. Deterministic, so two runs measure the same
    work rather than two different amounts of it.
    """

    PRODUCTION = "production"
    """A scheduled or served deployment producing results others rely on."""

    @property
    def is_production(self) -> bool:
        """Return whether this profile carries production guarantees.

        Used by code paths that must behave more strictly in production - for
        example refusing to start when a secret is unset rather than warning.
        """
        return self is Profile.PRODUCTION

    @property
    def is_deterministic(self) -> bool:
        """Return whether the profile guarantees reproducible execution.

        ``testing`` and ``benchmark`` both require that two runs do identical
        work: the first so a suite cannot flake, the second so a measurement
        means something. Both therefore forbid caching across runs and
        non-deterministic parallelism.
        """
        return self in {Profile.TESTING, Profile.BENCHMARK}

    @property
    def keeps_output(self) -> bool:
        """Return whether artefacts from a run are meant to survive it.

        ``testing`` and ``benchmark`` produce disposable output; the other
        three produce results someone may come back to, which is what decides
        whether experiment records are written durably.
        """
        return self in {Profile.DEVELOPMENT, Profile.RESEARCH, Profile.PRODUCTION}

    @property
    def config_filename(self) -> str:
        """Return the profile overlay filename, for example ``research.yaml``."""
        return f"{self.value}.yaml"


def resolve_profile(explicit: str | Profile | None = None) -> Profile:
    """Determine which profile to run as.

    Resolution order, most explicit first:

    1. the ``explicit`` argument (a CLI flag or a test fixture);
    2. the ``AQRP_PROFILE`` environment variable;
    3. ``development``.

    Args:
        explicit: Profile requested by the caller.

    Returns:
        The resolved profile.

    Raises:
        ConfigurationError: If a requested profile is not one of the five. The
            valid names are listed in the error, because this failure almost
            always happens in a deployment script where the operator cannot see
            the enum.
    """
    candidate = explicit if explicit is not None else os.environ.get(ENV_PROFILE, DEFAULT_PROFILE)
    if isinstance(candidate, Profile):
        return candidate
    try:
        return Profile(str(candidate).strip().lower())
    except ValueError as exc:
        message = "unknown configuration profile"
        raise ConfigurationError(
            message,
            context={
                "requested": candidate,
                "valid": [profile.value for profile in Profile],
                "env_var": ENV_PROFILE,
            },
            cause=exc,
        ) from exc
