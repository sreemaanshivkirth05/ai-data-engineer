"""Authenticated Studio accounts and role-bound Cleaner reviews."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["MODEL_PROVIDER"] = "deterministic"
from fastapi.testclient import TestClient
from app import app


class StudioAccessTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        config = {name: {"token_sha256": hashlib.sha256(token.encode()).hexdigest(), "role": role}
                  for name, token, role in (("reviewer", "test-reviewer-token", "approver"),
                                            ("analyst", "test-analyst-token", "analyst"))}
        env = patch.dict(os.environ, {"CLEANER_AUTH_ACCOUNTS": json.dumps(config),
                                      "PRIVATE_CLEANING_REVIEW_DIR": root.name,
                                      "PRIVATE_CLEANER_JOB_DIR": str(self.root / "jobs"),
                                      "ENVIRONMENT": "development"})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.approver = ("reviewer", "test-reviewer-token")
        self.analyst = ("analyst", "test-analyst-token")

    def upload(self, auth):
        return self.client.post("/clean", auth=auth, files={
            "dataset": ("role.csv", b"id,region\n001, North \n002,South\n", "text/csv")
        })

    def test_anonymous_and_wrong_credentials_rejected(self):
        self.assertEqual(self.client.get("/clean").status_code, 401)
        self.assertEqual(self.client.get("/api/studio/overview", auth=("reviewer", "wrong")).status_code, 401)
        self.assertEqual(self.client.get("/clean", auth=self.approver).status_code, 200)

    def test_analyst_can_validate_but_cannot_approve(self):
        response = self.upload(self.analyst)
        self.assertEqual(response.status_code, 200, response.text[-1000:])
        state = self.client.get("/api/studio/overview", auth=self.analyst).json()
        self.assertFalse(state["studio_access"]["can_review"])
        self.assertFalse(state["latest_cleaning_run"]["can_approve"])
        self.assertEqual(self.client.get("/clean/review", auth=self.analyst).status_code, 403)
        self.assertEqual(self.client.post("/clean/review/apply", auth=self.analyst,
            data={"run_id":"fake", "rule_fingerprint":"fake", "review_token":"fake", "confirm":"yes"}).status_code, 403)

    def test_approver_identity_audited_and_account_switch_isolated(self):
        reply = self.upload(self.approver)
        self.assertEqual(reply.status_code, 200, reply.text[-1000:])
        page = self.client.get("/clean/review", auth=self.approver)
        self.assertEqual(page.status_code, 200, page.text)
        self.assertIn("authenticated_account:reviewer", page.text)
        fields = {name: re.search(r'name="' + name + r'" value="([^"]+)"', page.text).group(1)
                  for name in ("run_id", "rule_fingerprint", "review_token")}
        result = self.client.post("/clean/review/apply", auth=self.approver,
                                  data={**fields, "confirm":"yes"}, follow_redirects=False)
        self.assertEqual(result.status_code, 303, result.text)
        with sqlite3.connect(self.root / "audit.sqlite3") as connection:
            self.assertEqual(connection.execute("SELECT actor_kind FROM approval_events").fetchone()[0],
                             "authenticated_account:reviewer")
        # Same browser cookie, different account: no shared data or review.
        state = self.client.get("/api/studio/overview", auth=self.analyst).json()
        self.assertIsNone(state["dataset"])
        self.assertIsNone(state["latest_cleaning_run"])
        self.assertEqual(self.client.get("/download-cleaned-dataset", auth=self.analyst).status_code, 404)

    def test_cross_origin_mutations_rejected(self):
        result = self.client.post("/clean", auth=self.approver,
            headers={"Origin":"https://untrusted.example"},
            files={"dataset": ("x.csv", b"region\nNorth\n", "text/csv")})
        self.assertEqual(result.status_code, 403)

    def test_job_access_isolated_after_account_switch_and_rotation(self):
        response = self.client.post("/clean/jobs", auth=self.approver, files={
            "dataset": ("x.csv", b"id,amount\n001,10\n", "text/csv")}, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        ident = self.client.get("/api/clean/jobs", auth=self.approver).json()["jobs"][0]["id"]
        from engineer_runtime import cleaner_jobs
        cleaner_jobs.run_once()
        self.assertEqual(self.client.get(f"/clean/jobs/{ident}/report", auth=self.approver).status_code, 200)
        saved_cookies = dict(self.client.cookies)
        self.assertEqual(self.client.get("/api/clean/jobs", auth=self.analyst).json()["jobs"], [])
        self.assertEqual(self.client.get(f"/clean/jobs/{ident}/report", auth=self.analyst).status_code, 404)
        config = json.loads(os.environ["CLEANER_AUTH_ACCOUNTS"])
        config["reviewer"]["token_sha256"] = hashlib.sha256(b"rotated-token").hexdigest()
        with patch.dict(os.environ, {"CLEANER_AUTH_ACCOUNTS": json.dumps(config)}):
            self.client.cookies.clear()
            self.client.cookies.update(saved_cookies)
            self.assertEqual(self.client.get("/api/clean/jobs", auth=self.approver).status_code, 401)
            self.assertEqual(self.client.get("/api/clean/jobs", auth=("reviewer", "rotated-token")).json()["jobs"], [])

    def test_analyst_cannot_queue_or_release_corrections(self):
        response = self.client.post("/clean/jobs/correction", auth=self.analyst, files={
            "dataset": ("x.csv", b"id,region\n001,\n", "text/csv")},
            data={"fill_column": "region", "fill_value": "Unknown", "confirm": "yes"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.post("/clean/jobs/fake/approve", auth=self.analyst,
                                         data={"confirm": "yes"}).status_code, 403)
        self.assertEqual(self.client.get("/api/clean/jobs", auth=self.analyst).json()["jobs"], [])

    def test_unconfigured_production_denied(self):
        """Production never answers an unauthenticated request with data.

        This used to be a 503: with no Basic accounts configured there was no
        way to sign in, so the only safe answer was that the service was
        unavailable. Now there is a login form, so the same refusal is a 401
        pointing at it. What matters, and is asserted here, is that no data
        comes back and the caller is told to sign in.
        """
        with patch.dict(os.environ, {"ENVIRONMENT": "production", "CLEANER_AUTH_ACCOUNTS": ""}):
            reply = self.client.get("/api/studio/overview")
        self.assertEqual(reply.status_code, 401)
        self.assertEqual(reply.json()["login_url"], "/login")
        self.assertNotIn("latest_cleaning_run", reply.text)


if __name__ == "__main__":
    unittest.main()
