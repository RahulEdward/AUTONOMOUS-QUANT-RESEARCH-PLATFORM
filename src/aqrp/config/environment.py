"""Environment detection.

Where is this process actually running? The answer changes several defaults and,
more importantly, changes what an operator needs to be told when something goes
wrong: "the workspace is not writable" means something different inside a
read-only container layer than it does on a laptop.

Detection is *advisory*. It never overrides an explicit setting - it only
supplies a default profile when nothing else selected one, and enriches
diagnostics. A platform that silently reconfigured itself based on a guess about
its surroundings would be unpredictable in exactly the situation where
predictability matters most.

Everything here reads the environment mapping it is given, so the whole module
is testable without touching the process.
"""

from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Self

from aqrp.config.profiles import Profile

__all__ = ["EnvironmentInfo", "detect_environment"]

#: Variables set by the common CI providers. Presence of any one is taken as
#: evidence that this is an automated run.
_CI_MARKERS: tuple[str, ...] = (
    "CI",
    "CONTINUOUS_INTEGRATION",
    "GITHUB_ACTIONS",
    "GITLAB_CI",
    "JENKINS_URL",
    "BUILDKITE",
    "TF_BUILD",
    "TEAMCITY_VERSION",
    "CIRCLECI",
)

#: Paths whose existence indicates a container runtime.
_CONTAINER_MARKERS: tuple[str, ...] = ("/.dockerenv", "/run/.containerenv")

#: Modules whose presence in ``sys.modules`` indicates an interactive session.
_NOTEBOOK_MODULES: tuple[str, ...] = ("ipykernel", "IPython")


@dataclass(frozen=True, slots=True)
class EnvironmentInfo:
    """What could be determined about the surroundings.

    Attributes:
        in_ci: Whether an automated build system is running this.
        in_container: Whether the process is inside a container.
        in_notebook: Whether an interactive kernel is driving it.
        in_virtualenv: Whether a virtual environment is active.
        is_tty: Whether standard output is a terminal. Decides whether ANSI
            colour is appropriate, which is not something to guess at.
        hostname: The machine's name.
        platform: Operating system summary.
        python_version: Interpreter version.
        cpu_count: Logical processors available.
        user: The account the process runs as.
        markers: Which detection markers fired, so a wrong inference can be
            explained rather than argued with.

    Example:
        >>> info = detect_environment(environ={"CI": "true"})
        >>> info.in_ci
        True
        >>> info.suggested_profile
        <Profile.TESTING: 'testing'>
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    in_ci: bool = False
    in_container: bool = False
    in_notebook: bool = False
    in_virtualenv: bool = False
    is_tty: bool = False
    hostname: str = ""
    platform: str = ""
    python_version: str = ""
    cpu_count: int = 1
    user: str = ""
    markers: tuple[str, ...] = ()
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    @property
    def suggested_profile(self) -> Profile:
        """Return the profile to assume when nothing else selected one.

        Returns:
            ``testing`` under CI - an automated build must not accidentally
            write to a shared store; ``research`` in a notebook, where the
            session's output is meant to be kept; ``development`` otherwise.

            Deliberately never ``production``. A guess must not be able to
            promote a process to the profile with the strictest consequences,
            so production is always selected explicitly.
        """
        if self.in_ci:
            return Profile.TESTING
        if self.in_notebook:
            return Profile.RESEARCH
        return Profile.DEVELOPMENT

    @property
    def supports_colour(self) -> bool:
        """Return whether ANSI colour is appropriate for this output stream.

        CI logs are captured to files, where escape sequences are noise, so
        colour is suppressed there even when the stream reports as a terminal.
        """
        return self.is_tty and not self.in_ci

    def describe(self) -> dict[str, Any]:
        """Return the block recorded in run manifests and diagnostics.

        Returns:
            A JSON-ready mapping. Included in the run manifest because "which
            machine produced this?" is a question every performance comparison
            eventually asks.
        """
        return {
            "hostname": self.hostname,
            "platform": self.platform,
            "python_version": self.python_version,
            "cpu_count": self.cpu_count,
            "user": self.user,
            "in_ci": self.in_ci,
            "in_container": self.in_container,
            "in_notebook": self.in_notebook,
            "in_virtualenv": self.in_virtualenv,
            "markers": list(self.markers),
        }

    @classmethod
    def unknown(cls) -> Self:
        """Return a neutral instance for callers that cannot detect anything.

        Returns:
            An instance whose every flag is ``False``, which suggests
            ``development`` - the profile that cannot cause damage.
        """
        return cls()


def detect_environment(
    *,
    environ: dict[str, str] | None = None,
    check_filesystem: bool = True,
) -> EnvironmentInfo:
    """Determine what can be established about the surroundings.

    Args:
        environ: Environment mapping to read; defaults to the process
            environment. Injectable so the whole detector is testable without
            mutating global state.
        check_filesystem: Probe for container marker files. Set to ``False`` in
            a test that must not touch the filesystem.

    Returns:
        What was determined, with the markers that fired.
    """
    source = environ if environ is not None else dict(os.environ)
    markers: list[str] = []

    in_ci = False
    for name in _CI_MARKERS:
        if source.get(name):
            in_ci = True
            markers.append(f"env:{name}")

    in_container = False
    if check_filesystem:
        for marker in _CONTAINER_MARKERS:
            if Path(marker).exists():
                in_container = True
                markers.append(f"file:{marker}")
    if source.get("KUBERNETES_SERVICE_HOST"):
        in_container = True
        markers.append("env:KUBERNETES_SERVICE_HOST")

    in_notebook = any(name in sys.modules for name in _NOTEBOOK_MODULES)
    if in_notebook:
        markers.append("module:ipykernel")

    # `sys.prefix != sys.base_prefix` is true inside a venv; VIRTUAL_ENV covers
    # the case where the venv was activated but the interpreter is the system
    # one, which happens with some task runners.
    in_virtualenv = sys.prefix != sys.base_prefix or bool(source.get("VIRTUAL_ENV"))
    if in_virtualenv:
        markers.append("venv")

    return EnvironmentInfo(
        in_ci=in_ci,
        in_container=in_container,
        in_notebook=in_notebook,
        in_virtualenv=in_virtualenv,
        is_tty=_is_tty(),
        hostname=platform.node(),
        platform=platform.platform(terse=True),
        python_version=platform.python_version(),
        cpu_count=os.cpu_count() or 1,
        user=source.get("USER") or source.get("USERNAME") or "",
        markers=tuple(markers),
    )


def _is_tty() -> bool:
    """Return whether standard output is an interactive terminal.

    Returns:
        ``True`` when the stream reports as a terminal. A redirected or closed
        stream returns ``False`` rather than raising, so detection never
        becomes the reason a process fails to start.
    """
    try:
        return bool(sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False
