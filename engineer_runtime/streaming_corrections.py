"""Out-of-core preview of narrowly defined, user-authorized text corrections.

All CSV fields remain strings in Parquet, including empty strings. Duplicate
groups are eligible only when every original row in a complete declared key
group is identical. Conflicting groups and missing keys are never deleted.
"""
import csv
import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from engineer_runtime.streaming_validation import streaming_limits
from engineer_runtime.cleaning_policy import is_identifier, column_tokens
from engineer_runtime.column_semantics import PII_TOKENS
from engineer_runtime.sensitive_data import has_sensitive_text
from engineer_runtime.output_safety import is_formula_risk

POLICY = "stream-correction-v1"


def _parse_keys(keys_json):
    """Parse declared keys, reporting malformed input in our own words."""
    try:
        return json.loads(keys_json or "[]")
    except ValueError:
        raise ValueError("Keys must be a JSON array of up to eight distinct column names") from None


def digest_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _encoded(row):
    return json.dumps(row, ensure_ascii=True, separators=(",", ":"))


def preview_corrections(source, report, output, *, separator=",", encoding="utf-8-sig",
                        keys_json="", remove_duplicates=False, fill_column="",
                        fill_value="", source_hash, progress=None):
    import pyarrow as pa
    import pyarrow.parquet as pq
    notify = progress or (lambda stage, rows: None)
    cap = streaming_limits()
    if min(cap.values()) <= 0 or os.path.getsize(source) > cap["file_bytes"]:
        raise ValueError("Input exceeds resource budget")
    if separator not in {",", ";", "\t", "|"} or encoding not in {"utf-8-sig", "latin-1"}:
        raise ValueError("Unsupported delimiter or encoding")
    if not remove_duplicates and not fill_column:
        raise ValueError("Declare at least one correction")
    keys = _parse_keys(keys_json)
    if (not isinstance(keys, list) or len(keys) > 8 or any(not isinstance(k, str) or not k for k in keys)
            or len(set(keys)) != len(keys) or (remove_duplicates and not keys)):
        raise ValueError("Duplicate removal requires explicit distinct business keys")
    if fill_column:
        if (fill_column in keys or is_identifier(fill_column)
                or set(column_tokens(fill_column)) & (PII_TOKENS | {"password","secret","token","credential","auth","private","key"})
                or not fill_value.strip() or len(fill_value) > 256
                or has_sensitive_text(fill_value) or is_formula_risk(fill_value)):
            raise ValueError("Unsafe or protected imputation field or literal")
    elif fill_value:
        raise ValueError("Specify an imputation column")
    if digest_file(source) != source_hash:
        raise ValueError("Source changed before preview")
    report, output = Path(report), Path(output)
    if report.exists() or output.exists():
        raise ValueError("Preview destination exists")
    pending_report = report.with_suffix(".pending.csv")
    pending_output = output.with_suffix(".pending.parquet")
    total = removed = filled = conflicts = written = 0
    expected = hashlib.sha256()
    verified = hashlib.sha256()
    success = False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            connection = sqlite3.connect(str(Path(tmp) / "keys.sqlite"))
            try:
                connection.execute("PRAGMA journal_mode=OFF")
                connection.execute("PRAGMA temp_store=FILE")
                connection.execute("PRAGMA cache_size=-4096")
                page = connection.execute("PRAGMA page_size").fetchone()[0]
                connection.execute("PRAGMA max_page_count=" + str(max(1, cap["disk_bytes"] // page)))
                connection.execute("CREATE TABLE keys (key TEXT PRIMARY KEY, original TEXT NOT NULL, first_row INTEGER NOT NULL, conflict INTEGER NOT NULL DEFAULT 0)")
                notify("checking_original_rows", 0)
                with open(source, encoding=encoding, newline="") as handle:
                    reader = csv.reader(handle, delimiter=separator, strict=True)
                    headers = next(reader, [])
                    if (not headers or len(headers) > cap["columns"] or any(not h.strip() for h in headers)
                            or len({h.casefold() for h in headers}) != len(headers)):
                        raise ValueError("Invalid column labels or budget")
                    if any(k not in headers for k in keys) or (fill_column and fill_column not in headers):
                        raise ValueError("Declared column not found")
                    positions = [headers.index(k) for k in keys]
                    fill_index = headers.index(fill_column) if fill_column else None
                    for row in reader:
                        if not row:
                            raise ValueError("Blank record in correction input")
                        total += 1
                        if len(row) != len(headers) or total > cap["rows"] or total * len(headers) > cap["cells"]:
                            raise ValueError("Malformed row or resource budget exceeded")
                        if fill_index is not None and has_sensitive_text(row[fill_index]):
                            raise ValueError("Imputation column contains sensitive-looking text")
                        if remove_duplicates and all(row[i].strip() for i in positions):
                            key = _encoded([row[i] for i in positions])
                            connection.execute("""INSERT INTO keys(key,original,first_row) VALUES (?,?,?)
                                ON CONFLICT(key) DO UPDATE SET conflict=1 WHERE original<>excluded.original""",
                                (key, _encoded(row), total))
                        if total % 1000 == 0:
                            notify("checking_original_rows", total)
                        if total % 10000 == 0:
                            connection.commit()
                if not total:
                    raise ValueError("Dataset has no records")
                conflicts = connection.execute("SELECT COUNT(*) FROM keys WHERE conflict=1").fetchone()[0]
                schema = pa.schema([pa.field(name, pa.string(), nullable=False) for name in headers])
                notify("building_preview", 0)
                with open(source, encoding=encoding, newline="") as handle, open(pending_report, "x", encoding="utf-8", newline="") as log, pq.ParquetWriter(pending_output, schema) as writer:
                    reader = csv.reader(handle, delimiter=separator, strict=True)
                    if next(reader, []) != headers:
                        raise ValueError("Source header changed")
                    audit = csv.writer(log)
                    audit.writerow(["data_row", "reason", "column_position"])
                    batch, batch_bytes, position = [], 0, 0
                    def flush():
                        nonlocal batch_bytes
                        if batch:
                            writer.write_table(pa.Table.from_arrays(
                                [pa.array([r[i] for r in batch], type=pa.string()) for i in range(len(headers))],
                                schema=schema))
                            batch.clear()
                            batch_bytes = 0
                            if pending_output.stat().st_size + pending_report.stat().st_size > cap["disk_bytes"]:
                                raise ValueError("Preview output exceeds disk budget")
                    for row in reader:
                        if not row:
                            raise ValueError("Blank record in correction input")
                        position += 1
                        if len(row) != len(headers) or position > total:
                            raise ValueError("Source changed during preview")
                        if remove_duplicates and all(row[i].strip() for i in positions):
                            key = _encoded([row[i] for i in positions])
                            record = connection.execute("SELECT first_row, conflict, original FROM keys WHERE key=?", (key,)).fetchone()
                            if not record:
                                raise ValueError("Source key changed")
                            if not record[1]:
                                if record[2] != _encoded(row):
                                    raise ValueError("Source row changed")
                                if record[0] != position:
                                    removed += 1
                                    audit.writerow([position, "identical_complete_key_duplicate", ""])
                                    if position % 1000 == 0:
                                        notify("building_preview", position)
                                    continue
                        if fill_index is not None and row[fill_index] == "":
                            row[fill_index] = fill_value
                            filled += 1
                            audit.writerow([position, "explicit_empty_string_fill", fill_index+1])
                        payload = (_encoded(row) + "\n").encode("ascii")
                        expected.update(payload)
                        batch.append(row)
                        batch_bytes += len(payload)
                        written += 1
                        if len(batch) >= 1000 or batch_bytes >= 4*1024*1024:
                            flush()
                        if position % 1000 == 0:
                            notify("building_preview", position)
                    flush()
                    if position != total or written + removed != total:
                        raise ValueError("Row conservation failed")
                notify("verifying_preview", 0)
                parquet = pq.ParquetFile(pending_output)
                if not parquet.schema_arrow.equals(schema) or parquet.metadata.num_rows != written:
                    raise ValueError("Preview schema or row count changed")
                checked = 0
                for batch in parquet.iter_batches(batch_size=1000):
                    arrays = [a.to_pylist() for a in batch.columns]
                    for row in zip(*arrays):
                        verified.update((_encoded(row) + "\n").encode("ascii"))
                        checked += 1
                    notify("verifying_preview", checked)
                if checked != written or expected.digest() != verified.digest() or digest_file(source) != source_hash:
                    raise ValueError("Preview value or source verification failed")
                if pending_output.stat().st_size + pending_report.stat().st_size > cap["disk_bytes"]:
                    raise ValueError("Preview output exceeds disk budget")
                os.replace(pending_output, output)
                os.replace(pending_report, report)
                success = True
                return {"kind": "correction_preview", "policy_version": POLICY,
                        "rows": total, "output_rows": written, "columns": len(headers),
                        "duplicate_rows_removed": removed, "conflicting_key_groups": conflicts,
                        "filled_cells": filled, "fill_column": fill_column or None,
                        "fill_value": fill_value if fill_column else None,
                        "business_keys": keys, "output_format": "parquet",
                        "source_sha256": source_hash, "output_sha256": digest_file(output),
                        "report_sha256": digest_file(report), "approved": False,
                        "changes_applied": False}
            finally:
                connection.close()
    finally:
        pending_report.unlink(missing_ok=True)
        pending_output.unlink(missing_ok=True)
        if not success:
            report.unlink(missing_ok=True)
            output.unlink(missing_ok=True)
