"""Removing duplicate rows.

The engine's other reviewable rules edit cells. This one deletes rows, which
is the only operation here that can destroy something outright, so the tests
are mostly about what it must refuse to do.
"""
import os
import unittest

os.environ.setdefault("MODEL_PROVIDER", "deterministic")

import pandas as pd

from engineer_runtime.review_approvals import (
    DEDUPE_STEP, MAX_REMOVED_ROWS, POLICY_VERSION, _validate_row_drop,
    duplicate_positions, survey_duplicate_rows,
)


def frame(rows):
    return pd.DataFrame(rows, columns=["a", "b"])


class FindingThemTests(unittest.TestCase):
    def test_later_copies_are_the_candidates_and_the_first_is_kept(self):
        data = frame([["x", 1], ["y", 2], ["x", 1], ["y", 2], ["z", 3]])
        self.assertEqual(duplicate_positions(data), [2, 3])

    def test_three_copies_leave_one(self):
        data = frame([["x", 1], ["x", 1], ["x", 1]])
        self.assertEqual(duplicate_positions(data), [1, 2])

    def test_rows_differing_in_any_visible_way_are_not_duplicates(self):
        data = frame([["x", 1], ["x", 2], ["X", 1], ["x ", 1]])
        self.assertEqual(duplicate_positions(data), [])

    def test_a_clean_file_has_none(self):
        self.assertEqual(duplicate_positions(frame([["x", 1], ["y", 2]])), [])

    def test_an_empty_file_does_not_raise(self):
        for data in (pd.DataFrame(), frame([])):
            with self.subTest(shape=data.shape):
                self.assertEqual(duplicate_positions(data), [])

    def test_missing_values_can_still_make_a_duplicate(self):
        data = pd.DataFrame({"a": ["x", "x"], "b": [None, None]})
        self.assertEqual(duplicate_positions(data), [1])

    def test_numbers_stored_differently_still_match(self):
        """1 and 1.0 are the same value; a file that stores them differently
        should not hide a duplicate."""
        data = pd.DataFrame({"a": ["x", "x"], "b": [1, 1.0]})
        self.assertEqual(duplicate_positions(data), [1])


class SurveyTests(unittest.TestCase):
    def test_a_rule_is_offered_with_a_count(self):
        rules = survey_duplicate_rows(frame([["x", 1], ["x", 1]]))["rules"]
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["action"], DEDUPE_STEP)
        self.assertIsNone(rules[0]["column"])
        self.assertEqual(rules[0]["parameters"],
                         {"keep": "first", "policy_version": POLICY_VERSION})
        self.assertIn("1 rows", rules[0]["reason"])

    def test_nothing_is_offered_for_a_clean_file(self):
        survey = survey_duplicate_rows(frame([["x", 1], ["y", 2]]))
        self.assertEqual(survey["rules"], [])
        self.assertEqual(survey["declined"], [])

    def test_an_absurd_number_of_duplicates_is_withheld_and_said_to_be(self):
        """A file that is mostly duplicates is worth looking at, not
        approving — but the refusal has to be visible, or it reads as 'this
        file is clean'."""
        rows = [["x", 1]] * (MAX_REMOVED_ROWS + 2)
        survey = survey_duplicate_rows(pd.DataFrame(rows, columns=["a", "b"]))
        self.assertEqual(survey["rules"], [])
        self.assertEqual(len(survey["declined"]), 1)
        self.assertIn("worth looking at", str(survey["declined"][0]))


class ValidationTests(unittest.TestCase):
    """What the check after the operation must catch."""

    def test_a_correct_removal_passes(self):
        before = frame([["x", 1], ["y", 2], ["x", 1]])
        after = before.drop(index=[before.index[2]])
        _validate_row_drop(before, after, [2])

    def test_removing_the_only_copy_is_caught(self):
        """The property that matters: a bug here must not be able to delete
        something that exists once."""
        before = frame([["x", 1], ["y", 2], ["z", 3]])
        after = before.drop(index=[before.index[1]])
        with self.assertRaises(ValueError) as caught:
            _validate_row_drop(before, after, [1])
        self.assertIn("only copy", str(caught.exception))

    def test_altering_a_row_it_kept_is_caught(self):
        before = frame([["x", 1], ["y", 2], ["x", 1]])
        after = before.drop(index=[before.index[2]]).copy()
        after.iloc[0, 1] = 99
        with self.assertRaises(ValueError) as caught:
            _validate_row_drop(before, after, [2])
        self.assertIn("altered a row", str(caught.exception))

    def test_removing_more_than_intended_is_caught(self):
        before = frame([["x", 1], ["y", 2], ["x", 1]])
        after = before.drop(index=[before.index[1], before.index[2]])
        with self.assertRaises(ValueError):
            _validate_row_drop(before, after, [2])

    def test_a_schema_change_is_caught(self):
        before = frame([["x", 1], ["x", 1]])
        after = before.drop(index=[before.index[1]]).drop(columns=["b"])
        with self.assertRaises(ValueError) as caught:
            _validate_row_drop(before, after, [1])
        self.assertIn("schema", str(caught.exception))

    def test_reordering_the_survivors_is_caught(self):
        before = frame([["x", 1], ["y", 2], ["x", 1]])
        after = before.drop(index=[before.index[2]]).iloc[::-1]
        with self.assertRaises(ValueError):
            _validate_row_drop(before, after, [2])


if __name__ == "__main__":
    unittest.main()
