# Datasets

Market data lives here. **Nothing in this directory is committed** except this
README and the manifests under `manifests/`.

## Why data is not committed

Market data is large, licensed, and reacquirable. Committing it would make the
repository unusable, and would redistribute vendor data in ways most licences
forbid. What *is* committed is the description of a dataset — its manifest —
which is small, diffable, and exactly what a run needs to record in order to be
reproducible.

## Why this is outside `var/`

`var/` is the runtime output tree: everything under it can be regenerated and is
safe to delete. Datasets are neither. They are expensive to reacquire, often
impossible to reacquire identically, and must survive a clean of the output
tree. Keeping them separate makes "what can I delete?" a question with a
one-word answer.

## Layout

The structure is established by Module 002; it is documented here so that a
manifest committed today remains meaningful.

```
datasets/
├── README.md                        this file (committed)
├── manifests/                       dataset descriptors (committed)
│   └── <provider>/<symbol>.yaml
└── <provider>/                      the data itself (never committed)
    └── <symbol>/
        └── <timeframe>/
            └── <year>.parquet
```

Partitioning by provider, symbol, timeframe and year is chosen so that a study
reading one symbol-year touches one file, and so that a re-download of one
period replaces one file rather than a whole series.

## Manifests

A manifest describes a dataset without containing it: provenance, coverage,
quality checks applied, and a content fingerprint.

```yaml
provider: example-vendor
symbol: EURUSD
asset_class: fx
timeframe: 1m
coverage:
  start: 2015-01-01T00:00:00+00:00
  end: 2026-06-30T23:59:00+00:00
timezone: UTC
fingerprint: blake2b-16:3f8a2c...
quality:
  gaps_detected: 214
  duplicates_removed: 0
  outliers_flagged: 7
licence: vendor-agreement-2026
acquired_at: 2026-07-01T09:14:00+00:00
```

The fingerprint is what makes reproducibility real: an experiment record stores
it, and a re-run whose data no longer matches is refused rather than silently
producing a different number. A dataset that changed under a stored result is
the single most common cause of a result that cannot be reproduced.

## Mounting

In a container, this directory is a read-only volume:

```yaml
volumes:
  - ../../datasets:/app/datasets:ro
```

Read-only on purpose. Ingestion is a deliberate, audited operation performed by
Module 002's tooling — not something a research run should be able to do as a
side effect.

To point the platform at data elsewhere:

```bash
aqrp --set paths.datasets_dir=/mnt/market-data paths
```

```bash
AQRP_PATHS__DATASETS_DIR=/mnt/market-data aqrp paths
```

## Until Module 002

No ingestion tooling exists yet. `aqrp paths` reports where the platform expects
data, and the directory is created on start-up, but nothing reads it. See
[`docs/ROADMAP.md`](../docs/ROADMAP.md#module-002--data-layer--ingestion-storage--time-series-access).
