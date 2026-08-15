"""Format readers.

Three readers cover every source the platform loads, because underneath the ten
advertised formats there are only three access patterns:

============  ==================================================================
Reader        Handles
============  ==================================================================
Delimited     CSV, TSV, MetaTrader, TradingView, custom OHLCV, JSON Lines, and
              any of those inside a ZIP or gzip container
Columnar      Parquet, Feather
Relational    SQLite, PostgreSQL
============  ==================================================================

MetaTrader and TradingView are **not** separate readers. Their exports are
delimited text whose *columns* differ, and column differences are
:mod:`aqrp.data.columns`'s job. A reader per vendor would be three copies of the
same parser with three copies of the same bugs, and a fourth the first time a
vendor changed a header.

Every reader satisfies :class:`~aqrp.data.readers.base.BarReader`: it streams
chunks, it never materialises a whole source, and it records what it could not
use rather than raising on the first bad row.
"""

from __future__ import annotations

from aqrp.data.readers.base import (
    MAX_SAMPLES_PER_KIND,
    BarReader,
    RejectionKind,
    RejectionLog,
    SourceInfo,
)
from aqrp.data.readers.columnar import ColumnarReader, read_schema, write_chunks
from aqrp.data.readers.delimited import DelimitedReader, column_values, sample_rows
from aqrp.data.readers.relational import RelationalReader, list_tables, table_columns

__all__ = [
    "MAX_SAMPLES_PER_KIND",
    "BarReader",
    "ColumnarReader",
    "DelimitedReader",
    "RejectionKind",
    "RejectionLog",
    "RelationalReader",
    "SourceInfo",
    "column_values",
    "list_tables",
    "read_schema",
    "sample_rows",
    "table_columns",
    "write_chunks",
]
