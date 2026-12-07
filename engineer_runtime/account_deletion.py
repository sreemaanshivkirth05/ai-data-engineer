"""Deleting an account, and everything that belongs to it.

There are already retention tools in this project, but they are operator
tools: offline, opt-in, and they want the server stopped. That is the wrong
shape for "delete my account", which a person has to be able to do themselves
while the thing is running.

The safety property that matters here
-------------------------------------
This routine deletes files whose paths it reads out of a JSON file on disk.
If that file were ever wrong — corrupted, hand-edited, written by an older
version — a path in it could point anywhere the process can reach, and a
delete would follow it. So every path is resolved and checked to be inside
one of the directories this application manages. Anything else is reported as
refused rather than removed.

What is kept, and why
---------------------
The cleaning audit trail stays. It records run identifiers, policy versions
and per-cell digests — hashes, never values — and it is what the integrity
claims about a cleaning run rest on. Removing it would mean the runs that have
already been exported could no longer be shown to have been what they say they
were. It holds no email address and no cell contents. `describe_what_remains`
states this, so the person is told rather than left to assume.
"""
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

# The only directories this routine will remove anything from.
def managed_roots():
    roots = [
        os.getenv("PRIVATE_SESSION_DIR", "private/session_state"),
        os.getenv("PRIVATE_CLEANING_REVIEW_DIR", "private/cleaning_reviews"),
        os.getenv("PRIVATE_CLEANER_JOB_DIR", "private/cleaner_jobs"),
        os.getenv("DATASET_DIR", "datasets"),
        os.getenv("OUTPUT_DIR", "outputs"),
    ]
    resolved = []
    for root in roots:
        try:
            resolved.append(Path(root).resolve())
        except OSError:
            continue
    return resolved


def within_managed_roots(path):
    """True only if the path really sits inside a directory we manage.

    Resolved first, so a symlink or a .. segment cannot step outside and still
    look like it belongs.
    """
    try:
        candidate = Path(path).resolve()
    except (OSError, ValueError, TypeError):
        return False
    for root in managed_roots():
        try:
            candidate.relative_to(root)
            return True
        except ValueError:
            continue
    return False


PATH_KEYS = ("path", "output_path", "source_path", "report_path", "file_path",
             "chart_path", "diagram_path", "cleaned_path", "export_path")


def _paths_in(value, found):
    """Every file path mentioned anywhere in the saved state.

    Walks the whole structure rather than naming the handful of keys it knows,
    because a key added later would otherwise leave a file behind for good.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and (key in PATH_KEYS or key.endswith("_path")):
                found.add(item)
            else:
                _paths_in(item, found)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _paths_in(item, found)


def inventory(session_id, state, session_state_dir=None):
    """What would be removed, without removing any of it."""
    directory = session_state_dir or os.getenv("PRIVATE_SESSION_DIR", "private/session_state")

    mentioned = set()
    _paths_in(state or {}, mentioned)

    removable, refused = [], []
    for path in sorted(mentioned):
        if not path:
            continue
        if within_managed_roots(path):
            removable.append({"path": path, "exists": os.path.isfile(path)})
        else:
            refused.append({"path": path,
                            "reason": "outside the directories this application manages"})

    state_file = os.path.join(directory, f"{session_id}.json")
    return {
        "session_id": session_id,
        "files": removable,
        "refused": refused,
        "state_file": {"path": state_file, "exists": os.path.isfile(state_file)},
        "counts": {"files": sum(1 for item in removable if item["exists"]),
                   "refused": len(refused)},
    }


def purge_data(session_id, state, session_state_dir=None, dry_run=False):
    """Remove this account's files and its saved state.

    Carries on past a file it cannot remove and reports it, because stopping
    half way through a deletion leaves the person worse off than either
    finishing or not starting.
    """
    plan = inventory(session_id, state, session_state_dir)
    removed, failed = [], []

    if dry_run:
        return {**plan, "removed": [], "failed": [], "dry_run": True}

    for item in plan["files"]:
        if not item["exists"]:
            continue
        try:
            os.remove(item["path"])
            removed.append(item["path"])
        except OSError as error:
            failed.append({"path": item["path"], "reason": error.strerror or str(error)})

    state_file = plan["state_file"]
    if state_file["exists"] and within_managed_roots(state_file["path"]):
        try:
            os.remove(state_file["path"])
            removed.append(state_file["path"])
        except OSError as error:
            failed.append({"path": state_file["path"],
                           "reason": error.strerror or str(error)})

    if failed:
        logger.warning("Account purge left %d file(s) in place", len(failed))

    return {**plan, "removed": removed, "failed": failed, "dry_run": False}


def cancel_jobs(owner_key):
    """Stop anything of this account's that is still queued.

    A queued job holds a copy of an uploaded file, so leaving one running
    after a deletion would put the data back.
    """
    try:
        from engineer_runtime import cleaner_jobs
    except Exception:
        return {"cancelled": [], "note": "job queue unavailable"}

    cancelled, failed = [], []
    try:
        for job in cleaner_jobs.recent(owner_key):
            identifier = job.get("job_id") or job.get("id")
            if not identifier or job.get("state") in ("done", "failed", "cancelled"):
                continue
            try:
                cleaner_jobs.cancel(owner_key, identifier)
                cancelled.append(identifier)
            except Exception as error:
                failed.append({"job": identifier, "reason": type(error).__name__})
    except Exception as error:
        return {"cancelled": cancelled, "failed": failed,
                "note": f"queue could not be read ({type(error).__name__})"}
    return {"cancelled": cancelled, "failed": failed}


def describe_what_remains():
    """Said to the person, not buried in a policy."""
    return [
        "The cleaning audit trail is kept. It records run identifiers, policy "
        "versions and per-cell digests — hashes, never your values — and it is "
        "what the integrity claims about past runs rest on. It holds no email "
        "address and no cell contents.",
        "Anything you downloaded is on your own computer and cannot be reached "
        "from here.",
    ]


def delete_account(user_id, session_id, state, session_state_dir=None):
    """Remove the account and its data, in that order of care.

    Data first, then the account row. If the row went first and a file removal
    then failed, the files would be left with nothing recording whose they
    were — unreachable, undeletable, and still on disk.
    """
    from engineer_runtime import user_accounts

    record = user_accounts.by_id(user_id)
    if record is None:
        return {"deleted": False, "reason": "That account no longer exists."}

    from engineer_runtime.studio_access import owner_digest
    owner_key = owner_digest(record["email"], record["credential_id"])

    jobs = cancel_jobs(owner_key)
    purged = purge_data(session_id, state, session_state_dir)

    # Leave no workspace listing a member who no longer exists, and take the
    # personal workspace with the account it belonged to. Shared workspaces
    # stay: they hold other people's work as well.
    try:
        from engineer_runtime import workspaces
        workspaces.delete_memberships_for_user(user_id)
    except Exception:
        logger.warning("Workspace memberships could not be cleared for a deleted account")

    user_accounts.delete_user(user_id)

    logger.info("Account deleted: %d file(s) removed, %d left in place",
                len(purged["removed"]), len(purged["failed"]))

    return {
        "deleted": True,
        "files_removed": len(purged["removed"]),
        "files_failed": purged["failed"],
        "refused": purged["refused"],
        "jobs_cancelled": len(jobs.get("cancelled", [])),
        "remains": describe_what_remains(),
    }
