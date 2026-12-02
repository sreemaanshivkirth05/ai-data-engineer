"""Export safety and contract arithmetic.

Each test here reproduces a defect found by auditing the Cleaner:
formula-like column headers reaching a spreadsheet, parquet list columns
becoming an unrecoverable repr in CSV, and missing-value counts that did
not add up.
"""
import os
import tempfile
import unittest

import numpy as np
import pandas as pd

os.environ.setdefault("MODEL_PROVIDER", "deterministic")
from data_access.loaders import load_dataset, save_dataframe
from engineer_runtime.business_contracts import evaluate_missing
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline
from engineer_runtime.output_safety import is_formula_risk, spreadsheet_formula_columns


class FormulaHeaderTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.dir = root.name

    def test_formula_like_header_is_flagged_like_a_formula_cell(self):
        header = "=cmd|' /C calc'!A0"
        self.assertTrue(is_formula_risk(header))
        frame = pd.DataFrame({header: [1, 2], "amount": [3, 4]})
        self.assertEqual(spreadsheet_formula_columns(frame), [header])

    def test_formula_like_header_cannot_be_written_to_csv_or_excel(self):
        frame = pd.DataFrame({"=cmd": [1, 2], "amount": [3, 4]})
        for extension in (".csv", ".xlsx"):
            with self.assertRaises(ValueError):
                save_dataframe(frame, os.path.join(self.dir, "out" + extension))

    def test_pipeline_switches_to_parquet_for_a_formula_like_header(self):
        path = os.path.join(self.dir, "head.csv")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("=cmd,amount\n1,3\n2,4\n")
        result = run_cleaning_pipeline(dataset_path=path)
        self.assertEqual(result["output_format"], "parquet")
        self.assertTrue(result["spreadsheet_risk_detected"])
        # The label itself is preserved; only the container changed.
        self.assertIn("=cmd", load_dataset(result["cleaned_file_path"]).dataframe.columns)

    def test_categorical_string_column_is_still_screened(self):
        frame = pd.DataFrame({"c": pd.Categorical(["=cmd", "b"])})
        self.assertEqual(spreadsheet_formula_columns(frame), ["c"])

    def test_ordinary_headers_and_signed_numbers_stay_allowed(self):
        frame = pd.DataFrame({"amount": ["-5", "+3.2"], "note": ["ok", "fine"]})
        self.assertEqual(spreadsheet_formula_columns(frame), [])
        written = save_dataframe(frame, os.path.join(self.dir, "fine.csv"))
        self.assertTrue(os.path.isfile(written))


class NestedValueTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.dir = root.name

    def test_parquet_list_column_is_rejected_not_stringified(self):
        path = os.path.join(self.dir, "nested.parquet")
        pd.DataFrame({"k": [np.array([1, 2]), np.array([3, 4])],
                      "amt": [1, 2]}).to_parquet(path)
        with self.assertRaises(ValueError) as caught:
            load_dataset(path)
        self.assertIn("Nested", str(caught.exception))

    def test_flat_parquet_still_loads(self):
        path = os.path.join(self.dir, "flat.parquet")
        pd.DataFrame({"note": ["a", "b"], "n": [1, 2]}).to_parquet(path)
        self.assertEqual(load_dataset(path).dataframe.shape, (2, 2))


class MissingContractCountTests(unittest.TestCase):
    frame = pd.DataFrame({"c": ["a", "b", "c", "d", None, None, None, "N/A", "N/A", ""]})

    def result(self, required):
        return evaluate_missing(self.frame, "c", '["N/A"]', required)

    def test_optional_values_do_not_count_nulls_as_checked_or_conforming(self):
        result = self.result(False)
        self.assertEqual(result["checked_rows"], 7)
        self.assertEqual(result["valid_rows"], 7)
        self.assertEqual(result["missing_rows"], 3)

    def test_required_values_count_nulls_and_placeholders_as_violations(self):
        result = self.result(True)
        self.assertEqual(result["status"], "violations")
        self.assertEqual(result["checked_rows"], 10)
        self.assertEqual(result["valid_rows"], 5)
        self.assertEqual(result["invalid_rows"], 5)
        self.assertEqual(result["missing_rows"], 3)

    def test_counts_reconcile_in_both_modes(self):
        for required in (False, True):
            result = self.result(required)
            self.assertEqual(result["checked_rows"],
                             result["valid_rows"] + result["invalid_rows"],
                             f"required={required}")

    def test_placeholders_are_still_reported_as_candidates(self):
        self.assertEqual(self.result(False)["placeholder_rows"], 2)
        self.assertEqual(self.result(False)["undeclared_blank_rows"], 1)


if __name__ == "__main__":
    unittest.main()
