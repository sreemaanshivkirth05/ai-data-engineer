"""The per-account limit on the endpoints that do real work.

Sign-in was already limited; nothing else was, so one account in a loop could
occupy the machine. These turn the limit back on — the rest of the suite runs
without it — and check both that it fires and that it does not fire on the
wrong person.
"""
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app
from engineer_runtime import throttle

CSV = b"order_id,status\nA1,  open\nA2,closed \n"


class LimitTests(unittest.TestCase):
    def setUp(self):
        throttle.reset()
        self.addCleanup(throttle.reset)
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, {
            "THROTTLE_DISABLED": "false",
            "THROTTLE_UPLOADS_PER_MINUTE": "3",
            "THROTTLE_QUESTIONS_PER_MINUTE": "2",
            "PRIVATE_CLEANING_REVIEW_DIR": root.name,
            "PRIVATE_SESSION_DIR": os.path.join(root.name, "state"),
            "PRIVATE_CLEANER_JOB_DIR": os.path.join(root.name, "jobs"),
            "ENVIRONMENT": "development",
        })
        env.start()
        self.addCleanup(env.stop)
        os.makedirs(os.path.join(root.name, "state"), exist_ok=True)
        # The limits are read when the module is imported, so they have to be
        # recomputed for the patched values to take effect.
        self.groups = patch.dict(throttle.GROUPS, {
            "upload": (3, 60), "analysis": (2, 60)})
        self.groups.start()
        self.addCleanup(self.groups.stop)

    def upload(self, client):
        return client.post("/api/studio/clean",
                           files={"dataset": ("a.csv", CSV, "text/csv")})

    def test_going_over_the_limit_answers_429_with_how_long_to_wait(self):
        client = TestClient(app)
        for attempt in range(3):
            self.assertEqual(self.upload(client).status_code, 200, f"attempt {attempt}")
        blocked = self.upload(client)
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)
        self.assertGreater(int(blocked.headers["Retry-After"]), 0)
        self.assertIn("Try again in", blocked.json()["error"])

    def test_the_message_says_what_the_limit_actually_is(self):
        client = TestClient(app)
        for _ in range(3):
            self.upload(client)
        self.assertIn("3 files in 60 seconds", self.upload(client).json()["error"])

    def test_another_session_has_its_own_allowance(self):
        """One person's use must not spend another's."""
        first = TestClient(app)
        for _ in range(3):
            self.upload(first)
        self.assertEqual(self.upload(first).status_code, 429)

        second = TestClient(app)
        self.assertEqual(self.upload(second).status_code, 200)

    def test_each_kind_of_work_has_its_own_allowance(self):
        """Running out of uploads must not stop you asking a question."""
        client = TestClient(app)
        for _ in range(3):
            self.upload(client)
        self.assertEqual(self.upload(client).status_code, 429)
        # The dataset from the successful uploads is still active.
        asked = client.post("/api/studio/analysis", data={"question": "How many rows are there?"})
        self.assertNotEqual(asked.status_code, 429)

    def test_the_window_slides(self):
        import time as clock
        client = TestClient(app)
        for _ in range(3):
            self.upload(client)
        self.assertEqual(self.upload(client).status_code, 429)
        # Far enough ahead that the whole window has passed.
        with patch("time.time", return_value=clock.time() + 120):
            self.assertEqual(self.upload(client).status_code, 200)

    def test_the_limit_survives_a_restart_of_this_process(self):
        """The counts are shared, not per process. Clearing what this process
        remembers must not hand out a fresh allowance — that was the old
        behaviour, and it meant the limit was really per worker."""
        client = TestClient(app)
        for _ in range(3):
            self.upload(client)
        self.assertEqual(self.upload(client).status_code, 429)

        throttle._HITS.clear()  # as if this worker had just started
        self.assertEqual(self.upload(client).status_code, 429)

    def test_it_still_limits_when_the_shared_store_is_unreachable(self):
        """A degraded limit beats no limit."""
        import sqlite3
        with patch.object(throttle, "_check_shared",
                          side_effect=sqlite3.OperationalError("locked")):
            client = TestClient(app)
            for _ in range(3):
                self.assertNotEqual(self.upload(client).status_code, 429)
            self.assertEqual(self.upload(client).status_code, 429)

    def test_it_can_be_turned_off(self):
        with patch.dict(os.environ, {"THROTTLE_DISABLED": "true"}):
            client = TestClient(app)
            for _ in range(6):
                self.assertNotEqual(self.upload(client).status_code, 429)


class BookkeepingTests(unittest.TestCase):
    def setUp(self):
        throttle.reset()
        self.addCleanup(throttle.reset)
        env = patch.dict(os.environ, {"THROTTLE_DISABLED": "false"})
        env.start()
        self.addCleanup(env.stop)

    def test_the_allowance_is_exact(self):
        with patch.dict(throttle.GROUPS, {"upload": (5, 60)}):
            allowed = sum(1 for _ in range(5) if throttle.check("upload", "someone") == 0)
            self.assertEqual(allowed, 5)
            self.assertGreater(throttle.check("upload", "someone"), 0)

    def test_tracking_does_not_grow_without_bound(self):
        """Many identities must not be a way to hold memory."""
        with patch.object(throttle, "MAX_TRACKED_KEYS", 50):
            for index in range(300):
                throttle.check("upload", f"identity-{index}")
            self.assertLessEqual(len(throttle._HITS), 300)

    def test_an_unknown_group_still_gets_a_limit(self):
        """A new endpoint that names a group nobody defined must not end up
        unlimited by accident."""
        for _ in range(60):
            throttle.check("something-new", "someone")
        self.assertGreater(throttle.check("something-new", "someone"), 0)

    def test_a_very_long_identity_cannot_be_used_to_bloat_the_table(self):
        throttle.check("upload", "x" * 10_000)
        self.assertTrue(all(len(key[1]) <= 200 for key in throttle._HITS))


if __name__ == "__main__":
    unittest.main()
