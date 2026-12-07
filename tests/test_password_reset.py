"""Resetting a forgotten password.

A reset link is a way into an account, so the tests here are mostly about the
ways it must stop working: once used, once expired, once a newer one has been
asked for, and the moment the database holding it is stolen.
"""
import os
import re
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app
from engineer_runtime import password_reset, user_accounts

PASSWORD = "the-original-passphrase"
NEW = "a-brand-new-passphrase"


class ResetTestCase(unittest.TestCase):
    extra_env = {}

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = root.name
        env = patch.dict(os.environ, {
            "PRIVATE_USER_DB": os.path.join(self.root, "users.db"),
            "PRIVATE_SESSION_DIR": os.path.join(self.root, "state"),
            "STUDIO_ALLOW_ANONYMOUS": "false",
            "CLEANER_AUTH_ACCOUNTS": "",
            "ENVIRONMENT": "development",
            "SMTP_HOST": "",
            **self.extra_env,
        })
        env.start()
        self.addCleanup(env.stop)
        os.makedirs(os.path.join(self.root, "state"), exist_ok=True)
        cheap = patch.object(user_accounts, "SCRYPT_N", 2 ** 8)
        cheap.start()
        self.addCleanup(cheap.stop)
        self.user = user_accounts.create_user("forgetful@example.com", PASSWORD)

    def client(self):
        return TestClient(app)


class TokenTests(ResetTestCase):
    def test_only_the_hash_of_a_token_is_stored(self):
        """A stolen database must not hand over working reset links."""
        token = password_reset.issue(self.user["id"])
        with open(os.path.join(self.root, "users.db"), "rb") as handle:
            raw = handle.read()
        for path in (os.path.join(self.root, "users.db-wal"),):
            if os.path.exists(path):
                with open(path, "rb") as handle:
                    raw += handle.read()
        self.assertNotIn(token.encode(), raw)

    def test_a_token_works_once(self):
        token = password_reset.issue(self.user["id"])
        password_reset.spend(token, NEW)
        with self.assertRaises(user_accounts.AccountError) as caught:
            password_reset.spend(token, "yet-another-passphrase")
        self.assertIn("already been used", str(caught.exception))

    def test_asking_again_invalidates_the_previous_link(self):
        """An old link in an old email must stop being a way in."""
        first = password_reset.issue(self.user["id"])
        second = password_reset.issue(self.user["id"])
        user, reason = password_reset.check(first)
        self.assertIsNone(user)
        self.assertIn("already been used", reason)
        self.assertIsNotNone(password_reset.check(second)[0])

    def test_an_expired_token_is_refused(self):
        with patch.dict(os.environ, {"PASSWORD_RESET_TTL_SECONDS": "60"}):
            token = password_reset.issue(self.user["id"])
            with patch("time.time", return_value=time.time() + 120):
                user, reason = password_reset.check(token)
        self.assertIsNone(user)
        self.assertIn("expired", reason)

    def test_an_invented_token_is_refused(self):
        for hostile in ("", "x", "a" * 600, "../../etc/passwd", None):
            with self.subTest(hostile=hostile):
                self.assertIsNone(password_reset.check(hostile)[0])

    def test_a_deleted_account_cannot_be_reset_into(self):
        token = password_reset.issue(self.user["id"])
        user_accounts.delete_user(self.user["id"])
        user, reason = password_reset.check(token)
        self.assertIsNone(user)
        self.assertIn("no longer exists", reason)

    def test_a_weak_new_password_is_refused_and_the_token_survives(self):
        """Being told the password is too short must not also burn the link."""
        token = password_reset.issue(self.user["id"])
        with self.assertRaises(user_accounts.AccountError):
            password_reset.spend(token, "short")
        self.assertIsNotNone(password_reset.check(token)[0])
        password_reset.spend(token, NEW)

    def test_the_new_password_works_and_the_old_one_stops(self):
        password_reset.spend(password_reset.issue(self.user["id"]), NEW)
        self.assertIsNone(user_accounts.authenticate("forgetful@example.com", PASSWORD))
        self.assertIsNotNone(user_accounts.authenticate("forgetful@example.com", NEW))


class DeliveryTests(ResetTestCase):
    def test_with_no_mail_server_the_link_is_logged_not_claimed_as_sent(self):
        outcome = password_reset.send("forgetful@example.com", "https://example.test/reset?token=x")
        self.assertFalse(outcome["delivered"])
        self.assertEqual(outcome["method"], "log")

    def test_a_failing_mail_server_is_never_reported_as_sent(self):
        with patch.dict(os.environ, {"SMTP_HOST": "smtp.invalid"}):
            with patch("smtplib.SMTP", side_effect=OSError("unreachable")):
                outcome = password_reset.send("forgetful@example.com", "https://example.test/r")
        self.assertFalse(outcome["delivered"])
        self.assertEqual(outcome["method"], "smtp")

    def test_the_message_carries_the_link_and_its_lifetime(self):
        message = password_reset.compose("forgetful@example.com", "https://example.test/r?token=abc")
        body = message.get_content()
        self.assertIn("https://example.test/r?token=abc", body)
        self.assertIn("60 minutes", body)


class FlowTests(ResetTestCase):
    def test_the_whole_flow_from_the_login_page(self):
        client = self.client()
        self.assertIn("/forgot", client.get("/login").text)

        asked = client.post("/forgot", data={"email": "forgetful@example.com"})
        self.assertEqual(asked.status_code, 200)
        self.assertIn("Check your email", asked.text)

        link = re.search(r"https?://[^\s<]+/reset\?token=[A-Za-z0-9_\-%]+", asked.text)
        self.assertIsNotNone(link, "the development link was not shown")
        token = link.group(0).split("token=")[1]

        form = client.get("/reset", params={"token": token})
        self.assertIn("Choose a new password", form.text)

        done = client.post("/reset", data={"token": token, "password": NEW,
                                           "confirm_password": NEW},
                           follow_redirects=False)
        self.assertEqual(done.status_code, 303)
        self.assertEqual(done.headers["location"], "/studio/")
        self.assertEqual(client.get("/api/studio/overview").status_code, 200)

    def test_an_unknown_address_gets_the_same_answer(self):
        """A different answer would make this a way to ask who is registered."""
        known = self.client().post("/forgot", data={"email": "forgetful@example.com"})
        unknown = self.client().post("/forgot", data={"email": "nobody@example.com"})
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertIn("Check your email", known.text)
        self.assertIn("Check your email", unknown.text)
        # Only the real one can carry a link.
        self.assertIsNone(re.search(r"/reset\?token=", unknown.text))

    def test_resetting_signs_other_devices_out(self):
        elsewhere = self.client()
        elsewhere.post("/login", data={"email": "forgetful@example.com", "password": PASSWORD})
        self.assertEqual(elsewhere.get("/api/studio/overview").status_code, 200)

        token = password_reset.issue(self.user["id"])
        client = self.client()
        client.post("/reset", data={"token": token, "password": NEW, "confirm_password": NEW})

        self.assertEqual(elsewhere.get("/api/studio/overview").status_code, 401)

    def test_mismatched_passwords_keep_the_link_alive(self):
        token = password_reset.issue(self.user["id"])
        client = self.client()
        reply = client.post("/reset", data={"token": token, "password": NEW,
                                            "confirm_password": "something-else"})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("do not match", reply.text)
        self.assertIsNotNone(password_reset.check(token)[0])

    def test_a_used_link_explains_itself_rather_than_erroring(self):
        token = password_reset.issue(self.user["id"])
        password_reset.spend(token, NEW)
        reply = self.client().get("/reset", params={"token": token})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("already been used", reply.text)

    def test_the_reset_pages_are_reachable_while_signed_out(self):
        """Forgetting a password is by definition done while signed out."""
        for path in ("/forgot", "/reset"):
            with self.subTest(path=path):
                self.assertNotEqual(self.client().get(path, follow_redirects=False).status_code, 303)

    def test_requests_are_rate_limited(self):
        with patch.dict(os.environ, {"AUTH_MAX_ATTEMPTS": "3"}):
            client = self.client()
            for _ in range(3):
                client.post("/forgot", data={"email": "forgetful@example.com"})
            blocked = client.post("/forgot", data={"email": "forgetful@example.com"})
        self.assertEqual(blocked.status_code, 429)

    def test_a_reset_cannot_be_driven_from_another_site(self):
        token = password_reset.issue(self.user["id"])
        reply = self.client().post("/reset",
                                   data={"token": token, "password": NEW,
                                         "confirm_password": NEW},
                                   headers={"origin": "https://evil.example.com"})
        self.assertEqual(reply.status_code, 403)
        self.assertIsNotNone(user_accounts.authenticate("forgetful@example.com", PASSWORD))


if __name__ == "__main__":
    unittest.main()
