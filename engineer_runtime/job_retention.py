"""Offline job artifact retention. Stop web server AND all workers first.

Dry run by default. Preserve job metadata and approval records, never
remove active-job artifacts. Only private job-directory files are eligible.
"""
import argparse
import json
import re
import time
from pathlib import Path

from engineer_runtime.cleaner_jobs import db, root

ATTEMPT = re.compile(r"^\.?([0-9a-f]{32})_[0-9a-f]{32}(?:\.pending)?\.(?:csv|parquet)(?:\.tmp)?$")
UPLOAD = re.compile(r"^[0-9a-f]{32}_.+\.(?:csv|tsv)$", re.I)


def retain_jobs(days=30, apply=False, now=None):
    if days < 7:
        raise ValueError("Minimum retention is seven days")
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    result = {"dry_run": not apply, "eligible_jobs": 0, "eligible_files": 0,
              "eligible_bytes": 0, "deleted_files": 0, "active_jobs_skipped": 0}
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = list(conn.execute("SELECT * FROM jobs"))
        by_id = {r["id"]: r for r in rows}
        owners = {}
        for row in rows:
            paths = [row["source"], row["report"]]
            if row["report"]:
                paths.append(str(Path(row["report"]).with_suffix(".parquet")))
            for path in filter(None, paths):
                owners.setdefault(str(Path(path).resolve()), set()).add(row["id"])
        active = {r["id"] for r in rows if r["state"] in ("queued", "running")}
        result["active_jobs_skipped"] = len(active)
        eligible = {r["id"] for r in rows if r["id"] not in active and
                    (r["retired_at"] is not None or r["updated"] <= cutoff)}
        candidates = []
        for path in root().iterdir():
            if path.is_symlink() or not path.is_file() or path.stat().st_mtime > cutoff:
                continue
            refs = owners.get(str(path.resolve()), set())
            match = ATTEMPT.fullmatch(path.name)
            if match and match.group(1) in by_id:
                refs = refs | {match.group(1)}
            if refs:
                if not refs <= eligible:
                    continue
            elif not (match or UPLOAD.fullmatch(path.name)):
                continue
            candidates.append(path)
        result["eligible_jobs"] = len(eligible)
        result["eligible_files"] = len(candidates)
        result["eligible_bytes"] = sum(p.stat().st_size for p in candidates)
        if apply:
            # Revoke download/approval before unlink; reruns can recover
            # interrupted retirement. Job records and approval metadata remain.
            for ident in eligible:
                conn.execute("UPDATE jobs SET retired_at=COALESCE(retired_at,?) WHERE id=?", (now, ident))
            conn.commit()
            for path in candidates:
                path.unlink()
                result["deleted_files"] += 1
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print(json.dumps(retain_jobs(args.days, args.apply), indent=2))
