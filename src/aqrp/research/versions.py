"""Which build of every module a run executed against.

One function and one constant. :func:`module_versions` reads the version each
module below this one declares about itself and returns them as a sorted mapping.

**The mapping reaches the run identity, and that is the point.** A plan replayed
against a different backtest engine, a different metric contract or a different
optimiser is a different execution, and nothing else in the record would say so.
Two runs whose plan fingerprints agree and whose module versions do not are two
runs, and a resume that found the versions had moved refuses rather than stitching
half a study onto half of another.

**Every version is read from the module that owns it.** There is no table here
mapping module numbers to strings that somebody has to remember to update: the
constants are imported, so a module that bumps its own version bumps what this
records, in the same commit, without anyone being told.

**Absence is recorded as absence.** A module that declares no version constant
appears with an empty string rather than being omitted or given a plausible
default. A reader can then tell "this module does not version itself" from "this
module was at 1.0.0", and the reproducibility assessment can say which components
it could not pin.
"""

from __future__ import annotations

from typing import Final

from aqrp.__about__ import __version__ as platform_version
from aqrp.datasets.identity import DATASET_ENGINE_VERSION
from aqrp.engine.reproducibility import ENGINE_VERSION
from aqrp.experiments.identity import RECORDING_ENGINE_VERSION
from aqrp.optimization.identity import OPTIMIZATION_ENGINE_VERSION
from aqrp.research.identity import ORCHESTRATION_ENGINE_VERSION
from aqrp.robustness.identity import ROBUSTNESS_ENGINE_VERSION
from aqrp.statistics.identity import STATISTICS_ENGINE_VERSION
from aqrp.statistics.registry import METRIC_CONTRACT_VERSION
from aqrp.validation.identity import VALIDATION_ENGINE_VERSION
from aqrp.validation.rules import RULESET_VERSION

__all__ = ["ORCHESTRATED_MODULES", "module_versions"]

#: The modules an orchestrated run can call, by the name used in the recorded
#: mapping. Ordered by module number, which is also the order the reference
#: pipeline runs them in.
ORCHESTRATED_MODULES: Final[tuple[str, ...]] = (
    "engine",
    "datasets",
    "validation",
    "validation_rules",
    "statistics",
    "statistics_metrics",
    "robustness",
    "optimization",
    "experiments",
    "research",
    "platform",
)


def module_versions() -> dict[str, str]:
    """Return the version of every module a run can call.

    Read at the moment a run is created rather than cached at import, so that a
    process which reloaded a module records what it actually ran against.

    Returns:
        A mapping of module name to version, in sorted key order so that the digest
        derived from it does not depend on insertion order.

    Example:
        >>> versions = module_versions()
        >>> versions["research"] == ORCHESTRATION_ENGINE_VERSION
        True
        >>> sorted(versions) == sorted(ORCHESTRATED_MODULES)
        True
    """
    return dict(
        sorted(
            {
                "datasets": DATASET_ENGINE_VERSION,
                "engine": ENGINE_VERSION,
                "experiments": RECORDING_ENGINE_VERSION,
                "optimization": OPTIMIZATION_ENGINE_VERSION,
                "platform": platform_version,
                "research": ORCHESTRATION_ENGINE_VERSION,
                "robustness": ROBUSTNESS_ENGINE_VERSION,
                "statistics": STATISTICS_ENGINE_VERSION,
                "statistics_metrics": METRIC_CONTRACT_VERSION,
                "validation": VALIDATION_ENGINE_VERSION,
                "validation_rules": RULESET_VERSION,
            }.items()
        )
    )
