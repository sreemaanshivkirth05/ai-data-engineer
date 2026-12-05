"""JSON API consumed by the React Studio (frontend/src/lib/api.ts).

These guard the contract the React app depends on: public shapes with no server
paths, JSON (never HTML) errors, and the same approval gates as the Jinja pages.
"""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app, json_safe

PADDED = (b"order_id,status,units\n"
          b"A100,  active,3\nA101,Closed ,5\nA102,active,2\nA103, active ,7\nA104,Closed,1\n")
REVIEWABLE = {"enable_reviewed_corrections": "true", "category_column": "status",
              "category_allowed": '["Active","Closed"]', "category_mappings": '{"active":"Active"}'}


class StudioJsonApiTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, {
            "PRIVATE_CLEANING_REVIEW_DIR": root.name,
            # Its own queue: the job queue has a shared capacity, so without
            # this one test's queued jobs make another test's enqueue fail.
            "PRIVATE_CLEANER_JOB_DIR": os.path.join(root.name, "jobs"),
            "ENVIRONMENT": "development"})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)

    def clean(self, name="padded.csv", payload=PADDED, **data):
        return self.client.post("/api/studio/clean",
                                files={"dataset": (name, payload, "text/csv")}, data=data)

    def review(self):
        response = self.client.get("/api/studio/clean/review")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    # ---------- serialization ----------

    def test_json_safe_removes_non_finite_numbers_and_unknown_types(self):
        cleaned = json_safe({"a": float("nan"), "b": [float("inf"), 1.5], "c": object()})
        self.assertIsNone(cleaned["a"])
        self.assertEqual(cleaned["b"], [None, 1.5])
        self.assertIsInstance(cleaned["c"], str)

    def test_clean_payload_is_strictly_serializable(self):
        body = self.clean(**REVIEWABLE)
        self.assertEqual(body.status_code, 200, body.text[:600])
        # allow_nan=False fails on NaN/Infinity, which no browser JSON parser accepts.
        json.dumps(body.json(), allow_nan=False)

    # ---------- cleaning ----------

    def test_clean_returns_public_json_without_server_paths(self):
        response = self.clean(**REVIEWABLE)
        self.assertEqual(response.status_code, 200, response.text[:600])
        body = response.json()
        self.assertEqual(body["cleaning_ui"]["status"], "validated_pending_review")
        self.assertEqual(body["download_url"], "/download-cleaned-dataset")
        for private in ("original_dataset_path", "cleaned_file_path", "reviewable_suggestions"):
            self.assertNotIn(private, body)
        self.assertNotIn("path", body["dataset"])
        self.assertTrue(body["cleaning_ui"]["can_approve"])
        overview = self.client.get("/api/studio/overview").json()
        self.assertEqual(overview["latest_cleaning_run"]["run_id"], body["cleaning_ui"]["run_id"])

    def test_clean_forwards_every_contract_field(self):
        with patch("app.run_cleaning_pipeline", side_effect=ValueError("stop")) as pipeline:
            self.clean(decimal_column="units", decimal_precision="10", decimal_scale="2",
                       business_keys='["order_id"]', range_column="units", range_min="0",
                       range_max="10", missing_required="true", allow_ai_planner="true",
                       **REVIEWABLE)
        contracts = pipeline.call_args.kwargs["business_contracts"]
        self.assertEqual(contracts["decimal_column"], "units")
        self.assertEqual(contracts["business_keys"], '["order_id"]')
        self.assertEqual(contracts["range_max"], "10")
        self.assertTrue(contracts["missing_required"])
        self.assertTrue(contracts["enable_reviewed_corrections"])
        self.assertTrue(pipeline.call_args.kwargs["allow_ai_planner"])

    def test_clean_rejection_is_json_and_marks_run_failed(self):
        response = self.clean("broken.csv", b"a,b\n1,2,3\n")
        self.assertEqual(response.status_code, 422)
        self.assertIn("error", response.json())
        self.assertNotIn("<html", response.text.lower())
        run = self.client.get("/api/studio/overview").json()["latest_cleaning_run"]
        self.assertEqual(run["status"], "failed")

    # ---------- review, approval and rollback ----------

    def test_review_round_trip_applies_once_and_records_audit(self):
        self.clean(**REVIEWABLE)
        review = self.review()
        self.assertTrue(review["choices"])
        choice = review["choices"][0]
        form = {"run_id": review["run_id"], "rule_fingerprint": choice["fingerprint"],
                "review_token": review["token"], "confirm": "yes"}
        applied = self.client.post("/api/studio/clean/review/apply", data=form)
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertTrue(applied.json()["run"]["changes_applied"])
        # A replayed approval must be refused, not applied twice.
        replay = self.client.post("/api/studio/clean/review/apply", data=form)
        self.assertEqual(replay.status_code, 409)
        self.assertEqual(len(self.review()["events"]), 1)

    def test_review_rollback_restores_the_original_export(self):
        self.clean(**REVIEWABLE)
        review = self.review()
        self.client.post("/api/studio/clean/review/apply", data={
            "run_id": review["run_id"], "rule_fingerprint": review["choices"][0]["fingerprint"],
            "review_token": review["token"], "confirm": "yes"})
        current = self.review()
        self.assertTrue(current["can_rollback"])
        rolled = self.client.post("/api/studio/clean/review/rollback", data={
            "run_id": current["run_id"], "review_token": current["token"], "confirm": "yes"})
        self.assertEqual(rolled.status_code, 200, rolled.text)
        run = rolled.json()["run"]
        self.assertTrue(run["rolled_back"])
        self.assertEqual(run["approved_cells"], 0)

    def test_review_requires_explicit_confirmation(self):
        self.clean(**REVIEWABLE)
        review = self.review()
        for confirm in ("", "no"):
            blocked = self.client.post("/api/studio/clean/review/apply", data={
                "run_id": review["run_id"], "rule_fingerprint": review["choices"][0]["fingerprint"],
                "review_token": review["token"], "confirm": confirm})
            self.assertEqual(blocked.status_code, 409)

    def test_review_rejects_a_foreign_session(self):
        self.clean(**REVIEWABLE)
        self.assertEqual(TestClient(app).get("/api/studio/clean/review").status_code, 404)

    def test_review_endpoints_respect_the_approver_role(self):
        self.clean(**REVIEWABLE)
        with patch("app.approval_permitted", return_value=False):
            self.assertEqual(self.client.get("/api/studio/clean/review").status_code, 403)
            denied = self.client.post("/api/studio/clean/review/apply", data={
                "run_id": "x", "rule_fingerprint": "y", "review_token": "z", "confirm": "yes"})
            self.assertEqual(denied.status_code, 403)

    # ---------- dataset ----------

    def test_upload_dataset_rejects_unreadable_files(self):
        bad = self.client.post("/api/studio/dataset",
                               files={"file": ("x.csv", b"a,b\n1,2,3\n", "text/csv")})
        self.assertEqual(bad.status_code, 422)
        ok = self.client.post("/api/studio/dataset",
                              files={"file": ("ok.csv", b"a,b\n1,2\n3,4\n", "text/csv")})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertNotIn("path", ok.json()["dataset"])
        self.assertEqual(self.client.get("/api/studio/overview").json()["dataset"]["rows"], 2)

    # ---------- queued jobs ----------

    def test_jobs_listing_exposes_limits_and_a_review_token(self):
        body = self.client.get("/api/studio/jobs").json()
        self.assertEqual(body["jobs"], [])
        self.assertTrue(body["review_token"])
        self.assertGreater(body["limits"]["file_bytes"], 0)
        self.assertTrue(body["can_review"])

    def test_job_enqueue_rejects_unsupported_types_and_queues_csv(self):
        bad = self.client.post("/api/studio/jobs",
                               files={"dataset": ("x.xlsx", b"PK\x03\x04", "application/vnd.ms-excel")})
        self.assertEqual(bad.status_code, 422)
        self.assertIn("error", bad.json())
        queued = self.client.post("/api/studio/jobs",
                                  files={"dataset": ("big.csv", PADDED, "text/csv")},
                                  data={"separator": ",", "business_keys": '["order_id"]'})
        self.assertEqual(queued.status_code, 200, queued.text)
        job_id = queued.json()["job_id"]
        jobs = self.client.get("/api/studio/jobs").json()["jobs"]
        self.assertEqual(jobs[0]["id"], job_id)
        self.assertEqual(jobs[0]["state"], "queued")
        # The queued scan must not become the session's active dataset.
        self.assertIsNone(self.client.get("/api/studio/overview").json()["dataset"])
        cancelled = self.client.post(f"/api/studio/jobs/{job_id}/cancel", data={"confirm": "yes"})
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertTrue(self.client.get("/api/studio/jobs").json()["jobs"][0]["cancel_requested"])

    def test_job_cancel_and_approve_require_confirmation(self):
        self.assertEqual(self.client.post("/api/studio/jobs/missing/cancel",
                                          data={"confirm": ""}).status_code, 409)
        self.assertEqual(self.client.post("/api/studio/jobs/missing/cancel",
                                          data={"confirm": "yes"}).status_code, 404)
        token = self.client.get("/api/studio/jobs").json()["review_token"]
        stale = self.client.post("/api/studio/jobs/missing/approve",
                                 data={"review_token": "wrong", "confirm": "yes"})
        self.assertEqual(stale.status_code, 409)
        missing = self.client.post("/api/studio/jobs/missing/approve",
                                   data={"review_token": token, "confirm": "yes"})
        self.assertEqual(missing.status_code, 409)
        with patch("app.approval_permitted", return_value=False):
            denied = self.client.post("/api/studio/jobs/missing/approve",
                                      data={"review_token": token, "confirm": "yes"})
        self.assertEqual(denied.status_code, 403)

    # ---------- architecture and reports ----------

    def test_design_and_reports_use_public_shape(self):
        fake = {"ingestion_strategy": "ING", "security_governance": "SEC", "cost_estimation": "COST",
                "mermaid_diagram": "flowchart LR\nA-->B", "data_contract": "DC", "storage_layout": "ST",
                "orchestration": "OR", "domain": "retail", "rag_context": "SECRET-CONTEXT"}
        with patch("app.run_architect_pipeline", return_value=dict(fake)):
            response = self.client.post("/api/studio/design", data={"requirements": "retail"})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["pipeline_architecture"], body["security"], body["cost"], body["diagram"]),
                         ("ING", "SEC", "COST", "flowchart LR\nA-->B"))
        self.assertNotIn("rag_context", body)
        reports = self.client.get("/api/studio/reports").json()
        self.assertEqual(reports["architecture"]["storage"], "ST")
        self.assertNotIn("raw_result", reports["architecture"])
        self.assertNotIn("shared_dataset", reports["architecture"])
        self.assertIsNone(reports["analysis"])

    def test_design_failure_is_json(self):
        with patch("app.run_architect_pipeline", side_effect=RuntimeError("model unavailable")):
            response = self.client.post("/api/studio/design", data={"requirements": "x"})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["error"], "model unavailable")

    def test_studio_responses_are_never_cached(self):
        for path in ("/api/studio/overview", "/api/studio/jobs", "/api/studio/reports"):
            self.assertEqual(self.client.get(path).headers["cache-control"], "no-store", path)

    # ---------- SPA shell ----------

    def test_spa_deep_links_do_not_shadow_assets(self):
        built = os.path.isfile("frontend/dist/index.html")
        deep = self.client.get("/studio/cleaner")
        self.assertEqual(deep.status_code, 200 if built else 503)
        if built:
            self.assertIn("text/html", deep.headers["content-type"])
            # A missing asset must 404, never fall back to the HTML shell.
            self.assertEqual(self.client.get("/studio/assets/missing.js").status_code, 404)

    # ---------- the Jinja routes the refactor touched ----------

    def test_jinja_routes_still_work_after_refactor(self):
        page = self.client.post("/clean", files={"dataset": ("p.csv", PADDED, "text/csv")},
                                data=REVIEWABLE)
        self.assertEqual(page.status_code, 200)
        self.assertIn("text/html", page.headers["content-type"])
        review_page = self.client.get("/clean/review")
        self.assertEqual(review_page.status_code, 200)
        # A rejected upload must clear the review it would otherwise leave behind.
        bad = self.client.post("/clean", files={"dataset": ("b.csv", b"a,b\n1,2,3\n", "text/csv")})
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(self.client.get("/clean/review").status_code, 404)


if __name__ == "__main__":
    unittest.main()
