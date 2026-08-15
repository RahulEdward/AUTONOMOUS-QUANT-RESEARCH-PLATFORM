"""The research boundary around Module 013, enforced as a test.

Module 013 is the platform's evaluation layer: it executes exactly the one
strategy and the one configuration it is given. Everything that *searches* -
generation, mutation, parameter exploration, ranking, selection, walk-forward
and Monte Carlo analysis, ML discovery - lives in modules numbered above it and
calls into it. See
`docs/adr/0017-the-backtest-engine-evaluates-and-does-not-search.md`.

The layer table cannot express that rule. Layer 6 declares `allow_intra_layer`,
so `engine` importing `optimization` is a permitted import as far as layering is
concerned, and would be reported by nothing. These tests cover the boundary
mechanism that does report it, and - most importantly - prove that it *can*
fail. A guard that has never been observed to fail is not known to be a guard.
"""

from __future__ import annotations

import dataclasses
import importlib
import inspect
import pkgutil
import textwrap
from typing import TYPE_CHECKING

import pytest

from aqrp import engine as engine_package
from aqrp.architecture.checker import check_architecture, iter_imports
from aqrp.architecture.contract import load_contract
from aqrp.core.errors import ArchitectureError
from aqrp.engine import BacktestEngine, BacktestRequest, BacktestResult, run_backtest

if TYPE_CHECKING:
    from pathlib import Path

    from aqrp.architecture.contract import ArchitectureContract, Boundary

pytestmark = pytest.mark.architecture

#: The packages the engine must never reach for, named individually in the
#: contract. Duplicated here on purpose: if someone quietly shortens the
#: contract's list, this test says so instead of silently agreeing with it.
FORBIDDEN_TO_THE_ENGINE = (
    "strategies",
    "optimization",
    "validation",
    "ml",
    "experiments",
    "research",
    "knowledge",
    "memory",
    "agents",
)

BOUNDARY_NAME = "the-backtest-engine-evaluates-and-does-not-search"


@pytest.fixture(scope="module")
def contract(request: pytest.FixtureRequest) -> ArchitectureContract:
    """Load the real architecture contract once for the module."""
    return load_contract(request.config.rootpath)


@pytest.fixture(scope="module")
def engine_boundary(contract: ArchitectureContract) -> Boundary:
    """Return the boundary protecting the backtest engine."""
    boundaries = contract.boundaries_for("engine")
    assert boundaries, "the backtest engine declares no research boundary"
    return boundaries[0]


class TestTheBoundaryIsDeclared:
    def test_the_engine_is_protected_by_exactly_one_boundary(self, contract):
        assert len(contract.boundaries_for("engine")) == 1

    def test_it_protects_module_013(self, engine_boundary):
        assert engine_boundary.name == BOUNDARY_NAME
        assert engine_boundary.module == 13
        assert engine_boundary.packages == ("engine",)

    @pytest.mark.parametrize("package", FORBIDDEN_TO_THE_ENGINE)
    def test_every_search_capable_package_is_named(self, engine_boundary, package: str):
        assert package in engine_boundary.must_not_import

    def test_later_modules_are_forbidden_wholesale(self, engine_boundary):
        # The denylist is correct today and would be silently wrong the day a
        # thirty-fourth module is added. This flag is what keeps it true.
        assert engine_boundary.forbid_later_modules is True

    def test_the_forbidden_set_covers_every_module_above_013(self, contract):
        forbidden = contract.forbidden_packages("engine")
        for module in contract.modules:
            if module.number > 13:
                assert set(module.packages) <= forbidden, (
                    f"module {module.number} is above the engine but its packages "
                    "are not forbidden to it"
                )

    def test_the_engine_may_still_import_what_it_is_built_on(self, contract):
        # Over-forbidding would be its own failure: the engine genuinely needs
        # the data, session and resampling work beneath it.
        forbidden = contract.forbidden_packages("engine")
        assert forbidden.isdisjoint({"domain", "core", "ports", "sessions", "resampling", "data"})
        assert forbidden.isdisjoint({"features", "indicators", "config", "observability"})

    def test_a_boundary_does_not_forbid_the_package_itself(self, contract):
        assert "engine" not in contract.forbidden_packages("engine")

    def test_the_boundary_cites_a_decision_record_that_exists(self, contract, engine_boundary):
        assert engine_boundary.adr
        assert (contract.root / engine_boundary.adr).is_file()

    def test_the_boundary_states_its_reason(self, engine_boundary):
        assert len(engine_boundary.reason) > 200

    def test_the_layer_table_alone_would_permit_these_imports(self, contract):
        # This is the test that justifies the whole mechanism. If it ever fails,
        # the layer rules have become strict enough to express the boundary and
        # the separate machinery is redundant.
        permitted = contract.permitted_packages("engine")
        assert set(FORBIDDEN_TO_THE_ENGINE) <= permitted


class TestTheSourceTreeSatisfiesIt:
    def test_no_boundary_violations(self, request: pytest.FixtureRequest):
        report = check_architecture(root=request.config.rootpath)
        breaches = [violation for violation in report.violations if violation.kind == "boundary"]
        assert breaches == [], "\n".join(str(violation) for violation in breaches)

    def test_the_engine_imports_nothing_it_must_not(self, contract):
        # Read the source directly rather than trusting the report, so a bug in
        # the checker cannot make this pass.
        forbidden = contract.forbidden_packages("engine")
        root = contract.package_root / "engine"
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            for edge in iter_imports(path, contract.package_root, contract.import_root):
                assert edge.target_package not in forbidden, (
                    f"{path}:{edge.line} imports {edge.target_module}"
                )

    def test_the_engine_is_implemented_rather_than_declared(self):
        # The boundary was enforced while the package was empty. It is worth
        # nothing unless it is still enforced now that the package is not.
        assert len(engine_package.__all__) > 50
        assert engine_package.run_backtest


class TestTheEngineHasNoSearchSurface:
    """Module 013 evaluates one strategy. Its API cannot express more.

    The import boundary stops the engine *depending* on a search module. These
    tests are about the other direction: that nothing in the engine's own public
    surface would let a caller ask it to search, rank, optimise or select - and
    that the one entry point takes one request and returns one result.
    """

    #: Words that name what Module 013 must not do. A public callable whose name
    #: contains one of these is either a search surface or a badly named
    #: function; either way it needs a reader to look at it.
    FORBIDDEN_VERBS = (
        "optimi",
        "search",
        "sweep",
        "tune",
        "rank",
        "select_best",
        "best_",
        "evolve",
        "mutate",
        "generate_strateg",
        "discover",
        "walk_forward",
        "grid",
        "genetic",
        "hyperparam",
    )

    def test_no_public_name_promises_a_search(self):
        offenders = [
            name
            for name in engine_package.__all__
            for verb in self.FORBIDDEN_VERBS
            if verb in name.lower()
        ]

        assert offenders == []

    def test_no_public_callable_in_the_package_promises_a_search(self):
        offenders: list[str] = []
        for info in pkgutil.iter_modules(engine_package.__path__, prefix="aqrp.engine."):
            module = importlib.import_module(info.name)
            for name in getattr(module, "__all__", ()):
                offenders.extend(
                    f"{info.name}.{name}" for verb in self.FORBIDDEN_VERBS if verb in name.lower()
                )

        assert offenders == []

    def test_the_entry_point_takes_one_request_and_returns_one_result(self):
        signature = inspect.signature(run_backtest)
        parameters = list(signature.parameters.values())

        assert len(parameters) == 1
        assert parameters[0].annotation == "BacktestRequest"
        assert signature.return_annotation == "BacktestResult"
        assert BacktestRequest is not None
        assert BacktestResult is not None

    def test_a_request_carries_exactly_one_strategy(self):
        fields = {field.name: field for field in dataclasses.fields(BacktestRequest)}

        assert "strategy" in fields
        assert "strategies" not in fields
        assert "parameter_grid" not in fields
        assert "parameter_space" not in fields

    def test_the_engine_class_has_one_public_method(self):
        public = {
            name
            for name in dir(BacktestEngine)
            if not name.startswith("_") and callable(getattr(BacktestEngine, name, None))
        }

        assert public == {"run"}

    def test_the_engine_imports_no_module_from_a_later_roadmap_module(self, contract):
        # Restates the boundary from the source side and in the roadmap's terms,
        # so a reader of this file does not have to hold the YAML in their head.
        later = {
            package
            for module in contract.modules
            if module.number > 13
            for package in module.packages
        }
        report = check_architecture(root=contract.root)
        reached = {edge.target_package for edge in report.edges if edge.source_package == "engine"}

        assert reached & later == set()


def _write_project(tmp_path: Path, *, boundary: bool, engine_body: str) -> Path:
    """Build a miniature project tree to run the checker against.

    Args:
        tmp_path: Directory to build in.
        boundary: Whether to declare the boundary at all. Omitting it is the
            control case: it shows the layer table permits the import.
        engine_body: Source for the engine's one module.

    Returns:
        The project root.
    """
    packages = {"sessions": 1, "engine": 2, "optimization": 3, "statistics": 4}
    package_root = tmp_path / "src" / "aqrp"
    for name in packages:
        (package_root / name).mkdir(parents=True)
        (package_root / name / "__init__.py").write_text('"""Layer: application."""\n', "utf-8")
    (package_root / "engine" / "loop.py").write_text(engine_body, encoding="utf-8")

    (tmp_path / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "docs" / "adr" / "0017-boundary.md").write_text("# decision\n", encoding="utf-8")

    declaration = textwrap.dedent(f"""
        version: 1
        project:
          package_root: src/aqrp
          import_root: aqrp
        layers:
          - index: 0
            name: application
            summary: The one layer this fixture needs.
            packages: [{", ".join(packages)}]
            may_import: []
            allow_intra_layer: true
        modules:
        """).lstrip()
    declaration += "".join(
        textwrap.dedent(f"""\
          - number: {number}
            name: Module {number}
            status: planned
            complexity: M
            packages: [{name}]
            depends_on: []
        """)
        for name, number in packages.items()
    )
    if boundary:
        declaration += textwrap.dedent("""\
            boundaries:
              - name: no-searching
                module: 2
                packages: [engine]
                must_not_import: [optimization]
                forbid_later_modules: true
                adr: docs/adr/0017-boundary.md
                reason: The engine evaluates one explicit strategy and does not search.
            """)

    (tmp_path / "architecture.yaml").write_text(declaration, encoding="utf-8")
    return tmp_path


class TestTheBoundaryCanFail:
    """The guard is observed failing, not merely observed passing."""

    def test_a_forbidden_import_is_reported(self, tmp_path: Path):
        root = _write_project(
            tmp_path,
            boundary=True,
            engine_body="import aqrp.optimization.search\n",
        )

        report = check_architecture(root=root)
        breaches = [violation for violation in report.violations if violation.kind == "boundary"]

        assert len(breaches) == 1
        assert not report.ok
        assert "aqrp.optimization.search" in breaches[0].detail
        assert "no-searching" in breaches[0].detail
        assert "does not search" in breaches[0].detail
        assert "docs/adr/0017-boundary.md" in breaches[0].detail
        assert breaches[0].location.endswith("loop.py:1")

    def test_without_the_boundary_the_same_import_passes(self, tmp_path: Path):
        # The control. The layer table permits `engine -> optimization`, so the
        # boundary is the only thing standing between the engine and a search.
        root = _write_project(
            tmp_path,
            boundary=False,
            engine_body="import aqrp.optimization.search\n",
        )

        report = check_architecture(root=root)

        assert report.ok, "\n".join(str(violation) for violation in report.violations)

    def test_a_later_module_not_on_the_denylist_is_still_forbidden(self, tmp_path: Path):
        # `statistics` is module 4 and is named nowhere in the boundary; it is
        # caught by `forbid_later_modules` alone.
        root = _write_project(
            tmp_path,
            boundary=True,
            engine_body="from aqrp.statistics import metrics\n",
        )

        breaches = [v for v in check_architecture(root=root).violations if v.kind == "boundary"]

        assert len(breaches) == 1
        assert "aqrp.statistics" in breaches[0].detail

    def test_a_type_checking_import_still_breaches(self, tmp_path: Path):
        # A type dependency is a design dependency: annotating a parameter as an
        # Optimizer means the engine's surface mentions the optimiser.
        root = _write_project(
            tmp_path,
            boundary=True,
            engine_body=(
                "from typing import TYPE_CHECKING\n"
                "if TYPE_CHECKING:\n"
                "    from aqrp.optimization.search import Optimizer\n"
            ),
        )

        breaches = [v for v in check_architecture(root=root).violations if v.kind == "boundary"]

        assert len(breaches) == 1
        assert "TYPE_CHECKING" in breaches[0].detail

    def test_an_earlier_module_is_not_reported(self, tmp_path: Path):
        root = _write_project(
            tmp_path,
            boundary=True,
            engine_body="import aqrp.sessions.calendar\n",
        )

        assert check_architecture(root=root).ok

    def test_the_engines_own_modules_are_not_reported(self, tmp_path: Path):
        root = _write_project(
            tmp_path,
            boundary=True,
            engine_body="import aqrp.engine.cursor\n",
        )

        assert check_architecture(root=root).ok


class TestTheContractRefusesAnUnsoundBoundary:
    """A prohibition naming something that does not exist forbids nothing."""

    def _load(self, tmp_path: Path, boundary: str) -> ArchitectureContract:
        for name in ("engine", "optimization"):
            (tmp_path / "src" / "aqrp" / name).mkdir(parents=True)
            (tmp_path / "src" / "aqrp" / name / "__init__.py").write_text("", encoding="utf-8")
        (tmp_path / "docs" / "adr").mkdir(parents=True)
        (tmp_path / "docs" / "adr" / "0017-boundary.md").write_text("#\n", encoding="utf-8")
        (tmp_path / "architecture.yaml").write_text(
            textwrap.dedent("""
                version: 1
                project:
                  package_root: src/aqrp
                  import_root: aqrp
                layers:
                  - index: 0
                    name: application
                    summary: One layer.
                    packages: [engine, optimization]
                    may_import: []
                    allow_intra_layer: true
                modules:
                  - number: 1
                    name: Engine
                    status: planned
                    complexity: M
                    packages: [engine]
                    depends_on: []
                  - number: 2
                    name: Optimiser
                    status: planned
                    complexity: M
                    packages: [optimization]
                    depends_on: []
                """).lstrip()
            + textwrap.dedent(boundary),
            encoding="utf-8",
        )
        return load_contract(tmp_path)

    @pytest.mark.parametrize(
        ("boundary", "expected"),
        [
            pytest.param(
                """\
                boundaries:
                  - name: b
                    module: 99
                    packages: [engine]
                    must_not_import: []
                    adr: docs/adr/0017-boundary.md
                    reason: Because.
                """,
                "unknown module 99",
                id="unknown-module",
            ),
            pytest.param(
                """\
                boundaries:
                  - name: b
                    module: 1
                    packages: [engine]
                    must_not_import: [nonexistent]
                    adr: docs/adr/0017-boundary.md
                    reason: Because.
                """,
                "which no layer declares",
                id="forbids-an-undeclared-package",
            ),
            pytest.param(
                """\
                boundaries:
                  - name: b
                    module: 1
                    packages: [engine]
                    must_not_import: [engine]
                    adr: docs/adr/0017-boundary.md
                    reason: Because.
                """,
                "both constrains and forbids",
                id="self-contradictory",
            ),
            pytest.param(
                """\
                boundaries:
                  - name: b
                    module: 1
                    packages: [engine]
                    must_not_import: []
                    adr: docs/adr/9999-missing.md
                    reason: Because.
                """,
                "which does not exist",
                id="cites-a-missing-decision-record",
            ),
            pytest.param(
                """\
                boundaries:
                  - name: b
                    module: 1
                    packages: [engine]
                    must_not_import: []
                    adr: docs/adr/0017-boundary.md
                """,
                "states no reason",
                id="unexplained",
            ),
            pytest.param(
                """\
                boundaries:
                  - name: b
                    module: 1
                    packages: []
                    must_not_import: [optimization]
                    adr: docs/adr/0017-boundary.md
                    reason: Because.
                """,
                "names no packages",
                id="constrains-nothing",
            ),
            pytest.param(
                """\
                boundaries:
                  - name: b
                    module: 1
                    packages: [ghost]
                    must_not_import: []
                    adr: docs/adr/0017-boundary.md
                    reason: Because.
                """,
                "constrains package 'ghost', which no layer declares",
                id="constrains-an-undeclared-package",
            ),
            pytest.param(
                """\
                boundaries:
                  - name: b
                    module: 1
                    packages: [optimization]
                    must_not_import: []
                    adr: docs/adr/0017-boundary.md
                    reason: Because.
                """,
                "which module 2 owns",
                id="constrains-another-modules-package",
            ),
            pytest.param(
                """\
                boundaries:
                  - name: b
                    module: 1
                    packages: [engine]
                    must_not_import: []
                    reason: Because.
                """,
                "cites no decision record",
                id="undocumented",
            ),
            pytest.param(
                """\
                boundaries:
                  - name: b
                    module: 1
                    packages: [engine]
                    must_not_import: []
                    adr: docs/adr/0017-boundary.md
                    reason: Because.
                  - name: b
                    module: 1
                    packages: [engine]
                    must_not_import: []
                    adr: docs/adr/0017-boundary.md
                    reason: Because.
                """,
                "declared twice",
                id="duplicated",
            ),
        ],
    )
    def test_an_unsound_boundary_is_rejected_on_load(
        self,
        tmp_path: Path,
        boundary: str,
        expected: str,
    ):
        with pytest.raises(ArchitectureError) as caught:
            self._load(tmp_path, boundary)

        problems = " ".join(caught.value.context["problems"])
        assert expected in problems

    def test_a_boundary_missing_a_required_key_is_rejected(self, tmp_path: Path):
        with pytest.raises(ArchitectureError, match="required key"):
            self._load(
                tmp_path,
                """\
                boundaries:
                  - name: b
                    must_not_import: []
                """,
            )
