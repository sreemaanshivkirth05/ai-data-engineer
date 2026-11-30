"""Reproducible synthetic, labeled end-to-end Cleaner benchmark.

Run as a standalone process: python -m engineer_runtime.cleaner_benchmark
No model request, no real personal data, no persistent dataset or audit files.
These metrics measure only this synthetic fixture, not universal accuracy.
"""
import json
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from data_access.loaders import load_dataset
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline
from engineer_runtime.review_approvals import register_review, review_page_data, approve_trim


def benchmark(rows=300):
    if not 1 <= rows <= 5000:
        raise ValueError("Benchmark supports 1–5000 synthetic rows")
    source, expected = [], []
    for i in range(rows):
        price = "10.5" if i % 2 == 0 else "20"
        status = "active" if i % 3 == 0 else "Closed"
        day = "13/02/2026" if i % 4 == 0 else "31/02/2026"
        region = " North " if i % 5 == 0 else "South"
        item = {"customer_id": f"{i:06d}", "amount": price,
                "status": status, "order_date": day, "region": region}
        source.append(item)
        expected.append({**item, "amount": float(price),
                         "status": "Active" if status == "active" else status,
                         "order_date": "2026-02-13" if day == "13/02/2026" else day,
                         "region": region.strip(" ")})
    previous = os.getcwd()
    start = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.chdir(tmp)
            with patch.dict(os.environ, {"PRIVATE_CLEANING_REVIEW_DIR": str(Path(tmp) / "reviews"),
                                         "ENVIRONMENT": "development", "MODEL_PROVIDER": "deterministic"}):
                path = Path(tmp) / "synthetic.json"
                path.write_text(json.dumps(source), encoding="utf-8")
                result = run_cleaning_pipeline(str(path), date_column="order_date",
                    date_format="DD/MM/YYYY", business_contracts={
                    "category_column": "status", "category_allowed": '["Active","Closed"]',
                    "category_mappings": '{"active":"Active"}', "enable_reviewed_corrections": True})
                current = result["cleaned_file_path"]
                run_id = result["cleaning_audit"]["run_id"]
                session = "synthetic-benchmark"
                registration = register_review(run_id, session, str(path), current,
                    result["reviewable_suggestions"], result["source_sha256"])
                token = registration["token"]
                while True:
                    choices = review_page_data(run_id, session, token)["choices"]
                    if not choices:
                        break
                    event = approve_trim(run_id, session, token, choices[0]["fingerprint"], current)
                    token, current = event["token"], event["output_path"]
                output = load_dataset(current).dataframe.to_dict(orient="records")
                resources = result["resource_usage"]
        finally:
            os.chdir(previous)
    if len(output) != len(source):
        raise AssertionError("Benchmark row count changed")
    def same(a, b):
        # Numeric representation is significant when the source is text.
        if isinstance(a, str) or isinstance(b, str):
            return isinstance(a, str) and isinstance(b, str) and a == b
        return a == b
    tp = fp = fn = protected_changes = 0
    for original, desired, actual in zip(source, expected, output):
        if set(actual) != set(original):
            raise AssertionError("Benchmark schema changed")
        for column in original:
            intended = not same(original[column], desired[column])
            changed = not same(original[column], actual[column])
            correct = same(desired[column], actual[column])
            tp += int(intended and changed and correct)
            fp += int(changed and not correct)
            fn += int(intended and not correct)
            protected_changes += int(column == "customer_id" and changed)
    return {
        "fixture": "synthetic-cleaner-v1", "rows": rows,
        "cells": rows * len(source[0]), "correct_edits": tp,
        "incorrect_edits": fp, "missed_intended_edits": fn,
        "protected_changes": protected_changes,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "elapsed_seconds": round(time.perf_counter() - start, 3),
        "loaded_dataframe_bytes": resources["dataframe_bytes"],
        "scope": "synthetic fixture only; no live provider or manual browser test",
    }


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
