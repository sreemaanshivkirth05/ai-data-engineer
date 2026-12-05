"""Offline, opt-in retention of inactive, registered Cleaner data files.

Run only with the application stopped. Default is a dry run. Audit tables
and per-cell digest logs are never deleted. Legacy untracked runs are skipped.
"""
import argparse
import hashlib
import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from engineer_runtime.cleaning_pipeline import source_sha256


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def retain_inactive(days=30, apply=False, now=None):
    if days < 7:
        raise ValueError("Retention period must be at least seven days")
    cutoff = (time.time() if now is None else now) - days * 86400
    sessions = Path(os.getenv("PRIVATE_SESSION_DIR", "private/session_state"))
    reviews = Path(os.getenv("PRIVATE_CLEANING_REVIEW_DIR", "private/cleaning_reviews"))
    db = reviews / "audit.sqlite3"
    result = {"eligible_runs": 0, "eligible_files": 0, "eligible_bytes": 0,
              "deleted_files": 0, "skipped_runs": 0, "dry_run": not apply}
    if not db.is_file():
        return result
    # Protect every reference found in any session, including old reports.
    refs, active_runs = set(), set()
    for path in sessions.glob("*.json"):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Fail closed: an unreadable session may name files still in use,
            # so treat it as protecting everything rather than nothing.
            raise ValueError("Session state is unreadable; retention stopped before deleting anything") from None
        for value in _strings(state):
            refs.add(os.path.realpath(value))
            active_runs.add(value)
    roots = [Path("datasets").resolve(), Path("outputs/cleaner/cleaned_files").resolve()]
    connection = sqlite3.connect(db)
    try:
        records = [(run_id, json.loads(raw)) for run_id, raw in connection.execute(
            "SELECT run_id, record_json FROM review_state")]
        owners = {}
        for run_id, record in records:
            for path in set(record.get("retention_files", {})) | {record.get("source_path"), record.get("output_path"), record.get("initial_output_path")}:
                if path:
                    owners.setdefault(os.path.realpath(path), set()).add(run_id)
        if apply:
            connection.execute("""CREATE TABLE IF NOT EXISTS retention_events (
                run_id TEXT PRIMARY KEY, occurred_at TEXT NOT NULL, files_removed INTEGER NOT NULL)""")
            connection.commit()
        for run_id, record in records:
            files = record.get("retention_files")
            try:
                created = datetime.fromisoformat(record["created_at"]).timestamp()
            except (KeyError, TypeError, ValueError):
                # One unreadable record must not abort a run that has already
                # deleted files, leaving no report of what was removed.
                result["skipped_runs"] += 1
                continue
            if not files or run_id in active_runs or created > cutoff or record.get("retired"):
                result["skipped_runs"] += 1
                continue
            eligible = []
            for name, digest in files.items():
                path = Path(name)
                resolved = path.resolve()
                if (not any(root in resolved.parents for root in roots)
                        or path.is_symlink() or not path.is_file()
                        or str(resolved) in refs or owners[str(resolved)] != {run_id}
                        or source_sha256(path) != digest or path.stat().st_mtime > cutoff):
                    break
                eligible.append(path)
            if len(eligible) != len(files):
                result["skipped_runs"] += 1
                continue
            result["eligible_runs"] += 1
            result["eligible_files"] += len(eligible)
            result["eligible_bytes"] += sum(path.stat().st_size for path in eligible)
            if apply:
                # Fail closed before deleting. If interrupted, this run is
                # unavailable and any remaining files require operator review.
                record["retired"] = True
                record["steps"] = []
                record["token_hash"] = ""
                with connection:
                    connection.execute("UPDATE review_state SET record_json=? WHERE run_id=?",
                                       (json.dumps(record), run_id))
                    connection.execute("INSERT INTO retention_events VALUES (?,?,?)",
                                       (run_id, datetime.now(timezone.utc).isoformat(), 0))
                mirror = reviews / (run_id + ".json")
                if mirror.is_file() and not mirror.is_symlink():
                    mirror.unlink()
                for path in eligible:
                    path.unlink()
                    result["deleted_files"] += 1
                    with connection:
                        connection.execute("UPDATE retention_events SET files_removed=files_removed+1 WHERE run_id=?", (run_id,))
        return result
    finally:
        connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--apply", action="store_true", help="Stop the app first; delete eligible inactive data files")
    args = parser.parse_args()
    print(json.dumps(retain_inactive(args.days, args.apply), indent=2))
