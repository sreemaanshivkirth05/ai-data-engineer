"""Batch 2: composite keys, exact bounds and opt-in planner safety."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["MODEL_PROVIDER"] = "deterministic"
import pandas as pd
import requests
from fastapi.testclient import TestClient

from app import app
from agents.engineer_agents.cleaning_planner_agent import CleaningPlannerAgent
from agents.engineer_agents.dataset_profiler import DatasetProfilerAgent
from engineer_runtime.business_contracts import evaluate_business_key, evaluate_numeric_range
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline
from data_access.loaders import load_dataset


class KeyAndRangeTests(unittest.TestCase):
    def test_composite_keys_flag_all_members_and_missing_components(self):
        frame = pd.DataFrame({"order_id": ["001", "001", "001", "002", "002", None, "003"],
                              "line": ["1", "2", "1", "1", "1", "1", " "]})
        before = frame.copy(deep=True)
        r = evaluate_business_key(frame, '["order_id","line"]')
        self.assertEqual(r["duplicate_groups"], 2)
        self.assertEqual(r["duplicate_key_rows"], 4)
        self.assertEqual(r["extra_occurrences"], 2)
        self.assertEqual(r["missing_rows"], 2)
        self.assertEqual(r["invalid_rows"], 6)
        self.assertEqual(r["example_candidate_rows"], [1, 3, 4, 5])
        self.assertEqual(r["valid_rows"], 1)
        pd.testing.assert_frame_equal(before, frame)
        self.assertFalse(r["changes_applied"])

    def test_key_comparison_is_case_and_type_sensitive(self):
        frame = pd.DataFrame({"key": pd.Series(["01", "1", 1, True, "A", "a"], dtype=object)})
        self.assertEqual(evaluate_business_key(frame, '["key"]')["invalid_rows"], 0)
        for keys in ('[]', '["key","key"]', '["missing"]', '{"key":1}', '[1]'):
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                evaluate_business_key(frame, keys)

    def test_inclusive_exact_bounds_and_invalid_numeric_text(self):
        frame = pd.DataFrame({"price": ["-1", "0", "19.99", "20.00", "20.01", "NaN", None]})
        r = evaluate_numeric_range(frame, "price", "0", "20.00")
        self.assertEqual(r["valid_rows"], 3)
        self.assertEqual(r["below_minimum"], 1)
        self.assertEqual(r["above_maximum"], 1)
        self.assertEqual(r["unparseable_rows"], 1)
        self.assertEqual(r["missing_rows"], 1)
        self.assertEqual(r["example_invalid_rows"], [1, 5, 6])
        self.assertEqual(r["example_candidate_rows"], [1, 5])
        self.assertEqual(evaluate_numeric_range(frame, "price", "", "20")["below_minimum"], 0)
        for low, high in (("21","20"), ("NaN","20"), ("",""), ("1e1","20")):
            with self.subTest(low=low, high=high), self.assertRaises(ValueError):
                evaluate_numeric_range(frame, "price", low, high)

    def test_key_fields_and_range_field_not_mutated_by_pipeline(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "keys.json"
            path.write_text(json.dumps([{"batch": " A ", "line": "1", "amount": "10.5"},
                                        {"batch": " A ", "line": "1", "amount": "20"}]), encoding="utf-8")
            plan = {"issues": [], "validation_checks": [], "cleaning_steps": [
                {"action": "cast_type", "column": "line", "parameters": {"target_type": "number"}},
                {"action": "cast_type", "column": "amount", "parameters": {"target_type": "number"}},
            ]}
            with patch("engineer_runtime.cleaning_pipeline.CleaningPlannerAgent.run", return_value=plan):
                r = run_cleaning_pipeline(str(path), business_contracts={
                    "business_keys": '["batch","line"]', "range_column": "amount", "range_max": "15"})
            self.assertEqual(r["cleaning_summary"]["applied_steps"], 0)
            self.assertEqual(r["reviewable_suggestions"], [])
            self.assertEqual(r["rows_after_cleaning"], 2)
            self.assertEqual(r["business_contracts"][0]["duplicate_key_rows"], 2)
            self.assertEqual(r["business_contracts"][1]["above_maximum"], 1)
            output = load_dataset(r["cleaned_file_path"]).dataframe
            self.assertEqual(output.loc[0, "batch"], " A ")
            self.assertEqual(output.loc[0, "line"], "1")
            self.assertEqual(output.loc[0, "amount"], "10.5")


class PlannerSafetyTests(unittest.TestCase):
    def setUp(self):
        self.profile = DatasetProfilerAgent(df=pd.DataFrame({
            "amount": ["10.5", "20", None],
            "region": ["North", "South", "N/A"],
            "email": ["person@example.com", "a@example.com", "b@example.com"],
        })).run()["profile"]

    def test_default_never_initializes_provider(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER": "huggingface"}):
            with patch("agents.engineer_agents.cleaning_planner_agent.HuggingFaceClient") as client:
                plan = CleaningPlannerAgent().run(self.profile, "private instructions")
        client.assert_not_called()
        self.assertEqual(plan["planner_status"]["reason"], "ai_not_enabled")
        self.assertFalse(any(s["action"] in {"fill_missing", "clip_outliers"} for s in plan["cleaning_steps"]))

    def _run_mock(self, response=None, error=None):
        with patch.dict(os.environ, {"MODEL_PROVIDER": "ollama"}):
            with patch("agents.engineer_agents.cleaning_planner_agent.OllamaClient") as mock:
                mock.return_value.generate.return_value = response
                mock.return_value.generate.side_effect = error
                plan = CleaningPlannerAgent(allow_ai=True).run(self.profile, "SECRET INSTRUCTIONS")
                prompt = mock.return_value.generate.call_args.args[0]
                return plan, prompt

    def test_malformed_and_timeout_fall_back_without_raw_details(self):
        for response in ("not JSON", '{"issues":[],"issues":[],"cleaning_steps":[],"validation_checks":[]}',
                         '{"issues":{},"cleaning_steps":[],"validation_checks":[]}',
                         'prefix {"issues":[],"cleaning_steps":[],"validation_checks":[]}'):
            with self.subTest(response=response):
                result, _ = self._run_mock(response)
                self.assertEqual(result["planner_status"]["mode"], "deterministic")
                self.assertEqual(result["planner_status"]["reason"], "provider_or_response_error")
        result, prompt = self._run_mock(error=requests.Timeout("PRIVATE ERROR"))
        self.assertEqual(result["planner_status"]["mode"], "deterministic")
        self.assertNotIn("PRIVATE ERROR", str(result))
        self.assertNotIn("SECRET INSTRUCTIONS", prompt)
        self.assertNotIn("person@example.com", prompt)
        self.assertNotIn('"email"', prompt)
        self.assertNotIn('"sample_values"', prompt)
        self.assertNotIn('"stats"', prompt)
        self.assertIn("placeholder_candidate_count", prompt)

    def test_parameters_preserved_and_limit_reported(self):
        steps = [{"action": "cast_type", "column": "amount", "parameters": {"target_type": "string"}, "reason": "Review representation"}]
        steps += [{"action": "standardize_text", "column": "region", "parameters": {"style": "lower", "test": i}, "reason": "Review mapping"} for i in range(30)]
        response = json.dumps({"issues": [], "cleaning_steps": steps + [steps[0]], "validation_checks": []})
        result, _ = self._run_mock(response)
        self.assertEqual(result["planner_status"]["mode"], "ai")
        self.assertEqual(len(result["cleaning_steps"]), 25)
        self.assertEqual(result["planner_status"]["omitted_steps"], 6)
        self.assertEqual(result["cleaning_steps"][0]["parameters"], {"target_type": "string"})
        self.assertEqual(result["cleaning_steps"][2]["parameters"]["test"], 1)

    def test_placeholder_detection_beyond_first_five_values(self):
        profile = DatasetProfilerAgent(df=pd.DataFrame({"region": ["North"] * 8 + ["UNKNOWN"]})).run()["profile"]
        self.assertEqual(profile["columns"][0]["placeholder_candidate_count"], 1)
        result = CleaningPlannerAgent().run(profile)
        self.assertTrue(any(i["issue_type"] == "invalid_placeholder_values" for i in result["issues"]))


class BatchTwoUiTests(unittest.TestCase):
    def test_key_range_and_planner_results_in_cleaner_and_overview(self):
        client = TestClient(app)
        html = client.get("/clean").text
        self.assertIn('name="business_keys"', html)
        self.assertIn('name="range_max"', html)
        self.assertIn('name="allow_ai_planner"', html)
        response = client.post("/clean", files={
            "dataset": ("keys.csv", b"order_id,line,amount\n001,1,10\n001,1,30\n002,2,-1\n", "text/csv")
        }, data={"business_keys": '["order_id","line"]', "range_column": "amount",
                 "range_min": "0", "range_max": "20"})
        self.assertEqual(response.status_code, 200, response.text[-1000:])
        for label in ("Business-key uniqueness check", "Numeric range check", "No rows removed", "No clipping", "No AI request made"):
            self.assertIn(label, response.text)
        run = client.get("/api/studio/overview").json()["latest_cleaning_run"]
        self.assertEqual(run["business_contracts"][0]["duplicate_key_rows"], 2)
        self.assertEqual(run["business_contracts"][1]["above_maximum"], 1)
        self.assertEqual(run["business_contracts"][1]["below_minimum"], 1)
        self.assertEqual(run["planner_status"]["reason"], "ai_not_enabled")
        self.assertTrue(run["validation_passed"])
        self.assertFalse(run["changes_applied"])

    def test_opt_in_provider_failure_is_visible(self):
        client = TestClient(app)
        with patch.dict(os.environ, {"MODEL_PROVIDER": "ollama"}):
            with patch("agents.engineer_agents.cleaning_planner_agent.OllamaClient") as model:
                model.return_value.generate.side_effect = requests.Timeout("private")
                response = client.post("/clean", files={
                    "dataset": ("timeout.csv", b"region,amount\nNorth,10\nSouth,20\n", "text/csv")
                }, data={"allow_ai_planner": "true"})
        self.assertEqual(response.status_code, 200, response.text[-1000:])
        self.assertIn("deterministic fallback used", response.text)
        status = client.get("/api/studio/overview").json()["latest_cleaning_run"]["planner_status"]
        self.assertTrue(status["requested_ai"])
        self.assertEqual(status["mode"], "deterministic")


if __name__ == "__main__":
    unittest.main()
