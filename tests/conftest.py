"""Suite-wide defaults.

Two things are set here before any test module is imported.

The user store is pointed at a temporary file. Tests that create accounts must
never write to a real users.db, and must not inherit accounts from a previous
run.

Anonymous access is allowed by default, because the tests written before
accounts existed are about cleaning, analysis and reporting — not about
signing in — and sending every one of them through a login form would test the
login form a hundred times and the features not at all. The tests that are
about authentication turn this off explicitly and assert the redirect, the
isolation and the lockout: see test_accounts_and_isolation.py.
"""
import os
import tempfile

_STORE = tempfile.mkdtemp(prefix="studio-test-users-")

os.environ.setdefault("PRIVATE_USER_DB", os.path.join(_STORE, "users.db"))
os.environ.setdefault("STUDIO_ALLOW_ANONYMOUS", "true")

# Nothing in the suite may read or write the repository's own private/
# directory. A test that enqueued a job there filled a real queue whose
# capacity is shared, so later runs failed for reasons that had nothing to do
# with the code under test — and the leftovers survived between runs.
os.environ.setdefault("PRIVATE_CLEANER_JOB_DIR", os.path.join(_STORE, "cleaner_jobs"))
os.environ.setdefault("PRIVATE_CLEANING_REVIEW_DIR", os.path.join(_STORE, "cleaning_reviews"))
os.environ.setdefault("PRIVATE_SESSION_DIR", os.path.join(_STORE, "session_state"))
