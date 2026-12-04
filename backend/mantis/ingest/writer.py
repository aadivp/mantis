"""Write PriceRows to Parquet in fixed-size batches.

Parquet is a columnar file format: values from the same column are stored
together and compressed, so "the negotiated_dollar column for code 73721"
can be read without touching the rest. DuckDB queries these files directly.

Batching keeps memory flat: we never hold more than BATCH_SIZE rows at once,
no matter how large the hospital's file is.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from ..models import PRICE_SCHEMA, PriceRow
from .quality import QualityReport

BATCH_SIZE = 50_000


def write_parquet(rows: Iterable[PriceRow], out_path: Path) -> QualityReport:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".parquet.tmp")
    report = QualityReport()
    names = PRICE_SCHEMA.names
    batch: dict[str, list] = {n: [] for n in names}
    count = 0

    with pq.ParquetWriter(tmp_path, PRICE_SCHEMA, compression="zstd") as writer:
        for row in rows:
            report.observe(row)
            d = row.as_dict()
            for n in names:
                batch[n].append(d[n])
            count += 1
            if count == BATCH_SIZE:
                writer.write_table(pa.table(batch, schema=PRICE_SCHEMA))
                batch = {n: [] for n in names}
                count = 0
        if count:
            writer.write_table(pa.table(batch, schema=PRICE_SCHEMA))

    # Atomic swap: the API never sees a half-written file.
    tmp_path.replace(out_path)
    return report
