"""Phase 2E.1 regression coverage: strict date-only source contracts."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ["MODEL_PROVIDER"] = "deterministic"

import pandas as pd
from fastapi.testclient import TestClient

from app import app
from engineer_runtime.date_contracts import DATE_CONTRACT_VERSION, evaluate_date_contract
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline
from data_access.loaders import load_dataset


class ExplicitDateContractsTests(unittest.TestCase):
    def test_day_first_is_checked_without_guessing_or_mutating_data(self):
        source = pd.DataFrame({
            "order_date": ["01/02/2026", "13/02/2026", "31/02/2026", None],
            "amount": [10, 20, 30, 40],
        })
        initial = source.copy(deep=True)
        result = evaluate_date_contract(source, "order_date", "DD/MM/YYYY")
        self.assertEqual(result["rule_id"], DATE_CONTRACT_VERSION)
        self.assertEqual(result["checked_rows"], 3)
        self.assertEqual(result["valid_rows"], 2)
        self.assertEqual(result["invalid_rows"], 1)
        self.assertEqual(result["missing_rows"], 1)
        self.assertEqual(result["example_invalid_rows"], [3])
        self.assertEqual(result["status"], "violations")
        self.assertFalse(result["changes_applied"])
        pd.testing.assert_frame_equal(source, initial)

    def test_ambiguous_strings_only_gain_meaning_from_explicit_format(self):
        frame = pd.DataFrame({"date": ["01/02/2026", "13/02/2026"]})
        day_first = evaluate_date_contract(frame, "date", "DD/MM/YYYY")
        month_first = evaluate_date_contract(frame, "date", "MM/DD/YYYY")
        self.assertEqual(day_first["status"], "valid")
        self.assertEqual(month_first["status"], "violations")
        self.assertEqual(month_first["invalid_rows"], 1)

    def test_calendar_leap_year_and_exact_padding(self):
        frame = pd.DataFrame({"date": [
            "2024-02-29", "2026-02-29", "2026-02-01", "2026-2-1"
        ]})
        result = evaluate_date_contract(frame, "date", "YYYY-MM-DD")
        self.assertEqual(result["valid_rows"], 2)
        self.assertEqual(result["invalid_rows"], 2)
        self.assertEqual(result["example_invalid_rows"], [2, 4])

    def test_no_contract_or_empty_contract(self):
        frame = pd.DataFrame({"date": ["2026-01-01"]})
        self.assertIsNone(evaluate_date_contract(frame))
        for args in [("date", ""), ("", "YYYY-MM-DD")]:
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "both a column"):
                evaluate_date_contract(frame, *args)

    def test_invalid_column_and_unlisted_format_are_rejected(self):
        frame = pd.DataFrame({"date": ["2026-01-01"]})
        with self.assertRaisesRegex(ValueError, "not found"):
            evaluate_date_contract(frame, "not_a_column", "YYYY-MM-DD")
        with self.assertRaisesRegex(ValueError, "Unsupported date format"):
            evaluate_date_contract(frame, "date", "%Y-%m-%d")

    def test_all_missing_values_do_not_pass_contract(self):
        frame = pd.DataFrame({"date": [None, None]})
        result = evaluate_date_contract(frame, "date", "YYYY-MM-DD")
        self.assertEqual(result["status"], "no_values")
        self.assertEqual(result["missing_rows"], 2)

    def test_typed_date_cannot_certify_original_text_format(self):
        frame = pd.DataFrame({"date": pd.to_datetime(["2026-01-01"])})
        result = evaluate_date_contract(frame, "date", "DD/MM/YYYY")
        self.assertEqual(result["status"], "violations")
        self.assertEqual(result["valid_rows"], 0)

    def test_pipeline_keeps_original_date_strings_with_violations(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "date_contract.csv"
            path.write_text(
                "customer_id,order_date\n001,01/02/2026\n002,31/02/2026\n",
                encoding="utf-8"
            )
            result = run_cleaning_pipeline(
                str(path), date_column="order_date", date_format="DD/MM/YYYY"
            )
            self.assertTrue(result["cleaning_validation"]["passed"])
            self.assertEqual(result["date_contract"]["invalid_rows"], 1)
            self.assertFalse(result["date_contract"]["changes_applied"])
            restored = load_dataset(result["cleaned_file_path"]).dataframe
            self.assertEqual(restored.loc[1, "order_date"], "31/02/2026")


class DateContractFrontendTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_form_has_explicit_date_controls(self):
        response = self.client.get("/clean")
        self.assertEqual(response.status_code, 200)
        self.assertIn('name="date_column"', response.text)
        self.assertIn('name="date_format"', response.text)
        self.assertIn("DD/MM/YYYY", response.text)
        self.assertIn("without changing them", response.text)

    def test_violations_appear_in_html_and_api_without_raw_values(self):
        csv = b"customer_id,order_date\n001,01/02/2026\n002,31/02/2026\n"
        response = self.client.post(
            "/clean",
            files={"dataset": ("date_check.csv", csv, "text/csv")},
            data={"date_column": "order_date", "date_format": "DD/MM/YYYY",
                  "business_requirements": ""},
        )
        self.assertEqual(response.status_code, 200, response.text[-850:])
        self.assertIn("Date contract violations detected", response.text)
        self.assertIn("1", response.text)
        state = self.client.get("/api/studio/overview").json()["latest_cleaning_run"]
        contract = state["date_contract"]
        self.assertEqual(contract["format"], "DD/MM/YYYY")
        self.assertEqual(contract["status"], "violations")
        self.assertEqual(contract["invalid_rows"], 1)
        self.assertEqual(contract["example_invalid_rows"], [2])
        self.assertFalse(contract["changes_applied"])
        self.assertFalse(state["quality_assessed"])
        self.assertNotIn("31/02/2026", str(state))

    def test_incomplete_contract_rejected_and_not_published(self):
        response = self.client.post(
            "/clean",
            files={"dataset": ("date_check.csv", b"customer_id,order_date\n001,01/02/2026\n", "text/csv")},
            data={"date_column": "order_date", "date_format": ""},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("both a column", response.text)
        state = self.client.get("/api/studio/overview").json()["latest_cleaning_run"]
        self.assertEqual(state["status"], "failed")
        self.assertIsNone(state["date_contract"])


if __name__ == "__main__":
    unittest.main()
