"""Regression coverage for large-file correction preview and release."""
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["MODEL_PROVIDER"] = "deterministic"
from fastapi.testclient import TestClient
import pyarrow.parquet as pq
from app import app
from engineer_runtime import cleaner_jobs as jobs
from engineer_runtime.streaming_corrections import preview_corrections, digest_file


class StreamingCorrectionsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ, {"PRIVATE_CLEANER_JOB_DIR": folder.name})
        env.start()
        self.addCleanup(env.stop)

    def source(self):
        return b"id,region,amount\n001,,19.99\n001,,19.99\n002,North,10\n002,North,20\n002,North,10\n,West,30\n,West,30\n003, ,40\n"

    def test_blank_record_cannot_be_removed_by_preview(self):
        source = self.root / "blank.csv"
        source.write_bytes(b"id,region\n001,North\n\n002,South\n")
        report = self.root / "changes.csv"
        output = self.root / "candidate.parquet"
        with self.assertRaisesRegex(ValueError, "Blank record"):
            preview_corrections(source, report, output, keys_json='["id"]',
                                remove_duplicates=True, source_hash=digest_file(source))
        self.assertFalse(report.exists())
        self.assertFalse(output.exists())

    def test_exact_duplicates_only_and_literal_fill(self):
        src = self.root / "input.csv"
        src.write_bytes(self.source())
        out, log = self.root / "candidate.parquet", self.root / "changes.csv"
        result = preview_corrections(src, log, out, keys_json='["id"]',
            remove_duplicates=True, fill_column="region", fill_value="Unknown",
            source_hash=digest_file(src))
        self.assertEqual(result["rows"], 8)
        self.assertEqual(result["output_rows"], 7)
        self.assertEqual(result["duplicate_rows_removed"], 1)
        self.assertEqual(result["conflicting_key_groups"], 1)
        self.assertEqual(result["filled_cells"], 1)
        self.assertFalse(result["approved"])
        self.assertFalse(result["changes_applied"])
        rows = pq.read_table(out).to_pylist()
        self.assertEqual(rows[0], {"id":"001","region":"Unknown","amount":"19.99"})
        self.assertEqual([r["amount"] for r in rows if r["id"]=="002"], ["10","20","10"])
        self.assertEqual(sum(r["id"]=="" for r in rows), 2)
        self.assertEqual(rows[-1]["region"], " ")
        self.assertEqual(src.read_bytes(), self.source())
        self.assertIn("2,identical_complete_key_duplicate,", log.read_text())
        self.assertNotIn("001", log.read_text())

    def test_protected_and_unsafe_fill_rejected(self):
        src = self.root / "input.csv"
        src.write_bytes(self.source())
        for col, val in [("id","unknown"),("region","=1+1"),("region","person@example.org")]:
            with self.subTest(col=col,val=val), self.assertRaises(ValueError):
                preview_corrections(src, self.root/"log.csv", self.root/"out.parquet",
                    keys_json='["id"]', fill_column=col, fill_value=val, source_hash=digest_file(src))
        self.assertFalse((self.root/"out.parquet").exists())

    def submit(self, client):
        response = client.post("/clean/jobs/correction", files={
            "dataset": ("fixture.csv", self.source(), "text/csv")
        }, data={"business_keys": '["id"]', "remove_duplicates": "true",
                 "fill_column": "region", "fill_value": "Unknown", "confirm":"yes"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303, response.text)
        job = client.get("/api/clean/jobs").json()["jobs"][0]
        self.assertEqual(job["state"], "queued")
        self.assertTrue(jobs.run_once())
        result = client.get("/api/clean/jobs").json()["jobs"][0]
        self.assertEqual(result["state"], "succeeded", result)
        return result

    def approval(self, client, job):
        page = client.get("/clean/jobs")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Approve and release Parquet", page.text)
        token = re.search(r'name="review_token" value="([^"]+)"', page.text).group(1)
        return {"review_token": token, "output_hash": job["result"]["output_sha256"], "confirm":"yes"}

    def test_release_requires_approval_and_owner(self):
        client = TestClient(app)
        job = self.submit(client)
        base = "/clean/jobs/" + job["id"]
        self.assertEqual(client.get(base+"/output").status_code, 404)
        fields = self.approval(client, job)
        outsider = TestClient(app)
        self.assertNotEqual(outsider.post(base+"/approve", data=fields).status_code, 303)
        self.assertEqual(client.post(base+"/approve", data={**fields,"output_hash":"wrong"}).status_code, 409)
        self.assertEqual(client.post(base+"/approve", data=fields, follow_redirects=False).status_code, 303)
        response = client.get(base+"/output")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(outsider.get(base+"/output").status_code, 404)
        self.assertEqual(client.post(base+"/approve", data=fields).status_code, 409)
        status = client.get("/api/studio/overview").json()
        self.assertTrue(status["latest_cleaner_job"]["result"]["approved"])
        self.assertIsNone(status["dataset"])

    def test_changed_change_log_is_not_downloadable(self):
        client = TestClient(app)
        job = self.submit(client)
        url = "/clean/jobs/" + job["id"] + "/report"
        self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(TestClient(app).get(url).status_code, 404)
        with jobs.db() as conn:
            path = Path(conn.execute("SELECT report FROM jobs WHERE id=?", (job["id"],)).fetchone()[0])
        path.write_bytes(b"row,reason\n999,fabricated\n")
        response = client.get(url)
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("fabricated", response.text)

    def test_tampered_candidate_cannot_be_released(self):
        client = TestClient(app)
        job = self.submit(client)
        fields = self.approval(client, job)
        with jobs.db() as conn:
            row = conn.execute("SELECT report FROM jobs WHERE id=?", (job["id"],)).fetchone()
        output = Path(row["report"]).with_suffix(".parquet")
        output.write_bytes(b"tampered")
        base = "/clean/jobs/" + job["id"]
        self.assertEqual(client.post(base+"/approve", data=fields).status_code, 409)
        self.assertEqual(client.get(base+"/output").status_code, 404)


if __name__ == "__main__":
    unittest.main()
