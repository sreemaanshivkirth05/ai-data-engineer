"""Regression checks for truthful cleaning results and semantic inference."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ["MODEL_PROVIDER"] = "deterministic"

import pandas as pd
from fastapi.testclient import TestClient

from app import app
from agents.engineer_agents.dataset_profiler import DatasetProfilerAgent
from engineer_runtime.column_semantics import classify_column
from engineer_runtime.cleaning_policy import is_identifier, assess_step
from engineer_runtime.data_quality import diagnose_column
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline


class ColumnClassificationTests(unittest.TestCase):
    def test_whole_tokens_do_not_misclassify_similar_names(self):
        dataset = pd.DataFrame({
            "country": ["US", "CA"],
            "account_balance": [19.99, 20.50],
            "update": ["open", "closed"],
            "candidate": ["A", "B"],
            "page_views": [100, 200],
            "usage": [10, 20],
            "age": [23, 42],
            "country_code": ["US", "CA"],
            "order_date": ["2026-01-02", "2026-01-03"],
        })
        profiles = DatasetProfilerAgent(df=dataset).run()["profile"]["columns"]
        roles = {item["name"]: item["semantic_type"] for item in profiles}
        self.assertEqual(roles["country"], "categorical")
        self.assertEqual(roles["account_balance"], "metric")
        self.assertEqual(roles["update"], "categorical")
        self.assertEqual(roles["candidate"], "categorical")
        self.assertEqual(roles["page_views"], "metric")
        self.assertEqual(roles["usage"], "numeric")
        self.assertEqual(roles["age"], "metric")
        self.assertEqual(roles["country_code"], "categorical")
        self.assertEqual(roles["order_date"], "datetime")
        for item in profiles:
            self.assertIn("semantic_evidence", item)
            self.assertIn("semantic_confidence", item)

    def test_ambiguous_dates_stay_candidates(self):
        series = pd.Series(["01/02/2026", "04/05/2026"])
        self.assertEqual(classify_column("update_date", series)["semantic_type"], "datetime_candidate")
        diagnosed = diagnose_column("update_date", series)
        self.assertEqual(diagnosed["issues"][0]["type"], "ambiguous_date")
        self.assertEqual(classify_column("update", series)["semantic_type"], "categorical")

    def test_protected_names_and_sensitive_sample_redaction(self):
        dataset = pd.DataFrame({
            "name": ["Alice", "Bob"],
            "address": ["A street", "B street"],
            "dob": ["2000-01-01", "2000-01-02"],
            "accountNumber": ["0012", "0013"],
            "account_balance": [19.99, 20.50],
            "country_code": ["US", "CA"],
            "notes": ["alice@example.com", "bob@example.org"],
        })
        profiles = DatasetProfilerAgent(df=dataset).run()["profile"]["columns"]
        data = {col["name"]: col for col in profiles}
        for protected in ("name", "address", "dob", "accountNumber", "notes"):
            self.assertTrue(data[protected]["protected"], protected)
            self.assertEqual(data[protected]["sample_values"], [])
        for unprotected in ("account_balance", "country_code"):
            self.assertFalse(data[unprotected]["protected"], unprotected)
            self.assertFalse(is_identifier(unprotected))
        allowed, _ = assess_step(dataset, {
            "action": "cast_type", "column": "name", "parameters": {"target_type": "number"}
        })
        self.assertFalse(allowed)

    def test_parseable_category_codes_are_not_automatically_cast(self):
        frame = pd.DataFrame({"country_code": ["1", "2"], "status": ["1", "2"]})
        for column in frame.columns:
            allowed, reason = assess_step(frame, {
                "action": "cast_type", "column": column,
                "parameters": {"target_type": "number"}
            })
            self.assertFalse(allowed, column)
            self.assertIn("Categorical", reason)

    def test_decimal_prices_still_wait_for_exact_decimal_contract(self):
        frame = pd.DataFrame({"price": ["19.99", "12.50"]})
        allowed, _ = assess_step(frame, {
            "action": "cast_type", "column": "price",
            "parameters": {"target_type": "number"}
        })
        self.assertFalse(allowed)

    def test_date_range_not_guessed_for_ambiguous_dates(self):
        df = pd.DataFrame({"event_date": ["01/02/2026", "02/03/2026"]})
        profile = DatasetProfilerAgent(df=df).run()["profile"]
        self.assertIsNone(profile["date_range_start"])
        self.assertEqual(profile["columns"][0]["semantic_type"], "datetime_candidate")

    def test_date_like_name_with_text_is_not_classified_datetime(self):
        df = pd.DataFrame({"update": ["draft", "published"], "candidate": ["A", "B"]})
        profile = DatasetProfilerAgent(df=df).run()["profile"]
        self.assertFalse(any(c["semantic_type"] == "datetime" for c in profile["columns"]))


class HonestResultsTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_zero_mutation_run_reports_no_change_and_no_quality_rating(self):
        payload = b"customer_id,country,order_date\n001,US,01/02/2026\n002,CA,03/04/2026\n"
        response = self.client.post(
            "/clean", files={"dataset": ("review.csv", payload, "text/csv")},
            data={"business_requirements": "Do not guess date formats"}
        )
        self.assertEqual(response.status_code, 200)
        html = response.text
        self.assertIn("Validated output", html)
        self.assertIn("no changes applied", html)
        self.assertIn("Business quality not rated", html)
        self.assertIn("Business quality: unassessed", html)
        self.assertIn("Source quality findings", html)
        self.assertIn("ambiguous date", html)
        self.assertNotIn("Cleaned dataset ready", html)
        self.assertNotIn("Cleaning quality: High", html)
        self.assertIn("require review", html)

    def test_summary_contract_distinguishes_integrity_and_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.csv"
            path.write_text(
                "customer_id,amount,region\n001,10,North\n002,20,north\n",
                encoding="utf-8"
            )
            result = run_cleaning_pipeline(str(path))
            self.assertTrue(result["cleaning_validation"]["passed"])
            self.assertEqual(result["cleaning_summary"]["quality_rating"], None)
            self.assertFalse(result["cleaning_summary"]["quality_assessed"])
            self.assertGreater(result["cleaning_summary"]["review_required_steps"], 0)
            self.assertFalse(result["cleaning_summary"]["review_executable"])
            self.assertIn(result["execution_outcome"], {
                "no_changes_pending_review", "changes_applied_pending_review"
            })


if __name__ == "__main__":
    unittest.main()
