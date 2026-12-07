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

In memory is a deliberate limitation, and it is the honest kind: the counts are
per process, so two workers allow twice the traffic, and a restart forgets
everything. That is worth saying plainly rather than implying a guarantee this
cannot make. It is a guard against one account running away with the machine,
not a defence against a distributed flood — that belongs in front of the
application, and SECURITY.md says so.
"""
import os
import threading
import time
from collections import defaultdict, deque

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


def check(group, identity):
    """Record a request. Returns seconds to wait, or 0 when it may proceed."""
    if disabled():
        return 0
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
