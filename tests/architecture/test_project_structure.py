"""Structural tests over the repository itself.

The promises Module 001 makes about layout, documentation and dependency
management are checked here rather than trusted. A foundation whose own rules
are unenforced stops being a foundation the first time someone is in a hurry.
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING

import pytest

from aqrp.__about__ import __version__

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.architecture

REQUIRED_TOP_LEVEL = (
    "pyproject.toml",
    "architecture.yaml",
    "requirements.in",
    "requirements.txt",
    "README.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "Makefile",
    ".gitignore",
    ".editorconfig",
    ".pre-commit-config.yaml",
    ".env.example",
)

REQUIRED_DOCS = (
    "ARCHITECTURE.md",
    "ROADMAP.md",
    "BUILD_LEDGER.md",
    "PROJECT_STATUS.md",
    "CODING_STANDARDS.md",
    "DOMAIN_MODEL.md",
    "TESTING_STANDARDS.md",
    "DEVELOPMENT_WORKFLOW.md",
    "CONFIGURATION.md",
    "LOGGING.md",
)

REQUIRED_DIRECTORIES = (
    "config",
    "datasets",
    "deploy/docker",
    "docs/adr",
    "docs/diagrams",
    "examples",
    "requirements",
    "scripts",
    "src/aqrp",
    "tests/architecture",
    "tests/integration",
    "tests/performance",
    "tests/unit",
    ".github/workflows",
)


@pytest.fixture(scope="module")
def root(request: pytest.FixtureRequest) -> Path:
    """Return the repository root."""
    return request.config.rootpath


@pytest.fixture(scope="module")
def pyproject(root: Path) -> dict:
    """Return the parsed ``pyproject.toml``."""
    return tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))


class TestLayout:
    @pytest.mark.parametrize("name", REQUIRED_TOP_LEVEL)
    def test_required_top_level_files_exist(self, root: Path, name: str):
        assert (root / name).is_file()

    @pytest.mark.parametrize("name", REQUIRED_DIRECTORIES)
    def test_required_directories_exist(self, root: Path, name: str):
        assert (root / name).is_dir()

    def test_the_package_uses_a_src_layout(self, root: Path):
        # A src layout is what stops tests from accidentally importing the
        # working tree instead of the installed distribution.
        assert (root / "src" / "aqrp" / "__init__.py").is_file()
        assert not (root / "aqrp").exists()

    def test_the_package_declares_inline_types(self, root: Path):
        assert (root / "src" / "aqrp" / "py.typed").is_file()


class TestDocumentation:
    @pytest.mark.parametrize("name", REQUIRED_DOCS)
    def test_required_documents_exist_and_are_substantial(self, root: Path, name: str):
        path = root / "docs" / name
        assert path.is_file()
        assert path.stat().st_size > 400, f"{name} looks like a stub"

    def test_the_readme_points_at_the_architecture(self, root: Path):
        readme = (root / "README.md").read_text(encoding="utf-8")
        assert "ARCHITECTURE.md" in readme
        assert "ROADMAP.md" in readme

    def test_the_changelog_records_the_current_version(self, root: Path):
        changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        assert __version__ in changelog

    def test_at_least_one_decision_record_exists(self, root: Path):
        records = list((root / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md"))
        assert records, "no architecture decision records"

    def test_diagrams_are_committed_as_text(self, root: Path):
        # Text diagrams diff in review; binary images do not.
        diagrams = list((root / "docs" / "diagrams").glob("*.md"))
        assert diagrams
        assert any("mermaid" in path.read_text(encoding="utf-8") for path in diagrams)


class TestPackaging:
    def test_the_distribution_is_named_consistently(self, pyproject: dict):
        assert pyproject["project"]["name"] == "aqrp"

    def test_the_version_is_read_from_the_package(self, pyproject: dict):
        assert pyproject["project"]["dynamic"] == ["version"]
        assert pyproject["tool"]["setuptools"]["dynamic"]["version"]["attr"] == (
            "aqrp.__about__.__version__"
        )

    def test_the_console_script_points_at_the_cli(self, pyproject: dict):
        assert pyproject["project"]["scripts"]["aqrp"] == "aqrp.interfaces.cli.main:run"

    def test_the_plugin_entry_point_group_is_declared(self, pyproject: dict):
        assert "aqrp.plugins" in pyproject["project"]["entry-points"]

    def test_strict_typing_is_enforced(self, pyproject: dict):
        assert pyproject["tool"]["mypy"]["strict"] is True

    def test_the_coverage_gate_is_set(self, pyproject: dict):
        assert pyproject["tool"]["coverage"]["report"]["fail_under"] >= 80

    def test_every_declared_test_marker_is_documented(self, pyproject: dict):
        markers = pyproject["tool"]["pytest"]["ini_options"]["markers"]
        names = {entry.split(":", 1)[0] for entry in markers}
        assert names == {"unit", "integration", "architecture", "performance", "slow"}
        assert all(":" in entry for entry in markers)


class TestDependencyManagement:
    @pytest.mark.parametrize(
        ("declaration", "lock"),
        [
            ("requirements.in", "requirements.txt"),
            ("requirements/dev.in", "requirements/dev.txt"),
            ("requirements/test.in", "requirements/test.txt"),
            ("requirements/docs.in", "requirements/docs.txt"),
        ],
    )
    def test_every_declaration_has_a_lock_file(self, root: Path, declaration: str, lock: str):
        assert (root / declaration).is_file()
        assert (root / lock).is_file()

    def test_lock_files_say_they_are_generated(self, root: Path):
        for lock in ("requirements.txt", "requirements/dev.txt", "requirements/test.txt"):
            text = (root / lock).read_text(encoding="utf-8")
            assert "AUTOGENERATED" in text
            assert "pip-compile" in text

    def test_the_test_layer_is_a_superset_of_runtime(self, root: Path):
        assert "requirements.in" in (root / "requirements/test.in").read_text(encoding="utf-8")

    def test_the_dev_layer_is_a_superset_of_test(self, root: Path):
        assert "test.in" in (root / "requirements/dev.in").read_text(encoding="utf-8")

    def test_runtime_requirements_carry_justifications(self, root: Path):
        # Every direct dependency is a permanent liability; the file must say
        # why each one is worth it.
        lines = (root / "requirements.in").read_text(encoding="utf-8").splitlines()
        requirements = [line for line in lines if line and not line.startswith("#")]
        comments = [line for line in lines if line.startswith("#")]
        assert len(requirements) >= 5
        assert len(comments) > len(requirements)
