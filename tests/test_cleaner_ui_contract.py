"""Backend-to-frontend Cleaner presentation contract and simplicity regressions."""
import os
import unittest
from unittest.mock import patch

os.environ["MODEL_PROVIDER"] = "deterministic"

from fastapi.testclient import TestClient
from app import app
from engineer_runtime.cleaning_contract import CONTRACT_VERSION


class CleanerUiContractTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def upload(self):
        payload = b"customer_id,region,order_date\n001,North,01/02/2026\n002,north,03/04/2026\n"
        return self.client.post(
            "/clean",
            files={"dataset": ("cleaner_contract.csv", payload, "text/csv")},
            data={"business_requirements": "Preserve IDs and flag ambiguous dates"},
        )

    def test_cleaner_get_is_compact_and_uses_shared_shell(self):
        response = self.client.get("/clean")
        self.assertEqual(response.status_code, 200)
        html = response.text
        self.assertIn('class="cleaner-simple"', html)
        self.assertIn('id="studioSideNav"', html)
        self.assertIn('href="/static/cleaner-simple.css"', html)
        self.assertIn('name="dataset"', html)
        self.assertIn('name="business_requirements"', html)
        self.assertIn("Analyze &amp; validate file", html)
        self.assertNotIn("Cleaned dataset ready", html)
        css = self.client.get("/static/cleaner-simple.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn(".cleaner-stats", css.text)

    def test_newest_run_is_visible_in_html_and_studio_api(self):
        response = self.upload()
        self.assertEqual(response.status_code, 200, response.text[:500])
        html = response.text
        self.assertIn("Transformation review", html)
        self.assertIn("no changes applied", html)
        self.assertIn("require review", html)
        self.assertIn("Source quality findings", html)
        self.assertIn("ambiguous date", html)
        self.assertIn("Business quality not rated", html)
        self.assertIn("Business quality: unassessed", html)
        self.assertIn("Technical details", html)
        self.assertNotIn("Cleaning quality: High", html)
        self.assertNotIn("Cleaned dataset ready", html)

        overview = self.client.get("/api/studio/overview")
        self.assertEqual(overview.status_code, 200)
        self.assertEqual(overview.headers.get("cache-control"), "no-store")
        body = overview.json()
        self.assertIsNotNone(body.get("dataset"))
        run = body["latest_cleaning_run"]
        self.assertEqual(run["schema_version"], CONTRACT_VERSION)
        self.assertEqual(run["status"], "validated_pending_review")
        self.assertTrue(run["validation_passed"])
        self.assertFalse(run["quality_assessed"])
        self.assertFalse(run["can_approve"])
        self.assertEqual(run["business_quality"], "not_assessed")
        self.assertFalse(run["changes_applied"])
        self.assertGreater(run["review_required_steps"], 0)
        self.assertIn(run["headline"], html)
        self.assertIn(run["run_id"], html)
        self.assertNotIn("Preserve IDs and flag ambiguous dates", str(run))
        self.assertNotIn("001", str(run))
        self.assertNotIn("North", str(run))

    def test_real_safe_conversion_is_visible_in_jinja_and_react_api(self):
        import json
        plan = {
            "issues": [],
            "validation_checks": [],
            "cleaning_steps": [{
                "action": "cast_type",
                "column": "amount",
                "parameters": {"target_type": "number"},
                "reason": "Verified exact numeric text",
            }],
        }
        payload = json.dumps([
            {"customer_id": "001", "amount": "10.5"},
            {"customer_id": "002", "amount": "20"},
        ]).encode("utf-8")
        with patch("engineer_runtime.cleaning_pipeline.CleaningPlannerAgent.run", return_value=plan):
            response = self.client.post(
                "/clean",
                files={"dataset": ("exact_cast.json", payload, "application/json")},
                data={"business_requirements": "Keep IDs untouched"},
            )
        self.assertEqual(response.status_code, 200, response.text[-1300:])
        self.assertIn("Cells converted", response.text)
        self.assertIn("safe-cast-v1", response.text)
        self.assertIn("Validated output", response.text)
        latest = self.client.get("/api/studio/overview").json()["latest_cleaning_run"]
        self.assertEqual(latest["converted_cells"], 2)
        self.assertEqual(latest["execution_engine"], "safe-cast-v1")
        self.assertEqual(latest["applied_steps"], 1)
        self.assertEqual(latest["status"], "validated")
        self.assertTrue(latest["changes_applied"])
        self.assertFalse(latest["quality_assessed"])

    def test_rejected_upload_is_visible_but_preserves_active_dataset(self):
        self.assertEqual(self.upload().status_code, 200)
        previous = self.client.get("/api/studio/overview").json()["dataset"]
        malformed = b'{"id":"001"}\nnot-json\n'
        response = self.client.post(
            "/clean",
            files={"dataset": ("broken.jsonl", malformed, "application/json")},
            data={"business_requirements": ""},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("Cleaning failed", response.text)
        state = self.client.get("/api/studio/overview").json()
        self.assertEqual(state["dataset"], previous)
        self.assertEqual(state["latest_cleaning_run"]["status"], "failed")
        self.assertFalse(state["latest_cleaning_run"]["validation_passed"])
        self.assertIsNone(state["latest_cleaning_run"]["run_id"])

    def test_clear_dataset_also_clears_latest_cleaner_run(self):
        self.assertEqual(self.upload().status_code, 200)
        self.assertIsNotNone(
            self.client.get("/api/studio/overview").json()["latest_cleaning_run"]
        )
        cleared = self.client.post("/api/studio/clear-dataset")
        self.assertEqual(cleared.status_code, 200)
        state = self.client.get("/api/studio/overview").json()
        self.assertIsNone(state["dataset"])
        self.assertIsNone(state["latest_cleaning_run"])


if __name__ == "__main__":
    unittest.main()
