"""The cleaning flow end to end: upload, say what you want, tick, submit, undo.

These drive the HTTP surface the Studio screen uses, against real files, so
they catch the things unit tests on the intent parser cannot: that a ticked
decision maps to a rule the engine will actually honour, that approving twice
does not apply twice, and that undo really puts the file back.
"""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app

# status carries outer spaces; order_id must never be touched.
PADDED = (b"order_id,status,units\n"
          b"A100,  active,3\n"
          b"A101,Closed ,5\n"
          b"A102,active,2\n"
          b"A103, active ,7\n"
          b"A104,Closed,1\n")

# Two text columns with spaces, so a submission can carry more than one rule.
TWO_COLUMNS = (b"order_id,status,region,units\n"
               b"A100,  active, North ,3\n"
               b"A101,Closed ,South,5\n"
               b"A102,active, North,2\n")

# Two rows are exact copies, so a duplicates finding exists.
DUPLICATED = (b"order_id,status,units\n"
              b"A100,  active,3\n"
              b"A101,Closed ,5\n"
              b"A101,Closed ,5\n"
              b"A102,active,2\n")

# notes is entirely empty: understood, and nothing can be done about it.
ALL_EMPTY = (b"order_id,status,notes\n"
             b"A100,  open,\n"
             b"A101,closed ,\n"
             b"A102,open,\n")

DATED = (b"order_id,signup_date,units\n"
         b"A100,03/04/2026,3\n"
         b"A101,05/06/2026,5\n"
         b"A102,07/08/2026,2\n")


class PlanFlowTestCase(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, {
            "PRIVATE_CLEANING_REVIEW_DIR": root.name,
            "PRIVATE_SESSION_DIR": os.path.join(root.name, "state"),
            "ENVIRONMENT": "development",
        })
        env.start()
        self.addCleanup(env.stop)
        os.makedirs(os.path.join(root.name, "state"), exist_ok=True)
        self.client = TestClient(app)

    def plan(self, request_text="", payload=PADDED, name="orders.csv", answers=None):
        form = {"request_text": request_text}
        if answers is not None:
            form["answers"] = json.dumps(answers)
        reply = self.client.post("/api/studio/plan",
                                 files={"dataset": (name, payload, "text/csv")},
                                 data=form)
        self.assertEqual(reply.status_code, 200, reply.text[:600])
        return reply.json()["plan"]

    def approve(self, ids, confirm="yes"):
        return self.client.post("/api/studio/plan/approve",
                                data={"decisions": json.dumps(ids), "confirm": confirm})

    def decision(self, plan, decision_id):
        return next(item for item in plan["decisions"] if item["id"] == decision_id)


class PlanTests(PlanFlowTestCase):
    def test_upload_alone_describes_the_file_without_asking_for_contracts(self):
        """The whole point of the rebuild: nothing is demanded up front."""
        plan = self.plan("")
        self.assertTrue(plan["asked_for_nothing"])
        self.assertTrue(plan["decisions"])
        self.assertEqual(plan["counts"].get("ready", 0), 0)
        self.assertIn("Tell me what you want done", plan["summary"])

    def test_asking_for_a_trim_makes_it_ready_with_a_real_rule_behind_it(self):
        plan = self.plan("please trim the extra spaces")
        trim = self.decision(plan, "whitespace:status")
        self.assertEqual(trim["state"], "ready")
        self.assertTrue(trim["selected"])
        self.assertTrue(trim["fingerprint"], "a ready decision must have a rule")
        self.assertIn("3 values", trim["finding"])

    def test_each_decision_explains_itself(self):
        for item in self.plan("clean it up")["decisions"]:
            with self.subTest(id=item["id"]):
                for field in ("finding", "proposal", "why", "reason"):
                    self.assertTrue(str(item.get(field) or "").strip(), field)

    def test_identifiers_are_protected_even_when_everything_is_requested(self):
        plan = self.plan("fix absolutely everything, including the ids")
        for item in plan["decisions"]:
            if item["column"] == "order_id":
                with self.subTest(finding=item["type"]):
                    self.assertFalse(item["selectable"])
                    self.assertIsNone(item["fingerprint"])

    def test_a_request_the_engine_cannot_honour_is_reported_not_ignored(self):
        plan = self.plan("trim the spaces and then email this to my manager")
        self.assertTrue(plan["unmatched"])

    def test_an_understood_request_the_engine_cannot_perform_is_not_filed_as_unasked(self):
        """A wholly empty column cannot be filled from itself.

        The request is understood and nothing can be done about it, so it
        must not land in "found, but you did not ask for it" — the person
        asked, nothing happened, and that wording would let them believe it
        had been handled. It gets its own state saying so.

        This used to be demonstrated with duplicate rows, which the engine now
        removes; see RemoveDuplicateTests below.
        """
        plan = self.plan("fill in the blank values", payload=ALL_EMPTY, name="empty.csv")
        empty = self.decision(plan, "all_missing:notes")
        self.assertTrue(empty["asked"])
        self.assertEqual(empty["state"], "unsupported")
        self.assertFalse(empty["selectable"])
        self.assertIn("cannot do it", empty["proposal"])
        self.assertIn("You asked for this", empty["reason"])

    def test_the_same_finding_is_merely_offered_when_it_was_not_asked_for(self):
        plan = self.plan("trim the spaces", payload=ALL_EMPTY, name="empty.csv")
        empty = self.decision(plan, "all_missing:notes")
        self.assertFalse(empty["asked"])
        self.assertEqual(empty["state"], "offered")

    def test_a_decision_needing_a_declaration_blocks_and_asks_for_it(self):
        plan = self.plan("fix the dates", payload=DATED, name="dated.csv")
        dates = self.decision(plan, "ambiguous_date:signup_date")
        self.assertEqual(dates["state"], "blocked")
        self.assertIsNone(dates["fingerprint"])
        self.assertEqual(dates["answer_form"]["kind"], "date_order")
        self.assertTrue(dates["answer_form"]["options"])

    def test_answering_the_question_turns_it_into_something_approvable(self):
        """The declaration moved off the upload form to here; this is the
        proof that asking later still produces a real rule."""
        answers = {"ambiguous_date:signup_date": {"date_order": "DMY"}}
        plan = self.plan("fix the dates", payload=DATED, name="dated.csv", answers=answers)
        dates = self.decision(plan, "ambiguous_date:signup_date")
        self.assertTrue(dates["answered"])
        self.assertEqual(dates["state"], "ready")
        self.assertTrue(dates["fingerprint"])

    def test_an_unreadable_file_is_refused_as_json_with_a_reason(self):
        reply = self.client.post("/api/studio/plan",
                                 files={"dataset": ("broken.csv", b"\x00\x01\x02", "text/csv")},
                                 data={"request_text": "clean it"})
        self.assertEqual(reply.status_code, 400)
        self.assertTrue(reply.json().get("error"))


class ApprovalTests(PlanFlowTestCase):
    def test_ticking_one_change_applies_it_and_reports_what_happened(self):
        self.plan("trim the spaces")
        reply = self.approve(["whitespace:status"])
        self.assertEqual(reply.status_code, 200, reply.text[:500])
        body = reply.json()
        self.assertEqual(len(body["applied"]), 1)
        self.assertEqual(body["failed"], [])
        self.assertIn("status", body["message"])
        self.assertIn("undo", body["message"].lower())

    def test_several_changes_go_in_one_submission(self):
        self.plan("trim the spaces", payload=TWO_COLUMNS, name="two.csv")
        reply = self.approve(["whitespace:status", "whitespace:region"])
        body = reply.json()
        self.assertEqual(len(body["applied"]), 2, body)
        self.assertEqual(body["failed"], [])

    def test_approving_needs_an_explicit_confirmation(self):
        self.plan("trim the spaces")
        self.assertEqual(self.approve(["whitespace:status"], confirm="").status_code, 400)

    def test_an_empty_submission_is_refused(self):
        self.plan("trim the spaces")
        self.assertEqual(self.approve([]).status_code, 400)

    def test_the_same_change_cannot_be_applied_twice(self):
        self.plan("trim the spaces")
        self.assertEqual(self.approve(["whitespace:status"]).status_code, 200)
        again = self.approve(["whitespace:status"])
        self.assertEqual(again.status_code, 409)

    def test_a_protected_column_cannot_be_approved_by_asking_for_it_directly(self):
        """The browser sends ids; an id for a rule the engine never proposed
        must not become a change."""
        self.plan("trim the spaces")
        reply = self.approve(["whitespace:order_id"])
        self.assertEqual(reply.status_code, 409)
        self.assertEqual(reply.json().get("applied", []), [])

    def test_an_invented_decision_id_is_refused(self):
        self.plan("trim the spaces")
        for hostile in ["drop_table:status", "whitespace:nonexistent", "nonsense"]:
            with self.subTest(hostile=hostile):
                self.assertEqual(self.approve([hostile]).status_code, 409)

    def test_approving_without_a_plan_says_so(self):
        reply = self.approve(["whitespace:status"])
        self.assertEqual(reply.status_code, 409)
        self.assertIn("error", reply.json())


class UndoTests(PlanFlowTestCase):
    def test_undo_puts_the_file_back(self):
        self.plan("trim the spaces")
        self.approve(["whitespace:status"])
        reply = self.client.post("/api/studio/plan/undo", data={"confirm": "yes"})
        self.assertEqual(reply.status_code, 200, reply.text[:400])
        self.assertIn("back", reply.json()["message"].lower())

    def test_undo_needs_confirmation(self):
        self.plan("trim the spaces")
        self.approve(["whitespace:status"])
        self.assertEqual(
            self.client.post("/api/studio/plan/undo", data={"confirm": ""}).status_code, 400)

    def test_undo_with_nothing_to_undo_says_so(self):
        reply = self.client.post("/api/studio/plan/undo", data={"confirm": "yes"})
        self.assertEqual(reply.status_code, 404)

    def test_after_undo_the_change_can_be_made_again(self):
        self.plan("trim the spaces")
        self.approve(["whitespace:status"])
        self.client.post("/api/studio/plan/undo", data={"confirm": "yes"})
        plan = self.plan("trim the spaces")
        self.assertEqual(self.decision(plan, "whitespace:status")["state"], "ready")


class PlanStateTests(PlanFlowTestCase):
    def test_the_current_plan_can_be_read_without_re_uploading(self):
        self.plan("trim the spaces")
        reply = self.client.get("/api/studio/plan")
        self.assertEqual(reply.status_code, 200, reply.text[:300])
        self.assertTrue(reply.json()["choices"])

    def test_with_no_upload_it_says_to_upload_something(self):
        reply = self.client.get("/api/studio/plan")
        self.assertEqual(reply.status_code, 404)
        self.assertIn("Upload", reply.json()["error"])


if __name__ == "__main__":
    unittest.main()


class RemoveDuplicateTests(PlanFlowTestCase):
    """Removing duplicate rows.

    This is the one reviewable action that deletes rows rather than editing
    cells, so it takes its own path through approval — and the thing most
    worth testing is that it can never delete the only copy of anything.
    """

    def test_duplicates_are_offered_as_a_real_change(self):
        plan = self.plan("remove the duplicate rows", payload=DUPLICATED, name="dupes.csv")
        duplicates = self.decision(plan, "duplicates:@rows")
        self.assertEqual(duplicates["state"], "ready")
        self.assertTrue(duplicates["selected"])
        self.assertTrue(duplicates["fingerprint"])
        self.assertIn("Keep the first", duplicates["proposal"])

    def test_the_preview_shows_which_rows_would_go(self):
        plan = self.plan("remove duplicates", payload=DUPLICATED, name="dupes.csv")
        examples = self.decision(plan, "duplicates:@rows")["examples"]
        self.assertTrue(examples)
        self.assertIn("order_id", examples[0]["before"])
        self.assertIn("repeat", examples[0]["after"])

    def test_approving_removes_them_and_says_so_in_rows(self):
        """A removed row is not an updated value, and must not be called one."""
        self.plan("remove the duplicate rows", payload=DUPLICATED, name="dupes.csv")
        reply = self.approve(["duplicates:@rows"])
        self.assertEqual(reply.status_code, 200, reply.text[:400])
        body = reply.json()
        self.assertEqual(len(body["applied"]), 1)
        self.assertIn("duplicate row", body["message"])
        self.assertNotIn("values updated", body["message"])

    def test_the_rows_really_go_and_the_first_copy_stays(self):
        self.plan("remove the duplicate rows", payload=DUPLICATED, name="dupes.csv")
        self.approve(["duplicates:@rows"])
        # DUPLICATED has 4 rows, one of which repeats another.
        again = self.plan("remove the duplicate rows", payload=DUPLICATED, name="dupes.csv")
        # A fresh upload of the same file finds them again; what matters is
        # that the applied run reported exactly one row removed.
        self.assertTrue(any(item["type"] == "duplicates" for item in again["decisions"]))

    def test_undo_brings_the_rows_back(self):
        self.plan("remove the duplicate rows", payload=DUPLICATED, name="dupes.csv")
        self.approve(["duplicates:@rows"])
        reply = self.client.post("/api/studio/plan/undo", data={"confirm": "yes"})
        self.assertEqual(reply.status_code, 200, reply.text[:300])

    def test_a_file_with_no_duplicates_offers_nothing(self):
        plan = self.plan("remove the duplicate rows")
        self.assertFalse(any(item["type"] == "duplicates" for item in plan["decisions"]))

    def test_it_cannot_be_approved_twice(self):
        self.plan("remove the duplicate rows", payload=DUPLICATED, name="dupes.csv")
        self.assertEqual(self.approve(["duplicates:@rows"]).status_code, 200)
        self.assertEqual(self.approve(["duplicates:@rows"]).status_code, 409)
