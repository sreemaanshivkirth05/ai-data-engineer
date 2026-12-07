"""Several declarations in one run.

A run used to carry one date column, one category mapping, one decimal rule.
A real file usually needs more than one, and the rest were deferred to a run
nobody went back and did — so a file with two date columns could never be
finished. These check that a run can now carry a declaration for every column
that needs one, and that the limits which remain are the ones that have a
reason.
"""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app
from engineer_runtime.cleaning_requests import contract_from_answers

TWO_DATES = (b"order_id,signup_date,ship_date,amount\n"
             b"A100,03/04/2026,05/06/2026,10.5\n"
             b"A101,11/12/2025,01/02/2026,20.25\n"
             b"A102,07/08/2026,09/10/2026,30.75\n")


class ContractBuildingTests(unittest.TestCase):
    def test_two_date_columns_both_survive(self):
        contract, column, fmt, unusable = contract_from_answers({
            "ambiguous_date:signup_date": {"date_order": "DMY"},
            "ambiguous_date:ship_date": {"date_order": "DMY"},
        })
        self.assertEqual(column, "ship_date")  # sorted order; the first of two
        self.assertEqual(fmt, "DD/MM/YYYY")
        carried = [item["column"] for item in contract["date_declarations"]]
        self.assertEqual(carried, ["signup_date"])
        self.assertEqual(unusable, [])

    def test_two_decimal_columns_both_survive(self):
        contract, _, _, unusable = contract_from_answers({
            "type_mismatch:amount": {"precision": "10", "scale": "2"},
            "type_mismatch:tax": {"precision": "8", "scale": "4"},
        })
        self.assertEqual(contract["decimal_column"], "amount")
        self.assertEqual([item["decimal_column"] for item in contract["declarations"]],
                         ["tax"])
        self.assertEqual(unusable, [])

    def test_different_kinds_on_different_columns_all_survive(self):
        contract, column, _, unusable = contract_from_answers({
            "ambiguous_date:signup_date": {"date_order": "MDY"},
            "type_mismatch:amount": {"precision": "10", "scale": "2"},
            "blank_string:status": {"placeholders": ["N/A"]},
        })
        self.assertEqual(column, "signup_date")
        self.assertEqual(contract["decimal_column"], "amount")
        self.assertEqual(contract["missing_column"], "status")
        self.assertEqual(unusable, [])

    def test_two_declarations_on_one_column_is_refused_and_said_to_be(self):
        """Two contracts on one column need a joint output policy that does
        not exist, so the second must be reported rather than fight the
        first."""
        _, _, _, unusable = contract_from_answers({
            "type_mismatch:amount": {"precision": "10", "scale": "2"},
            "blank_string:amount": {"placeholders": ["N/A"]},
        })
        self.assertEqual(len(unusable), 1)
        self.assertIn("already applies to this column", unusable[0]["reason"])

    def test_an_answer_missing_its_detail_is_simply_not_a_declaration(self):
        contract, column, _, unusable = contract_from_answers({
            "type_mismatch:amount": {"precision": "", "scale": ""},
            "ambiguous_date:signup_date": {},
        })
        self.assertEqual(contract["decimal_column"], "")
        self.assertEqual(column, "")

    def test_no_answers_produces_an_empty_contract(self):
        contract, column, fmt, unusable = contract_from_answers({})
        self.assertEqual(column, "")
        self.assertEqual(fmt, "")
        self.assertEqual(unusable, [])
        self.assertNotIn("declarations", contract)


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, {
            "PRIVATE_CLEANING_REVIEW_DIR": root.name,
            "PRIVATE_SESSION_DIR": os.path.join(root.name, "state"),
            "PRIVATE_CLEANER_JOB_DIR": os.path.join(root.name, "jobs"),
            "ENVIRONMENT": "development",
        })
        env.start()
        self.addCleanup(env.stop)
        os.makedirs(os.path.join(root.name, "state"), exist_ok=True)
        self.client = TestClient(app)

    def plan(self, answers):
        reply = self.client.post(
            "/api/studio/plan",
            files={"dataset": ("two.csv", TWO_DATES, "text/csv")},
            data={"request_text": "fix the dates", "answers": json.dumps(answers)})
        self.assertEqual(reply.status_code, 200, reply.text[:500])
        return reply.json()["plan"]

    def test_both_date_columns_become_approvable_in_one_run(self):
        """The whole point: one run, every column that needed an answer."""
        plan = self.plan({
            "ambiguous_date:signup_date": {"date_order": "DMY"},
            "ambiguous_date:ship_date": {"date_order": "DMY"},
        })
        dates = {item["column"]: item for item in plan["decisions"]
                 if item["type"] == "ambiguous_date"}
        for column in ("signup_date", "ship_date"):
            with self.subTest(column=column):
                self.assertEqual(dates[column]["state"], "ready", dates[column]["reason"])
                self.assertTrue(dates[column]["fingerprint"])

    def test_nothing_is_deferred_when_both_can_be_carried(self):
        plan = self.plan({
            "ambiguous_date:signup_date": {"date_order": "DMY"},
            "ambiguous_date:ship_date": {"date_order": "DMY"},
        })
        self.assertEqual(plan["deferred_answers"], [])

    def test_answering_one_still_leaves_the_other_asking(self):
        plan = self.plan({"ambiguous_date:signup_date": {"date_order": "DMY"}})
        dates = {item["column"]: item for item in plan["decisions"]
                 if item["type"] == "ambiguous_date"}
        self.assertEqual(dates["signup_date"]["state"], "ready")
        self.assertEqual(dates["ship_date"]["state"], "blocked")
        self.assertIsNotNone(dates["ship_date"]["answer_form"])


if __name__ == "__main__":
    unittest.main()
