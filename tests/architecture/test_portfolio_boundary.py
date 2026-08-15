"""The boundary around Module 015, and the Module 013 seam ADR-0021 opened.

Module 015 holds portfolio state and applies risk rules to it. It does not
decide what to trade. That is the rule ADR-0017 imposes on the engine, applied
two layers up and for a sharper reason: an execution layer that could reach a
research module could flatter a result through its cost assumptions, and a *risk*
layer that could do the same could relax the limit that was about to refuse the
trade - which leaves no trace at all, because the run then looks like one that
was never near its limits.

The second half guards the seam ADR-0021 opened in Module 013. It is one
protocol, one defaulted request field and two call sites, and every one of those
is easy to widen by accident, so all of them are pinned.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import pkgutil
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from aqrp import portfolio as portfolio_package
from aqrp.architecture.checker import check_architecture, iter_imports
from aqrp.architecture.contract import load_contract
from aqrp.engine import engine as engine_module
from aqrp.engine.protocols import OBSERVER_HOOKS, PortfolioObserver, describe_observer
from aqrp.engine.request import BacktestRequest
from aqrp.engine.specs import RiskContext
from aqrp.portfolio.config import PortfolioConfig, RiskLimits
from aqrp.portfolio.engine import PortfolioEngine
from aqrp.portfolio.errors import RiskConfigurationError
from aqrp.portfolio.integration import PortfolioRiskControl
from aqrp.portfolio.rules import RULE_ORDER, build_rules
from aqrp.portfolio.sizing import SizingRequest

if TYPE_CHECKING:
    from aqrp.architecture.contract import ArchitectureContract, Boundary

pytestmark = pytest.mark.architecture

#: The packages Module 015 must never reach for, named individually in the
#: contract. Duplicated here on purpose: if someone quietly shortens the
#: contract's list, this test says so instead of silently agreeing with it.
FORBIDDEN_TO_PORTFOLIO = (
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

BOUNDARY_NAME = "the-portfolio-holds-state-and-does-not-choose-what-to-trade"


def _identifiers_in(target) -> set[str]:
    """Return every identifier the code under a path refers to.

    Args:
        target: A module file, or a directory of them.

    Returns:
        Every name, attribute and imported alias, taken from the parsed syntax
        tree rather than from the text - so prose describing `run_backtest` is
        not flagged and a call made through an alias is not missed.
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
def portfolio_boundary(contract: ArchitectureContract) -> Boundary:
    """Return the boundary protecting the portfolio layer."""
    boundaries = contract.boundaries_for("portfolio")
    assert boundaries, "the portfolio layer declares no boundary"
    return boundaries[0]


class TestTheBoundaryIsDeclared:
    def test_portfolio_is_protected_by_exactly_one_boundary(self, contract):
        assert len(contract.boundaries_for("portfolio")) == 1

    def test_it_protects_module_015(self, portfolio_boundary):
        assert portfolio_boundary.name == BOUNDARY_NAME
        assert portfolio_boundary.module == 15
        assert portfolio_boundary.packages == ("portfolio",)

    @pytest.mark.parametrize("package", FORBIDDEN_TO_PORTFOLIO)
    def test_every_search_capable_package_is_named(self, portfolio_boundary, package: str):
        assert package in portfolio_boundary.must_not_import

    def test_later_modules_are_forbidden_wholesale(self, portfolio_boundary):
        assert portfolio_boundary.forbid_later_modules is True

    def test_the_forbidden_set_covers_every_module_above_015(self, contract):
        forbidden = contract.forbidden_packages("portfolio")
        for module in contract.modules:
            if module.number > 15:
                assert set(module.packages) <= forbidden, (
                    f"module {module.number} is above Module 015 but its packages "
                    "are not forbidden to it"
                )

    def test_it_may_still_import_what_it_is_built_on(self, contract):
        # Over-forbidding would be its own failure: Module 015 genuinely needs
        # the engine whose accounting it reuses and the execution models whose
        # fills it consumes.
        forbidden = contract.forbidden_packages("portfolio")

        assert forbidden.isdisjoint({"engine", "execution", "domain", "core", "utils", "ports"})

    def test_the_layer_table_alone_would_permit_these_imports(self, contract):
        assert set(FORBIDDEN_TO_PORTFOLIO) <= contract.permitted_packages("portfolio")

    def test_the_boundary_cites_a_decision_record_that_exists(self, contract, portfolio_boundary):
        assert portfolio_boundary.adr
        assert (contract.root / portfolio_boundary.adr).is_file()

    def test_the_boundary_states_its_reason(self, portfolio_boundary):
        assert len(portfolio_boundary.reason) > 200


class TestTheSourceTreeSatisfiesIt:
    def test_no_boundary_violations_anywhere(self, request: pytest.FixtureRequest):
        report = check_architecture(root=request.config.rootpath)
        breaches = [violation for violation in report.violations if violation.kind == "boundary"]

        assert breaches == [], "\n".join(str(violation) for violation in breaches)

    def test_the_package_imports_nothing_it_must_not(self, contract):
        # Read the source directly rather than trusting the report, so a bug in
        # the checker cannot make this pass.
        forbidden = contract.forbidden_packages("portfolio")
        root = contract.package_root / "portfolio"

        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            for edge in iter_imports(path, contract.package_root, contract.import_root):
                assert edge.target_package not in forbidden, (
                    f"{path}:{edge.line} imports {edge.target_module}"
                )

    def test_the_dependency_runs_from_portfolio_to_the_engine_and_not_back(self, contract):
        report = check_architecture(root=contract.root)
        from_engine = {
            edge.target_package for edge in report.edges if edge.source_package == "engine"
        }
        from_execution = {
            edge.target_package for edge in report.edges if edge.source_package == "execution"
        }

        assert "portfolio" not in from_engine
        assert "portfolio" not in from_execution

    def test_the_package_is_implemented_rather_than_declared(self):
        # The boundary was enforced while the package was empty. It is worth
        # nothing unless it is still enforced now that it is not.
        assert len(portfolio_package.__all__) > 60
        assert portfolio_package.PortfolioEngine
        assert portfolio_package.PortfolioRiskControl


class TestItHoldsStateAndDoesNotChooseWhatToTrade:
    """Module 015's own surface cannot express a search, a signal or a strategy."""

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
        "genetic",
        "hyperparam",
        "signal",
        "forecast",
        "predict",
    )

    def test_no_public_name_promises_a_search_or_a_signal(self):
        offenders = [
            name
            for name in portfolio_package.__all__
            for verb in self.FORBIDDEN_VERBS
            if verb in name.lower()
        ]

        assert offenders == []

    def test_no_public_callable_in_the_package_promises_one(self):
        offenders: list[str] = []
        for info in pkgutil.iter_modules(portfolio_package.__path__, prefix="aqrp.portfolio."):
            module = importlib.import_module(info.name)
            for name in getattr(module, "__all__", ()):
                offenders.extend(
                    f"{info.name}.{name}" for verb in self.FORBIDDEN_VERBS if verb in name.lower()
                )

        assert offenders == []

    def test_nothing_in_the_package_constructs_or_calls_a_strategy(self, contract):
        names = _identifiers_in(contract.package_root / "portfolio")

        assert "on_bar" not in names
        assert "run_backtest" not in names
        assert "BacktestEngine" not in names
        assert "validate_strategy" not in names

    def test_the_risk_engine_takes_one_order_and_returns_one_decision(self):
        signature = inspect.signature(PortfolioEngine.evaluate)

        # One order, plus what the caller already has working. Nothing that
        # could name a strategy, a parameter space or a set of candidates.
        assert list(signature.parameters) == ["self", "order", "commitments"]
        assert signature.parameters["commitments"].kind is inspect.Parameter.KEYWORD_ONLY
        assert signature.parameters["commitments"].default is None
        assert signature.return_annotation == "RiskDecision"

    def test_no_rule_can_resize_an_order(self):
        # A rule that returned a permitted size would make the strategy's
        # behaviour a function of the risk configuration.
        for _, rule_type in RULE_ORDER:
            signature = inspect.signature(rule_type.evaluate)
            assert signature.return_annotation == "RuleResult"

    def test_no_sizer_can_see_the_portfolios_history(self):
        fields = set(SizingRequest.__dataclass_fields__)

        for forbidden in ("trades", "history", "returns", "audit", "drawdown", "equity_curve"):
            assert forbidden not in fields

    def test_the_package_holds_no_martingale(self, contract):
        source = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted((contract.package_root / "portfolio").rglob("*.py"))
            if "__pycache__" not in path.parts
        ).lower()

        # Named only where the module explains that it does not do it.
        assert source.count("martingale") <= 3
        assert "recovery_multiplier" not in source


class TestTheModule013SeamStaysNarrow:
    """ADR-0021's extension, pinned so it cannot widen unnoticed."""

    def test_the_observer_protocol_has_exactly_two_hooks(self):
        assert OBSERVER_HOOKS == ("on_fill", "on_mark")
        members = {
            name
            for name in dir(PortfolioObserver)
            if not name.startswith("_") and callable(getattr(PortfolioObserver, name, None))
        }

        assert members == {"on_fill", "on_mark"}

    def test_neither_hook_returns_anything(self):
        for hook in OBSERVER_HOOKS:
            assert inspect.signature(getattr(PortfolioObserver, hook)).return_annotation == "None"

    def test_the_engine_ignores_whatever_an_observer_returns(self):
        source = inspect.getsource(engine_module.BacktestEngine)

        assert "observer.on_fill(fill, spec)" in source
        assert "observer.on_mark(state, prices)" in source
        # No assignment from either call: a return value that was used would be
        # a route for an observer to change the run.
        assert "= observer.on_fill" not in source
        assert "= observer.on_mark" not in source

    def test_the_engine_calls_nothing_else_on_an_observer(self):
        source = inspect.getsource(engine_module.BacktestEngine)
        calls = {
            line.split("observer.", 1)[1].split("(", 1)[0]
            for line in source.splitlines()
            if "observer." in line and "(" in line.split("observer.", 1)[1]
        }

        assert calls <= {"on_fill", "on_mark"}

    def test_the_request_field_defaults_to_empty(self):
        assert BacktestRequest.__dataclass_fields__["observers"].default == ()

    def test_the_manifest_records_the_observers(self):
        described = describe_observer(_MinimalObserver())

        assert described["hooks"] == ["on_fill", "on_mark"]
        assert described["class"] == "_MinimalObserver"

    def test_an_observer_publishing_no_fingerprint_still_leaves_a_trace(self):
        assert describe_observer(_MinimalObserver())["module"]

    def test_the_risk_context_did_not_grow(self):
        # ADR-0021 chose the observer over widening the context. If fields are
        # ever added here, the ADR's argument has to be revisited.
        assert set(RiskContext.__dataclass_fields__) == {
            "symbol",
            "side",
            "quantity",
            "price",
            "spec",
            "equity",
            "balance",
            "free_margin",
            "used_margin",
            "open_positions",
            "current_quantity",
            "gross_exposure",
            "drawdown",
            "metadata",
        }

    def test_the_context_still_carries_no_stop_loss(self):
        # The premise of the refusal PortfolioRiskControl makes at construction.
        assert "stop_loss" not in RiskContext.__dataclass_fields__

    def test_the_stop_based_limits_are_refused_rather_than_silently_disabled(self):
        with pytest.raises(RiskConfigurationError, match="no stop loss"):
            PortfolioRiskControl(
                PortfolioConfig(initial_capital=1.0, limits=RiskLimits(max_order_risk=0.01)),
                started_at=datetime(2026, 1, 1, tzinfo=UTC),
            )


class TestTheRuleTableMatchesTheConfiguration:
    def test_every_rule_in_the_table_names_a_real_limit(self):
        for name, _ in RULE_ORDER:
            assert name in RiskLimits.__dataclass_fields__

    def test_every_limit_that_can_be_configured_is_in_the_table(self):
        configurable = {name for name in RiskLimits.__dataclass_fields__ if name.startswith("max_")}

        assert configurable == {name for name, _ in RULE_ORDER}

    def test_the_two_unconditional_rules_are_always_present(self):
        names = [rule.rule for rule in build_rules(RiskLimits())]

        assert names[:2] == ["margin", "complete_valuation"]

    def test_the_loss_limits_are_evaluated_before_the_shape_limits(self):
        order = [name for name, _ in RULE_ORDER]

        assert order.index("max_daily_loss") < order.index("max_concentration")
        assert order.index("max_drawdown") < order.index("max_gross_exposure")


class _MinimalObserver:
    """An observer implementing both hooks and publishing no fingerprint."""

    def on_fill(self, fill, spec) -> None:
        """Ignore the leg."""

    def on_mark(self, state, prices) -> None:
        """Ignore the mark."""
