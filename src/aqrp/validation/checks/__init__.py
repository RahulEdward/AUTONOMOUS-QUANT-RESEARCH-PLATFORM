"""The rule families, and the one function that collects them.

Twelve modules, one per family, and every rule in the package is an instance of a
class in one of them. The split is by *what a rule reads* rather than by how
serious it is, because a reader looking for "what does this package check about
sessions?" wants one file and a reader looking for "what is fatal?" wants a
filter over a report.

    schema: the declared columns, their roles and their types
    timestamps: the timeline - order, duplicates, coverage, spacing
    prices: OHLC relationships and price validity
    volume: what volume can and cannot be
    missing: holes, classified into expected, suspicious and invalid
    anomalies: behaviour far outside the series' own distribution
    sessions: agreement with the declared calendar
    instruments: the panel across several instruments
    adjustment: corporate actions and contract rolls, as recorded
    features: features and indicators against their metadata
    warmup: where the dataset actually begins
    labels: the target, and its separation from the inputs
    splits: whether the segments partition time in order
    provenance: whether the record describes the dataset

:func:`all_rules` returns one instance of every one of them. It is the only place
the full set is enumerated, and a rule that is not in it does not exist as far as
the engine is concerned - which is deliberate: an implicitly discovered rule set
would depend on what a process happened to import, and a report's contents would
depend on execution order.
"""

from __future__ import annotations

from aqrp.validation.checks.adjustment import adjustment_rules
from aqrp.validation.checks.anomalies import anomaly_rules
from aqrp.validation.checks.features import feature_rules
from aqrp.validation.checks.instruments import instrument_rules
from aqrp.validation.checks.labels import label_rules
from aqrp.validation.checks.missing import missing_rules
from aqrp.validation.checks.prices import price_rules
from aqrp.validation.checks.provenance import provenance_rules
from aqrp.validation.checks.schema import schema_rules
from aqrp.validation.checks.sessions import session_rules
from aqrp.validation.checks.splits import split_rules
from aqrp.validation.checks.timestamps import timestamp_rules
from aqrp.validation.checks.volume import volume_rules
from aqrp.validation.checks.warmup import warmup_rules
from aqrp.validation.rules import RuleRegistry, ValidationRule

__all__ = [
    "adjustment_rules",
    "all_rules",
    "anomaly_rules",
    "default_registry",
    "feature_rules",
    "instrument_rules",
    "label_rules",
    "missing_rules",
    "price_rules",
    "provenance_rules",
    "schema_rules",
    "session_rules",
    "split_rules",
    "timestamp_rules",
    "volume_rules",
    "warmup_rules",
]


def all_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every rule the package ships.

    Returns:
        The rules, grouped by family in the order the families are documented
        above. The registry sorts them by identifier before running them, so this
        order affects nothing but a reader.
    """
    return (
        *schema_rules(),
        *timestamp_rules(),
        *price_rules(),
        *volume_rules(),
        *missing_rules(),
        *anomaly_rules(),
        *session_rules(),
        *instrument_rules(),
        *adjustment_rules(),
        *feature_rules(),
        *warmup_rules(),
        *label_rules(),
        *split_rules(),
        *provenance_rules(),
    )


def default_registry() -> RuleRegistry:
    """Return a registry holding every rule the package ships.

    Returns:
        A new registry. New rather than shared: a registry is handed to a
        validator, and a module-level one would let a caller that registered its
        own rule change what every other caller in the process checks.

    Raises:
        RuleRegistrationError: If two shipped rules claim one identifier, which
            is a defect in this package rather than in a caller's configuration.
    """
    return RuleRegistry(all_rules())
