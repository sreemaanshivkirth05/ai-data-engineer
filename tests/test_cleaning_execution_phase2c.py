"""Phase 2C regression tests for the isolated fail-closed executor."""
import unittest
import pandas as pd

from engineer_runtime.authorized_execution import (
    EXECUTION_ENGINE_VERSION, estimate_review_impact, execute_verified_cast,
)
from engineer_runtime.cleaning_pipeline import apply_cleaning_steps
from engineer_runtime.cleaning_review import validate_result


class AuthorizedExecutionTests(unittest.TestCase):
    def test_unapproved_mutation_operations_can_never_execute(self):
        original = pd.DataFrame({
            "amount": ["10", None, "999999"],
            "region": ["North", "north", "UNKNOWN"],
            "date": ["01/02/2026", "02/03/2026", "03/04/2026"],
            "name": ["Don'T", "ALICE", "BOB"],
        })
        steps = [
            {"action": "fill_missing", "column": "amount", "parameters": {"strategy": "median"}},
            {"action": "clip_outliers", "column": "amount", "parameters": {"lower": 0, "upper": 20}},
            {"action": "standardize_text", "column": "name", "parameters": {"style": "title"}},
            {"action": "standardize_date", "column": "date", "parameters": {"format": "%Y-%m-%d"}},
            {"action": "replace_invalid_values", "column": "region", "parameters": {"invalid_values": ["UNKNOWN"]}},
            {"action": "remove_duplicates", "column": None, "parameters": {}},
        ]
        output, execution_log = apply_cleaning_steps(original, steps)
        pd.testing.assert_frame_equal(output, original)
        self.assertEqual(len(execution_log), len(steps))
        self.assertTrue(all(item["status"] == "review_required" for item in execution_log))
        self.assertTrue(validate_result(original, output, execution_log)["passed"])

        for step in steps:
            with self.subTest(action=step["action"]):
                with self.assertRaisesRegex(ValueError, "not authorized"):
                    execute_verified_cast(original, step)

    def test_exact_cast_reports_actual_converted_cells_and_types(self):
        original = pd.DataFrame({"amount": ["10.5", "20", None], "customer_id": ["001", "002", "003"]})
        step = {"action": "cast_type", "column": "amount", "parameters": {"target_type": "number"}}
        output, logs = apply_cleaning_steps(original, [step])
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["status"], "applied")
        self.assertEqual(logs[0]["cells_converted"], 2)
        self.assertEqual(logs[0]["engine_version"], EXECUTION_ENGINE_VERSION)
        self.assertTrue(pd.api.types.is_numeric_dtype(output["amount"]))
        self.assertEqual(float(output.loc[0, "amount"]), 10.5)
        self.assertEqual(float(output.loc[1, "amount"]), 20)
        self.assertTrue(output["customer_id"].equals(original["customer_id"]))
        self.assertTrue(validate_result(original, output, logs)["passed"])

    def test_nullable_integers_stay_integers(self):
        frame = pd.DataFrame({"quantity": ["10", "20", None]})
        step = {"action": "cast_type", "column": "quantity", "parameters": {"target_type": "number"}}
        converted, execution = apply_cleaning_steps(frame, [step])
        self.assertEqual(execution[0]["status"], "applied")
        self.assertEqual(str(converted["quantity"].dtype), "Int64")
        self.assertEqual(str(converted.loc[0, "quantity"]), "10")
        self.assertTrue(pd.isna(converted.loc[2, "quantity"]))
        self.assertTrue(validate_result(frame, converted, execution)["passed"])

    def test_independent_validator_rejects_forged_numeric_changes(self):
        before = pd.DataFrame({"amount": ["10.5", "20"]})
        tampered = pd.DataFrame({"amount": [11.5, 20.0]})
        log = [{"status": "applied", "action": "cast_type", "column": "amount", "cells_converted": 2}]
        result = validate_result(before, tampered, log)
        self.assertFalse(result["passed"])
        self.assertTrue(any("precision or changed values" in item for item in result["errors"]))

    def test_bad_conversion_counts_fail_validation(self):
        before = pd.DataFrame({"amount": ["10", "20"]})
        after = pd.DataFrame({"amount": [10, 20]})
        log = [{"status": "applied", "action": "cast_type", "column": "amount", "cells_converted": 999}]
        result = validate_result(before, after, log)
        self.assertFalse(result["passed"])
        self.assertIn("incorrect conversion count", " ".join(result["errors"]))

    def test_candidate_impact_is_non_mutating_and_explicit(self):
        df = pd.DataFrame({"amount": [10.0, None, 10.0], "status": ["A", "A", "A"]})
        snapshot = df.copy(deep=True)
        missing = estimate_review_impact(df, {"action": "fill_missing", "column": "amount"})
        self.assertEqual(missing["candidate_rows"], 1)
        duplicate = estimate_review_impact(df, {"action": "remove_duplicates", "column": None})
        self.assertEqual(duplicate["candidate_rows"], 1)
        clipping = estimate_review_impact(df, {"action": "clip_outliers", "column": "amount"})
        self.assertIsNone(clipping["candidate_rows"])
        pd.testing.assert_frame_equal(df, snapshot)

    def test_unsafe_decimal_price_cast_stays_deferred(self):
        df = pd.DataFrame({"price": ["19.99", "10.50"]})
        step = {"action": "cast_type", "column": "price", "parameters": {"target_type": "number"}}
        output, logs = apply_cleaning_steps(df, [step])
        self.assertEqual(logs[0]["status"], "review_required")
        pd.testing.assert_frame_equal(output, df)


if __name__ == "__main__":
    unittest.main()
