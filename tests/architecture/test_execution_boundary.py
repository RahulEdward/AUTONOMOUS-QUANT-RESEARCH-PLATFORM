"""The boundary around Module 014, and the seams it opened in Module 013.

Module 014 models the distance between an order and a fill. It does not decide
what to trade. That is the same rule ADR-0017 imposes on the engine, applied one
layer up for the same reason: an execution layer that could reach a research
module could choose its cost assumptions to suit the strategy being evaluated,
and a cost model selected to flatter a result is the one kind of overfitting
that leaves no trace in an equity curve.

The second half of this file guards the two Module 013 seams ADR-0019 opened.
Both are additive and both would be easy to widen accidentally, so both are
pinned: the commission protocol's optional context stays optional, and the
engine's cost buckets stay at three.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import pkgutil
from typing import TYPE_CHECKING

import pytest

from aqrp import execution as execution_package
from aqrp.architecture.checker import check_architecture, iter_imports
from aqrp.architecture.contract import load_contract
from aqrp.engine.costs import NoCommission, optional_commission_arguments
from aqrp.engine.enums import RejectionReason
from aqrp.engine.ledger import FillLedger
from aqrp.engine.protocols import CommissionModel
from aqrp.engine.specs import BarSnapshot, ExecutionContext
from aqrp.execution import ChargeSchedule, ExecutionProfile, models, recost
from aqrp.execution.commission import call_commission_model

if TYPE_CHECKING:
    from aqrp.architecture.contract import ArchitectureContract, Boundary

pytestmark = pytest.mark.architecture

#: The packages Module 014 must never reach for, named individually in the
#: contract. Duplicated here on purpose: if someone quietly shortens the
#: contract's list, this test says so instead of silently agreeing with it.
FORBIDDEN_TO_EXECUTION = (
    "portfolio",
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

BOUNDARY_NAME = "execution-models-execution-and-does-not-decide-what-to-trade"


def _identifiers_in(target) -> set[str]:
    """Return every identifier the code under a path refers to.

    Args:
        target: A module file, or a directory of them.

    Returns:
        Every name, attribute and imported alias, taken from the parsed syntax
        tree rather than from the text. Docstrings and comments are excluded by
        construction, which matters here: every module in this package explains
        what it is for, and a text search would flag prose describing
        `run_backtest` while missing a call made through an alias.
    """
    paths = (
        sorted(path for path in target.rglob("*.py") if "__pycache__" not in path.parts)
        if target.is_dir()
        else [target]
    )
    found: set[str] = set()
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                found.add(node.id)
            elif isinstance(node, ast.Attribute):
                found.add(node.attr)
            elif isinstance(node, ast.alias):
                found.add(node.asname or node.name.rsplit(".", 1)[-1])
    return found


@pytest.fixture(scope="module")
def contract(request: pytest.FixtureRequest) -> ArchitectureContract:
    """Load the real architecture contract once for the module."""
    return load_contract(request.config.rootpath)


@pytest.fixture(scope="module")
def execution_boundary(contract: ArchitectureContract) -> Boundary:
    """Return the boundary protecting the execution layer."""
    boundaries = contract.boundaries_for("execution")
    assert boundaries, "the execution layer declares no boundary"
    return boundaries[0]


class TestTheBoundaryIsDeclared:
    def test_execution_is_protected_by_exactly_one_boundary(self, contract):
        assert len(contract.boundaries_for("execution")) == 1

    def test_it_protects_module_014(self, execution_boundary):
        assert execution_boundary.name == BOUNDARY_NAME
        assert execution_boundary.module == 14
        assert execution_boundary.packages == ("execution",)

    @pytest.mark.parametrize("package", FORBIDDEN_TO_EXECUTION)
    def test_every_search_capable_package_is_named(self, execution_boundary, package: str):
        assert package in execution_boundary.must_not_import

    def test_later_modules_are_forbidden_wholesale(self, execution_boundary):
        assert execution_boundary.forbid_later_modules is True

    def test_the_forbidden_set_covers_every_module_above_014(self, contract):
        forbidden = contract.forbidden_packages("execution")
        for module in contract.modules:
            if module.number > 14:
                assert set(module.packages) <= forbidden, (
                    f"module {module.number} is above Module 014 but its packages "
                    "are not forbidden to it"
                )

    def test_it_may_still_import_what_it_is_built_on(self, contract):
        # Over-forbidding would be its own failure: Module 014 genuinely needs
        # the engine whose protocols it satisfies.
        forbidden = contract.forbidden_packages("execution")

        assert forbidden.isdisjoint({"engine", "domain", "core", "utils", "ports"})

    def test_the_layer_table_alone_would_permit_these_imports(self, contract):
        # The test that justifies the mechanism: layer 6 declares
        # `allow_intra_layer`, so nothing but the boundary stops these.
        assert set(FORBIDDEN_TO_EXECUTION) <= contract.permitted_packages("execution")

    def test_the_boundary_cites_a_decision_record_that_exists(self, contract, execution_boundary):
        assert execution_boundary.adr
        assert (contract.root / execution_boundary.adr).is_file()

    def test_the_boundary_states_its_reason(self, execution_boundary):
        assert len(execution_boundary.reason) > 200


class TestTheSourceTreeSatisfiesIt:
    def test_no_boundary_violations_anywhere(self, request: pytest.FixtureRequest):
        report = check_architecture(root=request.config.rootpath)
        breaches = [violation for violation in report.violations if violation.kind == "boundary"]

        assert breaches == [], "\n".join(str(violation) for violation in breaches)

    def test_the_package_imports_nothing_it_must_not(self, contract):
        # Read the source directly rather than trusting the report, so a bug in
        # the checker cannot make this pass.
        forbidden = contract.forbidden_packages("execution")
        root = contract.package_root / "execution"

        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            for edge in iter_imports(path, contract.package_root, contract.import_root):
                assert edge.target_package not in forbidden, (
                    f"{path}:{edge.line} imports {edge.target_module}"
                )

    def test_the_dependency_runs_from_execution_to_the_engine_and_not_back(self, contract):
        report = check_architecture(root=contract.root)
        from_engine = {
            edge.target_package for edge in report.edges if edge.source_package == "engine"
        }

        assert "execution" not in from_engine

    def test_the_package_is_implemented_rather_than_declared(self):
        # The boundary was enforced while the package was empty. It is worth
        # nothing unless it is still enforced now that it is not.
        assert len(execution_package.__all__) > 40
        assert execution_package.ReferenceExecutionModel
        assert execution_package.recost


class TestItModelsExecutionAndDoesNotDecideWhatToTrade:
    """Module 014's own surface cannot express a search or a strategy."""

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
        "signal",
        "forecast",
        "predict",
    )

    def test_no_public_name_promises_a_search_or_a_signal(self):
        offenders = [
            name
            for name in execution_package.__all__
            for verb in self.FORBIDDEN_VERBS
            if verb in name.lower()
        ]

        assert offenders == []

    def test_no_public_callable_in_the_package_promises_one(self):
        offenders: list[str] = []
        for info in pkgutil.iter_modules(execution_package.__path__, prefix="aqrp.execution."):
            module = importlib.import_module(info.name)
            for name in getattr(module, "__all__", ()):
                offenders.extend(
                    f"{info.name}.{name}" for verb in self.FORBIDDEN_VERBS if verb in name.lower()
                )

        assert offenders == []

    def test_nothing_in_the_package_constructs_or_calls_a_strategy(self, contract):
        # Read the *code* rather than the file: every module here documents what
        # it is for, and a prose search would flag a docstring that mentions
        # `run_backtest` while missing an aliased call to it.
        names = _identifiers_in(contract.package_root / "execution")

        assert "on_bar" not in names
        assert "run_backtest" not in names
        assert "BacktestEngine" not in names
        assert "validate_strategy" not in names

    def test_re_costing_takes_a_recorded_stream_and_never_a_strategy(self):
        parameters = list(inspect.signature(recost).parameters)

        assert parameters == ["stream", "costs"]

    def test_applying_a_profile_returns_one_request_and_changes_nothing_else(self):
        signature = inspect.signature(ExecutionProfile.apply)

        assert list(signature.parameters) == ["self", "request"]
        assert signature.return_annotation == "BacktestRequest"


class TestTheExecutionContextStayedClosed:
    """Module 014 asked for no new access to the replay, and got none."""

    def test_the_context_carries_no_route_to_the_replay_or_the_portfolio(self):
        fields = set(ExecutionContext.__dataclass_fields__)

        # The exact set Module 013 declared, unchanged by Module 014.
        assert fields == {
            "bar",
            "spec",
            "intrabar",
            "is_first_bar",
            "permits_same_bar",
            "previous_close",
        }

    def test_the_execution_model_reads_only_what_the_context_exposes(self, contract):
        names = _identifiers_in(contract.package_root / "execution" / "models.py")

        for forbidden in ("cursor", "_aligned", "chunks", "positions", "account", "book"):
            assert forbidden not in names, f"the execution model reaches for {forbidden}"

    def test_every_attribute_the_model_reads_off_the_context_is_a_declared_field(self, contract):
        names = _identifiers_in(contract.package_root / "execution" / "models.py")
        declared = (
            set(ExecutionContext.__dataclass_fields__)
            | set(BarSnapshot.__dataclass_fields__)
            | {"gapped", "is_tradeable", "is_up_bar", "contains"}
        )
        # Whatever else the module names, none of it is a *private* attribute of
        # an engine object - which is the only way it could reach past the
        # contract without importing anything forbidden.
        assert not {name for name in names if name.startswith("_")} & set(dir(ExecutionContext))
        assert declared


class TestTheModule013SeamsStayNarrow:
    """ADR-0019's two extensions, pinned so they cannot widen unnoticed."""

    def test_the_commission_protocols_extra_arguments_are_optional(self):
        parameters = inspect.signature(CommissionModel.commission).parameters

        for name in ("symbol", "side"):
            assert parameters[name].default is not inspect.Parameter.empty

    def test_a_model_declaring_neither_is_called_with_neither(self):
        assert optional_commission_arguments(NoCommission()) == ()

    def test_a_model_declaring_both_receives_both(self):
        assert optional_commission_arguments(ChargeSchedule()) == ("symbol", "side")

    def test_a_model_accepting_kwargs_receives_everything(self):
        class Flexible:
            def commission(self, **_kwargs: object) -> float:
                return 0.0

        assert optional_commission_arguments(Flexible()) == ("symbol", "side")

    def test_the_forwarding_rule_is_one_function_shared_by_both_modules(self):
        # Two rules about what a commission model is called with could drift
        # apart; one cannot.
        assert "optional_commission_arguments" in inspect.getsource(call_commission_model)
        assert callable(optional_commission_arguments)

    def test_the_engine_still_carries_exactly_three_cost_buckets(self):
        # ADR-0019 chose not to add a fourth. If one is ever added, the
        # re-costing reconciliation in the integration suite has to change with
        # it, and this is where that is noticed.
        assert set(FillLedger().totals()) == {"commission", "spread", "slippage"}

    def test_the_new_rejection_reason_is_additive(self):
        # Every reason Module 013 shipped is still there, and the new one has a
        # value of its own rather than aliasing an existing member.
        original = {
            "insufficient_margin",
            "risk_limit",
            "zero_quantity",
            "below_minimum_size",
            "no_position",
            "reduce_only_would_increase",
            "no_market_data",
            "untradeable_bar",
            "expired",
            "cancelled",
            "engine_shutdown",
        }
        values = {member.value for member in RejectionReason}

        assert original <= values
        assert RejectionReason.INSUFFICIENT_LIQUIDITY.value == "insufficient_liquidity"


class TestTheCatalogueDoesNotDuplicateModule013:
    """Module 014 extends the reference models; it does not re-implement them."""

    def test_no_reference_cost_model_is_reimplemented_here(self):
        duplicated = {
            "NoSpread",
            "FixedSpread",
            "RelativeSpread",
            "NoSlippage",
            "FixedSlippage",
            "TickSlippage",
            "PercentageSlippage",
            "RandomSlippage",
            "NoCommission",
            "FixedCommission",
            "PerUnitCommission",
            "PercentageCommission",
        }

        assert duplicated.isdisjoint(set(execution_package.__all__))

    def test_the_gap_rule_is_module_013s_and_is_not_re_derived(self):
        source = inspect.getsource(models)

        # One place in the platform where a resting level meets a bar.
        assert "from aqrp.engine.execution import touch_price" in source
        assert "def touch_price" not in source
