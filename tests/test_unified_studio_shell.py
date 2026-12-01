"""Keep all legacy routes on one enterprise Studio navigation + visual system."""
import os
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"

from app import app

_real_isfile = os.path.isfile


class UnifiedShellTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    @patch("app.os.path.isfile", side_effect=lambda path: False if str(path) == "frontend/dist/index.html" else _real_isfile(path))
    def test_all_pages_share_exact_shell(self, _isfile):
        routes = (
            "/", "/home", "/clean", "/engineer", "/analyst",
            "/architect", "/analysis-report", "/architecture-report",
        )
        for route in routes:
            with self.subTest(route=route):
                response = self.client.get(route)
                self.assertEqual(response.status_code, 200, route)
                body = response.text
                self.assertEqual(body.lower().count("<!doctype html>"), 1, route)
                self.assertEqual(body.count('id="studioSideNav"'), 1, route)
                self.assertEqual(body.count('id="studioNavToggle"'), 1, route)
                self.assertEqual(body.count('class="topbar"'), 1, route)
                self.assertEqual(body.count('class="main-area"'), 1, route)
                self.assertIn('href="/static/studio-unified.css"', body, route)
                self.assertIn('data-route="' + route + '"', body, route)
                for href in (
                    "/studio/", "/clean", "/analyst", "/architect",
                    "/analysis-report", "/architecture-report",
                ):
                    self.assertIn('href="' + href + '"', body, route)

    def test_analyst_retains_original_controls_but_not_duplicate_navigation(self):
        response = self.client.get("/analyst")
        self.assertEqual(response.status_code, 200)
        body = response.text
        self.assertEqual(body.count('id="studioSideNav"'), 1)
        self.assertIn('id="question"', body)
        self.assertIn('id="results"', body)
        self.assertIn('function runAnalysis(', body)
        self.assertIn("echarts.min.js", body)
        self.assertIn("nav-item active", body)

    def test_report_highlighting_uses_report_nav(self):
        for url, label in [
            ("/analysis-report", "Analysis report"),
            ("/architecture-report", "Architecture report"),
        ]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertIn('class="nav-item active"', response.text)
            self.assertIn(label, response.text)

    def test_unified_stylesheet_and_private_session_actions(self):
        css = self.client.get("/static/studio-unified.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("--studio-sidebar:#11161f", css.text)
        self.assertIn("studioNavToggle", self.client.get("/analyst").text)

        before = self.client.get("/api/studio/overview")
        self.assertEqual(before.status_code, 200)
        clear = self.client.post("/api/studio/clear-dataset")
        self.assertEqual(clear.status_code, 200)
        self.assertEqual(clear.json().get("status"), "cleared")
        after = self.client.get("/api/studio/overview")
        self.assertIsNone(after.json().get("dataset"))


if __name__ == "__main__":
    unittest.main()
