"""Release checks for job retention, provider diagnostics and streaming accuracy."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from engineer_runtime import cleaner_jobs as jobs
from engineer_runtime.job_retention import retain_jobs
from engineer_runtime.cleaner_provider_smoke import smoke
from engineer_runtime.streaming_benchmark import benchmark


class JobRetentionTests(unittest.TestCase):
    def test_expired_artifacts_and_orphans_only(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"PRIVATE_CLEANER_JOB_DIR": folder}):
            root = Path(folder)
            expired = root / ("a"*32 + "_old.csv")
            active = root / ("b"*32 + "_active.csv")
            orphan = root / ("c"*32 + "_orphan.csv")
            unrelated = root / "notes.txt"
            for path in (expired, active, orphan, unrelated):
                path.write_text("id,region\n001,North\n", encoding="utf-8")
            first = jobs.enqueue("owner", expired, {})
            self.assertTrue(jobs.run_once())
            second = jobs.enqueue("owner", active, {})
            report = Path(jobs.report_path("owner", first))
            now = time.time()
            past = now - 40*86400
            with jobs.db() as conn:
                conn.execute("UPDATE jobs SET updated=? WHERE id=?", (past, first))
            for path in (expired, active, orphan, unrelated, report):
                os.utime(path, (past,past))
            dry = retain_jobs(now=now)
            self.assertEqual(dry["eligible_files"], 3)
            self.assertTrue(report.exists())
            self.assertEqual(retain_jobs(apply=True, now=now)["deleted_files"], 3)
            self.assertTrue(active.exists())
            self.assertTrue(unrelated.exists())
            self.assertIsNone(jobs.report_path("owner", first))
            self.assertTrue(jobs.status("owner", first)["artifacts_retired"])
            self.assertEqual(jobs.status("owner", second)["state"], "queued")

    def test_storage_admission_limit(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "PRIVATE_CLEANER_JOB_DIR": folder, "CLEANER_JOB_STORAGE_BYTES": "1"
        }):
            source = Path(folder)/"fixture.csv"
            source.write_text("id\n1\n")
            with self.assertRaisesRegex(ValueError, "storage admission"):
                jobs.enqueue("owner", source, {})


class ProviderDiagnosticTests(unittest.TestCase):
    def test_success_and_timeout_smoke(self):
        import json
        valid = json.dumps({"issues": [], "cleaning_steps": [], "validation_checks": []})
        with patch.dict(os.environ, {"MODEL_PROVIDER": "ollama"}):
            with patch("agents.engineer_agents.cleaning_planner_agent.OllamaClient") as provider:
                provider.return_value.generate.return_value = valid
                result = smoke(3)
                self.assertTrue(result["passed"])
                self.assertEqual(result["cases_run"], 3)
                self.assertEqual(result["diagnostic"], "validated_response")
                provider.return_value.generate.side_effect = TimeoutError("sensitive detail")
                result = smoke(3)
                self.assertFalse(result["passed"])
                self.assertEqual(result["cases_run"], 1)
                self.assertEqual(result["diagnostic"], "timeout")
                self.assertNotIn("sensitive detail", str(result))

    def test_huggingface_mock_response_and_rate_limit(self):
        import json
        import requests
        with patch.dict(os.environ, {"MODEL_PROVIDER": "huggingface"}):
            with patch("agents.engineer_agents.cleaning_planner_agent.HuggingFaceClient") as provider:
                provider.return_value.generate.return_value = json.dumps({"issues":[],"cleaning_steps":[],"validation_checks":[]})
                self.assertTrue(smoke()["passed"])
                response = requests.Response()
                response.status_code = 429
                provider.return_value.generate.side_effect = requests.HTTPError("private", response=response)
                result = smoke()
                self.assertEqual(result["diagnostic"], "rate_limit")
                self.assertFalse(result["passed"])


class StreamingBenchmarkTests(unittest.TestCase):
    def test_adversarial_fixture(self):
        import json
        result = benchmark(5000)
        print("STREAMING_BENCHMARK", json.dumps(result, sort_keys=True))
        self.assertEqual(result["input_rows"],11250)
        self.assertEqual(result["correct_actions"],3750)
        self.assertEqual(result["incorrect_actions"],0)
        self.assertEqual(result["missed_actions"],0)
        self.assertEqual(result["mismatched_output_cells"],0)
        self.assertEqual(result["mismatched_output_keys"],0)
        self.assertTrue(result["source_preserved"])


if __name__ == "__main__":
    unittest.main()
