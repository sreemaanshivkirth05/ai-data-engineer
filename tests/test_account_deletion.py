"""Deleting an account and the data belonging to it.

The property most worth testing is the one that could do damage: this routine
removes files whose paths it reads out of a JSON file on disk. If that file is
ever wrong, a path in it could point anywhere the process can reach. Several
tests below try to make it delete something it has no business touching.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app
from engineer_runtime import account_deletion, user_accounts

CSV = b"order_id,status\nA1,  open\nA2,closed \n"


class ConfinementTests(unittest.TestCase):
    """Nothing outside the managed directories may be removed."""

    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.datasets = Path(self.root.name) / "datasets"
        self.state_dir = Path(self.root.name) / "state"
        self.outside = Path(self.root.name) / "elsewhere"
        for directory in (self.datasets, self.state_dir, self.outside):
            directory.mkdir(parents=True, exist_ok=True)
        env = patch.dict(os.environ, {
            "DATASET_DIR": str(self.datasets),
            "PRIVATE_SESSION_DIR": str(self.state_dir),
            "OUTPUT_DIR": str(Path(self.root.name) / "outputs"),
            "PRIVATE_CLEANING_REVIEW_DIR": str(Path(self.root.name) / "reviews"),
            "PRIVATE_CLEANER_JOB_DIR": str(Path(self.root.name) / "jobs"),
        })
        env.start()
        self.addCleanup(env.stop)

    def test_a_managed_file_is_removed(self):
        target = self.datasets / "mine.csv"
        target.write_bytes(CSV)
        state = {"shared_dataset": {"path": str(target)}}
        result = account_deletion.purge_data("u-1", state, str(self.state_dir))
        self.assertIn(str(target), result["removed"])
        self.assertFalse(target.exists())

    def test_a_path_outside_the_managed_roots_is_refused(self):
        """A stored path pointing anywhere else must be reported, not followed."""
        bystander = self.outside / "someone-elses.csv"
        bystander.write_bytes(b"not mine")
        state = {"shared_dataset": {"path": str(bystander)}}
        result = account_deletion.purge_data("u-1", state, str(self.state_dir))
        self.assertTrue(bystander.exists(), "a file outside the managed roots was deleted")
        self.assertEqual(result["removed"], [])
        self.assertEqual(len(result["refused"]), 1)

    def test_dot_dot_cannot_escape(self):
        bystander = self.outside / "escape.csv"
        bystander.write_bytes(b"not mine")
        sneaky = str(self.datasets / ".." / "elsewhere" / "escape.csv")
        state = {"shared_dataset": {"path": sneaky}}
        result = account_deletion.purge_data("u-1", state, str(self.state_dir))
        self.assertTrue(bystander.exists())
        self.assertEqual(result["removed"], [])

    def test_a_symlink_out_of_the_managed_roots_cannot_escape(self):
        bystander = self.outside / "real.csv"
        bystander.write_bytes(b"not mine")
        link = self.datasets / "looks-local.csv"
        try:
            link.symlink_to(bystander)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported here")
        state = {"shared_dataset": {"path": str(link)}}
        result = account_deletion.purge_data("u-1", state, str(self.state_dir))
        self.assertTrue(bystander.exists(), "a symlink was followed out of the managed roots")
        self.assertEqual(result["removed"], [])

    def test_obvious_system_paths_are_refused(self):
        for hostile in ("/etc/passwd", "/home/claude/.bashrc", "C:\\Windows\\System32\\x.dll"):
            with self.subTest(hostile=hostile):
                self.assertFalse(account_deletion.within_managed_roots(hostile))

    def test_rubbish_in_the_state_file_does_not_raise(self):
        for state in ({"shared_dataset": {"path": None}},
                      {"shared_dataset": {"path": 12345}},
                      {"a": {"b": {"c": {"path": ""}}}},
                      {}, None):
            with self.subTest(state=state):
                result = account_deletion.purge_data("u-1", state, str(self.state_dir))
                self.assertEqual(result["removed"], [])

    def test_paths_are_found_however_deeply_nested(self):
        """A key added later must not leave a file behind for good."""
        deep = self.datasets / "deep.csv"
        deep.write_bytes(CSV)
        state = {"runs": [{"steps": [{"output_path": str(deep)}]}]}
        result = account_deletion.purge_data("u-1", state, str(self.state_dir))
        self.assertIn(str(deep), result["removed"])

    def test_the_saved_state_file_is_removed_too(self):
        state_file = self.state_dir / "u-7.json"
        state_file.write_text(json.dumps({"shared_dataset": {"path": None}}))
        result = account_deletion.purge_data("u-7", {}, str(self.state_dir))
        self.assertFalse(state_file.exists())
        self.assertIn(str(state_file), result["removed"])

    def test_a_dry_run_removes_nothing(self):
        target = self.datasets / "kept.csv"
        target.write_bytes(CSV)
        result = account_deletion.purge_data(
            "u-1", {"shared_dataset": {"path": str(target)}}, str(self.state_dir),
            dry_run=True)
        self.assertTrue(target.exists())
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["counts"]["files"], 1)

    def test_one_unremovable_file_does_not_abandon_the_rest(self):
        """Stopping half way leaves the person worse off than finishing."""
        good = self.datasets / "good.csv"
        good.write_bytes(CSV)
        missing = self.datasets / "vanished.csv"
        missing.write_bytes(CSV)
        state = {"a": {"path": str(missing)}, "b": {"path": str(good)}}
        with patch("os.remove", side_effect=lambda path: (_ for _ in ()).throw(
                OSError(13, "Permission denied")) if "vanished" in str(path)
                else os.unlink(path)):
            result = account_deletion.purge_data("u-1", state, str(self.state_dir))
        self.assertIn(str(good), result["removed"])
        self.assertEqual(len(result["failed"]), 1)


class DeletionFlowTests(unittest.TestCase):
    """The route, end to end."""

    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        env = patch.dict(os.environ, {
            "PRIVATE_USER_DB": os.path.join(self.root.name, "users.db"),
            "PRIVATE_SESSION_DIR": os.path.join(self.root.name, "state"),
            "PRIVATE_CLEANING_REVIEW_DIR": os.path.join(self.root.name, "reviews"),
            "PRIVATE_CLEANER_JOB_DIR": os.path.join(self.root.name, "jobs"),
            "STUDIO_ALLOW_ANONYMOUS": "false",
            "CLEANER_AUTH_ACCOUNTS": "",
            "ENVIRONMENT": "development",
        })
        env.start()
        self.addCleanup(env.stop)
        os.makedirs(os.path.join(self.root.name, "state"), exist_ok=True)
        cheap = patch.object(user_accounts, "SCRYPT_N", 2 ** 8)
        cheap.start()
        self.addCleanup(cheap.stop)

    def register(self, email="leaving@example.com", password="a-long-enough-passphrase"):
        client = TestClient(app)
        reply = client.post("/signup", data={"email": email, "password": password,
                                             "confirm_password": password},
                            follow_redirects=False)
        self.assertEqual(reply.status_code, 303, reply.text[:300])
        return client

    def test_deleting_removes_the_account_and_signs_you_out(self):
        client = self.register()
        client.post("/api/studio/clean", files={"dataset": ("mine.csv", CSV, "text/csv")})
        self.assertEqual(user_accounts.count(), 1)

        reply = client.post("/account/delete", data={
            "confirm_email": "leaving@example.com",
            "password": "a-long-enough-passphrase"})
        self.assertEqual(reply.status_code, 200, reply.text[:400])
        self.assertIn("has been deleted", reply.text)
        self.assertEqual(user_accounts.count(), 0)
        self.assertEqual(client.get("/api/studio/overview").status_code, 401)

    def test_the_old_password_no_longer_signs_in(self):
        client = self.register()
        client.post("/account/delete", data={"confirm_email": "leaving@example.com",
                                             "password": "a-long-enough-passphrase"})
        fresh = TestClient(app)
        self.assertEqual(fresh.post("/login", data={
            "email": "leaving@example.com",
            "password": "a-long-enough-passphrase"}).status_code, 401)

    def test_a_wrong_password_deletes_nothing(self):
        client = self.register()
        reply = client.post("/account/delete", data={
            "confirm_email": "leaving@example.com", "password": "not-the-password"})
        self.assertEqual(reply.status_code, 401)
        self.assertEqual(user_accounts.count(), 1)
        self.assertEqual(client.get("/api/studio/overview").status_code, 200)

    def test_the_wrong_email_deletes_nothing(self):
        """Typing the address is what makes this deliberate rather than a
        stray click."""
        client = self.register()
        reply = client.post("/account/delete", data={
            "confirm_email": "someone@else.example",
            "password": "a-long-enough-passphrase"})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("Type your own email", reply.text)
        self.assertEqual(user_accounts.count(), 1)

    def test_a_blank_confirmation_deletes_nothing(self):
        client = self.register()
        reply = client.post("/account/delete", data={
            "confirm_email": "", "password": "a-long-enough-passphrase"})
        self.assertEqual(reply.status_code, 400)
        self.assertEqual(user_accounts.count(), 1)

    def test_deleting_one_account_leaves_another_alone(self):
        first = self.register("first@example.com")
        self.register("second@example.com")
        self.assertEqual(user_accounts.count(), 2)
        first.post("/account/delete", data={"confirm_email": "first@example.com",
                                            "password": "a-long-enough-passphrase"})
        self.assertEqual(user_accounts.count(), 1)
        self.assertIsNotNone(user_accounts.by_email("second@example.com"))

    def test_the_uploaded_file_is_gone_afterwards(self):
        client = self.register()
        client.post("/api/studio/clean", files={"dataset": ("mine.csv", CSV, "text/csv")})
        state_dir = Path(self.root.name) / "state"
        before = list(state_dir.glob("u-*.json"))
        self.assertTrue(before, "no saved state was written")
        client.post("/account/delete", data={"confirm_email": "leaving@example.com",
                                             "password": "a-long-enough-passphrase"})
        self.assertEqual(list(state_dir.glob("u-*.json")), [])

    def test_what_is_kept_is_stated_not_implied(self):
        client = self.register()
        reply = client.post("/account/delete", data={
            "confirm_email": "leaving@example.com",
            "password": "a-long-enough-passphrase"})
        self.assertIn("audit trail is kept", reply.text)
        self.assertIn("never your values", reply.text)

    def test_signed_out_visitors_cannot_delete_anything(self):
        reply = TestClient(app).post("/account/delete", data={
            "confirm_email": "leaving@example.com", "password": "x"},
            follow_redirects=False)
        self.assertEqual(reply.status_code, 303)
        self.assertTrue(reply.headers["location"].startswith("/login"))

    def test_deletion_cannot_be_triggered_from_another_site(self):
        client = self.register()
        reply = client.post("/account/delete",
                            data={"confirm_email": "leaving@example.com",
                                  "password": "a-long-enough-passphrase"},
                            headers={"origin": "https://evil.example.com"})
        self.assertEqual(reply.status_code, 403)
        self.assertEqual(user_accounts.count(), 1)


if __name__ == "__main__":
    unittest.main()
