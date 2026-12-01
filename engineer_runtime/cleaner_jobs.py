"""Persistent local scan queue. One operator-managed worker, SQLite leases.

The worker runs in a separate process. No request-local thread is relied upon
for durability. Stale leases are reclaimed; attempt-specific reports ensure
a stale worker cannot publish over a newer attempt.
"""
import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from engineer_runtime.streaming_validation import scan_delimited


class Cancelled(Exception):
    pass


class LeaseLost(Exception):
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
        conn.commit()
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _public(row):
    return {"id": row["id"], "state": row["state"], "stage": row["stage"],
            "rows_processed": row["rows"], "attempt": row["attempt"],
            "created_at": row["created"], "updated_at": row["updated"],
            "cancel_requested": bool(row["cancel"]), "error": row["error"],
            "result": json.loads(row["result"]) if row["result"] else None}


def enqueue(owner, source, options):
    path = Path(source).resolve()
    if path.parent != root() or not path.is_file() or path.is_symlink():
        raise ValueError("Job source must be a private staged file")
    if len(json.dumps(options)) > 16000:
        raise ValueError("Job configuration too large")
    ident = uuid.uuid4().hex
    now = time.time()
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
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
        row = conn.execute("SELECT report FROM jobs WHERE id=? AND owner=? AND state='succeeded'", (ident, owner)).fetchone()
        if row and row["report"]:
            path = Path(row["report"])
            if path.parent.resolve() == root() and path.is_file() and not path.is_symlink():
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
        return _public(conn.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone())


def claim():
    now = time.time()
    lease = uuid.uuid4().hex
    timeout = max(30, min(3600, int(os.getenv("CLEANER_JOB_TIMEOUT_SECONDS", "600"))))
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
        if time.time() >= row["deadline"]:
            raise TimeoutError("Scan deadline exceeded")
        conn.execute("UPDATE jobs SET stage=?,rows=?,updated=? WHERE id=? AND lease=?",
                     (stage, rows, time.time(), job["id"], job["lease"]))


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


def run_once():
    job = claim()
    if not job:
        return False
    report = root() / (job["id"] + "_" + job["lease"] + ".csv")
    success = False
    try:
        checkpoint(job, "scanning", 0)
        result = scan_delimited(job["source"], report,
            progress=lambda stage, rows: checkpoint(job, stage, rows), **json.loads(job["options"]))
        checkpoint(job, "publishing", result["rows"])
        success = finish(job, "succeeded", result=result, report=str(report))
    except Cancelled:
        finish(job, "cancelled")
    except LeaseLost:
        pass
    except TimeoutError:
        finish(job, "failed", error="Scan deadline exceeded")
    except Exception as exc:
        # Avoid exposing paths, values or untrusted exception messages.
        finish(job, "failed", error="Scan rejected; check file format, rules and resource limits (" + type(exc).__name__ + ")")
    finally:
        if not success:
            report.unlink(missing_ok=True)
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
            if not run_once():
                time.sleep(1)
