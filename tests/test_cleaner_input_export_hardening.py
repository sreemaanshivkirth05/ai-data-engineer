"""Strict ingestion, lossless exports and Cleaner UI boundary regressions."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ["MODEL_PROVIDER"] = "deterministic"

import pandas as pd
from fastapi.testclient import TestClient

from app import app
from data_access.loaders import load_dataset, save_dataframe
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline
from engineer_runtime.output_safety import is_formula_risk, spreadsheet_formula_columns
from engineer_runtime.cleaning_pipeline import preview_records
from agents.engineer_agents.dataset_profiler import DatasetProfilerAgent


class LoaderBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def file(self, filename, raw):
        path = self.root / filename
        path.write_bytes(raw)
        return str(path)

    def test_semicolon_csv_uses_correct_fields(self):
        path = self.file("semicolon.csv", b"customer_id;amount;region\n001;10;North\n002;20;South\n")
        df = load_dataset(path).dataframe
        self.assertEqual(df.columns.to_list(), ["customer_id", "amount", "region"])
        self.assertEqual(df.loc[0, "customer_id"], "001")

    def test_latin1_decoding_requires_explicit_choice(self):
        path = self.file("legacy.csv", "customer_id,region\n001,café\n".encode("latin-1"))
        with self.assertRaises(UnicodeDecodeError):
            load_dataset(path)
        df = load_dataset(path, text_encoding="latin-1").dataframe
        self.assertEqual(df.loc[0, "region"], "café")

    def test_utf8_bom_and_integer_nullability(self):
        path = self.file("bom.csv", b"\xef\xbb\xbfcustomer_id,quantity\n001,10\n002,\n003,20\n")
        df = load_dataset(path).dataframe
        self.assertEqual(df.columns.to_list(), ["customer_id", "quantity"])
        self.assertEqual(str(df["quantity"].dtype), "Int64")
        self.assertEqual(df.loc[0, "customer_id"], "001")
        self.assertTrue(pd.isna(df.loc[1, "quantity"]))

    def test_reject_unsupported_encodings_and_legacy_xls(self):
        path = self.file("records.csv", b"customer_id\n001\n")
        with self.assertRaisesRegex(ValueError, "Unsupported text encoding"):
            load_dataset(path, text_encoding="utf-7")
        path_xls = self.file("records.xls", b"not an Excel document")
        with self.assertRaisesRegex(ValueError, r"Legacy \.xls"):
            load_dataset(path_xls)

    def test_nested_json_data_is_not_silently_flattened_or_accepted(self):
        path = self.file(
            "nested.json",
            b'[{"customer_id":"001","tags":["priority","a"]},{"customer_id":"002","tags":[]}]'
        )
        with self.assertRaisesRegex(ValueError, "Nested objects or arrays"):
            load_dataset(path)

    def test_excel_formula_cells_are_rejected(self):
        from openpyxl import Workbook
        path = str(self.root / "calculated.xlsx")
        wb = Workbook()
        ws = wb.active
        ws.append(["customer_id", "amount"])
        ws.append(["001", "=1+1"])
        wb.save(path)
        wb.close()
        with self.assertRaisesRegex(ValueError, "Excel formula cells"):
            load_dataset(path)


class SpreadsheetExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_signed_numbers_not_falsely_treated_as_formulas(self):
        for value in ("-5", "+10", "-0.5", "+1.5", " -25.00 "):
            with self.subTest(value=value):
                self.assertFalse(is_formula_risk(value))
        for value in ("=1+1", "@SUM(1)", "+HYPERLINK(1)", "  =2+2", "\t-1+2"):
            with self.subTest(value=value):
                self.assertTrue(is_formula_risk(value))

    def test_unsafe_csv_and_excel_export_are_rejected(self):
        df = pd.DataFrame({"customer_id": ["001"], "notes": ["=1+1"]})
        self.assertEqual(spreadsheet_formula_columns(df), ["notes"])
        with self.assertRaisesRegex(ValueError, "spreadsheet formula"):
            save_dataframe(df, str(self.root / "danger.csv"))
        with self.assertRaisesRegex(ValueError, "spreadsheet formula"):
            save_dataframe(df, str(self.root / "danger.xlsx"))

    def test_pipeline_falls_back_to_parquet_without_changing_text(self):
        path = self.root / "formula.csv"
        path.write_bytes(b'customer_id,notes\n001,"=SUM(1,2)"\n002,"Safe"\n')
        result = run_cleaning_pipeline(str(path))
        self.assertEqual(result["output_format"], "parquet")
        self.assertTrue(result["spreadsheet_risk_detected"])
        self.assertTrue(result["cleaned_file_path"].endswith(".parquet"))
        out = load_dataset(result["cleaned_file_path"]).dataframe
        self.assertEqual(out.loc[0, "notes"], "=SUM(1,2)")
        self.assertTrue(any("Parquet" in warning for warning in result["source_warnings"]))

    def test_safe_csv_export_retains_negative_number_text(self):
        df = pd.DataFrame({"region": ["North", "South"], "amount": ["-5", "+10"]})
        path = str(self.root / "safe.csv")
        save_dataframe(df, path)
        self.assertTrue(Path(path).exists())
        self.assertEqual(load_dataset(path).dataframe.loc[0, "amount"], "-5")


class SensitivePreviewTests(unittest.TestCase):
    def test_one_sensitive_value_redacts_entire_prompt_sample(self):
        df = pd.DataFrame({"notes": ["Ready", "Person@Example.org", "Other", "Done"]})
        col = DatasetProfilerAgent(df=df).run()["profile"]["columns"][0]
        self.assertTrue(col["protected"])
        self.assertTrue(col["possible_pii"])
        self.assertEqual(col["sample_values"], [])
        previews = preview_records(df)
        self.assertNotIn("Person@Example.org", str(previews))
        self.assertEqual(previews[1]["notes"], "[redacted]")

    def test_sparse_sensitive_value_does_not_appear_in_previews(self):
        values = ["Normal"] * 206
        values[1] = "401-555-2233"
        df = pd.DataFrame({"notes": values})
        profile = DatasetProfilerAgent(df=df).run()["profile"]["columns"][0]
        self.assertEqual(profile["sample_values"], [])
        self.assertNotIn("401-555-2233", str(preview_records(df)))


class CleanerInputUiTests(unittest.TestCase):
    def test_formula_fallback_is_visible_in_cleaner_and_dashboard(self):
        client = TestClient(app)
        response = client.post(
            "/clean",
            files={"dataset": ("unsafe.csv", b'customer_id,notes\n001,"=1+1"\n', "text/csv")},
            data={"text_encoding": "utf-8-sig", "business_requirements": ""},
        )
        self.assertEqual(response.status_code, 200, response.text[-700:])
        self.assertIn("Export: PARQUET", response.text)
        self.assertIn("Spreadsheet-formula-like text detected", response.text)
        run = client.get("/api/studio/overview").json()["latest_cleaning_run"]
        self.assertEqual(run["output_format"], "parquet")
        self.assertTrue(run["spreadsheet_risk_detected"])
        self.assertTrue(run["source_warnings"])
        self.assertNotIn("=1+1", str(run))

    def test_form_exposes_encoding_and_output_warning(self):
        client = TestClient(app)
        page = client.get("/clean")
        self.assertEqual(page.status_code, 200)
        self.assertIn('name="text_encoding"', page.text)
        self.assertIn('value="latin-1"', page.text)
        self.assertNotIn('accept=".csv,.tsv,.xlsx,.xls', page.text)
        response = client.post(
            "/clean",
            files={"dataset": ("legacy.csv", "customer_id,region\n001,café\n".encode("latin-1"), "text/csv")},
            data={"text_encoding": "latin-1", "business_requirements": ""},
        )
        self.assertEqual(response.status_code, 200, response.text[-900:])
        self.assertIn("Validated output", response.text)
        self.assertIn('value="latin-1" selected', response.text)


if __name__ == "__main__":
    unittest.main()
