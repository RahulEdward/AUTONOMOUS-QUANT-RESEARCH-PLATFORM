"""The quality rules.

Four families, run in this order because each assumes the previous one's
answers:

============  ==================================================================
Family        Asks
============  ==================================================================
Structure     Is this a series at all? Ordering, duplication, gaps, cadence.
OHLC          Is each bar internally coherent? The only certain findings.
Anomalies     Is this bar plausible given the rest? Every one a judgement.
Calendar      Are the timestamps where they should be? Detectors only.
============  ==================================================================

Running a spike detector over unsorted bars measures returns between unrelated
instants; running a gap detector over duplicates counts zero-length gaps. The
order is not a preference.

Adding a rule: subclass :class:`~aqrp.quality.rules.base.BaseRule`, implement
``check``, and add it to the family's factory. It will be picked up by the
analyser, appear in the report's ``rules_run``, and be skippable by name.
"""

from __future__ import annotations

from aqrp.quality.rules.anomalies import PriceAnomalyRule, VolumeAnomalyRule, anomaly_rules
from aqrp.quality.rules.base import (
    BaseRule,
    QualityRule,
    RuleContext,
    RuleSettings,
    SeriesStatistics,
)
from aqrp.quality.rules.calendar import (
    DaylightSavingRule,
    SessionRule,
    TimeframeRule,
    calendar_rules,
)
from aqrp.quality.rules.ohlc import FlatnessRule, OhlcIntegrityRule, SpreadRule, ohlc_rules
from aqrp.quality.rules.structure import (
    CadenceRule,
    ContinuityRule,
    OrderingRule,
    structural_rules,
)

__all__ = [
    "BaseRule",
    "CadenceRule",
    "ContinuityRule",
    "DaylightSavingRule",
    "FlatnessRule",
    "OhlcIntegrityRule",
    "OrderingRule",
    "PriceAnomalyRule",
    "QualityRule",
    "RuleContext",
    "RuleSettings",
    "SeriesStatistics",
    "SessionRule",
    "SpreadRule",
    "TimeframeRule",
    "VolumeAnomalyRule",
    "all_rules",
    "anomaly_rules",
    "calendar_rules",
    "ohlc_rules",
    "structural_rules",
]


def all_rules() -> list[BaseRule]:
    """Return every rule, in the order the analyser should run them.

    Returns:
        Structure, then OHLC, then anomalies, then calendar - see the module
        docstring for why the order is load-bearing.
    """
    return [*structural_rules(), *ohlc_rules(), *anomaly_rules(), *calendar_rules()]
