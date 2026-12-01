"""Phase 1: fail-closed ingestion, source integrity and rule safety tests."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

os.environ["MODEL_PROVIDER"] = "deterministic"

from data_access.loaders import load_dataset
from engineer_runtime.cleaning_policy import assess_step, is_identifier
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline
from engineer_runtime.cleaning_review import validate_result


class StrictIngestionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_jsonl_malformed_line_rejects_entire_file(self):
        path = self.write("records.jsonl", '{"id":"001"}\nnot json\n{"id":"002"}\n')
        with self.assertRaisesRegex(ValueError, "line 2"):
            load_dataset(path)

    def test_jsonl_array_is_not_valid_record(self):
        path = self.write("records.jsonl", '{"id":"001"}\n[1,2]\n')
        with self.assertRaisesRegex(ValueError, "line 2"):
            load_dataset(path)

    def test_json_multiple_tables_are_not_guessed(self):
        path = self.write("records.json", json.dumps({
            "transactions": [{"id": 1}], "customers": [{"id": 2}]
        }))
        with self.assertRaisesRegex(ValueError, "multiple record tables"):
            load_dataset(path)

    def test_duplicate_csv_headers_are_rejected_before_pandas_mangles_them(self):
        path = self.write("duplicate.csv", "order_id,order_id,amount\n001,002,10\n")
        with self.assertRaisesRegex(ValueError, "Duplicate column labels"):
            load_dataset(path)

    def test_ragged_csv_rows_are_rejected(self):
        path = self.write("ragged.csv", "id,price\n1,10\n2\n")
        with self.assertRaisesRegex(ValueError, "expected 2"):
            load_dataset(path)

    def test_blank_csv_and_tsv_records_are_not_silently_dropped(self):
        for name, content in (
            ("blank.csv", "id,amount\n001,10\n\n002,20\n"),
            ("blank.tsv", "id\tamount\n001\t10\n\n002\t20\n"),
        ):
            with self.subTest(name=name):
                path = self.write(name, content)
                with self.assertRaisesRegex(ValueError, "record 3 is blank"):
                    load_dataset(path)

    def test_explicitly_empty_csv_fields_remain_rows(self):
        path = self.write("empty-field.csv", "id,amount\n001,10\n,\n002,20\n")
        frame = load_dataset(path).dataframe
        self.assertEqual(len(frame), 3)
        self.assertTrue(pd.isna(frame.loc[1, "id"]))

    def test_headers_differing_only_by_case_are_rejected(self):
        path = self.write("case.csv", "Status,status\nNEW,closed\n")
        with self.assertRaisesRegex(ValueError, "Duplicate column labels"):
            load_dataset(path)

    def test_nonfinite_source_tokens_remain_literal_text(self):
        path = self.write("nonfinite.csv", "value\ninf\n10\n")
        self.assertEqual(load_dataset(path).dataframe.loc[0, "value"], "inf")

    def test_multi_sheet_workbook_is_not_guessed(self):
        path = str(self.root / "multiple.xlsx")
        with pd.ExcelWriter(path) as writer:
            pd.DataFrame({"a": [1]}).to_excel(writer, sheet_name="First", index=False)
            pd.DataFrame({"b": [2]}).to_excel(writer, sheet_name="Second", index=False)
        with self.assertRaisesRegex(ValueError, "multiple sheets"):
            load_dataset(path)

    def test_excel_display_only_leading_zeros_are_not_silently_discarded(self):
        from openpyxl import load_workbook
        path = str(self.root / "styled.xlsx")
        with pd.ExcelWriter(path) as writer:
            pd.DataFrame({"account_id": [123, 456], "amount": [10, 20]}).to_excel(
                writer, sheet_name="Data", index=False
            )
        workbook = load_workbook(path)
        workbook.active["A2"].number_format = "00000"
        workbook.save(path)
        workbook.close()
        with self.assertRaisesRegex(ValueError, "display-only leading zeros"):
            load_dataset(path)

    def test_formatted_numeric_text_preserved_with_uninformative_header(self):
        path = self.write("formatted.csv", "value,amount,trackingNumber\n00123,10.50,00001\n90210,20.25,00002\n")
        frame = load_dataset(path).dataframe
        self.assertEqual(frame.loc[0, "value"], "00123")
        self.assertEqual(frame.loc[0, "amount"], "10.50")
        self.assertEqual(frame.loc[0, "trackingNumber"], "00001")

    def test_fractional_decimal_text_preserved_when_float_is_not_exact(self):
        path = self.write("fraction.csv", "amount\n0.1\n0.25\n")
        frame = load_dataset(path).dataframe
        self.assertEqual(frame.loc[0, "amount"], "0.1")


class StrictPolicyTests(unittest.TestCase):
    def test_identifiers_include_camel_case_and_real_codes_only(self):
        for name in ("orderID", "postalCode", "trackingNumber", "invoice_number",
                     "contactEmail", "serialNumber", "fullName", "accountRef"):
            with self.subTest(name=name):
                self.assertTrue(is_identifier(name))
        for name in ("paid", "valid", "paid_amount", "valid_count"):
            with self.subTest(name=name):
                self.assertFalse(is_identifier(name))

    def test_exact_numeric_conversion_remains_possible(self):
        series = pd.Series(["10.5", "20", None])
        allowed, reason = assess_step(
            pd.DataFrame({"amount": series}),
            {"action": "cast_type", "column": "amount", "parameters": {"target_type": "number"}}
        )
        self.assertTrue(allowed, reason)

    def test_unsafe_numeric_formats_and_precision_are_deferred(self):
        for source in ("00123", "10.50", "0.1", "1e3", "+10", "12345678901234567890", "NaN", "10,000"):
            with self.subTest(source=source):
                frame = pd.DataFrame({"amount": [source, "20"]})
                allowed, _ = assess_step(
                    frame,
                    {"action": "cast_type", "column": "amount", "parameters": {"target_type": "number"}}
                )
                self.assertFalse(allowed)

    def test_non_conversion_actions_remain_deferred(self):
        frame = pd.DataFrame({"status": ["UNKNOWN", "ACTIVE"]})
        for action in ("replace_invalid_values", "standardize_text", "fill_missing", "remove_duplicates", "clip_outliers"):
            with self.subTest(action=action):
                allowed, _ = assess_step(frame, {"action": action, "column": "status"})
                self.assertFalse(allowed)


class PublicationGateTests(unittest.TestCase):
    def test_protected_field_changes_block_publication(self):
        before = pd.DataFrame({"customerID": ["001", "002"], "amount": ["1", "2"]})
        after = before.copy()
        after.loc[0, "customerID"] = "1"
        validation = validate_result(before, after, [])
        self.assertFalse(validation["passed"])
        self.assertTrue(any("Protected column changed" in x for x in validation["errors"]))

    def test_row_deletion_and_new_nulls_block_publication(self):
        original = pd.DataFrame({"amount": [10, 20]})
        deletion = validate_result(original, original.iloc[:1], [])
        self.assertFalse(deletion["passed"])
        changed = original.copy()
        changed.loc[0, "amount"] = None
        validation = validate_result(original, changed, [])
        self.assertFalse(validation["passed"])
        self.assertTrue(any("New missing values" in x for x in validation["errors"]))

    def test_failed_steps_and_unauthorized_changes_block_publication(self):
        before = pd.DataFrame({"amount": ["10", "20"]})
        after = pd.DataFrame({"amount": [10, 20]})
        result = validate_result(before, after, [{"action": "fill_missing", "column": "amount", "status": "applied"}])
        self.assertFalse(result["passed"])
        failed = validate_result(before, before, [{"action": "cast_type", "column": "amount", "status": "failed"}])
        self.assertFalse(failed["passed"])

    def test_real_pipeline_produces_versioned_validated_output_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "phase1_source.csv"
            path.write_text("customer_id,amount,region\n001,10,North\n002,20,north\n", encoding="utf-8")
            first = run_cleaning_pipeline(str(path), "Protect customer IDs")
            second = run_cleaning_pipeline(str(path), "Protect customer IDs")
            self.assertEqual(first["status"], "success")
            self.assertTrue(first["cleaning_validation"]["passed"])
            self.assertEqual(first["source_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertNotEqual(first["cleaned_file_path"], second["cleaned_file_path"])
            self.assertTrue(Path(first["cleaned_file_path"]).exists())
            self.assertEqual(first["rows_before_cleaning"], first["rows_after_cleaning"])
            self.assertEqual(first["publication_status"], "validated_pending_review")

    def test_high_precision_json_values_survive_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "phase1_precise.json"
            path.write_text(
                json.dumps([{"order_id": "001", "amount": 0.123456789012345}]),
                encoding="utf-8"
            )
            result = run_cleaning_pipeline(str(path))
            self.assertTrue(result["cleaning_validation"]["passed"])
            saved = load_dataset(result["cleaned_file_path"]).dataframe
            self.assertEqual(saved.loc[0, "amount"], 0.123456789012345)
            self.assertEqual(saved.loc[0, "order_id"], "001")

    def test_pipeline_rejects_failed_execution_before_creating_any_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "phase1_failed_input.csv"
            path.write_text("customer_id,amount\n001,10\n002,20\n", encoding="utf-8")
            with patch("engineer_runtime.cleaning_pipeline.apply_cleaning_steps") as mocked:
                mocked.return_value = (
                    pd.DataFrame({"customer_id": ["001"], "amount": ["10"]}),
                    [{"action": "cast_type", "column": "amount", "status": "failed"}]
                )
                with self.assertRaisesRegex(ValueError, "validation failed"):
                    run_cleaning_pipeline(str(path))
            self.assertEqual(path.read_text(encoding="utf-8").splitlines()[1], "001,10")


    def test_invalid_upload_does_not_replace_active_session_dataset(self):
        from fastapi.testclient import TestClient
        from app import app
        client = TestClient(app)
        initial = client.get("/api/studio/overview").json()["dataset"]
        result = client.post(
            "/clean",
            files={"dataset": ("broken.jsonl", b'{"id":"001"}\nnot-json\n', "application/json")},
            data={"business_requirements": ""}
        )
        self.assertEqual(result.status_code, 422)
        self.assertIn("Invalid JSONL", result.text)
        self.assertEqual(client.get("/api/studio/overview").json()["dataset"], initial)

    def test_serialized_corruption_prevents_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "phase1_corrupt_source.csv"
            path.write_text("customer_id,amount\n001,10\n002,20\n", encoding="utf-8")
            outputs = Path("outputs/cleaner/cleaned_files")
            original_files = set(outputs.glob("cleaned_phase1_corrupt_source_*.csv"))
            def corrupt_save(df, destination):
                tampered = df.copy()
                tampered.loc[0, "customer_id"] = "999"
                tampered.to_csv(destination, index=False)
                return destination
            with patch("engineer_runtime.cleaning_pipeline.save_dataframe", side_effect=corrupt_save):
                with self.assertRaisesRegex(ValueError, "round-trip fidelity"):
                    run_cleaning_pipeline(str(path))
            self.assertEqual(
                set(outputs.glob("cleaned_phase1_corrupt_source_*.csv")),
                original_files
            )



if __name__ == "__main__":
    unittest.main()
