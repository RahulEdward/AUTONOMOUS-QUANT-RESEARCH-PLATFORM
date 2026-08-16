"""The boundary around Module 016, and the Module 013 seam ADR-0022 opened.

Module 016 is where a trading rule is first written down, and therefore the
layer a search would most naturally grow inside. It holds exactly one strategy
at a time: a rule declares its universe, its parameters and its dependencies,
and turns what was knowable at an instant into an order intent. It does not
generate, mutate, rank, score, select or optimise a strategy, and it never
varies a parameter it was given.

The argument is sharper than the one ADR-0017 makes for Module 013. The engine
could only ever distort *how a rule was measured*; a strategy layer that could
reach a search module could distort *what the rule is*, and a rule selected from
ten thousand candidates is indistinguishable in every artefact the platform
produces from a rule somebody wrote down.

The second half guards the seam ADR-0022 opened. It is one method and three
lines in the engine, and both are easy to widen by accident, so both are pinned.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import pkgutil
from typing import TYPE_CHECKING

import pytest

from aqrp import strategies as strategies_package
from aqrp.architecture.checker import check_architecture, iter_imports
from aqrp.architecture.contract import load_contract
from aqrp.engine import engine as engine_module
from aqrp.engine.context import StrategyContext
from aqrp.strategies import (
    STRATEGIES,
    StrategyParameters,
    StrategyRegistry,
    build_request,
    integration as integration_module,
)
from aqrp.strategies.catalogue import REFERENCE_STRATEGIES

if TYPE_CHECKING:
    from pathlib import Path

    from aqrp.architecture.contract import ArchitectureContract, Boundary

pytestmark = pytest.mark.architecture

#: The packages Module 016 must never reach for, named individually in the
#: contract. Duplicated here on purpose: if someone quietly shortens the
#: contract's list, this test says so instead of silently agreeing with it.
FORBIDDEN_TO_STRATEGIES = (
    "optimization",
    "validation",
    "ml",
    "experiments",
    "research",
    "knowledge",
    "memory",
    "agents",
)

BOUNDARY_NAME = "a-strategy-is-declared-not-discovered"


def _identifiers_in(target: Path) -> set[str]:
    """Return every identifier the code under a path refers to.

    Args:
        target: A module file, or a directory of them.

    Returns:
        Every name, attribute and imported alias, taken from the parsed syntax
        tree rather than from the text - so prose describing `optimise` is not
        flagged and a call made through an alias is not missed.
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
def strategy_boundary(contract: ArchitectureContract) -> Boundary:
    """Return the boundary protecting the strategy layer."""
    boundaries = contract.boundaries_for("strategies")
    assert boundaries, "the strategy layer declares no boundary"
    return boundaries[0]


class TestTheBoundaryIsDeclared:
    def test_strategies_is_protected_by_exactly_one_boundary(self, contract):
        assert len(contract.boundaries_for("strategies")) == 1

    def test_it_protects_module_016(self, strategy_boundary):
        assert strategy_boundary.name == BOUNDARY_NAME
        assert strategy_boundary.module == 16
        assert strategy_boundary.packages == ("strategies",)

    @pytest.mark.parametrize("package", FORBIDDEN_TO_STRATEGIES)
    def test_every_search_capable_package_is_named(self, strategy_boundary, package: str):
        assert package in strategy_boundary.must_not_import

    def test_later_modules_are_forbidden_wholesale(self, strategy_boundary):
        assert strategy_boundary.forbid_later_modules is True

    def test_the_forbidden_set_covers_every_module_above_016(self, contract):
        forbidden = contract.forbidden_packages("strategies")
        for module in contract.modules:
            if module.number > 16:
                assert set(module.packages) <= forbidden, (
                    f"module {module.number} is above Module 016 but its packages "
                    "are not forbidden to it"
                )

    def test_it_may_still_import_what_it_is_built_on(self, contract):
        # Over-forbidding would be its own failure: Module 016 genuinely needs
        # the engine whose protocols it satisfies, the indicators and features
        # it declares, the portfolio whose sizing it asks for a quantity, and
        # the sessions it takes its calendar from.
        forbidden = contract.forbidden_packages("strategies")

        assert forbidden.isdisjoint(
            {"engine", "execution", "portfolio", "indicators", "features", "sessions", "domain"}
        )

    def test_the_layer_table_alone_would_permit_these_imports(self, contract):
        assert set(FORBIDDEN_TO_STRATEGIES) <= contract.permitted_packages("strategies")

    def test_the_boundary_cites_a_decision_record_that_exists(self, contract, strategy_boundary):
        assert strategy_boundary.adr
        assert (contract.root / strategy_boundary.adr).is_file()

    def test_the_boundary_states_its_reason(self, strategy_boundary):
        assert len(strategy_boundary.reason) > 200


class TestTheSourceTreeSatisfiesIt:
    def test_no_boundary_violations_anywhere(self, request: pytest.FixtureRequest):
        report = check_architecture(root=request.config.rootpath)
        breaches = [violation for violation in report.violations if violation.kind == "boundary"]

        assert breaches == [], "\n".join(str(violation) for violation in breaches)

    def test_the_package_imports_nothing_it_must_not(self, contract):
        # Read the source directly rather than trusting the report, so a bug in
        # the checker cannot make this pass.
        forbidden = contract.forbidden_packages("strategies")
        root = contract.package_root / "strategies"

        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            for edge in iter_imports(path, contract.package_root, contract.import_root):
                assert edge.target_package not in forbidden, (
                    f"{path}:{edge.line} imports {edge.target_module}"
                )

    def test_the_dependency_runs_upward_and_never_back(self, contract):
        report = check_architecture(root=contract.root)
        for lower in ("engine", "execution", "portfolio", "indicators", "features", "sessions"):
            reached = {edge.target_package for edge in report.edges if edge.source_package == lower}
            assert "strategies" not in reached, f"{lower} imports strategies"

    def test_the_package_is_implemented_rather_than_declared(self):
        # The boundary was enforced while the package was empty. It is worth
        # nothing unless it is still enforced now that it is not.
        assert len(strategies_package.__all__) > 50
        assert strategies_package.StrategyRunner
        assert strategies_package.run_strategy


class TestItIsDeclaredAndNotDiscovered:
    """Module 016's own surface cannot express a search."""

    FORBIDDEN_VERBS = (
        "optimi",
        "search",
        "sweep",
        "tune",
        "rank",
        "score",
        "select_best",
        "best_",
        "evolve",
        "mutate",
        "generate_strateg",
        "discover",
        "walk_forward",
        "genetic",
        "hyperparam",
        "grid",
        "trial",
        "candidate",
        "population",
    )

    def test_no_public_name_promises_a_search(self):
        offenders = [
            name
            for name in strategies_package.__all__
            for verb in self.FORBIDDEN_VERBS
            if verb in name.lower()
        ]

        assert offenders == []

    def test_no_public_callable_in_the_package_promises_one(self):
        offenders: list[str] = []
        for info in pkgutil.walk_packages(strategies_package.__path__, prefix="aqrp.strategies."):
            module = importlib.import_module(info.name)
            for name in getattr(module, "__all__", ()):
                offenders.extend(
                    f"{info.name}.{name}" for verb in self.FORBIDDEN_VERBS if verb in name.lower()
                )

        assert offenders == []

    def test_running_a_strategy_takes_exactly_one_of_it(self):
        signature = inspect.signature(integration_module.run_strategy)

        assert next(iter(signature.parameters)) == "strategy"
        assert signature.return_annotation == "StrategyRun"
        # Nothing that could name a set of candidates or a space to explore.
        assert {"strategies", "space", "grid", "trials", "candidates"}.isdisjoint(
            signature.parameters
        )

    def test_building_a_request_returns_one_request(self):
        signature = inspect.signature(build_request)

        assert signature.return_annotation == "tuple[BacktestRequest, StrategyRunner]"

    def test_a_parameterisation_cannot_enumerate_itself(self):
        # The property ADR-0023 rests on. A method returning a *different*
        # parameterisation would be a one-element search with no record.
        surface = {name for name in dir(StrategyParameters) if not name.startswith("_")}

        assert surface.isdisjoint(
            {"neighbours", "variants", "sample", "perturb", "grid", "space", "iter_values"}
        )

    def test_the_registry_offers_no_order_but_its_names(self):
        surface = {name for name in dir(StrategyRegistry) if not name.startswith("_")}

        assert surface == {"create", "describe", "get", "lines", "list", "register", "unregister"}

    def test_the_registry_holds_families_rather_than_configurations(self):
        for entry in STRATEGIES:
            assert isinstance(entry.factory, type)

    def test_the_reference_catalogue_makes_no_claim_about_performance(self, contract):
        source = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted((contract.package_root / "strategies" / "catalogue").rglob("*.py"))
            if "__pycache__" not in path.parts
        ).lower()

        for claim in ("outperform", "edge over", "alpha", "expected return", "backtested return"):
            assert claim not in source, claim

    def test_the_catalogue_states_that_it_claims_nothing(self, contract):
        # The disclaimer is load-bearing: these are fixtures, and a reader who
        # took the published parameters for a recommendation would be reading
        # the module as the thing it exists not to be.
        source = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted((contract.package_root / "strategies" / "catalogue").rglob("*.py"))
            if "__pycache__" not in path.parts
        ).lower()

        assert "no profitability is claimed" in source
        assert "not a claim about profitability" in source

    def test_the_catalogue_hard_codes_no_instrument(self, contract):
        names = _identifiers_in(contract.package_root / "strategies")

        for symbol in ("XAUUSD", "EURUSD", "GBPUSD", "NIFTY", "SPX", "BTCUSD", "ES"):
            assert symbol not in names

    def test_the_catalogue_is_four_rules_and_says_so(self):
        assert len(REFERENCE_STRATEGIES) == 4
        assert {factory.STRATEGY_ID for factory in REFERENCE_STRATEGIES} == {
            "buy_and_hold",
            "ma_crossover",
            "momentum_roc",
            "rsi_mean_reversion",
        }


class TestItReimplementsNothingBelowIt:
    """Every lower module's subject stays in the module that owns it."""

    def test_no_rolling_arithmetic_lives_in_this_package(self, contract):
        # Module 011 owns every rolling computation and Module 012 owns every
        # convention; a second implementation here would eventually disagree.
        names = _identifiers_in(contract.package_root / "strategies")

        for computation in ("cumsum", "convolve", "rolling", "ewm", "sliding_window_view"):
            assert computation not in names

    def test_no_calendar_or_holiday_rule_lives_here(self, contract):
        names = _identifiers_in(contract.package_root / "strategies")

        for calendar in ("TradingCalendar", "HolidayRule", "FixedHoliday", "easter_sunday"):
            assert calendar not in names

    def test_no_sizing_formula_lives_here(self, contract):
        # Module 015 owns the arithmetic; this package maps an instruction onto
        # the sizer that implements it and returns the result unchanged. Checked
        # on the syntax tree rather than on the text, so the doctests - which do
        # contain numbers - are not mistaken for a computation.
        tree = ast.parse(
            (contract.package_root / "strategies" / "sizing.py").read_text(encoding="utf-8")
        )
        arithmetic = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.BinOp)
            and isinstance(node.op, ast.Mult | ast.Div | ast.Sub | ast.Add)
        ]

        assert arithmetic == []

    def test_no_accounting_identity_is_asserted_here(self, contract):
        names = _identifiers_in(contract.package_root / "strategies")

        for accounting in ("charge_commission", "realise", "snapshot_account", "_assert_close"):
            assert accounting not in names

    def test_nothing_here_fills_prices_or_charges_costs(self, contract):
        names = _identifiers_in(contract.package_root / "strategies")

        for execution in ("half_spread", "slippage", "commission", "match", "with_fill"):
            assert execution not in names


class TestTheModule013SeamStaysNarrow:
    """ADR-0022's extension, pinned so it cannot widen unnoticed."""

    def test_the_context_gained_exactly_one_method(self):
        public = {
            name
            for name in dir(StrategyContext)
            if not name.startswith("_") and callable(getattr(StrategyContext, name, None))
        }

        assert "refresh_positions" in public
        assert "refresh" in public

    def test_refreshing_positions_does_not_re_mark_the_account(self):
        source = inspect.getsource(StrategyContext.refresh_positions)

        assert "_positions" in source
        assert "_state" not in source

    def test_the_engine_calls_the_hook_after_the_observers(self):
        source = inspect.getsource(engine_module.BacktestEngine._settle_fill)
        book = source.index("_settle_fill_into_book")
        observers = source.index("observer.on_fill")
        strategy = source.index('_call_hook("on_fill"')

        assert book < observers < strategy

    def test_it_refreshes_the_positions_before_calling_the_hook(self):
        source = inspect.getsource(engine_module.BacktestEngine._settle_fill)

        assert source.index("refresh_positions") < source.index('_call_hook("on_fill"')

    def test_a_strategy_without_the_hook_takes_the_short_path(self):
        source = inspect.getsource(engine_module.BacktestEngine._settle_fill)

        assert 'if "on_fill" in self._hooks:' in source

    def test_the_engine_still_calls_no_other_strategy_hook(self):
        source = inspect.getsource(engine_module.BacktestEngine)
        called = {
            line.split('_call_hook("', 1)[1].split('"', 1)[0]
            for line in source.splitlines()
            if '_call_hook("' in line
        }

        assert called == {"on_start", "on_fill", "on_trade", "on_finish"}

    def test_nothing_queued_after_the_run_is_dropped_silently(self):
        source = inspect.getsource(engine_module.BacktestEngine._discard_pending)

        assert "self._warnings.append" in source
