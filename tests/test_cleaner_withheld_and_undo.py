"""Withheld corrections stay visible, and an approved correction stays undoable.

Both guard the same principle as the rest of the Cleaner contract: work the
engine declined to do must not read to the user as work that was unnecessary.
"""
import datetime
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

os.environ.setdefault("MODEL_PROVIDER", "deterministic")
from engineer_runtime import review_approvals as ra
from engineer_runtime.cleaning_contract import build_cleaning_run_status
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline


class WithheldCorrectionTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.dir = root.name
        env = patch.dict(os.environ, {"PRIVATE_CLEANING_REVIEW_DIR": self.dir,
                                      "ENVIRONMENT": "development"})
        env.start()
        self.addCleanup(env.stop)

    def clean(self, name, text, **kwargs):
        path = os.path.join(self.dir, name)
        Path(path).write_text(text, encoding="utf-8")
        return run_cleaning_pipeline(dataset_path=path, **kwargs)

    def test_formula_risk_is_reported_rather_than_dropped(self):
        result = self.clean("formula.csv", "note,x\n  hello ,1\n=cmd ,2\n")
        self.assertEqual(result["reviewable_suggestions"], [])
        declined = result["declined_corrections"]
        self.assertEqual(len(declined), 1)
        self.assertEqual(declined[0]["column"], "note")
        self.assertEqual(declined[0]["candidate_cells"], 2)
        self.assertIn("formula", declined[0]["reason"].lower())

    def test_over_limit_rule_reports_its_true_candidate_count(self):
        rows = "\n".join(f"  v{i} ,{i}" for i in range(ra.MAX_APPROVED_CHANGES + 50))
        result = self.clean("big.csv", "note,x\n" + rows + "\n")
        declined = result["declined_corrections"]
        self.assertEqual(len(declined), 1)
        self.assertEqual(declined[0]["candidate_cells"], ra.MAX_APPROVED_CHANGES + 50)
        # The versioned status carries it, so every interface can show it.
        self.assertEqual(build_cleaning_run_status(result)["declined_corrections"], declined)

    def test_column_cap_names_the_columns_it_withheld(self):
        columns = [f"c{i}" for i in range(10)]
        rows = ",".join(columns) + "\n" + ",".join(f"  v{i} " for i in range(10)) + "\n"
        result = self.clean("wide.csv", rows)
        self.assertEqual(len(result["reviewable_suggestions"]), 8)
        self.assertEqual([item["column"] for item in result["declined_corrections"]], ["c8", "c9"])

    def test_clean_input_withholds_nothing(self):
        result = self.clean("clean.csv", "note,x\nhello,1\nworld,2\n")
        self.assertEqual(result["declined_corrections"], [])
        self.assertEqual(result["reviewable_suggestions"], [])

    def test_declines_are_bounded_and_carry_no_values(self):
        columns = [f"c{i}" for i in range(30)]
        rows = ",".join(columns) + "\n" + ",".join("=cmd " for _ in columns) + "\n"
        result = self.clean("many.csv", rows)
        self.assertLessEqual(len(result["declined_corrections"]), 20)
        self.assertEqual({"action", "column", "reason", "candidate_cells"},
                         set(result["declined_corrections"][0]))
        self.assertNotIn("cmd", json.dumps(result["declined_corrections"]))


class UndoAfterExpiryTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.dir = root.name
        env = patch.dict(os.environ, {"PRIVATE_CLEANING_REVIEW_DIR": self.dir,
                                      "ENVIRONMENT": "development"})
        env.start()
        self.addCleanup(env.stop)
        path = os.path.join(self.dir, "pad.csv")
        Path(path).write_text("note,x\n  hello ,1\n world ,2\n", encoding="utf-8")
        self.result = run_cleaning_pipeline(dataset_path=path)
        self.run_id = self.result["cleaning_audit"]["run_id"]
        self.session = "session-under-test"
        registered = ra.register_review(
            self.run_id, self.session, self.result["original_dataset_path"],
            self.result["cleaned_file_path"], self.result["reviewable_suggestions"],
            self.result["source_sha256"])
        page = ra.review_page_data(self.run_id, self.session, registered["token"])
        self.fingerprint = page["choices"][0]["fingerprint"]
        self.approved = ra.approve_trim(self.run_id, self.session, registered["token"],
                                        self.fingerprint, self.result["cleaned_file_path"])

    def age_out(self):
        connection = ra._db()
        row = connection.execute("SELECT record_json FROM review_state WHERE run_id=?",
                                 (self.run_id,)).fetchone()
        record = json.loads(row[0])
        record["created_at"] = (datetime.datetime.now(datetime.timezone.utc)
                                - datetime.timedelta(days=2)).isoformat(timespec="seconds")
        connection.execute("UPDATE review_state SET record_json=? WHERE run_id=?",
                           (json.dumps(record), self.run_id))
        connection.commit()
        connection.close()

    def test_expired_review_offers_no_new_approvals(self):
        self.age_out()
        page = ra.review_page_data(self.run_id, self.session, self.approved["token"])
        self.assertTrue(page["expired"])
        self.assertEqual(page["choices"], [])
        with self.assertRaises(ValueError):
            ra.approve_trim(self.run_id, self.session, self.approved["token"],
                            self.fingerprint, self.approved["output_path"])

    def test_expired_review_can_still_be_undone(self):
        self.age_out()
        page = ra.review_page_data(self.run_id, self.session, self.approved["token"])
        self.assertTrue(page["can_rollback"])
        restored = ra.rollback_review(self.run_id, self.session, self.approved["token"],
                                      self.approved["output_path"])
        self.assertEqual(restored["reverted_cells"], 2)
        self.assertEqual(pd.read_csv(restored["output_path"])["note"].tolist(),
                         ["  hello ", " world "])

    def test_undo_still_requires_the_session_token_and_current_file(self):
        self.age_out()
        with self.assertRaises(ValueError):
            ra.rollback_review(self.run_id, self.session, "wrong-token",
                               self.approved["output_path"])
        with self.assertRaises(ValueError):
            ra.rollback_review(self.run_id, "another-session", self.approved["token"],
                               self.approved["output_path"])
        with self.assertRaises(ValueError):
            ra.rollback_review(self.run_id, self.session, self.approved["token"],
                               self.result["cleaned_file_path"])

    def test_undo_cannot_replay(self):
        first = ra.rollback_review(self.run_id, self.session, self.approved["token"],
                                   self.approved["output_path"])
        with self.assertRaises(ValueError):
            ra.rollback_review(self.run_id, self.session, first["token"],
                               first["output_path"])


if __name__ == "__main__":
    unittest.main()
