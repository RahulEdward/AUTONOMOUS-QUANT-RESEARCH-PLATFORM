"""Module 017 - Research dataset engine.

The layer that turns market data into the thing a research experiment is
actually run against, and turns the *recipe* into something that can be
recorded, re-run and held to::

    from aqrp.datasets import (
        DatasetBuilder,
        DatasetSpec,
        InMemorySource,
        LabelSpec,
        MissingDataSpec,
        MissingPolicy,
        SplitSpec,
    )

    spec = DatasetSpec(
        name="eurusd-momentum",
        universe=("EURUSD",),
        timeframe="1h",
        start=start,
        end=end,
        source=source.identity,
        missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
        indicators=(IndicatorRequest.of("rsi", period=14),),
        features=(FeatureSpec.of("volatility.atr", window=14),),
        labels=(LabelSpec.of("labels.forward_return", horizon=5),),
        split=SplitSpec.fractional(train=0.6, validation=0.2, test=0.2, purge_bars=5),
    )

    dataset = DatasetBuilder(spec).build(source)

    dataset.features()  # what a rule may read
    dataset.labels()  # what it may not
    dataset.usable()  # the rows a model may be fitted on
    dataset.segment(SplitRole.TEST)  # purged and embargoed already
    dataset.snapshot.to_json()  # and exactly what produced all of it

Six properties hold everywhere in the package.

**A dataset is a fingerprinted specification, not a table of numbers.** A table
cannot be checked, rebuilt, or compared with the table another study called by
the same name. :class:`~aqrp.datasets.spec.DatasetSpec` digests the universe,
the coverage, the alignment, the missing-data policy, the adjustment, every
feature, every indicator - *including the version of every Module 012
convention* - and the split. Two builds whose specifications and sources
fingerprint identically must produce identical datasets.

**Identity and version are two questions.**
:attr:`~aqrp.datasets.identity.DatasetIdentity.dataset_id` says *which dataset*
and is derived from configuration alone;
:attr:`~aqrp.datasets.identity.DatasetIdentity.dataset_version` says *which
build* and incorporates the data's own digest. A vendor who restates six months
of history leaves the first unchanged and the second not, and that difference is
the only place the restatement is visible.

**Features and labels are separated structurally, in three places.** The
declaration refuses a forward-looking factory under ``features`` and requires
one under ``labels``; the schema derives ``is_forward_looking`` from the role
rather than from a flag; and :meth:`~aqrp.datasets.dataset.Dataset.view` refuses
to build a decision-time view containing a label unless the caller types out
``allow_labels=True``. One check at declaration time is not enough to prevent a
model matrix that quietly held its own target.

**Nothing is invented and nothing important is inferred.** There is no default
missing-data policy. A forward fill is permitted only for columns the
specification names, never for a price, and every value it produces is counted
and reported as ``CONTAINS INVENTED DATA``. Absent bars are ``nan`` with a
provenance column saying so, because absent data is not wrong data.

**Warm-up is accounted for, whatever the policy does with it.** A dataset states
where its raw data begins, where its dependencies become computable, where every
requested column becomes valid, and where the label horizon stops it being
computable at the tail. The policy decides which rows survive; the account
decides what a reader is told.

**Splits preserve time, and a split that would leak is refused.** Segments are
contiguous, ordered and non-overlapping, there is no shuffle option, and a
labelled dataset whose purge is narrower than its label horizon raises rather
than building - because those training rows read bars inside the following
segment and nothing else in any artefact shows it.

What this package does *not* own is any computation. The read is a
:class:`~aqrp.datasets.source.DatasetSource`'s, the adjustment arithmetic is
Module 010's, and every feature, indicator and label is computed by Module 011's
pipeline through Module 012's registry - one graph, one composed warm-up, one
cache, one leak check. There is no rolling arithmetic, no calendar, no
adjustment factor and no indicator recurrence in this package.

Boundary
    Layer: **application**. Depends on the kernel, utilities, the domain,
    configuration, observability, and - inside its own layer - on
    :mod:`aqrp.sessions`, :mod:`aqrp.instruments`, :mod:`aqrp.features` and
    :mod:`aqrp.indicators`. It **constructs** a dataset; it does not search for
    one. No feature selection, no timeframe search, no split search, no
    parameter search, no ranking, no model selection and no research
    orchestration - those are Modules 018 and 020-027, all of which sit above
    this one and call into it. Declared in ``architecture.yaml`` under ``boundaries:``
    and recorded in
    `ADR-0025 <../../../docs/adr/0025-a-dataset-is-constructed-not-searched.md>`_.

Submodules:
    access: Bounded, chunked and cursor reads of a built dataset.
    alignment: Several instruments on one timeline, and the missing-data rules.
    builder: One specification and one source into one dataset.
    cache: Built datasets, keyed so one configuration's answer never serves
        another.
    columns: The schema, and the feature/label separation it carries.
    dataset: The dataset itself, and read-only views of it.
    enums: The closed vocabularies a dataset is described with.
    errors: The typed failures.
    identity: Which dataset this is, and which build of it.
    manifest: The record of the build, and the research snapshot around it.
    source: Where the raw bars come from, as a protocol.
    spec: Everything that decides what a dataset contains.
    splits: Chronological splitting, with purge and embargo.
    warmup: Where a dataset begins, becomes usable, and ends.
"""

from __future__ import annotations

from aqrp.datasets.access import DatasetCursor, iter_windows, row_of, window
from aqrp.datasets.alignment import (
    AlignedPanel,
    AlignmentReport,
    align_series,
    apply_missing_policy,
    forward_fill,
)
from aqrp.datasets.builder import BuildOptions, DatasetBuilder, build_dataset
from aqrp.datasets.cache import (
    DEFAULT_CACHE_BYTES,
    CacheStatistics,
    DatasetCache,
    cache_key,
)
from aqrp.datasets.columns import ColumnSpec, DatasetSchema
from aqrp.datasets.dataset import Dataset, DatasetView
from aqrp.datasets.enums import (
    AlignmentPolicy,
    ColumnRole,
    MissingPolicy,
    SplitRole,
    WarmupPolicy,
)
from aqrp.datasets.errors import (
    AlignmentError,
    DatasetError,
    DatasetSpecError,
    LabelLeakError,
    MissingDataError,
    SplitError,
)
from aqrp.datasets.identity import (
    DATASET_ENGINE_VERSION,
    DatasetIdentity,
    derive_identity,
)
from aqrp.datasets.manifest import DatasetManifest, ResearchSnapshot
from aqrp.datasets.source import (
    AuxiliarySource,
    DatasetSource,
    InMemorySource,
    SourceIdentity,
)
from aqrp.datasets.spec import (
    DEFAULT_BAR_COLUMNS,
    PRICE_COLUMNS,
    AdjustmentSpec,
    AlignmentSpec,
    DatasetSpec,
    IndicatorRequest,
    LabelSpec,
    MissingDataSpec,
    SessionSpec,
)
from aqrp.datasets.splits import (
    DatasetSplit,
    SegmentSpec,
    SplitPlan,
    SplitSpec,
)
from aqrp.datasets.warmup import WarmupAccount

__all__ = [
    "DATASET_ENGINE_VERSION",
    "DEFAULT_BAR_COLUMNS",
    "DEFAULT_CACHE_BYTES",
    "PRICE_COLUMNS",
    "AdjustmentSpec",
    "AlignedPanel",
    "AlignmentError",
    "AlignmentPolicy",
    "AlignmentReport",
    "AlignmentSpec",
    "AuxiliarySource",
    "BuildOptions",
    "CacheStatistics",
    "ColumnRole",
    "ColumnSpec",
    "Dataset",
    "DatasetBuilder",
    "DatasetCache",
    "DatasetCursor",
    "DatasetError",
    "DatasetIdentity",
    "DatasetManifest",
    "DatasetSchema",
    "DatasetSource",
    "DatasetSpec",
    "DatasetSpecError",
    "DatasetSplit",
    "DatasetView",
    "InMemorySource",
    "IndicatorRequest",
    "LabelLeakError",
    "LabelSpec",
    "MissingDataError",
    "MissingDataSpec",
    "MissingPolicy",
    "ResearchSnapshot",
    "SegmentSpec",
    "SessionSpec",
    "SourceIdentity",
    "SplitError",
    "SplitPlan",
    "SplitRole",
    "SplitSpec",
    "WarmupAccount",
    "WarmupPolicy",
    "align_series",
    "apply_missing_policy",
    "build_dataset",
    "cache_key",
    "derive_identity",
    "forward_fill",
    "iter_windows",
    "row_of",
    "window",
]
