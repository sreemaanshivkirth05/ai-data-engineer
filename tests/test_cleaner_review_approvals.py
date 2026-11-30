"""Phase 2D: browser-session approvals and auditable whitespace corrections."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app
from data_access.loaders import load_dataset
from engineer_runtime.review_approvals import (
    POLICY_VERSION, manifest_path, propose_whitespace_rules, register_review,
    review_page_data, approve_trim, list_run_events,
)


class ReviewRuleTests(unittest.TestCase):
    def test_only_safe_unprotected_text_whitespace_is_proposed(self):
        frame = pd.DataFrame({
            "customer_id": [" 001 ", " 002 "],
            "name": [" Alice ", " Bob "],
            "region": [" North ", "South "],
            "notes": [" person@example.com ", "Other"],
            "account_balance": ["10.50", "20.25"],
            "plain": [" =1+1 ", "hello"],
            "blank": ["   ", " \t "],
        })
        rules = propose_whitespace_rules(frame)
        self.assertEqual([s["column"] for s in rules], ["region"])
        self.assertEqual(rules[0]["parameters"]["policy_version"], POLICY_VERSION)
        self.assertEqual(frame.loc[0, "region"], " North ")
        self.assertEqual(frame.loc[0, "customer_id"], " 001 ")

    def test_low_volume_sensitive_values_block_entire_review_column(self):
        frame = pd.DataFrame({
            "notes": [" North ", " hello ", " alice@example.org ", "Test"]
        })
        self.assertEqual(propose_whitespace_rules(frame), [])

    def test_risky_operations_remain_review_only_even_when_planned(self):
        from engineer_runtime.cleaning_pipeline import apply_cleaning_steps
        frame = pd.DataFrame({"region": [" North ", " South "]})
        steps = [
            {"action": "trim_whitespace", "column": "region",
             "parameters": {"mode": "outer_spaces", "policy_version": POLICY_VERSION}},
            {"action": "remove_duplicates", "column": None},
            {"action": "fill_missing", "column": "region"},
        ]
        result, log = apply_cleaning_steps(frame, steps)
        pd.testing.assert_frame_equal(result, frame)
        self.assertTrue(all(item["status"] == "review_required" for item in log))


class ReviewApprovalRouteTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        env_patch = patch.dict(os.environ, {
            "PRIVATE_CLEANING_REVIEW_DIR": self.dir.name
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.client = TestClient(app)

    def upload(self):
        response = self.client.post(
            "/clean",
            files={
                "dataset": (
                    "review_source.csv",
                    b"customer_id,region,amount\n001, North ,10\n002,South,20\n",
                    "text/csv",
                ),
            },
            data={"business_requirements": "Preserve identifiers"},
        )
        self.assertEqual(response.status_code, 200, response.text[-1100:])
        return response

    def review_form(self):
        response = self.client.get("/clean/review")
        self.assertEqual(response.status_code, 200, response.text[-1100:])
        html = response.text
        values = {}
        for name in ("run_id", "review_token", "rule_fingerprint"):
            found = re.search(r'name="' + name + r'" value="([^"]+)"', html)
            self.assertIsNotNone(found, name)
            values[name] = found.group(1)
        return html, values

    def test_approved_trim_updates_output_session_and_private_audit(self):
        page = self.upload()
        self.assertIn("Review 1 safe whitespace rule(s)", page.text)
        html, fields = self.review_form()
        self.assertIn("Review proposed corrections", html)
        self.assertIn("North", html)
        self.assertIn("Requires approval", html)
        self.assertIn('name="confirm"', html)
        initial = self.client.get("/api/studio/overview").json()
        self.assertEqual(initial["latest_cleaning_run"]["schema_version"], 2)
        self.assertTrue(initial["latest_cleaning_run"]["can_approve"])
        self.assertEqual(initial["latest_cleaning_run"]["reviewable_steps"], 1)
        self.assertFalse(initial["latest_cleaning_run"]["changes_applied"])

        record_before = json.loads(Path(manifest_path(fields["run_id"])).read_text())
        source_path = Path(record_before["source_path"])
        source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
        initial_export = Path(record_before["output_path"])
        self.assertTrue(initial_export.exists())

        approved = self.client.post(
            "/clean/review/apply", data={**fields, "confirm": "yes"},
            follow_redirects=False,
        )
        self.assertEqual(approved.status_code, 303, approved.text)
        self.assertEqual(approved.headers["location"], "/clean/review?applied=1")
        after = self.client.get("/api/studio/overview").json()
        summary = after["latest_cleaning_run"]
        self.assertEqual(summary["approved_steps"], 1)
        self.assertEqual(summary["approved_cells"], 1)
        self.assertEqual(summary["applied_steps"], initial["latest_cleaning_run"]["applied_steps"] + 1)
        self.assertFalse(summary["can_approve"])
        self.assertTrue(summary["changes_applied"])
        self.assertIn("reviewed correction applied", summary["headline"])
        self.assertNotIn(" North ", str(summary))
        self.assertEqual(after["dataset"]["rows"], 2)

        record = json.loads(Path(manifest_path(fields["run_id"])).read_text())
        self.assertNotEqual(record["output_path"], str(initial_export))
        self.assertTrue(initial_export.exists())  # never overwrite old version
        updated = load_dataset(record["output_path"]).dataframe
        self.assertEqual(updated.loc[0, "region"], "North")
        self.assertEqual(updated.loc[1, "region"], "South")
        self.assertEqual(hashlib.sha256(source_path.read_bytes()).hexdigest(), source_hash)

        downloaded = self.client.get("/download-cleaned-dataset")
        self.assertEqual(downloaded.status_code, 200)
        self.assertIn(b"001,North,10", downloaded.content)

        db_path = Path(self.dir.name) / "audit.sqlite3"
        connection = sqlite3.connect(db_path)
        try:
            rows = connection.execute(
                "SELECT actor_kind, changed_cells, change_log_path, policy_version "
                "FROM approval_events WHERE run_id=?", (fields["run_id"],)
            ).fetchall()
        finally:
            connection.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "anonymous_session")
        self.assertEqual(rows[0][1], 1)
        self.assertEqual(rows[0][3], POLICY_VERSION)
        changes = Path(rows[0][2]).read_text(encoding="utf-8")
        self.assertIn('"before_digest"', changes)
        self.assertIn('"after_digest"', changes)
        self.assertNotIn(" North ", changes)
        self.assertNotIn('"old_value"', changes)

        review_again = self.client.get("/clean/review?applied=1")
        self.assertEqual(review_again.status_code, 200)
        self.assertIn("Reviewed correction applied", review_again.text)
        self.assertIn("Approval history", review_again.text)
        self.assertNotIn("Approve and apply 1 cell edits", review_again.text)
        self.assertIn("reviewed correction applied", self.client.get("/clean").text)

        repeated = self.client.post("/clean/review/apply", data={**fields, "confirm": "yes"})
        self.assertEqual(repeated.status_code, 409)

    def test_cross_session_and_unconfirmed_requests_blocked(self):
        self.upload()
        _, fields = self.review_form()
        missing_confirmation = self.client.post("/clean/review/apply", data=fields)
        self.assertEqual(missing_confirmation.status_code, 409)

        outsider = TestClient(app)
        self.assertEqual(
            outsider.post("/clean/review/apply", data={**fields, "confirm": "yes"}).status_code, 409
        )
        invalid = self.client.post(
            "/clean/review/apply",
            data={**fields, "rule_fingerprint": "0"*64, "confirm": "yes"},
        )
        self.assertEqual(invalid.status_code, 409)
        self.assertEqual(self.client.get("/clean/review").status_code, 200)

    def test_source_or_output_tampering_blocks_approval(self):
        self.upload()
        _, fields = self.review_form()
        record = json.loads(Path(manifest_path(fields["run_id"])).read_text())
        original = Path(record["source_path"])
        original.write_bytes(original.read_bytes() + b"003,West,30\n")
        reply = self.client.post("/clean/review/apply", data={**fields, "confirm": "yes"})
        self.assertEqual(reply.status_code, 409)
        self.assertIn("Source changed", reply.text)

    def test_clear_dataset_disables_review_controls(self):
        self.upload()
        self.assertEqual(self.client.get("/clean/review").status_code, 200)
        self.assertEqual(self.client.post("/api/studio/clear-dataset").status_code, 200)
        self.assertEqual(self.client.get("/clean/review").status_code, 404)
        overview = self.client.get("/api/studio/overview").json()
        self.assertIsNone(overview["latest_cleaning_run"])


if __name__ == "__main__":
    unittest.main()
