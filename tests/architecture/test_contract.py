"""Structural tests: the architecture contract, enforced as a test.

These run in the ordinary suite so that a layering breach fails the build in
exactly the same way as a broken assertion. An architecture that is only
described in a document is an architecture that will be wrong within a quarter.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from aqrp.architecture.checker import check_architecture, iter_imports
from aqrp.architecture.contract import load_contract

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.architecture


@pytest.fixture(scope="module")
def contract(request: pytest.FixtureRequest):
    """Load the architecture contract once for the module."""
    return load_contract(request.config.rootpath)


class TestContractConsistency:
    def test_the_contract_loads_and_validates(self, contract):
        assert contract.layers
        assert contract.modules

    def test_layers_are_ordered_and_unique(self, contract):
        indices = [layer.index for layer in contract.layers]
        assert indices == sorted(indices)
        assert len(set(indices)) == len(indices)

    def test_the_kernel_depends_on_nothing(self, contract):
        kernel = contract.layers[0]
        assert kernel.name == "kernel"
        assert kernel.may_import == ()

    def test_dependencies_point_downward(self, contract):
        by_name = {layer.name: layer for layer in contract.layers}
        for layer in contract.layers:
            for permitted in layer.may_import:
                assert by_name[permitted].index < layer.index

    def test_every_package_belongs_to_exactly_one_layer(self, contract):
        seen: set[str] = set()
        for layer in contract.layers:
            for package in layer.packages:
                assert package not in seen, f"{package} claimed twice"
                seen.add(package)

    def test_every_package_is_owned_by_exactly_one_module(self, contract):
        owners: dict[str, int] = {}
        for module in contract.modules:
            for package in module.packages:
                assert package not in owners, f"{package} owned twice"
                owners[package] = module.number
        assert set(owners) == contract.declared_packages()

    def test_module_dependencies_point_at_earlier_modules(self, contract):
        for module in contract.modules:
            for dependency in module.depends_on:
                assert dependency < module.number

    def test_module_numbers_are_contiguous(self, contract):
        numbers = [module.number for module in contract.modules]
        assert numbers == list(range(1, len(numbers) + 1))

    def test_completed_modules_are_a_contiguous_prefix(self, contract):
        # Modules are delivered in order, so the completed set must be 1..n with
        # no gaps. A gap means a module was declared complete while something it
        # depends on is not.
        complete = sorted(
            module.number for module in contract.modules if module.status == "complete"
        )
        assert complete == list(range(1, len(complete) + 1))
        assert complete == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20]

    def test_the_feature_engine_precedes_the_indicator_engine(self, contract):
        # ADR-0014: indicators are named conventions bound to the feature
        # engine's kernels, so the dependency runs from 012 to 011 and not the
        # other way. If this ever inverts, one of the two packages has grown a
        # second implementation of the same rolling arithmetic.
        features = next(module for module in contract.modules if module.number == 11)
        indicators = next(module for module in contract.modules if module.number == 12)
        assert tuple(features.packages) == ("features",)
        assert tuple(indicators.packages) == ("indicators",)
        assert 11 in indicators.depends_on
        assert 12 not in features.depends_on

    def test_every_completed_module_depends_only_on_completed_ones(self, contract):
        complete = {module.number for module in contract.modules if module.status == "complete"}
        for module in contract.modules:
            if module.number in complete:
                assert set(module.depends_on) <= complete, (
                    f"module {module.number} is complete but depends on unfinished work"
                )

    def test_module_one_owns_the_foundation_packages(self, contract):
        module_one = next(module for module in contract.modules if module.number == 1)
        assert {"core", "utils", "config", "observability", "bootstrap"} <= set(module_one.packages)


class TestSourceTree:
    def test_the_source_tree_satisfies_the_contract(self, request: pytest.FixtureRequest):
        report = check_architecture(root=request.config.rootpath)
        assert report.ok, "\n".join(str(violation) for violation in report.violations)

    def test_no_layer_violations(self, request: pytest.FixtureRequest):
        report = check_architecture(root=request.config.rootpath)
        layer_violations = [v for v in report.violations if v.kind == "layer"]
        assert layer_violations == []

    def test_no_import_cycles(self, request: pytest.FixtureRequest):
        report = check_architecture(root=request.config.rootpath)
        cycles = [v for v in report.violations if v.kind == "cycle"]
        assert cycles == []

    def test_the_checker_actually_scanned_the_tree(self, request: pytest.FixtureRequest):
        # A checker that silently found nothing would pass every test above.
        report = check_architecture(root=request.config.rootpath)
        assert report.modules_scanned > 50
        assert len(report.edges) > 50

    def test_every_declared_package_has_a_docstring(self, contract):
        for package in sorted(contract.declared_packages()):
            init = contract.package_root / package / "__init__.py"
            assert init.is_file(), f"{package} has no __init__.py"
            text = init.read_text(encoding="utf-8")
            assert text.lstrip().startswith('"""'), f"{package} has no module docstring"

    def test_every_declared_package_states_its_layer(self, contract):
        # The docstring is the first thing a contributor reads; it must say
        # where the package sits so the rule is learnable without the YAML.
        for package in sorted(contract.declared_packages()):
            text = (contract.package_root / package / "__init__.py").read_text(encoding="utf-8")
            assert "Layer" in text, f"{package} does not state its layer"


class TestCheckerBehaviour:
    """The checker is itself platform code, so its behaviour is tested."""

    def test_type_checking_imports_are_marked(self, tmp_path: Path):
        module = tmp_path / "aqrp" / "sample"
        module.mkdir(parents=True)
        (module / "__init__.py").write_text("", encoding="utf-8")
        (module / "thing.py").write_text(
            "from __future__ import annotations\n"
            "from typing import TYPE_CHECKING\n"
            "import aqrp.core.errors\n"
            "if TYPE_CHECKING:\n"
            "    import aqrp.domain.instrument\n",
            encoding="utf-8",
        )

        edges = list(iter_imports(module / "thing.py", tmp_path / "aqrp", "aqrp"))
        guarded = {edge.target_module: edge.type_checking_only for edge in edges}

        assert guarded["aqrp.core.errors"] is False
        assert guarded["aqrp.domain.instrument"] is True

    def test_external_imports_are_ignored(self, tmp_path: Path):
        module = tmp_path / "aqrp" / "sample"
        module.mkdir(parents=True)
        (module / "__init__.py").write_text("", encoding="utf-8")
        (module / "thing.py").write_text("import json\nimport pydantic\n", encoding="utf-8")

        assert list(iter_imports(module / "thing.py", tmp_path / "aqrp", "aqrp")) == []

    def test_the_package_of_a_module_is_its_top_level_directory(self, tmp_path: Path):
        module = tmp_path / "aqrp" / "config" / "nested"
        module.mkdir(parents=True)
        (module / "deep.py").write_text("import aqrp.core.errors\n", encoding="utf-8")

        edge = next(iter_imports(module / "deep.py", tmp_path / "aqrp", "aqrp"))

        assert edge.source_package == "config"
        assert edge.target_package == "core"
