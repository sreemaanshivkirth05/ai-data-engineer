"""Release gate regression tests: rollback and streamed validation."""
import csv
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["MODEL_PROVIDER"] = "deterministic"
from fastapi.testclient import TestClient
from app import app
from engineer_runtime.streaming_validation import scan_delimited


class StreamingValidationTests(unittest.TestCase):
    def test_complete_quarantine_index(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.csv"
            report = Path(folder) / "report.csv"
            source.write_text("id,line,amount\n001,1,10\n001,2,20\n001,1,30\n002,1,-1\n,2,wrong\n")
            before = source.read_bytes()
            result = scan_delimited(source, report, keys_json='["id","line"]',
                                    range_column="amount", minimum="0", maximum="20")
            self.assertEqual(result["rows"], 5)
            self.assertEqual(result["duplicate_key_rows"], 2)
            self.assertEqual(result["duplicate_groups"], 1)
            self.assertEqual(result["missing_key_rows"], 1)
            self.assertEqual(result["range_violations"], 3)
            self.assertEqual(result["quarantine_rows"], 4)
            self.assertEqual(source.read_bytes(), before)
            with report.open(newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(rows, [["data_row","reason"], ["1","duplicate_key"],
                ["3","above_maximum"], ["3","duplicate_key"], ["4","below_minimum"],
                ["5","missing_key"], ["5","range_unparseable"]])

    def test_stream_budget_and_malformed_records(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.csv"
            report = Path(folder) / "report.csv"
            source.write_text("a,b\n1,2\n3,4\n")
            with patch.dict(os.environ, {"CLEANER_STREAM_MAX_ROWS": "1"}):
                with self.assertRaisesRegex(ValueError, "budget"):
                    scan_delimited(source, report)
            self.assertFalse(report.exists())
            source.write_text("a,b\n1\n")
            with self.assertRaisesRegex(ValueError, "field count"):
                scan_delimited(source, report)
            self.assertFalse(report.exists())

    def test_blank_record_is_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.csv"
            report = Path(folder) / "report.csv"
            source.write_text("id,amount\n001,10\n\n002,20\n")
            with self.assertRaisesRegex(ValueError, "Blank record"):
                scan_delimited(source, report)
            self.assertFalse(report.exists())

    def test_session_scoped_report_and_dashboard(self):
        client = TestClient(app)
        before = client.get("/api/studio/overview").json()["dataset"]
        result = client.post("/clean/large", files={
            "dataset": ("large.csv", b"id,amount\n001,10\n001,50\n", "text/csv")
        }, data={"business_keys": '["id"]', "range_column": "amount", "range_max": "20"})
        self.assertEqual(result.status_code, 200, result.text[-1000:])
        self.assertIn("Last successful scan", result.text)
        overview = client.get("/api/studio/overview").json()
        self.assertEqual(overview["dataset"], before)
        self.assertEqual(overview["latest_stream_scan"]["quarantine_rows"], 2)
        report = client.get("/clean/large/report")
        self.assertEqual(report.status_code, 200)
        self.assertIn("duplicate_key", report.text)
        self.assertNotIn("001", report.text)
        self.assertEqual(TestClient(app).get("/clean/large/report").status_code, 404)


class RollbackReleaseTests(unittest.TestCase):
    def test_rollback_restores_original_and_blocks_replay(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "PRIVATE_CLEANING_REVIEW_DIR": folder, "ENVIRONMENT": "development"
        }):
            client = TestClient(app)
            reply = client.post("/clean", files={
                "dataset": ("rollback.csv", b"id,region\n001, North \n002,South\n", "text/csv")
            })
            self.assertEqual(reply.status_code, 200)
            initial = client.get("/download-cleaned-dataset").content
            html = client.get("/clean/review").text
            fields = {n: re.search(r'name="' + n + r'" value="([^"]+)"', html).group(1)
                      for n in ("run_id", "review_token", "rule_fingerprint")}
            response = client.post("/clean/review/apply", data={**fields, "confirm": "yes"}, follow_redirects=False)
            self.assertEqual(response.status_code, 303, response.text)
            self.assertNotEqual(client.get("/download-cleaned-dataset").content, initial)
            self.assertTrue(client.get("/api/studio/overview").json()["latest_cleaning_run"]["can_rollback"])
            html = client.get("/clean/review").text
            token = re.search(r'name="review_token" value="([^"]+)"', html).group(1)
            form = {"run_id": fields["run_id"], "review_token": token, "confirm": "yes"}
            self.assertEqual(TestClient(app).post("/clean/review/rollback", data=form).status_code, 409)
            restore = client.post("/clean/review/rollback", data=form, follow_redirects=False)
            self.assertEqual(restore.status_code, 303, restore.text)
            self.assertEqual(client.get("/download-cleaned-dataset").content, initial)
            summary = client.get("/api/studio/overview").json()["latest_cleaning_run"]
            self.assertTrue(summary["rolled_back"])
            self.assertFalse(summary["can_rollback"])
            self.assertFalse(summary["can_approve"])
            self.assertEqual(summary["approved_cells"], 0)
            self.assertIn("rollback", client.get("/clean/review").text)
            self.assertEqual(client.post("/clean/review/rollback", data=form).status_code, 409)


class RetentionTests(unittest.TestCase):
    def test_only_old_unreferenced_hash_verified_registered_data_removed(self):
        import hashlib
        import json
        import sqlite3
        import time
        from engineer_runtime.cleaner_retention import retain_inactive
        with tempfile.TemporaryDirectory() as folder:
            previous = os.getcwd()
            try:
                os.chdir(folder)
                Path("datasets").mkdir()
                Path("outputs/cleaner/cleaned_files").mkdir(parents=True)
                Path("sessions").mkdir()
                Path("reviews").mkdir()
                with patch.dict(os.environ, {"PRIVATE_SESSION_DIR": "sessions", "PRIVATE_CLEANING_REVIEW_DIR": "reviews"}):
                    conn = sqlite3.connect("reviews/audit.sqlite3")
                    conn.execute("CREATE TABLE review_state (run_id TEXT PRIMARY KEY, record_json TEXT)")
                    past = time.time() - 40 * 86400
                    for name in ("inactive", "active", "tampered"):
                        file = Path("datasets") / (name + ".csv")
                        file.write_text("a\n1\n")
                        os.utime(file, (past, past))
                        digest = hashlib.sha256(file.read_bytes()).hexdigest()
                        if name == "tampered":
                            digest = "wrong"
                        record = {"created_at": "2000-01-01T00:00:00+00:00", "source_path": str(file),
                                  "retention_files": {str(file): digest}, "steps": [], "token_hash": "test"}
                        conn.execute("INSERT INTO review_state VALUES (?,?)", (name, json.dumps(record)))
                    conn.commit()
                    conn.close()
                    Path("sessions/current.json").write_text(json.dumps({"shared_dataset": {"path": "datasets/active.csv"}}))
                    result = retain_inactive()
                    self.assertEqual(result["eligible_files"], 1)
                    self.assertTrue(Path("datasets/inactive.csv").exists())
                    result = retain_inactive(apply=True)
                    self.assertEqual(result["deleted_files"], 1)
                    self.assertFalse(Path("datasets/inactive.csv").exists())
                    self.assertTrue(Path("datasets/active.csv").exists())
                    self.assertTrue(Path("datasets/tampered.csv").exists())
                    conn = sqlite3.connect("reviews/audit.sqlite3")
                    self.assertEqual(conn.execute("SELECT files_removed FROM retention_events").fetchone()[0], 1)
                    conn.close()
            finally:
                os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
