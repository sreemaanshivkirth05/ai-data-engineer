"""Persistent local scan queue. One operator-managed worker, SQLite leases.

The worker runs in a separate process. No request-local thread is relied upon
for durability. Stale leases are reclaimed; attempt-specific reports ensure
a stale worker cannot publish over a newer attempt.
"""
import hashlib
import json
import logging
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from engineer_runtime.streaming_validation import scan_delimited
from engineer_runtime.streaming_corrections import preview_corrections, digest_file
from engineer_runtime.studio_access import approval_permitted, actor_label

logger = logging.getLogger(__name__)


class Cancelled(Exception):
    pass


class LeaseLost(Exception):
    pass


class SourceChanged(Exception):
    pass


def root():
    p = Path(os.getenv("PRIVATE_CLEANER_JOB_DIR", "private/cleaner_jobs")).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def owner_id(session, account=""):
    return hashlib.sha256((str(session) + ":" + str(account)).encode()).hexdigest()


@contextmanager
def db():
    conn = sqlite3.connect(root() / "jobs.sqlite3", timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, state TEXT NOT NULL,
            created REAL NOT NULL, updated REAL NOT NULL, source TEXT NOT NULL,
            options TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0,
            lease TEXT, deadline REAL, cancel INTEGER NOT NULL DEFAULT 0,
            stage TEXT NOT NULL DEFAULT 'queued', rows INTEGER NOT NULL DEFAULT 0,
            result TEXT, report TEXT, error TEXT
        )""")
        if "retired_at" not in {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}:
            try:
                conn.execute("ALTER TABLE jobs ADD COLUMN retired_at REAL")
            except sqlite3.OperationalError as error:
                if "duplicate column" not in str(error).lower():
                    raise
        conn.commit()
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _public(row):
    return {"id": row["id"], "kind": json.loads(row["options"]).get("kind", "validation"), "state": row["state"], "stage": row["stage"],
            "rows_processed": row["rows"], "attempt": row["attempt"],
            "created_at": row["created"], "updated_at": row["updated"],
            "cancel_requested": bool(row["cancel"]), "error": row["error"],
            "artifacts_retired": row["retired_at"] is not None,
            "result": json.loads(row["result"]) if row["result"] else None}


def enqueue(owner, source, options):
    original = Path(source)
    path = original.resolve()
    if path.parent != root() or not path.is_file() or original.is_symlink():
        raise ValueError("Job source must be a private staged file")
    options = dict(options)
    if options.get("kind") == "correction_preview":
        if not approval_permitted():
            raise ValueError("Approver role required")
    elif "kind" in options:
        raise ValueError("Unknown job kind")
    options["source_hash"] = digest_file(path)
    if len(json.dumps(options)) > 16000:
        raise ValueError("Job configuration too large")
    ident = uuid.uuid4().hex
    now = time.time()
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        # Include retained outputs and orphan files in the admission budget.
        quota = int(os.getenv("CLEANER_JOB_STORAGE_BYTES", str(2 * 1024**3)))
        used = sum(p.stat().st_size for p in root().iterdir() if p.is_file() and not p.is_symlink())
        if quota <= 0 or used > quota:
            raise ValueError("Job storage admission limit reached; run offline retention")
        active = conn.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0]
        mine = conn.execute("SELECT COUNT(*) FROM jobs WHERE owner=? AND state IN ('queued','running')", (owner,)).fetchone()[0]
        if active >= 16 or mine >= 2:
            raise ValueError("Queue capacity reached")
        conn.execute("INSERT INTO jobs (id,owner,state,created,updated,source,options) VALUES (?,?,'queued',?,?,?,?)",
                     (ident, owner, now, now, str(path), json.dumps(options)))
    return ident


def status(owner, ident):
    with db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=? AND owner=?", (ident, owner)).fetchone()
        return _public(row) if row else None


def recent(owner):
    with db() as conn:
        rows = conn.execute("SELECT * FROM jobs WHERE owner=? ORDER BY created DESC LIMIT 10", (owner,)).fetchall()
        return [_public(row) for row in rows]


def report_path(owner, ident):
    with db() as conn:
        row = conn.execute("SELECT report,result FROM jobs WHERE id=? AND owner=? AND state='succeeded' AND retired_at IS NULL", (ident, owner)).fetchone()
        if row and row["report"]:
            path = Path(row["report"])
            if path.parent.resolve() == root() and path.is_file() and not path.is_symlink():
                result = json.loads(row["result"] or "{}")
                try:
                    if digest_file(path) != result.get("report_sha256"):
                        return None
                except OSError:
                    return None
                return str(path)
    return None


def _private_file(path):
    file = Path(path)
    return file.parent.resolve() == root() and file.is_file() and not file.is_symlink()


def approve_correction(owner, ident, expected_hash):
    """Authorize release of an exact, verified preview; never overwrite shared data."""
    if not approval_permitted():
        raise ValueError("Approver role required")
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM jobs WHERE id=? AND owner=? AND state='succeeded' AND retired_at IS NULL", (ident, owner)).fetchone()
        if not row:
            raise ValueError("Completed preview unavailable")
        result = json.loads(row["result"] or "{}")
        if (result.get("kind") != "correction_preview" or result.get("approved")
                or result.get("output_sha256") != expected_hash):
            raise ValueError("Preview is stale or already approved")
        if not result["duplicate_rows_removed"] and not result["filled_cells"]:
            raise ValueError("No corrections to approve")
        output = Path(row["report"]).with_suffix(".parquet")
        for path, key in ((row["source"], "source_sha256"), (row["report"], "report_sha256"), (output, "output_sha256")):
            if not _private_file(path) or digest_file(path) != result[key]:
                raise ValueError("Preview or source integrity verification failed")
        result.update(approved=True, changes_applied=True, approved_at=time.time(), approved_by=actor_label())
        conn.execute("UPDATE jobs SET result=?,updated=? WHERE id=?", (json.dumps(result), time.time(), ident))
        return result


def correction_path(owner, ident):
    with db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=? AND owner=? AND state='succeeded' AND retired_at IS NULL", (ident, owner)).fetchone()
        if row and row["report"]:
            result = json.loads(row["result"] or "{}")
            if result.get("kind") == "correction_preview" and result.get("approved"):
                path = Path(row["report"]).with_suffix(".parquet")
                if _private_file(path) and digest_file(path) == result.get("output_sha256"):
                    return str(path)
    return None


def cancel(owner, ident):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM jobs WHERE id=? AND owner=?", (ident, owner)).fetchone()
        if not row:
            return None
        if row["state"] == "queued":
            conn.execute("UPDATE jobs SET state='cancelled',stage='cancelled',cancel=1,updated=? WHERE id=?", (time.time(), ident))
        elif row["state"] == "running":
            conn.execute("UPDATE jobs SET cancel=1,updated=? WHERE id=?", (time.time(), ident))
        else:
            # Already finished: nothing to cancel. Returning the row here made
            # the caller answer 303 and tell the user it had been cancelled.
            return None
        return _public(conn.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone())


def _lease_seconds():
    """How long a worker may go without reporting progress before reclaim."""
    return max(30, min(3600, int(os.getenv("CLEANER_JOB_TIMEOUT_SECONDS", "600"))))


def claim():
    now = time.time()
    lease = uuid.uuid4().hex
    timeout = _lease_seconds()
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""UPDATE jobs SET state=CASE WHEN cancel=1 THEN 'cancelled' WHEN attempt>=3 THEN 'failed' ELSE 'queued' END,
                     stage=CASE WHEN cancel=1 THEN 'cancelled' WHEN attempt>=3 THEN 'failed' ELSE 'recovered' END,
                     error=CASE WHEN cancel=0 AND attempt>=3 THEN 'Worker lease expired repeatedly' ELSE NULL END,
                     lease=NULL,deadline=NULL,updated=? WHERE state='running' AND deadline<?""", (now, now))
        # Global single active scan across worker processes.
        if conn.execute("SELECT 1 FROM jobs WHERE state='running'").fetchone():
            return None
        row = conn.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
        if not row:
            return None
        conn.execute("""UPDATE jobs SET state='running',stage='starting',rows=0,attempt=attempt+1,
                     lease=?,deadline=?,updated=? WHERE id=?""", (lease, now+timeout, now, row["id"]))
        return dict(conn.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone())


def checkpoint(job, stage, rows):
    with db() as conn:
        row = conn.execute("SELECT state,lease,cancel,deadline FROM jobs WHERE id=?", (job["id"],)).fetchone()
        if not row or row["state"] != "running" or row["lease"] != job["lease"]:
            raise LeaseLost()
        if row["cancel"]:
            raise Cancelled()
        now = time.time()
        if now >= row["deadline"]:
            raise TimeoutError("Scan deadline exceeded")
        # Renew on every heartbeat. A fixed deadline set at claim time killed
        # healthy jobs that simply ran longer than the timeout, and because the
        # worker failed them itself the documented attempt/retry never engaged.
        # Expiry now means "this worker stopped reporting", which is what the
        # reclaim path in claim() is for.
        conn.execute("UPDATE jobs SET stage=?,rows=?,updated=?,deadline=? WHERE id=? AND lease=?",
                     (stage, rows, now, now + _lease_seconds(), job["id"], job["lease"]))


def finish(job, state, result=None, report=None, error=None):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM jobs WHERE id=? AND lease=? AND state='running'", (job["id"], job["lease"])).fetchone()
        if not row:
            return False
        if row["cancel"]:
            state, result, report, error = "cancelled", None, None, None
        elif time.time() >= row["deadline"]:
            state, result, report, error = "failed", None, None, "Scan deadline exceeded"
        conn.execute("""UPDATE jobs SET state=?,stage=?,result=?,report=?,error=?,lease=NULL,deadline=NULL,updated=?
                     WHERE id=? AND lease=?""", (state,state,json.dumps(result) if result is not None else None,
                     report,error,time.time(),job["id"],job["lease"]))
        return state == "succeeded"


def _finish_safely(job, state, **fields):
    """Record a terminal state without letting a database error kill the worker.

    claim() allows one running scan across all workers, so a worker that dies
    inside its own failure handler leaves the job in 'running' and stalls every
    queued job until the lease expires.
    """
    for attempt in range(3):
        try:
            return finish(job, state, **fields)
        except sqlite3.Error:
            if attempt == 2:
                # Leave it to lease expiry rather than taking the worker down.
                logger.warning("Could not record terminal job state; leaving it to lease expiry")
                return False
            time.sleep(0.5 * (attempt + 1))


def run_once():
    job = claim()
    if not job:
        return False
    report = root() / (job["id"] + "_" + job["lease"] + ".csv")
    output = report.with_suffix(".parquet")
    success = False
    try:
        checkpoint(job, "scanning", 0)
        options = json.loads(job["options"])
        if not _private_file(job["source"]):
            raise ValueError("Staged source unavailable")
        kind = options.pop("kind", "validation")
        progress = lambda stage, rows: checkpoint(job, stage, rows)
        if kind == "correction_preview":
            result = preview_corrections(job["source"], report, output, progress=progress, **options)
        else:
            source_hash = options.pop("source_hash", None)
            if not source_hash or digest_file(job["source"]) != source_hash:
                raise SourceChanged()
            result = scan_delimited(job["source"], report, progress=progress, **options)
            if not _private_file(job["source"]) or digest_file(job["source"]) != source_hash:
                raise SourceChanged()
            result["source_sha256"] = source_hash
            result["report_sha256"] = digest_file(report)
        checkpoint(job, "publishing", result["rows"])
        success = finish(job, "succeeded", result=result, report=str(report))
    except SourceChanged:
        _finish_safely(job, "failed", error="Source verification failed. Upload the original file as a new scan.")
    except Cancelled:
        _finish_safely(job, "cancelled")
    except LeaseLost:
        pass
    except TimeoutError:
        _finish_safely(job, "failed", error="Scan deadline exceeded")
    except Exception as exc:
        # Avoid exposing paths, values or untrusted exception messages.
        _finish_safely(job, "failed", error="Scan rejected; check file format, rules and resource limits (" + type(exc).__name__ + ")")
    finally:
        if not success:
            report.unlink(missing_ok=True)
            output.unlink(missing_ok=True)
    return True


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.once:
        run_once()
    else:
        while True:
            try:
                idle = not run_once()
            except Exception:
                # One poisoned job must not end the worker process.
                logger.exception("Worker iteration failed; continuing")
                idle = True
            if idle:
                time.sleep(1)
