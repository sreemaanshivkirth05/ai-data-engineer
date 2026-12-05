"""The blanket defences, and the things that must never leak.

These are not a substitute for the checks inside the application. They are
what stops a mistake elsewhere from becoming an incident, so they are tested
as deliberately as the features.
"""
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app
from engineer_runtime import security_headers, user_accounts

CSV = b"order_id,status\nA1,open\nA2,closed\n"


class HeaderTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_the_studio_cannot_be_framed(self):
        """It has buttons that apply and approve changes to data. Framed,
        those clicks can be stolen."""
        for path in ("/login", "/signup"):
            with self.subTest(path=path):
                headers = self.client.get(path).headers
                self.assertEqual(headers["x-frame-options"], "DENY")
                self.assertIn("frame-ancestors 'none'", headers["content-security-policy"])

    def test_content_types_are_not_guessed(self):
        self.assertEqual(self.client.get("/login").headers["x-content-type-options"], "nosniff")

    def test_scripts_may_only_come_from_this_origin(self):
        policy = self.client.get("/login").headers["content-security-policy"]
        self.assertIn("script-src 'self'", policy)
        self.assertNotIn("'unsafe-eval'", policy)
        # Inline scripts are allowed by hash, never by blanket permission.
        self.assertNotIn("script-src 'self' 'unsafe-inline'", policy)

    def test_inline_scripts_are_allowed_by_hash(self):
        """The theme script has to run before paint, so it cannot move to a
        file. Its hash is computed from the file, so it cannot drift."""
        hashes = security_headers.inline_script_hashes()
        self.assertTrue(hashes)
        policy = self.client.get("/login").headers["content-security-policy"]
        for digest in hashes:
            self.assertIn(digest, policy)

    def test_urls_are_not_leaked_to_other_sites(self):
        self.assertEqual(self.client.get("/login").headers["referrer-policy"], "same-origin")

    def test_headers_are_on_error_responses_too(self):
        """A 401 or a redirect is still a response an attacker can reach."""
        with patch.dict(os.environ, {"STUDIO_ALLOW_ANONYMOUS": "false",
                                     "CLEANER_AUTH_ACCOUNTS": ""}):
            reply = TestClient(app).get("/api/studio/overview")
        self.assertEqual(reply.status_code, 401)
        self.assertEqual(reply.headers["x-frame-options"], "DENY")

    def test_transport_security_is_production_only(self):
        self.assertNotIn("strict-transport-security", self.client.get("/login").headers)
        with patch.dict(os.environ, {"ENVIRONMENT": "production",
                                     "SESSION_SECRET_KEY": "x" * 40}):
            reply = TestClient(app).get("/login")
        self.assertIn("max-age=", reply.headers["strict-transport-security"])


class CookieTests(unittest.TestCase):
    def test_the_session_cookie_is_not_readable_by_scripts(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        with patch.dict(os.environ, {"PRIVATE_USER_DB": os.path.join(root.name, "u.db"),
                                     "STUDIO_ALLOW_ANONYMOUS": "false",
                                     "CLEANER_AUTH_ACCOUNTS": ""}):
            with patch.object(user_accounts, "SCRYPT_N", 2 ** 8):
                client = TestClient(app)
                reply = client.post("/signup", data={
                    "email": "cookie@example.com",
                    "password": "a-long-enough-passphrase",
                    "confirm_password": "a-long-enough-passphrase"},
                    follow_redirects=False)
        header = reply.headers.get("set-cookie", "")
        self.assertIn("httponly", header.lower())
        self.assertIn("samesite=lax", header.lower())


class CrossOriginTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_a_write_from_another_site_is_refused(self):
        reply = self.client.post("/api/studio/clean",
                                 files={"dataset": ("a.csv", CSV, "text/csv")},
                                 headers={"origin": "https://evil.example.com"})
        self.assertEqual(reply.status_code, 403)

    def test_a_write_marked_cross_site_by_the_browser_is_refused(self):
        reply = self.client.post("/api/studio/clean",
                                 files={"dataset": ("a.csv", CSV, "text/csv")},
                                 headers={"sec-fetch-site": "cross-site"})
        self.assertEqual(reply.status_code, 403)

    def test_a_same_origin_write_is_allowed(self):
        reply = self.client.post("/api/studio/clean",
                                 files={"dataset": ("a.csv", CSV, "text/csv")},
                                 headers={"sec-fetch-site": "same-origin"})
        self.assertNotEqual(reply.status_code, 403)


class LeakTests(unittest.TestCase):
    """What must never appear in a response."""

    def setUp(self):
        self.client = TestClient(app)

    def test_server_paths_are_not_returned_to_the_browser(self):
        reply = self.client.post("/api/studio/clean",
                                 files={"dataset": ("leak.csv", CSV, "text/csv")})
        self.assertEqual(reply.status_code, 200, reply.text[:300])
        for marker in ("/home/", "C:\\", "datasets/", "private/"):
            self.assertNotIn(marker, reply.text, f"{marker} leaked into the response")

    def test_a_rejected_upload_does_not_describe_the_server(self):
        reply = self.client.post("/api/studio/clean",
                                 files={"dataset": ("bad.csv", b"\x00\x01\x02", "text/csv")})
        self.assertGreaterEqual(reply.status_code, 400)
        self.assertNotIn("Traceback", reply.text)
        self.assertNotIn("/home/", reply.text)

    def test_the_api_never_answers_html_for_an_error(self):
        """The React client parses JSON. An HTML error page becomes an
        unreadable 'something went wrong'."""
        reply = self.client.post("/api/studio/plan/approve",
                                 data={"decisions": "[]", "confirm": "yes"})
        self.assertGreaterEqual(reply.status_code, 400)
        self.assertIn("application/json", reply.headers["content-type"])


if __name__ == "__main__":
    unittest.main()
