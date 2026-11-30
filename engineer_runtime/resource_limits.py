"""Resource budgets for the synchronous Cleaner; not an out-of-core engine."""
import os
import zipfile
from pathlib import Path


def limits():
    def positive(key, default):
        value = int(os.getenv(key, str(default)))
        if value <= 0:
            raise ValueError("Cleaner resource limits must be positive")
        return value
    return {
        "max_file_bytes": positive("CLEANER_MAX_FILE_BYTES", 32 * 1024 * 1024),
        "max_rows": positive("CLEANER_MAX_ROWS", 250000),
        "max_columns": positive("CLEANER_MAX_COLUMNS", 200),
        "max_cells": positive("CLEANER_MAX_CELLS", 2000000),
        "max_dataframe_bytes": positive("CLEANER_MAX_FRAME_BYTES", 128 * 1024 * 1024),
        "max_expanded_bytes": positive("CLEANER_MAX_EXPANDED_BYTES", 128 * 1024 * 1024),
    }


def preflight(path):
    cap = limits()
    if os.path.getsize(path) > cap["max_file_bytes"]:
        raise ValueError("Cleaner input exceeds the configured file-size limit")
    ext = Path(path).suffix.lower()
    if ext == ".xlsx":
        with zipfile.ZipFile(path) as archive:
            if sum(item.file_size for item in archive.infolist()) > cap["max_expanded_bytes"]:
                raise ValueError("Workbook exceeds expanded-size limit")
    elif ext == ".parquet":
        import pyarrow.parquet as pq
        metadata = pq.ParquetFile(path).metadata
        check_shape(metadata.num_rows, metadata.num_columns, cap)
        expanded = sum(metadata.row_group(i).total_byte_size for i in range(metadata.num_row_groups))
        if expanded > cap["max_expanded_bytes"]:
            raise ValueError("Parquet exceeds expanded-size limit")
    return cap


def check_shape(rows, columns, cap):
    if rows > cap["max_rows"] or columns > cap["max_columns"] or rows * columns > cap["max_cells"]:
        raise ValueError("Dataset exceeds Cleaner row, column or cell budget")


def check_frame(frame, cap):
    check_shape(len(frame), len(frame.columns), cap)
    size = int(frame.memory_usage(index=True, deep=True).sum())
    if size > cap["max_dataframe_bytes"]:
        raise ValueError("Dataset exceeds Cleaner in-memory dataframe budget")
    return {"rows": len(frame), "columns": len(frame.columns),
            "dataframe_bytes": size, "limits": cap, "engine": "bounded_pandas"}
