"""Persistent validation jobs: worker lifecycle, recovery and ownership."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["MODEL_PROVIDER"] = "deterministic"
from fastapi.testclient import TestClient
from app import app
from engineer_runtime import cleaner_jobs as jobs


class CleanerJobTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"PRIVATE_CLEANER_JOB_DIR": temp.name})
        env.start()
        self.addCleanup(env.stop)

    def submit(self, client):
        response = client.post("/clean/jobs", files={
            "dataset": ("jobs.csv", b"id,amount\n001,10\n001,30\n002,-1\n", "text/csv")
        }, data={"business_keys": '["id"]', "range_column": "amount",
                 "range_min": "0", "range_max": "20"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303, response.text)
        return client.get("/api/clean/jobs").json()["jobs"][0]["id"]

    def test_queue_worker_and_session_owned_report(self):
        client = TestClient(app)
        ident = self.submit(client)
        initial = client.get("/api/clean/jobs").json()["jobs"][0]
        self.assertEqual(initial["state"], "queued")
        self.assertIn("Cleaner jobs", client.get("/clean/jobs").text)
        self.assertTrue(jobs.run_once())
        final = client.get("/api/clean/jobs").json()["jobs"][0]
        self.assertEqual(final["state"], "succeeded")
        self.assertEqual(final["rows_processed"], 3)
        self.assertEqual(final["result"]["quarantine_rows"], 3)
        response = client.get(f"/clean/jobs/{ident}/report")
        self.assertEqual(response.status_code, 200)
        self.assertIn("duplicate_key", response.text)
        self.assertNotIn("001", response.text)
        outsider = TestClient(app)
        self.assertEqual(outsider.get("/api/clean/jobs").json()["jobs"], [])
        self.assertEqual(outsider.get(f"/clean/jobs/{ident}/report").status_code, 404)
        self.assertEqual(outsider.post(f"/clean/jobs/{ident}/cancel", data={"confirm":"yes"}).status_code, 404)
        self.assertIsNone(client.get("/api/studio/overview").json()["dataset"])

    def test_validation_report_integrity_and_legacy_rejection(self):
        client = TestClient(app)
        ident = self.submit(client)
        jobs.run_once()
        url = f"/clean/jobs/{ident}/report"
        self.assertEqual(client.get(url).status_code, 200)
        with jobs.db() as conn:
            row = conn.execute("SELECT report,result FROM jobs WHERE id=?", (ident,)).fetchone()
        path = Path(row["report"])
        original = path.read_bytes()
        path.write_bytes(b"row,reason\n999,fabricated\n")
        self.assertEqual(client.get(url).status_code, 404)
        path.write_bytes(original)
        self.assertEqual(client.get(url).status_code, 200)
        import json
        result = json.loads(row["result"])
        result.pop("report_sha256", None)
        with jobs.db() as conn:
            conn.execute("UPDATE jobs SET result=? WHERE id=?", (json.dumps(result), ident))
        self.assertEqual(client.get(url).status_code, 404)

    def test_changed_queued_source_is_rejected(self):
        client = TestClient(app)
        ident = self.submit(client)
        with jobs.db() as conn:
            source = Path(conn.execute("SELECT source FROM jobs WHERE id=?", (ident,)).fetchone()[0])
        source.write_bytes(b"id,amount\n999,1\n")
        jobs.run_once()
        job = client.get("/api/clean/jobs").json()["jobs"][0]
        self.assertEqual(job["state"], "failed")
        self.assertIn("Source verification failed", client.get("/clean/jobs").text)
        self.assertEqual(client.get(f"/clean/jobs/{ident}/report").status_code, 404)

    def test_source_changed_during_scan_is_not_published(self):
        client = TestClient(app)
        ident = self.submit(client)
        original_scan = jobs.scan_delimited
        def changed_scan(source, report, **options):
            result = original_scan(source, report, **options)
            Path(source).write_bytes(b"id,amount\n999,1\n")
            return result
        with patch.object(jobs, "scan_delimited", side_effect=changed_scan):
            jobs.run_once()
        job = client.get("/api/clean/jobs").json()["jobs"][0]
        self.assertEqual(job["state"], "failed")
        self.assertIn("Source verification failed", client.get("/clean/jobs").text)
        self.assertEqual(client.get(f"/clean/jobs/{ident}/report").status_code, 404)
        self.assertEqual(list(jobs.root().glob(ident + "_*.csv")), [])

    def test_cancel_queued_and_running(self):
        client = TestClient(app)
        ident = self.submit(client)
        response = client.post(f"/clean/jobs/{ident}/cancel", data={"confirm":"yes"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertFalse(jobs.run_once())
        self.assertEqual(client.get("/api/clean/jobs").json()["jobs"][0]["state"], "cancelled")
        ident = self.submit(client)
        claimed = jobs.claim()
        client.post(f"/clean/jobs/{ident}/cancel", data={"confirm":"yes"})
        with self.assertRaises(jobs.Cancelled):
            jobs.checkpoint(claimed, "scanning", 1)
        jobs.finish(claimed, "cancelled")
        self.assertEqual(client.get("/api/clean/jobs").json()["jobs"][0]["state"], "cancelled")

    def test_reclaim_expired_worker_lease(self):
        client = TestClient(app)
        ident = self.submit(client)
        old = jobs.claim()
        with jobs.db() as connection:
            connection.execute("UPDATE jobs SET deadline=? WHERE id=?", (time.time()-1, ident))
        new = jobs.claim()
        self.assertEqual(new["id"], ident)
        self.assertEqual(new["attempt"], 2)
        self.assertNotEqual(old["lease"], new["lease"])
        self.assertFalse(jobs.finish(old, "succeeded", result={"rows": 999}))
        with self.assertRaises(jobs.LeaseLost):
            jobs.checkpoint(old, "scanning", 1)
        jobs.finish(new, "failed", error="test")
        self.assertEqual(client.get("/api/clean/jobs").json()["jobs"][0]["state"], "failed")


if __name__ == "__main__":
    unittest.main()
