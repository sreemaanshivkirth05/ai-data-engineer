"""A per-account limit on the endpoints that do real work.

Sign-in was already limited; nothing else was. Uploading, cleaning, planning
and answering a question each read a whole file and run a pipeline, so one
account in a loop could occupy the machine and make the Studio unusable for
everyone else on it.

How it behaves
--------------
A sliding window per account and endpoint group, counted in memory. Going over
it answers 429 with the number of seconds to wait, which is a real answer
rather than a hang.

Counts are kept in SQLite, so they hold across workers and across a restart.
Two processes behind one address share an allowance rather than each granting
a full one, which was the previous behaviour and meant the limit was really
"this many per worker".

If the store cannot be reached the limiter falls back to counting in memory
for that process rather than letting everything through: a degraded limit is
better than none, and the failure is logged rather than silent.

This is still a guard against one account running away with the machine, not
a defence against a distributed flood — that belongs in front of the
application, and SECURITY.md says so.
"""
import logging
import os
import sqlite3
import threading
import time
from collections import defaultdict, deque

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS request_events (
    bucket TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS request_events_bucket ON request_events (bucket, at);
"""

# Each group has its own allowance, because the work is not comparable: a
# question is seconds of CPU, a cleaning run on a large file is much more.
GROUPS = {
    "upload": (int(os.getenv("THROTTLE_UPLOADS_PER_MINUTE", "12")), 60),
    "analysis": (int(os.getenv("THROTTLE_QUESTIONS_PER_MINUTE", "30")), 60),
    "design": (int(os.getenv("THROTTLE_DESIGN_PER_MINUTE", "40")), 60),
    "approve": (int(os.getenv("THROTTLE_APPROVALS_PER_MINUTE", "30")), 60),
}

_LOCK = threading.Lock()
_HITS = defaultdict(deque)

# One account cannot be made to hold unbounded memory, and neither can many.
MAX_TRACKED_KEYS = 10_000


def _limit(group):
    allowance, window = GROUPS.get(group, (30, 60))
    return max(1, allowance), max(1, window)


def disabled():
    return os.getenv("THROTTLE_DISABLED", "").strip().lower() in ("1", "true", "yes")


def _store_path():
    return os.getenv("PRIVATE_THROTTLE_DB",
                     os.getenv("PRIVATE_USER_DB", os.path.join("private", "users.db")))


def _connect():
    path = _store_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.executescript(_SCHEMA)
    return connection


def _check_shared(group, identity):
    """Count this request against the shared window.

    The delete, the count and the insert happen in one immediate transaction,
    so two workers cannot both read "one under the limit" and both proceed.
    """
    allowance, window = _limit(group)
    bucket = f"{group}|{str(identity)[:200]}"
    now = time.time()

    with _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM request_events WHERE at < ?", (now - window,))
        row = connection.execute(
            "SELECT COUNT(*) AS c, MIN(at) AS oldest FROM request_events WHERE bucket = ?",
            (bucket,)).fetchone()
        if row["c"] >= allowance:
            return max(1, int(window - (now - row["oldest"])) + 1)
        connection.execute("INSERT INTO request_events (bucket, at) VALUES (?, ?)",
                           (bucket, now))
    return 0


def check(group, identity):
    """Record a request. Returns seconds to wait, or 0 when it may proceed."""
    if disabled():
        return 0
    try:
        return _check_shared(group, identity)
    except sqlite3.Error as error:
        # A degraded limit beats no limit. Say so once per failure rather
        # than letting the limiter quietly stop limiting.
        logger.warning("Shared rate limit unavailable (%s); counting in this "
                       "process only", type(error).__name__)
        return _check_in_memory(group, identity)


def _check_in_memory(group, identity):
    allowance, window = _limit(group)
    key = (group, str(identity)[:200])
    now = time.monotonic()

    with _LOCK:
        if len(_HITS) > MAX_TRACKED_KEYS:
            # Drop the windows that have nothing live in them rather than
            # growing without bound.
            for stale in [k for k, hits in _HITS.items()
                          if not hits or now - hits[-1] > window]:
                del _HITS[stale]

        hits = _HITS[key]
        while hits and now - hits[0] >= window:
            hits.popleft()
        if len(hits) >= allowance:
            return max(1, int(window - (now - hits[0])) + 1)
        hits.append(now)
        return 0


def message(group, retry_after):
    allowance, window = _limit(group)
    what = {
        "upload": "files",
        "analysis": "questions",
        "design": "design messages",
        "approve": "approvals",
    }.get(group, "requests")
    return (f"That is more than {allowance} {what} in {window} seconds. "
            f"Try again in {retry_after} second{'' if retry_after == 1 else 's'}.")


def reset():
    """For tests, and for a process that wants a clean slate."""
    with _LOCK:
        _HITS.clear()
    try:
        with _connect() as connection:
            connection.execute("DELETE FROM request_events")
    except sqlite3.Error:
        pass
