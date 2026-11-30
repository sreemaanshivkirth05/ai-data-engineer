"""Offline maintenance for *abandoned temporary* Cleaner files only.

Run with the application stopped. Dry-run is default; --apply explicitly
removes recognized old temp files. Never delete source files, published
outputs, session records, SQLite audit events or change logs.
"""
import argparse
import os
import re
import time
from pathlib import Path

PENDING = re.compile(r"^\.pending_[0-9a-f]{32}\.(csv|xlsx|json|jsonl|parquet)$")
REVIEW_PENDING = re.compile(r"^cleaned_.*_pending_[0-9a-f]{32}\.(csv|xlsx|json|jsonl|parquet)$")


def maintenance(root="outputs/cleaner/cleaned_files", age_hours=24, apply=False, now=None):
    if age_hours < 24:
        raise ValueError("Minimum cleanup age is 24 hours")
    cutoff = (time.time() if now is None else now) - age_hours * 3600
    candidates, deleted, total_bytes = 0, 0, 0
    for file in Path(root).glob("*"):
        if file.is_symlink() or not file.is_file():
            continue
        if not (PENDING.fullmatch(file.name) or REVIEW_PENDING.fullmatch(file.name)):
            continue
        stat = file.stat()
        if stat.st_mtime > cutoff:
            continue
        candidates += 1
        total_bytes += stat.st_size
        if apply:
            file.unlink()
            deleted += 1
    return {"candidates": candidates, "deleted": deleted, "bytes": total_bytes,
            "dry_run": not apply}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--age-hours", type=int, default=24)
    parser.add_argument("--apply", action="store_true", help="Stop app before using")
    args = parser.parse_args()
    print(maintenance(age_hours=args.age_hours, apply=args.apply))
