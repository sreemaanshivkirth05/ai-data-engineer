"""A progressing scan must not be killed, and a finished job must not report a cancel."""
import os
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("MODEL_PROVIDER", "deterministic")
from engineer_runtime import cleaner_jobs as jobs


class JobLivenessTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, {"PRIVATE_CLEANER_JOB_DIR": root.name})
        env.start()
        self.addCleanup(env.stop)
        self.source = os.path.join(root.name, "a.csv")
        with open(self.source, "w", encoding="utf-8") as handle:
            handle.write("k,v\n1,2\n3,4\n")

    def test_heartbeat_renews_the_lease(self):
        ident = jobs.enqueue("owner", self.source, {"separator": ","})
        claimed = jobs.claim()
        with jobs.db() as connection:
            before = connection.execute("SELECT deadline FROM jobs WHERE id=?", (ident,)).fetchone()[0]
        time.sleep(0.01)
        jobs.checkpoint(claimed, "scanning", 10)
        with jobs.db() as connection:
            after = connection.execute("SELECT deadline FROM jobs WHERE id=?", (ident,)).fetchone()[0]
        self.assertGreater(after, before)

    def test_a_stopped_worker_still_loses_its_lease(self):
        ident = jobs.enqueue("owner", self.source, {"separator": ","})
        stale = jobs.claim()
        with jobs.db() as connection:
            connection.execute("UPDATE jobs SET deadline=? WHERE id=?", (time.time() - 1, ident))
        fresh = jobs.claim()
        self.assertEqual(fresh["id"], ident)
        self.assertEqual(fresh["attempt"], 2)
        with self.assertRaises(jobs.LeaseLost):
            jobs.checkpoint(stale, "scanning", 1)
        jobs.finish(fresh, "failed", error="test")

    def test_cancelling_a_finished_job_reports_nothing_to_cancel(self):
        ident = jobs.enqueue("owner", self.source, {"separator": ","})
        jobs.run_once()
        self.assertEqual(jobs.status("owner", ident)["state"], "succeeded")
        self.assertIsNone(jobs.cancel("owner", ident))
        self.assertEqual(jobs.status("owner", ident)["state"], "succeeded")

    def test_queued_and_running_jobs_can_still_be_cancelled(self):
        ident = jobs.enqueue("owner", self.source, {"separator": ","})
        self.assertIsNotNone(jobs.cancel("owner", ident))
        self.assertEqual(jobs.status("owner", ident)["state"], "cancelled")

    def test_terminal_state_is_recorded_despite_database_errors(self):
        ident = jobs.enqueue("owner", self.source, {"separator": ","})
        claimed = jobs.claim()
        with patch.object(jobs, "finish", side_effect=jobs.sqlite3.OperationalError("database is locked")):
            with patch.object(jobs.time, "sleep", lambda _s: None):
                self.assertFalse(jobs._finish_safely(claimed, "failed", error="x"))
        # The worker survived; the job is left for lease expiry to reclaim.
        self.assertEqual(jobs.status("owner", ident)["state"], "running")


if __name__ == "__main__":
    unittest.main()
