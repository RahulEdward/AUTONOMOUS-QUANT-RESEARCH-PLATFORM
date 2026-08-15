"""Prepare a continuous futures series, then turn it into model inputs.

The point of this example is the two things a study is usually missing rather
than the two it usually has. It builds a continuous ES series and shows *which
contract each bar came from* and *what the printed prices were*; then it builds
a feature set and shows *how many leading rows are warm-up* and *which column
reads the future*.

Every number below is derivable from the objects the platform hands back. None
of it needs a chart, and none of it can be recovered later from a bare matrix of
floats.

Run it from the repository root, with or without an install::

    python examples/04_instruments_and_features.py
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

# Makes the example runnable from a bare checkout, before `pip install -e .`.
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from aqrp.domain.chunks import BarChunk
from aqrp.features import FeatureContext, FeaturePipeline, PipelineOptions
from aqrp.instruments import (
    ActionSchedule,
    AdjustmentMethod,
    ContractMonth,
    ContractQuotes,
    CorporateAction,
    CorporateActionType,
    PreparationSpec,
    RollRule,
    RollTrigger,
    build_continuous,
    expiration_calendar,
    get_specification,
    prepare_continuous,
    prepare_equity,
)

#: Delivery year of the synthetic contracts. In the past, because the platform's
#: loader refuses a bar stamped after the wall clock and an example should look
#: like real data.
YEAR = 2024


def contract_history(root: str, month: int, level: float, seed: int) -> ContractQuotes:
    """Build one contract's own daily history, ending at its expiry."""
    contract = get_specification(root).contract_for(ContractMonth(YEAR, month))
    end = contract.last_trade + timedelta(days=2)
    start = end - timedelta(days=300)
    stamps = np.arange(
        np.datetime64(start.isoformat(), "ns"),
        np.datetime64(end.isoformat(), "ns"),
        np.timedelta64(1, "D"),
    )
    generator = np.random.default_rng(seed)
    close = level * (1.0 + np.cumsum(generator.normal(0.0, 0.004, len(stamps))))
    spread = np.abs(generator.normal(0.0, level * 0.002, len(stamps))) + level * 0.0005
    return ContractQuotes(
        contract,
        BarChunk.from_arrays(
            stamps,
            close,
            close + spread,
            close - spread,
            close,
            generator.integers(1_000, 50_000, len(stamps)).astype(float),
        ),
    )


def show_expirations() -> None:
    """Print a root's expiration calendar - the first thing to check."""
    print("=" * 72)
    print("Expirations are rules, not a table")
    print("=" * 72)
    for contract in expiration_calendar("GC", YEAR, YEAR).contracts[:4]:
        notice = contract.first_notice.isoformat() if contract.first_notice else "-"
        print(
            f"  {contract.symbol}  last trade {contract.last_trade}"
            f"  first notice {notice}  roll deadline {contract.roll_deadline}"
        )
    print(
        "\n  Gold's first notice falls a MONTH before its last trading day, which is\n"
        "  why every roll rule measures from `roll_deadline` and not from expiry.\n"
    )


def show_continuous() -> None:
    """Build a continuous series and show what travels with it."""
    print("=" * 72)
    print("A continuous series states what produced it")
    print("=" * 72)
    quotes = [
        contract_history("ES", month, 4000.0 + 30.0 * index, index + 1)
        for index, month in enumerate((3, 6, 9, 12))
    ]
    result = prepare_continuous(
        quotes,
        PreparationSpec("ES", roll=RollRule(trigger=RollTrigger.TRADING_DAYS, offset_days=5)),
    )
    series = result.continuous
    assert series is not None

    print(f"  bars        : {len(series)}")
    print(f"  contracts   : {', '.join(c.symbol for c in series.contracts)}")
    for contract, start, stop in series.segments():
        print(f"    {contract.symbol}: rows {start}-{stop - 1}")
    print(f"  method      : {series.method.value}")
    print(f"  usable      : {result.is_usable}")
    print(f"  validation  : {result.validation.summary()}")
    print("\n  Every roll, with the gap it closed:")
    for event in series.calendar.events:
        print(f"    {event}")

    # The three methods are all defensible and all different. That is the reason
    # the stitch is recorded on the series rather than recomputed on demand.
    print("\n  The same contracts under three methods, at the oldest bar:")
    for method in (
        AdjustmentMethod.NONE,
        AdjustmentMethod.BACKWARD_DIFFERENCE,
        AdjustmentMethod.BACKWARD_RATIO,
    ):
        alternative = build_continuous(
            quotes, RollRule(trigger=RollTrigger.TRADING_DAYS, offset_days=5, method=method)
        )
        print(f"    {method.value:22s} {alternative.chunk.close[0]:10.2f}")
    print("\n  And the printed price is always one call away:")
    print(f"    unadjusted()[0]        {result.unadjusted().close[0]:10.2f}\n")


def show_corporate_actions() -> None:
    """Adjust an equity series and show what was, and was not, corrected."""
    print("=" * 72)
    print("What was skipped is as visible as what was done")
    print("=" * 72)
    stamps = np.arange(
        np.datetime64("2024-01-02", "ns"),
        np.datetime64("2024-07-01", "ns"),
        np.timedelta64(1, "D"),
    )
    generator = np.random.default_rng(19)
    close = 100.0 * (1.0 + np.cumsum(generator.normal(0.0, 0.006, len(stamps))))
    chunk = BarChunk.from_arrays(
        stamps, close, close * 1.004, close * 0.996, close, np.full(len(stamps), 1e6)
    )

    schedule = ActionSchedule.of(
        [
            # This one precedes every bar, so it cannot be measured - and the
            # engine says so rather than guessing a reference price.
            CorporateAction(
                date(2024, 1, 2), CorporateActionType.CASH_DIVIDEND, "ACME", cash_amount=0.4
            ),
            CorporateAction(
                date(2024, 3, 1), CorporateActionType.STOCK_SPLIT, "ACME", terms_new=2.0
            ),
            CorporateAction(
                date(2024, 5, 2), CorporateActionType.CASH_DIVIDEND, "ACME", cash_amount=0.45
            ),
            CorporateAction(
                date(2024, 6, 3),
                CorporateActionType.TICKER_CHANGE,
                "ACME",
                new_symbol="NEWCO",
            ),
        ]
    )
    result = prepare_equity(chunk, schedule, PreparationSpec("ACME"))
    for line in result.lines():
        print(f"  {line}")
    print(f"\n  usable: {result.is_usable}  <- false, because one action was skipped")
    if result.identity is not None:
        print(f"  identity: {' -> '.join(result.identity.aliases())}")
    print(f"  spec fingerprint: {result.spec.fingerprint()[:16]}...\n")


def show_features() -> None:
    """Build a feature set and show warm-up, labels and reproducibility."""
    print("=" * 72)
    print("A feature set is a recipe, and it says what it cannot fill")
    print("=" * 72)
    stamps = np.arange(
        np.datetime64("2024-01-02T00:00", "ns"),
        np.datetime64("2024-01-02T00:00", "ns") + np.timedelta64(2_000, "h"),
        np.timedelta64(1, "h"),
    )
    generator = np.random.default_rng(23)
    close = 100.0 * (1.0 + np.cumsum(generator.normal(0.0, 0.0015, len(stamps))))
    spread = np.abs(generator.normal(0.0, 0.08, len(stamps))) + 0.02
    chunk = BarChunk.from_arrays(
        stamps,
        close,
        close + spread,
        close - spread,
        close,
        generator.integers(1_000, 50_000, len(stamps)).astype(float),
    )

    pipeline = FeaturePipeline.of(
        "returns.log",
        ("volatility.realised", {"window": 20}),
        ("trend.slope", {"window": 30}),
        ("transform.zscore", {"window": 60}, ("volatility_realised_20",)),
        ("labels.forward_return", {"horizon": 5}),
        options=PipelineOptions(workers=2),
    )
    result = pipeline.build(FeatureContext(chunk=chunk))

    for line in result.lines():
        print(f"  {line}")

    print("\n  The z-score's warm-up is composed along its chain:")
    plan = pipeline.plan
    print(f"    volatility_realised_20 : {plan.warmup['volatility_realised_20']}")
    print(f"    transform_zscore_60    : {plan.warmup['transform_zscore_60']}  <- 20 + 59")

    print("\n  The label is flagged and excluded from the model matrix:")
    print(f"    labels : {result.frame.leaking()}")
    print(f"    inputs : {result.frame.inputs()}")
    print(f"    matrix : {result.matrix().shape}")

    print("\n  And the whole set is reproducible from its fingerprint:")
    print(f"    {pipeline.fingerprint()}")
    rebuilt = FeaturePipeline(specs=pipeline.specs)
    print(f"    rebuilt identically: {rebuilt.fingerprint() == pipeline.fingerprint()}\n")


def main() -> None:
    """Run every part of the example."""
    show_expirations()
    show_continuous()
    show_corporate_actions()
    show_features()
    print("=" * 72)
    print("See docs/INSTRUMENTS.md and docs/FEATURES.md for the reasoning.")
    print("=" * 72)


if __name__ == "__main__":
    main()
