"""Removing data nobody came back for, and taking a backup you can restore.

Both are operational rather than user-facing, and both are the kind of thing
that is assumed to work until the day it matters.
"""
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("MODEL_PROVIDER", "deterministic")

from engineer_runtime import backup, retention_sweep


class SweepTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.state = self.root / "state"
        self.datasets = self.root / "datasets"
        self.state.mkdir()
        self.datasets.mkdir()
        env = patch.dict(os.environ, {
            "PRIVATE_SESSION_DIR": str(self.state),
            "DATASET_DIR": str(self.datasets),
            "OUTPUT_DIR": str(self.root / "outputs"),
            "RETENTION_DAYS": "30",
        })
        env.start()
        self.addCleanup(env.stop)

    def write(self, key, days_old, filename="file.csv"):
        target = self.datasets / filename
        target.write_bytes(b"id,v\n1,2\n")
        when = time.strftime("%Y-%m-%d %H:%M:%S",
                             time.localtime(time.time() - days_old * 86400))
        (self.state / f"{key}.json").write_text(json.dumps({
            "updated_at": when, "shared_dataset": {"path": str(target)}}))
        return target

    def test_old_state_and_its_files_are_removed(self):
        target = self.write("w-old", days_old=60)
        outcome = retention_sweep.sweep(dry_run=False)
        self.assertFalse(target.exists())
        self.assertFalse((self.state / "w-old.json").exists())
        self.assertEqual(outcome["removed_files"], 2)

    def test_recent_state_is_left_alone(self):
        target = self.write("w-new", days_old=2)
        retention_sweep.sweep(dry_run=False)
        self.assertTrue(target.exists())
        self.assertTrue((self.state / "w-new.json").exists())

    def test_a_dry_run_removes_nothing_but_reports_what_it_would(self):
        target = self.write("w-old", days_old=60)
        outcome = retention_sweep.sweep()
        self.assertTrue(target.exists())
        self.assertTrue(outcome["dry_run"])
        self.assertEqual(len(outcome["workspaces"]), 1)

    def test_retention_is_off_unless_configured(self):
        """Nothing should start deleting because the software was updated."""
        with patch.dict(os.environ, {"RETENTION_DAYS": "0"}):
            target = self.write("w-old", days_old=900)
            outcome = retention_sweep.sweep(dry_run=False)
            self.assertTrue(target.exists())
            self.assertEqual(outcome["workspaces"], [])

    def test_a_file_outside_the_managed_directories_is_not_swept(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        bystander = elsewhere / "theirs.csv"
        bystander.write_bytes(b"not mine")
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 60 * 86400))
        (self.state / "w-odd.json").write_text(json.dumps({
            "updated_at": when, "shared_dataset": {"path": str(bystander)}}))
        retention_sweep.sweep(dry_run=False)
        self.assertTrue(bystander.exists())

    def test_unreadable_state_falls_back_to_the_file_date(self):
        """A state file with no usable date must not be immortal."""
        path = self.state / "w-broken.json"
        path.write_text("{ not json")
        old = time.time() - 90 * 86400
        os.utime(path, (old, old))
        outcome = retention_sweep.sweep()
        self.assertEqual([item["key"] for item in outcome["workspaces"]], ["w-broken"])

    def test_the_background_sweeper_stays_off_without_configuration(self):
        with patch.dict(os.environ, {"RETENTION_DAYS": "0"}):
            self.assertFalse(retention_sweep.start_background_sweeper())


class BackupTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.private = self.root / "private"
        self.private.mkdir()
        self.datasets = self.root / "datasets"
        self.datasets.mkdir()
        (self.datasets / "a.csv").write_bytes(b"id,v\n1,2\n")

        self.users = self.private / "users.db"
        connection = sqlite3.connect(self.users)
        connection.execute("CREATE TABLE users (id TEXT, email TEXT)")
        connection.execute("INSERT INTO users VALUES ('1', 'a@example.com')")
        connection.commit()
        self.live = connection  # deliberately left open: the database is in use
        self.addCleanup(connection.close)

        env = patch.dict(os.environ, {
            "PRIVATE_USER_DB": str(self.users),
            "DATASET_DIR": str(self.datasets),
            "PRIVATE_SESSION_DIR": str(self.private / "state"),
            "OUTPUT_DIR": str(self.root / "outputs"),
            "PRIVATE_CLEANING_REVIEW_DIR": str(self.private / "reviews"),
            "PRIVATE_CLEANER_JOB_DIR": str(self.private / "jobs"),
        })
        env.start()
        self.addCleanup(env.stop)

    def test_a_backup_of_a_live_database_opens_and_holds_its_rows(self):
        """Copying a database that is being written to can capture a torn
        file; the backup API cannot."""
        written = backup.run(self.root / "backups")
        copies = list(Path(written["path"]).rglob("users.db"))
        self.assertEqual(len(copies), 1)

        restored = sqlite3.connect(copies[0])
        try:
            rows = restored.execute("SELECT email FROM users").fetchall()
            self.assertEqual(rows, [("a@example.com",)])
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            restored.close()

    def test_data_directories_are_copied(self):
        written = backup.run(self.root / "backups")
        self.assertTrue((Path(written["path"]) / "files" / "datasets" / "a.csv").is_file())

    def test_it_writes_instructions_for_restoring(self):
        """A backup nobody knows how to restore is not a backup."""
        written = backup.run(self.root / "backups")
        notes = (Path(written["path"]) / "RESTORE.txt").read_text()
        self.assertIn("Stop the application first", notes)
        self.assertIn(str(self.users), notes)

    def test_each_backup_is_its_own_directory(self):
        first = backup.run(self.root / "backups")
        time.sleep(1.1)
        second = backup.run(self.root / "backups")
        self.assertNotEqual(first["path"], second["path"])

    def test_a_corrupt_source_is_reported_rather_than_silently_copied(self):
        broken = self.private / "jobs.sqlite3"
        broken.write_bytes(b"this is not a database")
        with self.assertRaises(sqlite3.DatabaseError):
            backup.copy_database(str(broken), str(self.root / "out.db"))


if __name__ == "__main__":
    unittest.main()
