"""Out-of-core CSV/TSV validation. Exact text keys; disk-backed collision detection.

This deliberately does not publish a cleaned dataset. The quarantine index
contains row positions and reason codes, never raw key or cell values.
"""
import csv
import json
import os
import sqlite3
import tempfile
import threading
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re

_SCAN_SLOT = threading.BoundedSemaphore(1)

NUMERIC = re.compile(r"^[+-]?[0-9]+(?:\.[0-9]+)?$")


def _parse_keys(keys_json):
    """Parse declared keys, reporting malformed input in our own words."""
    try:
        return json.loads(keys_json or "[]")
    except ValueError:
        raise ValueError("Keys must be a JSON array of up to eight distinct column names") from None


def streaming_limits():
    return {
        "file_bytes": min(int(os.getenv("CLEANER_STREAM_MAX_BYTES", str(256 * 1024 * 1024))), int(os.getenv("MAX_UPLOAD_BYTES", str(100 * 1024 * 1024)))),
        "rows": int(os.getenv("CLEANER_STREAM_MAX_ROWS", "2000000")),
        "columns": int(os.getenv("CLEANER_STREAM_MAX_COLUMNS", "200")),
        "cells": int(os.getenv("CLEANER_STREAM_MAX_CELLS", "50000000")),
        "disk_bytes": int(os.getenv("CLEANER_STREAM_MAX_DISK_BYTES", str(512 * 1024 * 1024))),
    }


def _bound(raw):
    if not raw:
        return None
    if len(raw) > 128 or not NUMERIC.fullmatch(raw):
        raise ValueError("Bounds must be finite decimal text")
    return Decimal(raw)


def scan_delimited(path, report_path, **options):
    """Limit concurrent scans per worker; avoid accumulating disk-backed jobs."""
    if not _SCAN_SLOT.acquire(blocking=False):
        raise ValueError("A streaming scan is already running in this worker")
    try:
        return _scan_delimited(path, report_path, **options)
    finally:
        _SCAN_SLOT.release()


def _scan_delimited(path, report_path, *, separator=",", encoding="utf-8-sig",
                   keys_json="", range_column="", minimum="", maximum="", progress=None):
    notify = progress or (lambda stage, rows: None)
    notify("checking_input", 0)
    cap = streaming_limits()
    if min(cap.values()) <= 0:
        raise ValueError("Streaming limits must be positive")
    if os.path.getsize(path) > cap["file_bytes"]:
        raise ValueError("Streaming upload exceeds file-size limit")
    if separator not in {",", ";", "\t", "|"} or encoding not in {"utf-8-sig", "latin-1"}:
        raise ValueError("Unsupported separator or encoding")
    keys = _parse_keys(keys_json)
    if not isinstance(keys, list) or len(keys) > 8 or any(not isinstance(k, str) or not k for k in keys) or len(set(keys)) != len(keys):
        raise ValueError("Keys must be a JSON array of up to eight distinct column names")
    low, high = _bound(minimum), _bound(maximum)
    if bool(range_column) != (low is not None or high is not None):
        raise ValueError("Provide a range column and at least one bound")
    if low is not None and high is not None and low > high:
        raise ValueError("Minimum exceeds maximum")
    report = Path(report_path)
    if report.exists():
        raise ValueError("Report destination already exists")
    pending = report.with_name("." + report.name + ".tmp")
    rows = missing_key = range_bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        connection = sqlite3.connect(str(Path(tmp) / "scan.sqlite"))
        try:
            connection.execute("PRAGMA journal_mode=OFF")
            connection.execute("PRAGMA temp_store=FILE")
            connection.execute("PRAGMA cache_size=-4096")
            page_size = connection.execute("PRAGMA page_size").fetchone()[0]
            connection.execute("PRAGMA max_page_count=" + str(max(1, cap["disk_bytes"] // page_size)))
            connection.execute("CREATE TABLE key_rows (row_no INTEGER PRIMARY KEY, key_text TEXT NOT NULL)")
            connection.execute("CREATE INDEX key_index ON key_rows(key_text)")
            connection.execute("CREATE TABLE findings (row_no INTEGER NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(row_no, reason))")
            with open(path, encoding=encoding, newline="") as source:
                reader = csv.reader(source, delimiter=separator, strict=True)
                headers = next(reader, [])
                if not headers or any(not h.strip() for h in headers) or len({h.casefold() for h in headers}) != len(headers):
                    raise ValueError("Empty or duplicate column labels")
                if len(headers) > cap["columns"]:
                    raise ValueError("Streaming column budget exceeded")
                if any(k not in headers for k in keys) or range_column and range_column not in headers:
                    raise ValueError("Declared column not found")
                positions = [headers.index(k) for k in keys]
                range_position = headers.index(range_column) if range_column else None
                empty = [0] * len(headers)
                for row in reader:
                    if not row:
                        raise ValueError("Blank record in streaming input")
                    rows += 1
                    if rows > cap["rows"] or rows * len(headers) > cap["cells"]:
                        raise ValueError("Streaming row or cell budget exceeded")
                    if len(row) != len(headers):
                        raise ValueError(f"Record {rows} has an unexpected field count")
                    for i, value in enumerate(row):
                        empty[i] += int(value == "")
                    if positions:
                        values = [row[i] for i in positions]
                        if any(not v.strip() for v in values):
                            missing_key += 1
                            connection.execute("INSERT INTO findings VALUES (?,?)", (rows, "missing_key"))
                        else:
                            connection.execute("INSERT INTO key_rows VALUES (?,?)",
                                               (rows, json.dumps(values, ensure_ascii=True, separators=(",", ":"))))
                    if range_position is not None:
                        value = row[range_position]
                        if value != "":
                            reason = None
                            if len(value) > 256 or not NUMERIC.fullmatch(value):
                                reason = "range_unparseable"
                            else:
                                number = Decimal(value)
                                if low is not None and number < low:
                                    reason = "below_minimum"
                                elif high is not None and number > high:
                                    reason = "above_maximum"
                            if reason:
                                range_bad += 1
                                connection.execute("INSERT INTO findings VALUES (?,?)", (rows, reason))
                    if rows % 1000 == 0:
                        notify("scanning", rows)
                    if rows % 10000 == 0:
                        connection.commit()
                if not rows:
                    raise ValueError("Dataset has no records")
            notify("checking_duplicates", rows)
            duplicates, groups = connection.execute(
                "SELECT COALESCE(SUM(n),0), COUNT(*) FROM (SELECT COUNT(*) n FROM key_rows GROUP BY key_text HAVING COUNT(*)>1)"
            ).fetchone()
            connection.execute("""INSERT INTO findings
                SELECT row_no, 'duplicate_key' FROM key_rows WHERE key_text IN
                (SELECT key_text FROM key_rows GROUP BY key_text HAVING COUNT(*)>1)""")
            notify("writing_report", rows)
            count = connection.execute("SELECT COUNT(DISTINCT row_no) FROM findings").fetchone()[0]
            with open(pending, "x", encoding="utf-8", newline="") as out:
                writer = csv.writer(out)
                writer.writerow(["data_row", "reason"])
                for i, finding in enumerate(connection.execute("SELECT row_no, reason FROM findings ORDER BY row_no, reason"), 1):
                    writer.writerow(finding)
                    if i % 1000 == 0:
                        notify("writing_report", rows)
            notify("publishing", rows)
            os.replace(pending, report)
            return {"rows": rows, "columns": len(headers), "empty_cells": sum(empty),
                    "duplicate_groups": groups, "duplicate_key_rows": duplicates,
                    "missing_key_rows": missing_key, "range_violations": range_bad,
                    "quarantine_rows": count, "key_check_enabled": bool(keys),
                    "range_check_enabled": bool(range_column), "engine": "streaming_csv_sqlite",
                    "changes_applied": False}
        except (csv.Error, sqlite3.Error, InvalidOperation) as error:
            raise ValueError("Streaming scan rejected malformed input or exceeded its disk budget") from error
        finally:
            connection.close()
            if pending.exists():
                pending.unlink()
