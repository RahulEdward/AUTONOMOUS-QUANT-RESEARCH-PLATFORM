"""Shared fixtures.

Three principles govern everything here, and they are the reason the suite can
be trusted:

* **Hermetic.** No test reads or writes outside its own ``tmp_path``, and no
  test depends on the developer's environment. The ``clean_environment``
  fixture strips every ``AQRP_*`` variable, so a developer with
  ``AQRP_PROFILE=production`` exported does not get different results from CI.
* **Isolated.** Logging and log context are global state. They are reset around
  every test, because a leaked handler makes an unrelated test fail later and
  somewhere else, which is the most expensive kind of failure to diagnose.
* **Deterministic.** Time and randomness are injected. A test that reads the
  wall clock is a test that fails on a leap second at 3 a.m.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from aqrp.config.models import PathsConfig, PlatformConfig
from aqrp.config.profiles import Profile
from aqrp.core.clock import FrozenClock
from aqrp.core.container import Container
from aqrp.core.determinism import SeedScope
from aqrp.observability.logging.context import clear_context
from aqrp.observability.logging.setup import shutdown_logging
from aqrp.observability.metrics import MetricsRegistry

if TYPE_CHECKING:
    from collections.abc import Iterator

#: Fixed instant used wherever a test needs "now". Chosen to be unambiguous in
#: any timezone reading and far from a DST boundary.
FIXED_NOW = datetime(2026, 8, 3, 14, 15, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove platform environment variables for the duration of a test.

    Args:
        monkeypatch: pytest's environment patcher.
    """
    import os  # noqa: PLC0415 - only needed to enumerate the live environment

    for name in list(os.environ):
        if name.startswith("AQRP_"):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def reset_observability() -> Iterator[None]:
    """Reset logging and log context around every test.

    Yields:
        Control to the test, then tears down the global logging topology.
    """
    clear_context()
    yield
    shutdown_logging()
    clear_context()


@pytest.fixture(scope="session")
def project_root() -> Path:
    """Return the repository root.

    Returns:
        The directory holding ``pyproject.toml``.
    """
    return Path(__file__).resolve().parent.parent


@pytest.fixture
def frozen_clock() -> FrozenClock:
    """Return a clock pinned to :data:`FIXED_NOW`.

    Returns:
        The clock, advanced only by the test.
    """
    return FrozenClock(FIXED_NOW)


@pytest.fixture
def seed_scope() -> SeedScope:
    """Return a seed scope with a fixed root seed.

    Returns:
        The scope every generator in a test derives from.
    """
    return SeedScope(1234567)


@pytest.fixture
def metrics() -> MetricsRegistry:
    """Return an empty metrics registry.

    Returns:
        A registry scoped to one test.
    """
    return MetricsRegistry()


@pytest.fixture
def container() -> Container:
    """Return an empty dependency-injection container.

    Returns:
        A container scoped to one test.
    """
    return Container(name="test")


@pytest.fixture
def platform_config(tmp_path: Path) -> PlatformConfig:
    """Return a validated configuration rooted in ``tmp_path``.

    Building the model directly - rather than loading YAML - keeps a unit test
    focused on the behaviour under test instead of on fixture files, and makes
    the settings that matter to the test visible in the test itself.

    Args:
        tmp_path: pytest's per-test temporary directory.

    Returns:
        The configuration, with every path inside ``tmp_path``.
    """
    return PlatformConfig(
        profile=Profile.TESTING,
        paths=PathsConfig(
            root=tmp_path,
            config_dir=tmp_path / "config",
            var_dir=tmp_path / "var",
            datasets_dir=tmp_path / "datasets",
        ),
    )


@pytest.fixture
def config_tree(tmp_path: Path) -> Path:
    """Create a minimal but complete configuration directory.

    Every profile overlay the loader may look for is written, because a missing
    *required* overlay is an error and a test should fail on what it is testing.

    Args:
        tmp_path: pytest's per-test temporary directory.

    Returns:
        The configuration directory.
    """
    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (tmp_path / "pyproject.toml").write_text("# test project marker\n", encoding="utf-8")

    (config_dir / "base.yaml").write_text(
        "app:\n  name: aqrp-test\nlogging:\n  level: INFO\nresearch:\n  seed: 11\n",
        encoding="utf-8",
    )
    for profile in Profile:
        (config_dir / profile.config_filename).write_text(
            f"app:\n  instance: {profile.value}\n", encoding="utf-8"
        )
    return config_dir


class RecordingPlugin:
    """A plugin that records the context it was set up with.

    Defined here rather than in each test so that plugin-system tests assert on
    behaviour instead of re-declaring the contract.
    """

    def __init__(self, name: str = "recording", requires: tuple[str, ...] = ()) -> None:
        """Initialise the plugin.

        Args:
            name: Plugin name.
            requires: Names of plugins that must load first.
        """
        from aqrp.plugins.spec import PluginMetadata  # noqa: PLC0415 - test helper

        self._metadata = PluginMetadata(
            name=name,
            version="1.0.0",
            description="Test plugin recording its setup context.",
            requires=requires,
        )
        self.setup_calls: list[Any] = []

    @property
    def metadata(self) -> Any:
        """Return the plugin's identity declaration."""
        return self._metadata

    def setup(self, context: Any) -> None:
        """Record the setup call.

        Args:
            context: The plugin context supplied by the loader.
        """
        self.setup_calls.append(context)
