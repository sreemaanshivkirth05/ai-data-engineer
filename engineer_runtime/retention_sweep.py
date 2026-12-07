"""Removing data nobody has come back for.

There were already retention tools here, but they are offline: they want the
server stopped and someone to run them. Nothing removed an old upload on its
own, so a file uploaded once stayed on disk for ever. For anyone holding
other people's data that is the difference between a retention policy and an
intention to have one.

What it removes
---------------
A whole workspace's saved state, and the files that state refers to, once
nothing in it has been touched for the retention period. Not individual
files: a half-swept workspace, with a run whose output has gone, is worse
than either leaving it or removing it cleanly.

What it will not touch
----------------------
The same confinement as account deletion — a path is only removed if it
resolves inside a directory this application manages — because this walks the
same stored paths and the same reasoning applies. The audit trail is never
swept: it holds digests rather than values, and the integrity claims about
exported runs rest on it.

Running it
----------
`python -m engineer_runtime.retention_sweep` reports what it would remove.
Add `--apply` to remove it. Set RETENTION_DAYS and the application sweeps on
its own at startup and daily after that.
"""
import argparse
import json
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

DEFAULT_RETENTION_DAYS = 0  # 0 means never sweep.


def retention_days():
    try:
        return max(0, int(os.getenv("RETENTION_DAYS", str(DEFAULT_RETENTION_DAYS))))
    except ValueError:
        return DEFAULT_RETENTION_DAYS


def session_state_dir():
    return os.getenv("PRIVATE_SESSION_DIR", os.path.join("private", "session_state"))


def _age_days(path, state):
    """How long since anything happened here.

    Prefers the timestamp the application wrote, and falls back to the file's
    own modification time when that is missing or unreadable — a state file
    with no usable date should not be immortal.
    """
    stamp = state.get("updated_at") or state.get("created_at")
    if stamp:
        for shape in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                written = time.mktime(time.strptime(str(stamp), shape))
                return (time.time() - written) / 86400.0
            except (ValueError, OverflowError):
                continue
    try:
        return (time.time() - os.path.getmtime(path)) / 86400.0
    except OSError:
        return 0.0


def plan(days=None):
    """What a sweep would remove, without removing any of it."""
    from engineer_runtime import account_deletion

    days = retention_days() if days is None else days
    directory = session_state_dir()
    stale = []
    if not days or not os.path.isdir(directory):
        return {"days": days, "workspaces": [], "reason":
                "Retention is off." if not days else "No saved state to sweep."}

    for name in sorted(os.listdir(directory)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(directory, name)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                state = json.load(handle)
        except (OSError, ValueError):
            state = {}
        age = _age_days(path, state)
        if age < days:
            continue
        inventory = account_deletion.inventory(name[:-5], state, directory)
        stale.append({
            "key": name[:-5], "age_days": round(age, 1),
            "files": inventory["counts"]["files"],
            "refused": inventory["counts"]["refused"],
        })
    return {"days": days, "workspaces": stale}


def sweep(days=None, dry_run=True):
    """Remove the state of workspaces nobody has touched, and their files."""
    from engineer_runtime import account_deletion

    days = retention_days() if days is None else days
    directory = session_state_dir()
    intended = plan(days)
    removed_files = 0
    swept = []

    if dry_run:
        return {**intended, "dry_run": True, "removed_files": 0}

    for item in intended["workspaces"]:
        path = os.path.join(directory, item["key"] + ".json")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                state = json.load(handle)
        except (OSError, ValueError):
            state = {}
        outcome = account_deletion.purge_data(item["key"], state, directory)
        removed_files += len(outcome["removed"])
        swept.append({"key": item["key"], "removed": len(outcome["removed"]),
                      "failed": len(outcome["failed"])})

    if swept:
        logger.info("Retention sweep removed %d file(s) across %d workspace(s)",
                    removed_files, len(swept))
    return {**intended, "dry_run": False, "removed_files": removed_files,
            "swept": swept}


# ----------------------------------------------------------------------
# Running on its own
# ----------------------------------------------------------------------

_STARTED = False


def start_background_sweeper():
    """Sweep at startup and once a day, when RETENTION_DAYS is set.

    A daemon thread, so it never holds the process open, and every failure is
    swallowed and logged: a retention sweep must not be able to take the
    application down with it.
    """
    global _STARTED
    if _STARTED or not retention_days():
        return False

    def run():
        while True:
            try:
                sweep(dry_run=False)
            except Exception:
                logger.warning("Retention sweep failed; will try again tomorrow")
            time.sleep(24 * 3600)

    thread = threading.Thread(target=run, name="retention-sweep", daemon=True)
    thread.start()
    _STARTED = True
    logger.info("Retention sweeping every 24h, removing anything untouched "
                "for %d days", retention_days())
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=None,
                        help="override RETENTION_DAYS for this run")
    parser.add_argument("--apply", action="store_true",
                        help="actually remove; without this it only reports")
    arguments = parser.parse_args()

    outcome = sweep(days=arguments.days, dry_run=not arguments.apply)
    if not outcome.get("workspaces"):
        print(outcome.get("reason") or "Nothing is old enough to remove.")
        return

    verb = "Would remove" if outcome["dry_run"] else "Removed"
    for item in outcome["workspaces"]:
        print(f"  {item['key']}  {item['age_days']} days old  "
              f"{item['files']} file(s)")
    print(f"{verb} {len(outcome['workspaces'])} workspace(s), "
          f"anything untouched for {outcome['days']} days.")
    if outcome["dry_run"]:
        print("Nothing was removed. Pass --apply to do it.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
