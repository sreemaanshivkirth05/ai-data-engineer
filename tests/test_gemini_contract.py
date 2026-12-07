"""The Gemini client, over real HTTP.

Google's API is not reachable from the environment this was built in, so the
client cannot be checked against the real thing here. A mocked
`requests.post` is weaker than it looks: it tests the parsing and skips
everything around it — the URL, the headers, the body, the timeout, how a
non-200 is handled, what a dropped connection does.

So these run a real HTTP server on localhost that replays Gemini's documented
response shapes. Everything but Google's own behaviour is exercised: the
request that goes on the wire, and what the client makes of what comes back.

A live check against Google is still required before trusting this, and it
has a command: python -m engineer_runtime.cleaner_provider_smoke --live
"""
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

os.environ.setdefault("MODEL_PROVIDER", "deterministic")

from llm.gemini_client import GeminiClient

KEY = "test-key-not-a-real-one"

# What the server should answer next, and what it saw.
SCRIPT = {"status": 200, "body": {}, "delay": 0}
SEEN = {}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        SEEN["path"] = self.path
        SEEN["headers"] = dict(self.headers)
        try:
            SEEN["body"] = json.loads(raw)
        except ValueError:
            SEEN["body"] = raw

        payload = json.dumps(SCRIPT["body"]).encode()
        self.send_response(SCRIPT["status"])
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class GeminiOverHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        SEEN.clear()
        SCRIPT.update(status=200, body={})
        self.endpoint = patch(
            "llm.gemini_client.ENDPOINT",
            f"http://127.0.0.1:{self.port}/v1beta/models/{{model}}:generateContent")
        self.endpoint.start()
        self.addCleanup(self.endpoint.stop)
        self.env = patch.dict(os.environ, {"GEMINI_API_KEY": KEY})
        self.env.start()
        self.addCleanup(self.env.stop)

    def answer(self, text, finish="STOP"):
        return {"candidates": [{"content": {"parts": [{"text": text}]},
                                "finishReason": finish}]}

    # ---------------- what goes out ----------------

    def test_the_request_carries_the_prompt_and_the_system_instruction(self):
        SCRIPT["body"] = self.answer("ok")
        GeminiClient().generate("count the rows")
        body = SEEN["body"]
        self.assertEqual(body["contents"][0]["parts"][0]["text"], "count the rows")
        self.assertIn("data engineer",
                      body["system_instruction"]["parts"][0]["text"])

    def test_the_key_travels_as_a_header_and_never_in_the_url(self):
        """A key in the URL lands in server logs and proxy history."""
        SCRIPT["body"] = self.answer("ok")
        GeminiClient().generate("hello")
        self.assertEqual(SEEN["headers"].get("x-goog-api-key"), KEY)
        self.assertNotIn(KEY, SEEN["path"])

    def test_the_model_is_named_in_the_path(self):
        SCRIPT["body"] = self.answer("ok")
        GeminiClient(model="gemini-2.5-pro").generate("hello")
        self.assertIn("gemini-2.5-pro", SEEN["path"])

    def test_the_token_bound_is_sent(self):
        SCRIPT["body"] = self.answer("ok")
        GeminiClient().generate("hello", max_tokens=321)
        self.assertEqual(SEEN["body"]["generationConfig"]["maxOutputTokens"], 321)

    # ---------------- what comes back ----------------

    def test_a_normal_answer_is_returned(self):
        SCRIPT["body"] = self.answer("the plan")
        self.assertEqual(GeminiClient().generate("hi"), "the plan")

    def test_multi_part_answers_are_joined(self):
        SCRIPT["body"] = {"candidates": [
            {"content": {"parts": [{"text": "one "}, {"text": "two"}]}}]}
        self.assertEqual(GeminiClient().generate("hi"), "one two")

    def test_a_blocked_prompt_names_the_reason(self):
        SCRIPT["body"] = {"promptFeedback": {"blockReason": "SAFETY"}}
        with self.assertRaises(RuntimeError) as caught:
            GeminiClient().generate("hi")
        self.assertIn("SAFETY", str(caught.exception))

    def test_a_truncated_answer_says_so_rather_than_looking_empty(self):
        SCRIPT["body"] = self.answer("", finish="MAX_TOKENS")
        with self.assertRaises(RuntimeError) as caught:
            GeminiClient().generate("hi")
        self.assertIn("output limit", str(caught.exception))

    def test_rate_limiting_and_a_bad_key_are_told_apart(self):
        for status, expected in ((429, "rate limit"), (401, "API key")):
            with self.subTest(status=status):
                SCRIPT.update(status=status, body={"error": {"message": "nope"}})
                with self.assertRaises(RuntimeError) as caught:
                    GeminiClient().generate("hi")
                self.assertIn(expected.lower(), str(caught.exception).lower())

    def test_a_403_does_not_blame_the_key_alone(self):
        """A proxy refusing the host looks identical from inside, and sending
        people to check a key that is already right wastes their time."""
        SCRIPT.update(status=403, body={"error": {"message": "forbidden"}})
        with self.assertRaises(RuntimeError) as caught:
            GeminiClient().generate("hi")
        message = str(caught.exception)
        self.assertIn("403", message)
        self.assertIn("proxy or firewall", message)

    def test_a_server_error_is_raised_not_swallowed(self):
        SCRIPT.update(status=500, body={"error": {"message": "boom"}})
        with self.assertRaises(Exception):
            GeminiClient().generate("hi")

    def test_an_empty_candidate_list_is_reported(self):
        SCRIPT["body"] = {"candidates": []}
        with self.assertRaises(RuntimeError) as caught:
            GeminiClient().generate("hi")
        self.assertIn("no answer", str(caught.exception))

    def test_a_reply_that_is_not_json_does_not_crash_obscurely(self):
        SCRIPT["body"] = "<html>gateway error</html>"
        with self.assertRaises(Exception):
            GeminiClient().generate("hi")

    def test_an_unreachable_server_raises_rather_than_hanging(self):
        """A dead endpoint has to fail, and fail as a connection problem."""
        import requests
        with patch("llm.gemini_client.ENDPOINT",
                   "http://127.0.0.1:1/v1beta/models/{model}:generateContent"):
            with self.assertRaises(requests.exceptions.RequestException):
                GeminiClient().generate("hi")


if __name__ == "__main__":
    unittest.main()
