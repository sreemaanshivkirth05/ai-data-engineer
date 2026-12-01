"""Labeled streaming correction benchmark, with adversarial synthetic records.

No network access or real personal data. Measures the change log against
independently specified expected actions and verifies every retained field.
"""
import argparse
import csv
import json
import tempfile
import time
from pathlib import Path

from engineer_runtime.streaming_corrections import preview_corrections, digest_file


def benchmark(groups=5000):
    import pyarrow.parquet as pq
    if not 1 <= groups <= 50000:
        raise ValueError("Benchmark supports 1–50000 groups")
    headers = ["order_id", "line_number", "region", "amount", "description"]
    expected_rows, expected_edits = [], set()
    position = 0
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source, report, output = root/"source.csv", root/"report.csv", root/"candidate.parquet"
        with source.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            def add(row, remove=False, fill=False):
                nonlocal position
                position += 1
                writer.writerow(row)
                if remove:
                    expected_edits.add((position, "identical_complete_key_duplicate", ""))
                    return
                desired = list(row)
                if fill:
                    expected_edits.add((position, "explicit_empty_string_fill", "3"))
                    desired[2] = "Unknown"
                expected_rows.append(desired)
            for i in range(groups):
                key = f"{i:08d}"
                if i % 4 == 0:
                    row = [key, "01", "", "19.99", "quoted, café\nsecond line"]
                    add(row, fill=True)
                    add(row, remove=True)
                elif i % 4 == 1:
                    # Identical repetition within a conflicting key group
                    # must not be removed.
                    row = [key, "01", "North", "-0", "N/A"]
                    add(row)
                    add([key, "01", "North", "0.00", "N/A"])
                    add(row)
                elif i % 4 == 2:
                    row = ["", "01", " ", "00010", "=1+1"]
                    add(row)
                    add(row)
                else:
                    add([key, "01", "N/A", "1e3", "literal"])
                    add([key, "02", "", "10.50", "literal"], fill=True)
        before = digest_file(source)
        started = time.perf_counter()
        metrics = preview_corrections(source, report, output, keys_json='["order_id","line_number"]',
            remove_duplicates=True, fill_column="region", fill_value="Unknown", source_hash=before)
        elapsed = time.perf_counter() - started
        with report.open(newline="", encoding="utf-8") as handle:
            actual_list = [tuple(row) for row in csv.reader(handle)][1:]
        actual_edits = {(int(r[0]), r[1], r[2]) for r in actual_list}
        if len(actual_edits) != len(actual_list):
            raise AssertionError("Duplicate audit entries")
        actual_rows = []
        for batch in pq.ParquetFile(output).iter_batches(batch_size=1000):
            actual_rows.extend([list(row) for row in zip(*(a.to_pylist() for a in batch.columns))])
        if len(actual_rows) != len(expected_rows):
            raise AssertionError("Unexpected row count")
        mismatched_cells = sum(a != b for actual, expected in zip(actual_rows, expected_rows)
                               for a, b in zip(actual, expected))
        key_changes = sum(a[:2] != b[:2] for a, b in zip(actual_rows, expected_rows))
        tp = len(actual_edits & expected_edits)
        fp = len(actual_edits - expected_edits)
        fn = len(expected_edits - actual_edits)
        return {"fixture": "synthetic-stream-v1", "groups": groups,
                "input_rows": position, "output_rows": len(actual_rows),
                "correct_actions": tp, "incorrect_actions": fp, "missed_actions": fn,
                "mismatched_output_cells": mismatched_cells, "mismatched_output_keys": key_changes,
                "source_preserved": before == digest_file(source),
                "precision": tp/(tp+fp) if tp+fp else None,
                "recall": tp/(tp+fn) if tp+fn else None,
                "elapsed_seconds": round(elapsed, 4),
                "rows_per_second": round(position/max(elapsed, 0.000001)),
                "source_bytes": source.stat().st_size, "output_bytes": output.stat().st_size,
                "conflicting_key_groups": metrics["conflicting_key_groups"],
                "scope": "synthetic adversarial fixture; preview only; no peak-memory measurement"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--groups", type=int, default=5000)
    args = parser.parse_args()
    result = benchmark(args.groups)
    print(json.dumps(result, indent=2))
    raise SystemExit(1 if result["incorrect_actions"] or result["missed_actions"] or
                     result["mismatched_output_cells"] or not result["source_preserved"] else 0)
