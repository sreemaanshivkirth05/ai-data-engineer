"""Combined cleaning hardening: budget, expiry, reviewed rules and deadline."""
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app
from data_access.loaders import load_dataset
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline
from engineer_runtime.review_approvals import manifest_path, propose_contract_corrections
from engineer_runtime.cleaner_maintenance import maintenance
from agents.engineer_agents.cleaning_planner_agent import CleaningPlannerAgent


class BudgetTests(unittest.TestCase):
    def test_file_and_streamed_row_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "rows.csv"
            source.write_text("id,region\n001,North\n002,South\n003,West\n")
            with patch.dict(os.environ, {"CLEANER_MAX_ROWS": "2"}):
                with self.assertRaisesRegex(ValueError, "row, column or cell budget"):
                    run_cleaning_pipeline(str(source))
            with patch.dict(os.environ, {"CLEANER_MAX_FILE_BYTES": "10"}):
                with self.assertRaisesRegex(ValueError, "file-size limit"):
                    run_cleaning_pipeline(str(source))

    def test_budget_rejection_visible_and_previous_dataset_preserved(self):
        client = TestClient(app)
        files = {"dataset": ("sample.csv", b"id,region\n001,North\n002,South\n", "text/csv")}
        self.assertEqual(client.post("/clean", files=files).status_code, 200)
        before = client.get("/api/studio/overview").json()["dataset"]
        with patch.dict(os.environ, {"CLEANER_MAX_ROWS": "1"}):
            result = client.post("/clean", files=files)
        self.assertEqual(result.status_code, 422)
        self.assertIn("row, column or cell budget", result.text)
        state = client.get("/api/studio/overview").json()
        self.assertEqual(state["dataset"], before)
        self.assertEqual(state["latest_cleaning_run"]["status"], "failed")

    def test_offline_cleanup_only_known_old_temporary_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / (".pending_" + "a"*32 + ".csv")
            recent = root / (".pending_" + "b"*32 + ".csv")
            published = root / "cleaned_published.csv"
            for path in (old, recent, published):
                path.write_text("sample")
            past = time.time() - 100000
            os.utime(old, (past, past))
            os.utime(published, (past, past))
            self.assertEqual(maintenance(directory)["candidates"], 1)
            self.assertTrue(old.exists())
            self.assertEqual(maintenance(directory, apply=True)["deleted"], 1)
            self.assertTrue(published.exists())
            self.assertTrue(recent.exists())


class CorrectionTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        env = patch.dict(os.environ, {"PRIVATE_CLEANING_REVIEW_DIR": self.root.name,
                                      "ENVIRONMENT": "development"})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)

    def upload(self, enable=True):
        payload = b"id,status,order_date\n001,active,13/02/2026\n002,Closed,31/02/2026\n"
        result = self.client.post("/clean", files={
            "dataset": ("declared.csv", payload, "text/csv")
        }, data={"category_column": "status", "category_allowed": '["Active","Closed"]',
                 "category_mappings": '{"active":"Active"}', "date_column": "order_date",
                 "date_format": "DD/MM/YYYY",
                 "enable_reviewed_corrections": "true" if enable else "false"})
        self.assertEqual(result.status_code, 200, result.text[-1200:])
        return result

    def fields(self):
        html = self.client.get("/clean/review").text
        fields = {name: re.search(r'name="' + name + r'" value="([^"]+)"', html).group(1)
                  for name in ("run_id", "review_token", "rule_fingerprint")}
        return html, fields

    def test_two_reviewed_rules_apply_separately_and_preserve_invalid_dates(self):
        result = self.upload()
        self.assertIn("eligible correction(s)", result.text)
        run = self.client.get("/api/studio/overview").json()["latest_cleaning_run"]
        self.assertEqual(run["reviewable_steps"], 2)
        self.assertEqual(run["resource_usage"]["engine"], "bounded_pandas")
        html, fields = self.fields()
        self.assertIn("Apply declared mapping", html)
        self.assertIn("Normalize valid dates to ISO", html)
        self.assertIn("Expires", html)
        original_record = json.loads(Path(manifest_path(fields["run_id"])).read_text())
        original = Path(original_record["output_path"])
        self.assertIn(b"active,13/02/2026", original.read_bytes())
        # Changing the diagnostic mirror cannot change the authoritative rule.
        mirror = Path(manifest_path(fields["run_id"]))
        mirror.write_text("{}")
        response = self.client.post("/clean/review/apply", data={**fields, "confirm": "yes"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303, response.text)
        _, next_fields = self.fields()
        self.assertNotEqual(fields["review_token"], next_fields["review_token"])
        response = self.client.post("/clean/review/apply", data={**next_fields, "confirm": "yes"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303, response.text)
        latest = self.client.get("/api/studio/overview").json()["latest_cleaning_run"]
        self.assertEqual(latest["approved_steps"], 2)
        self.assertEqual(latest["approved_cells"], 2)
        self.assertFalse(latest["can_approve"])
        record = json.loads(mirror.read_text())
        output = load_dataset(record["output_path"]).dataframe
        self.assertEqual(output["id"].tolist(), ["001", "002"])
        self.assertEqual(output["status"].tolist(), ["Active", "Closed"])
        self.assertEqual(output["order_date"].tolist(), ["2026-02-13", "31/02/2026"])
        self.assertTrue(original.exists())

    def test_exact_decimal_and_placeholder_reviews_preserve_parquet_schema(self):
        from decimal import Decimal
        import pyarrow as pa
        import pyarrow.parquet as pq
        response = self.client.post("/clean", files={
            "dataset": ("fixed.csv", b'customer_id,price,region\n001,19.99,N/A\n002,12.50,North\n003,0.10,UNKNOWN\n', "text/csv")
        }, data={"decimal_column": "price", "decimal_precision": "10", "decimal_scale": "2",
                 "missing_column": "region", "missing_placeholders": '["N/A"]',
                 "enable_reviewed_corrections": "true"})
        self.assertEqual(response.status_code, 200, response.text[-1500:])
        summary = self.client.get("/api/studio/overview").json()["latest_cleaning_run"]
        self.assertEqual(summary["reviewable_steps"], 2)
        html, fields = self.fields()
        self.assertIn("Store exact fixed-point decimal", html)
        self.assertIn("Replace declared placeholders with null", html)
        self.assertIn("19.99 (fixed decimal)", html)
        for _ in range(2):
            _, fields = self.fields()
            reply = self.client.post("/clean/review/apply", data={**fields, "confirm": "yes"}, follow_redirects=False)
            self.assertEqual(reply.status_code, 303, reply.text)
        record = json.loads(Path(manifest_path(fields["run_id"])).read_text())
        path = record["output_path"]
        self.assertTrue(path.endswith(".parquet"))
        self.assertEqual(pq.read_schema(path).field("price").type, pa.decimal128(10, 2))
        frame = load_dataset(path).dataframe
        self.assertEqual(frame["price"].tolist(), [Decimal("19.99"), Decimal("12.50"), Decimal("0.10")])
        self.assertTrue(pd.isna(frame.loc[0, "region"]))
        self.assertEqual(frame.loc[2, "region"], "UNKNOWN")
        self.assertEqual(frame["customer_id"].tolist(), ["001","002","003"])
        status = self.client.get("/api/studio/overview").json()["latest_cleaning_run"]
        self.assertEqual(status["approved_cells"], 4)
        self.assertEqual(status["output_format"], "parquet")
        self.assertEqual(status["approved_steps"], 2)

    def test_inexact_decimal_cannot_be_offered_for_review(self):
        result = self.client.post("/clean", files={
            "dataset": ("invalid.csv", b"customer_id,price\n001,1.234\n002,1000.00\n", "text/csv")
        }, data={"decimal_column": "price", "decimal_precision": "5", "decimal_scale": "2",
                 "enable_reviewed_corrections": "true"})
        self.assertEqual(result.status_code, 200)
        run = self.client.get("/api/studio/overview").json()["latest_cleaning_run"]
        self.assertEqual(run["business_contracts"][0]["invalid_rows"], 2)
        self.assertFalse(run["can_approve"])

    def test_opt_in_required_and_production_gate(self):
        self.upload(False)
        self.assertFalse(self.client.get("/api/studio/overview").json()["latest_cleaning_run"]["can_approve"])
        self.upload()
        _, fields = self.fields()
        with patch.dict(os.environ, {"ENVIRONMENT": "production"}):
            # An anonymous approval in production is now turned away at the
            # door and sent to sign in, rather than reaching the route and
            # being refused there. Either way nothing is applied; asserting
            # the redirect itself keeps the test honest about which happens.
            reply = self.client.post("/clean/review/apply", data={**fields, "confirm": "yes"},
                                     follow_redirects=False)
            self.assertEqual(reply.status_code, 303)
            self.assertTrue(reply.headers["location"].startswith("/login"))
        self.assertFalse(
            self.client.get("/api/studio/overview").json()["latest_cleaning_run"]["changes_applied"])

    def test_expired_approval_is_rejected(self):
        self.upload()
        _, fields = self.fields()
        db = sqlite3.connect(str(Path(self.root.name) / "audit.sqlite3"))
        with db:
            record = json.loads(db.execute("SELECT record_json FROM review_state WHERE run_id=?", (fields["run_id"],)).fetchone()[0])
            record["created_at"] = "2000-01-01T00:00:00+00:00"
            db.execute("UPDATE review_state SET record_json=? WHERE run_id=?", (json.dumps(record), fields["run_id"]))
        db.close()
        result = self.client.post("/clean/review/apply", data={**fields, "confirm": "yes"})
        self.assertEqual(result.status_code, 409)
        self.assertIn("Review expired", result.text)


class DeadlineTests(unittest.TestCase):
    def test_slow_provider_falls_back_without_waiting_for_response(self):
        entered = threading.Event()
        release = threading.Event()
        def slow(*args, **kwargs):
            entered.set()
            release.wait(3)
            return "{}"
        with patch.dict(os.environ, {"MODEL_PROVIDER": "ollama", "CLEANER_AI_DEADLINE_SECONDS": "0.02"}):
            with patch("agents.engineer_agents.cleaning_planner_agent.get_client") as provider:
                provider.return_value.generate.side_effect = slow
                start = time.monotonic()
                try:
                    result = CleaningPlannerAgent(True).run({"columns": []})
                    self.assertTrue(entered.is_set())
                    self.assertLess(time.monotonic() - start, 1)
                    self.assertEqual(result["planner_status"]["mode"], "deterministic")
                finally:
                    release.set()
                    # Ensure the worker returns before subsequent mocked calls.
                    time.sleep(0.05)


class SyntheticBenchmarkTests(unittest.TestCase):
    def test_labeled_end_to_end_fixture(self):
        from engineer_runtime.cleaner_benchmark import benchmark
        result = benchmark(rows=100)
        print("CLEANER_BENCHMARK", json.dumps(result, sort_keys=True))
        self.assertEqual(result["incorrect_edits"], 0)
        self.assertEqual(result["protected_changes"], 0)
        self.assertEqual(result["missed_intended_edits"], 0)
        self.assertEqual(result["precision"], 1.0)
        self.assertEqual(result["recall"], 1.0)


if __name__ == "__main__":
    unittest.main()
