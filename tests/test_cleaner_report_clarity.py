"""Reasons, labels and rejections must say what actually happened.

From testing against real datasets: a datetime cast refused with a message
about numeric casts, two names for one numeric role, outlier clipping
proposed on a row counter, and rejections that named no column to fix.
"""
import os
import tempfile
import unittest
from pathlib import Path

import pandas as pd

os.environ.setdefault("MODEL_PROVIDER", "deterministic")
from agents.engineer_agents.cleaning_planner_agent import CleaningPlannerAgent, _is_row_index
from data_access.loaders import load_dataset
from engineer_runtime.cleaning_policy import assess_step
from engineer_runtime.data_quality import diagnose_column


class RefusalReasonTests(unittest.TestCase):
    frame = pd.DataFrame({"Date received": ["03/04/2024", "05/06/2024"]})

    def reason(self, target):
        return assess_step(self.frame, {"action": "cast_type", "column": "Date received",
                                        "parameters": {"target_type": target}})[1]

    def test_datetime_cast_is_not_refused_as_a_numeric_problem(self):
        reason = self.reason("datetime")
        self.assertIn("Date conversion", reason)
        self.assertNotIn("numeric", reason.lower())

    def test_text_cast_states_its_own_reason(self):
        self.assertIn("text", self.reason("string").lower())

    def test_numeric_cast_keeps_its_numeric_reason(self):
        self.assertIn("numeric", self.reason("number").lower())


class RoleLabelTests(unittest.TestCase):
    def test_one_numeric_role_is_shown_under_one_name(self):
        age = diagnose_column("Age", pd.Series([22, 38, 26]))["semantic_hint"]
        fare = diagnose_column("Fare", pd.Series([7.25, 71.3, 8.05]))["semantic_hint"]
        self.assertEqual(age, fare)
        self.assertEqual(age, "numeric")

    def test_identifiers_keep_their_own_label(self):
        hint = diagnose_column("order_id", pd.Series(["a1", "b2"]))["semantic_hint"]
        self.assertEqual(hint, "identifier")


class RowIndexTests(unittest.TestCase):
    _COLUMNS = [
        {"name": "row_index", "dtype": "int64", "unique_count": 100, "semantic_type": "numeric"},
        {"name": "amount", "dtype": "int64", "unique_count": 12, "semantic_type": "numeric"},
        {"name": "label", "dtype": "object", "unique_count": 100, "semantic_type": "categorical"}]
    profile = {"row_count": 100, "columns": _COLUMNS, "column_profiles": _COLUMNS}

    def test_a_sequential_counter_is_recognised(self):
        self.assertTrue(_is_row_index(self.profile, "row_index"))

    def test_a_repeating_measure_is_not(self):
        self.assertFalse(_is_row_index(self.profile, "amount"))

    def test_a_text_column_is_not(self):
        self.assertFalse(_is_row_index(self.profile, "label"))

    def test_clipping_is_not_proposed_for_a_row_counter(self):
        agent = CleaningPlannerAgent(allow_ai=True)
        plan = agent._validate_plan({
            "issues": [], "validation_checks": [],
            "cleaning_steps": [
                {"action": "clip_outliers", "column": "row_index", "parameters": {}, "reason": "x"},
                {"action": "clip_outliers", "column": "amount", "parameters": {}, "reason": "x"}],
        }, self.profile)
        self.assertEqual([s["column"] for s in plan["cleaning_steps"]], ["amount"])


class RejectionMessageTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.dir = root.name

    def load(self, name, text):
        path = os.path.join(self.dir, name)
        Path(path).write_text(text, encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            load_dataset(path)
        return str(caught.exception)

    def test_unnamed_column_message_locates_it_and_names_the_cause(self):
        message = self.load("u.csv", "a,,c\n1,2,3\n")
        self.assertIn("position 2", message)
        self.assertIn("index=False", message)

    def test_duplicate_column_message_names_the_offender(self):
        message = self.load("d.csv", "a,A,b\n1,2,3\n")
        self.assertIn("a", message)
        self.assertIn("Rename", message)


class AutomaticCastReachabilityTests(unittest.TestCase):
    """Records how rarely the automatic conversion path actually fires.

    load_dataset either parses a numeric column into a numeric dtype, leaving
    nothing to convert, or pins it to text precisely because its values are
    noncanonical, which the policy then refuses to convert. Real exports
    therefore report zero converted cells. This is the conservative behaviour
    the design intends; the test exists so that a change to either side is a
    deliberate decision rather than a silent one.
    """

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.dir = root.name

    def frame_for(self, text):
        path = os.path.join(self.dir, "n.csv")
        Path(path).write_text(text, encoding="utf-8")
        return load_dataset(path).dataframe

    def test_whole_numbers_with_blanks_arrive_already_typed(self):
        frame = self.frame_for("quantity,label\n5,a\n,b\n9,c\n")
        self.assertEqual(str(frame["quantity"].dtype), "Int64")

    def test_noncanonical_numeric_text_is_kept_as_text_and_refused(self):
        frame = self.frame_for("amount,label\n0012,a\n0013,b\n")
        self.assertEqual(str(frame["amount"].dtype), "string")
        allowed, reason = assess_step(frame, {"action": "cast_type", "column": "amount",
                                              "parameters": {"target_type": "number"}})
        self.assertFalse(allowed)
        self.assertIn("review", reason.lower())


if __name__ == "__main__":
    unittest.main()
