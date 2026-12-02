"""Diagnostics must report what the profiler already measured.

Found by testing against real datasets: a CFPB extract with columns 53% and
79% empty, and postal codes carrying a trailing ".0", reported "0 source
findings" because missingness was only reported at 100% and the identifier
role returned before any check ran.
"""
import os
import unittest

import pandas as pd

os.environ.setdefault("MODEL_PROVIDER", "deterministic")
from engineer_runtime.data_quality import diagnose_column, diagnose_dataframe


def issues(name, series):
    return {item["type"]: item for item in diagnose_column(name, pd.Series(series))["issues"]}


class MissingValueVisibilityTests(unittest.TestCase):
    def test_partial_missingness_is_reported_with_count_and_percent(self):
        found = issues("Sub-issue", [None] * 53 + ["x"] * 47)
        self.assertEqual(found["missing_values"]["count"], 53)
        self.assertEqual(found["missing_values"]["percent"], 53.0)

    def test_missingness_is_reported_for_every_role(self):
        for name, values in (("Age", [None] * 3 + [22, 38]),
                             ("order_id", [None] * 3 + ["a1", "b2"]),
                             ("Date received", [None] * 3 + ["2026-01-01", "2026-01-02"]),
                             ("Sub-issue", [None] * 3 + ["x", "y"])):
            with self.subTest(name):
                self.assertIn("missing_values", issues(name, values))

    def test_a_complete_column_reports_nothing(self):
        self.assertEqual(issues("Age", [22, 38, 26]), {})

    def test_fully_empty_column_reports_all_missing_once(self):
        found = issues("Cabin", [None, None])
        self.assertEqual(list(found), ["all_missing"])
        self.assertEqual(found["all_missing"]["count"], 2)

    def test_empty_frame_does_not_invent_a_finding(self):
        result = diagnose_dataframe(pd.DataFrame({"a": []}))
        self.assertEqual(result["columns"][0]["issues"], [])
        self.assertFalse(result["requires_review"])


class IdentifierIntegrityTests(unittest.TestCase):
    def test_float_shaped_identifiers_are_flagged(self):
        found = issues("ZIP code", ["76119.0", "2127.0", "01234"])
        self.assertEqual(found["numeric_identifier_suffix"]["count"], 2)

    def test_intact_identifiers_are_not_flagged(self):
        self.assertNotIn("numeric_identifier_suffix", issues("ZIP code", ["02127", "76119"]))

    def test_identifiers_are_still_never_modified(self):
        frame = pd.DataFrame({"ZIP code": ["76119.0", "2127.0"]})
        original = frame.copy(deep=True)
        diagnose_dataframe(frame)
        pd.testing.assert_frame_equal(frame, original)

    def test_a_dataset_with_real_defects_requires_review(self):
        frame = pd.DataFrame({"ZIP code": ["76119.0"] * 4,
                              "Sub-issue": [None, None, "x", "y"]})
        self.assertTrue(diagnose_dataframe(frame)["requires_review"])


if __name__ == "__main__":
    unittest.main()
