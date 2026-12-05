"""The provider seam: one factory, and Gemini's response handling.

Gemini is not reachable from CI, so the transport is mocked. What is tested
here is our handling of its answers, not Google's uptime.
"""
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import requests

from agents.engineer_agents.cleaning_planner_agent import CleaningPlannerAgent
from agents.engineer_agents.dataset_profiler import DatasetProfilerAgent
from llm import CHAT_PROVIDERS, NoModelConfigured, get_client, provider_name
from llm.gemini_client import GeminiClient, _extract_text

KEY = {"GEMINI_API_KEY": "test-key-not-a-real-one"}


def _response(status=200, payload=None):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(payload or {}).encode()
    return response


def _answer(text, finish="STOP"):
    return {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}]}


class FactoryDispatchTests(unittest.TestCase):
    def test_each_provider_builds_its_own_client(self):
        for provider, expected in (("gemini", "GeminiClient"),
                                   ("ollama", "OllamaClient"),
                                   ("huggingface", "HuggingFaceClient")):
            with self.subTest(provider=provider):
                env = {"MODEL_PROVIDER": provider, "HF_TOKEN": "x", **KEY}
                with patch.dict(os.environ, env):
                    self.assertEqual(type(get_client()).__name__, expected)

    def test_deterministic_is_a_setting_not_a_typo(self):
        """It must be distinguishable from a misconfiguration.

        The cleaner runs happily without a model; Analysis cannot. Separate
        exception types are what let one fall back and the other explain.
        """
        with patch.dict(os.environ, {"MODEL_PROVIDER": "deterministic"}):
            with self.assertRaises(NoModelConfigured) as caught:
                get_client()
        self.assertIn("gemini", str(caught.exception))

    def test_unknown_provider_names_the_valid_ones(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER": "gpt4all"}):
            with self.assertRaises(ValueError) as caught:
                get_client()
        for provider in CHAT_PROVIDERS:
            self.assertIn(provider, str(caught.exception))

    def test_default_is_the_free_provider(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MODEL_PROVIDER", None)
            self.assertEqual(provider_name(), "gemini")

    def test_provider_name_tolerates_stray_whitespace_and_case(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER": "  Gemini \n"}):
            self.assertEqual(provider_name(), "gemini")

    def test_pinned_model_reaches_the_client(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER": "gemini", **KEY}):
            self.assertEqual(get_client(model="gemini-2.5-pro").model, "gemini-2.5-pro")

    def test_every_client_accepts_a_token_bound(self):
        """The planner passes max_tokens; a provider that ignores it must still take it."""
        env = {"HF_TOKEN": "x", **KEY}
        for provider in ("gemini", "ollama", "huggingface"):
            with self.subTest(provider=provider):
                with patch.dict(os.environ, {"MODEL_PROVIDER": provider, **env}):
                    client = get_client()
                import inspect
                self.assertIn("max_tokens",
                              inspect.signature(client.generate).parameters)


class GeminiResponseTests(unittest.TestCase):
    def test_missing_key_says_where_to_get_one(self):
        with patch.dict(os.environ, {}, clear=False):
            for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
                os.environ.pop(name, None)
            with self.assertRaises(ValueError) as caught:
                GeminiClient()
        self.assertIn("aistudio.google.com", str(caught.exception))

    def test_answer_is_returned(self):
        with patch.dict(os.environ, KEY):
            with patch("requests.post", return_value=_response(200, _answer("the plan"))):
                self.assertEqual(GeminiClient().generate("hi"), "the plan")

    def test_multi_part_answers_are_joined(self):
        payload = {"candidates": [{"content": {"parts": [{"text": "one "}, {"text": "two"}]}}]}
        with patch.dict(os.environ, KEY):
            with patch("requests.post", return_value=_response(200, payload)):
                self.assertEqual(GeminiClient().generate("hi"), "one two")

    def test_key_is_sent_as_a_header_not_a_query_string(self):
        """A key in the URL lands in server logs and proxy history."""
        with patch.dict(os.environ, KEY):
            with patch("requests.post", return_value=_response(200, _answer("x"))) as post:
                GeminiClient().generate("hi")
        url = post.call_args.args[0]
        self.assertNotIn("test-key-not-a-real-one", url)
        self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"],
                         "test-key-not-a-real-one")

    def test_rate_limit_and_bad_key_are_told_apart(self):
        for status, expected in ((429, "rate limit"), (403, "API key"), (401, "API key")):
            with self.subTest(status=status):
                with patch.dict(os.environ, KEY):
                    with patch("requests.post", return_value=_response(status, {})):
                        with self.assertRaises(RuntimeError) as caught:
                            GeminiClient().generate("hi")
                self.assertIn(expected.lower(), str(caught.exception).lower())

    def test_empty_answers_name_their_cause(self):
        """A blocked or truncated answer is HTTP 200 with no text.

        Reporting "empty response" for these would hide why they were empty.
        """
        cases = (
            ({"promptFeedback": {"blockReason": "SAFETY"}}, "SAFETY"),
            (_answer("", finish="MAX_TOKENS"), "output limit"),
            (_answer("", finish="RECITATION"), "RECITATION"),
            ({"candidates": []}, "no answer"),
        )
        for payload, expected in cases:
            with self.subTest(expected=expected):
                with self.assertRaises(RuntimeError) as caught:
                    _extract_text(payload)
                self.assertIn(expected, str(caught.exception))


class PlannerUsesTheFactoryTests(unittest.TestCase):
    """Regression: the planner had its own hardcoded provider list.

    Any provider outside {ollama, huggingface} fell through to the
    deterministic plan and reported "unsupported_provider" — so switching to
    Gemini would have silently turned AI planning off with the UI still
    saying AI was requested.
    """

    def setUp(self):
        self.profile = DatasetProfilerAgent(df=pd.DataFrame({
            "amount": ["10.5", "20", None],
            "region": ["North", "South", "N/A"],
        })).run()["profile"]

    def test_gemini_reaches_the_provider(self):
        plan = json.dumps({"issues": [], "cleaning_steps": [], "validation_checks": []})
        with patch.dict(os.environ, {"MODEL_PROVIDER": "gemini", **KEY}):
            with patch("agents.engineer_agents.cleaning_planner_agent.get_client") as factory:
                factory.return_value.generate.return_value = plan
                result = CleaningPlannerAgent(allow_ai=True).run(self.profile)
        factory.assert_called_once()
        self.assertEqual(result["planner_status"]["mode"], "ai")
        self.assertEqual(result["planner_status"]["diagnostic"], "validated_response")

    def test_deterministic_still_plans_without_a_model(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER": "deterministic"}):
            result = CleaningPlannerAgent(allow_ai=True).run(self.profile)
        self.assertEqual(result["planner_status"]["mode"], "deterministic")
        self.assertEqual(result["planner_status"]["diagnostic"], "unsupported_provider")
        self.assertTrue(result["cleaning_steps"] or result["issues"])


if __name__ == "__main__":
    unittest.main()
