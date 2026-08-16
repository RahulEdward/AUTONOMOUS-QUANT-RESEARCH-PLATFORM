"""A small, deterministic reference catalogue - and what it is not.

Four rules: buy-and-hold, a moving-average crossover, a rate-of-change momentum
rule and an RSI mean-reversion rule with a cooldown. Importing this package
registers all four in :data:`~aqrp.strategies.registry.STRATEGIES`.

**These are fixtures, not recommendations.** Each exists to exercise a part of
the framework that the others do not:

=========================  ==================================================
Rule                       What it proves
=========================  ==================================================
``buy_and_hold``           no dependencies, no warm-up, one entry held to the
                           end - the control against which every other number
                           is read
``ma_crossover``           two indicator dependencies, a composed warm-up, and
                           reversal: long to short in one decision
``momentum_roc``           a dead band, a third state, and a flat target that
                           closes a position exactly once
``rsi_mean_reversion``     an explicit exit distinct from a flat target, and
                           state that must survive a snapshot
=========================  ==================================================

**No profitability is claimed, implied or measured here.** The parameters are
the published conventional ones - ten and thirty, fourteen, thirty and seventy -
chosen because a reader already knows what they mean, not because anything was
tried. Nothing in this package or the one above it searches a parameter space,
ranks these four against each other, or reports a best. If any of that is
wanted, it belongs to Modules 018-025, which sit above this one and are
forbidden to reach into it.

**They hold no instrument.** Every rule takes its universe from the caller, and
no symbol appears anywhere in this package.
"""

from __future__ import annotations

from aqrp.strategies.catalogue.buy_and_hold import BuyAndHold
from aqrp.strategies.catalogue.crossover import MovingAverageCrossover
from aqrp.strategies.catalogue.mean_reversion import RsiMeanReversion
from aqrp.strategies.catalogue.momentum import MomentumRoc

__all__ = [
    "REFERENCE_STRATEGIES",
    "BuyAndHold",
    "MomentumRoc",
    "MovingAverageCrossover",
    "RsiMeanReversion",
]

#: The four reference rules, in the order the table above lists them. A tuple
#: rather than a mapping keyed on anything a score could be attached to: this is
#: a list of fixtures, and nothing in the platform ranks it.
REFERENCE_STRATEGIES: tuple[type, ...] = (
    BuyAndHold,
    MovingAverageCrossover,
    MomentumRoc,
    RsiMeanReversion,
)
