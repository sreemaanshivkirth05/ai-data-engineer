"""Business rules must validate exact source values without making edits."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["MODEL_PROVIDER"] = "deterministic"

import pandas as pd
from fastapi.testclient import TestClient

from app import app
from data_access.loaders import load_dataset
from engineer_runtime.business_contracts import (
    evaluate_business_contracts, evaluate_category, evaluate_decimal, evaluate_missing,
)
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline


class BusinessContractTests(unittest.TestCase):
    def test_exact_decimal_precision_scale_and_no_rounding(self):
        frame = pd.DataFrame({"price": ["19.99", "1000.00", "1.234", "-12.50",
                                         "NaN", None, "0.01", 10.5, 19.99]})
        original = frame.copy(deep=True)
        check = evaluate_decimal(frame, "price", "5", "2")
        self.assertEqual(check["valid_rows"], 4)
        # Row 9 is the float 19.99, whose binary expansion carries 50
        # fractional digits. It is not provably DECIMAL(5,2) and not provably
        # in breach either, so it is counted once as unverifiable and left out
        # of both the conforming and the violating totals. Rows 2, 3 and 5
        # ("1000.00" exceeding precision, "1.234" exceeding scale and the
        # unparseable "NaN") remain genuine violations.
        self.assertEqual(check["invalid_rows"], 3)
        self.assertEqual(check["missing_rows"], 1)
        self.assertEqual(check["unverified_numeric_rows"], 1)
        self.assertEqual(check["example_invalid_rows"], [2, 3, 5])
        self.assertEqual(check["checked_rows"],
                         check["valid_rows"] + check["invalid_rows"])
        self.assertFalse(check["changes_applied"])
        pd.testing.assert_frame_equal(frame, original)

    def test_float_that_cannot_round_to_scale_is_still_a_violation(self):
        """Unverifiable must not become a loophole for real breaches."""
        check = evaluate_decimal(pd.DataFrame({"price": [0.125]}), "price", "5", "2")
        self.assertEqual(check["status"], "violations")
        self.assertEqual(check["invalid_rows"], 1)
        self.assertEqual(check["example_invalid_rows"], [1])

    def test_conforming_float_column_is_not_reported_as_violating(self):
        check = evaluate_decimal(pd.DataFrame({"price": [0.1, 0.25, 1.5]}), "price", "10", "2")
        self.assertEqual(check["status"], "valid")
        self.assertEqual(check["invalid_rows"], 0)
        self.assertEqual(check["unverified_numeric_rows"], 1)

    def test_decimal_zero_and_boundary(self):
        frame = pd.DataFrame({"price": ["0.00", "0.99", "1.00", "-0.99"]})
        check = evaluate_decimal(frame, "price", "2", "2")
        self.assertEqual(check["valid_rows"], 3)
        self.assertEqual(check["invalid_rows"], 1)

    def test_category_mappings_only_preview_declared_matches(self):
        frame = pd.DataFrame({"status": ["Active", "active", "Unknown", "Closed", None]})
        original = frame.copy(deep=True)
        check = evaluate_category(frame, "status", '["Active","Closed"]', '{"active":"Active"}')
        self.assertEqual(check["valid_rows"], 2)
        self.assertEqual(check["invalid_rows"], 2)
        self.assertEqual(check["missing_rows"], 1)
        self.assertEqual(check["candidate_rows"], 1)
        self.assertEqual(check["example_candidate_rows"], [2])
        self.assertNotIn("Unknown", str(check))
        pd.testing.assert_frame_equal(frame, original)

    def test_missing_tokens_are_exact_and_distinct_from_nulls(self):
        frame = pd.DataFrame({"region": ["North", None, "N/A", "n/a", " ", ""]})
        original = frame.copy(deep=True)
        check = evaluate_missing(frame, "region", '["N/A"]', True)
        self.assertEqual(check["missing_rows"], 1)
        self.assertEqual(check["placeholder_rows"], 1)
        self.assertEqual(check["undeclared_blank_rows"], 2)
        self.assertEqual(check["invalid_rows"], 2)
        self.assertEqual(check["example_invalid_rows"], [2, 3])
        self.assertEqual(evaluate_missing(frame, "region", '["N/A"]', False)["invalid_rows"], 0)
        pd.testing.assert_frame_equal(frame, original)

    def test_malformed_or_partial_rules_fail_closed(self):
        frame = pd.DataFrame({"status": ["Active"]})
        for cfg in (
            {"decimal_column": "status", "decimal_precision": "2", "decimal_scale": "3"},
            {"decimal_column": "status"},
            {"category_column": "status", "category_allowed": '["Active","Active"]'},
            {"category_column": "status", "category_allowed": '["Active"]', "category_mappings": '{"x":"Wrong"}'},
            {"category_column": "status", "category_allowed": '["Active"]', "category_mappings": '{"x":"Active","x":"Active"}'},
            {"missing_column": "status", "missing_placeholders": '[1]'},
            {"missing_required": True},
        ):
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                evaluate_business_contracts(frame, cfg)
        self.assertEqual(evaluate_business_contracts(frame), [])

    def test_contract_columns_cannot_be_automatically_converted_or_trimmed(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "contracts.json"
            path.write_text('[{"price":"10.5","status":" Active "},{"price":"19.5","status":"Closed"}]', encoding="utf-8")
            plan = {"issues": [], "validation_checks": [], "cleaning_steps": [
                {"action": "cast_type", "column": "price", "parameters": {"target_type": "number"}},
            ]}
            with patch("engineer_runtime.cleaning_pipeline.CleaningPlannerAgent.run", return_value=plan):
                result = run_cleaning_pipeline(str(path), business_contracts={
                    "decimal_column": "price", "decimal_precision": "5", "decimal_scale": "2",
                    "category_column": "status", "category_allowed": '["Active","Closed"]',
                    "category_mappings": '{" Active ":"Active"}',
                })
            self.assertTrue(result["cleaning_validation"]["passed"])
            self.assertEqual(result["cleaning_summary"]["applied_steps"], 0)
            self.assertEqual(result["business_contracts"][0]["valid_rows"], 2)
            self.assertEqual(result["business_contracts"][1]["candidate_rows"], 1)
            self.assertEqual(result["reviewable_suggestions"], [])
            output = load_dataset(result["cleaned_file_path"]).dataframe
            self.assertEqual(output.loc[0, "price"], "10.5")
            self.assertEqual(output.loc[0, "status"], " Active ")


class BusinessContractUiTests(unittest.TestCase):
    def test_three_contracts_are_visible_in_html_and_overview(self):
        client = TestClient(app)
        self.assertIn('name="decimal_precision"', client.get("/clean").text)
        payload = b'customer_id,price,status,region\n001,19.99,active,N/A\n002,1000.00,Closed,North\n'
        response = client.post("/clean", files={
            "dataset": ("rules.csv", payload, "text/csv")
        }, data={
            "decimal_column": "price", "decimal_precision": "5", "decimal_scale": "2",
            "category_column": "status", "category_allowed": '["Active","Closed"]',
            "category_mappings": '{"active":"Active"}',
            "missing_column": "region", "missing_placeholders": '["N/A"]',
            "missing_required": "true",
        })
        self.assertEqual(response.status_code, 200, response.text[-1000:])
        for title in ("Business rule checks", "Exact decimal check", "Category allowlist check", "Missing-value policy check"):
            self.assertIn(title, response.text)
        checks = client.get("/api/studio/overview").json()["latest_cleaning_run"]["business_contracts"]
        self.assertEqual(len(checks), 3)
        self.assertEqual([c["invalid_rows"] for c in checks], [1, 1, 1])
        self.assertEqual([c["candidate_rows"] for c in checks], [0, 1, 1])
        self.assertTrue(all(not c["changes_applied"] for c in checks))
        self.assertNotIn("19.99", str(checks))
        self.assertNotIn("N/A", str(checks))
        self.assertNotIn('"active"', str(checks))
        self.assertIn("Missing-value policy check", client.get("/clean").text)

    def test_bad_configuration_rejects_upload(self):
        client = TestClient(app)
        response = client.post("/clean", files={
            "dataset": ("bad.csv", b"price\n19.99\n", "text/csv")
        }, data={"decimal_column": "price", "decimal_precision": "2", "decimal_scale": "3"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(client.get("/api/studio/overview").json()["latest_cleaning_run"]["business_contracts"], [])


if __name__ == "__main__":
    unittest.main()
