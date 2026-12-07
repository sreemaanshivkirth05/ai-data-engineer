"""Proving the address on an account belongs to whoever is using it.

Reset proves control of a mailbox at reset time. Nothing proved it at signup,
so anyone could register with someone else's address.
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
from engineer_runtime import email_verification, user_accounts

PASSWORD = "a-long-enough-passphrase"


class VerificationTestCase(unittest.TestCase):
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
        })
        env.start()
        self.addCleanup(env.stop)
        os.makedirs(os.path.join(self.root, "state"), exist_ok=True)
        cheap = patch.object(user_accounts, "SCRYPT_N", 2 ** 8)
        cheap.start()
        self.addCleanup(cheap.stop)

    def client(self):
        return TestClient(app)

    def register(self, email="new@example.com"):
        client = self.client()
        reply = client.post("/signup", data={"email": email, "password": PASSWORD,
                                             "confirm_password": PASSWORD},
                            follow_redirects=False)
        self.assertEqual(reply.status_code, 303, reply.text[:300])
        return client, user_accounts.by_email(email)


class TokenTests(VerificationTestCase):
    def test_a_new_account_starts_unconfirmed(self):
        _, user = self.register()
        self.assertFalse(user["email_verified"])
        self.assertIsNone(user["email_verified_at"])

    def test_confirming_marks_the_account(self):
        _, user = self.register()
        token = email_verification.issue(user["id"], user["email"])
        updated = email_verification.spend(token)
        self.assertTrue(updated["email_verified"])

    def test_only_the_hash_of_a_token_is_stored(self):
        _, user = self.register()
        token = email_verification.issue(user["id"], user["email"])
        raw = b""
        for name in os.listdir(self.root):
            if name.startswith("users.db"):
                with open(os.path.join(self.root, name), "rb") as handle:
                    raw += handle.read()
        self.assertNotIn(token.encode(), raw)

    def test_a_token_works_once(self):
        _, user = self.register()
        token = email_verification.issue(user["id"], user["email"])
        email_verification.spend(token)
        with self.assertRaises(user_accounts.AccountError):
            email_verification.spend(token)

    def test_asking_again_retires_the_previous_link(self):
        _, user = self.register()
        first = email_verification.issue(user["id"], user["email"])
        email_verification.issue(user["id"], user["email"])
        self.assertIsNone(email_verification.check(first)[0])

    def test_an_expired_token_is_refused(self):
        _, user = self.register()
        with patch.dict(os.environ, {"EMAIL_VERIFICATION_TTL_SECONDS": "600"}):
            token = email_verification.issue(user["id"], user["email"])
            with patch("time.time", return_value=time.time() + 1200):
                account, reason = email_verification.check(token)
        self.assertIsNone(account)
        self.assertIn("expired", reason)

    def test_an_invented_token_is_refused(self):
        for hostile in ("", "x", "a" * 600, None):
            with self.subTest(hostile=hostile):
                self.assertIsNone(email_verification.check(hostile)[0])

    def test_a_link_for_an_address_that_has_since_changed_is_refused(self):
        """Otherwise it would confirm an address nobody asked it to."""
        _, user = self.register()
        token = email_verification.issue(user["id"], "old@example.com")
        account, reason = email_verification.check(token)
        self.assertIsNone(account)
        self.assertIn("different address", reason)


class FlowTests(VerificationTestCase):
    def test_signing_up_sends_a_link_without_blocking_the_signup(self):
        client, user = self.register()
        # Signed in straight away, unconfirmed.
        self.assertEqual(client.get("/api/studio/overview").status_code, 200)
        self.assertFalse(user["email_verified"])

    def test_the_account_page_says_it_is_unconfirmed_and_offers_to_resend(self):
        client, _ = self.register()
        page = client.get("/account")
        self.assertIn("not confirmed yet", page.text)
        self.assertIn("resend-verification", page.text)

    def test_resending_shows_the_link_when_there_is_no_mail_server(self):
        client, _ = self.register()
        reply = client.post("/account/resend-verification")
        self.assertEqual(reply.status_code, 200, reply.text[:300])
        self.assertIsNotNone(re.search(r"/verify\?token=", reply.text), reply.text[:600])

    def test_opening_the_link_confirms_and_says_so(self):
        client, user = self.register()
        token = email_verification.issue(user["id"], user["email"])
        reply = client.get("/verify", params={"token": token})
        self.assertEqual(reply.status_code, 200)
        self.assertIn("Email confirmed", reply.text)
        self.assertTrue(user_accounts.by_id(user["id"])["email_verified"])

    def test_the_account_page_stops_nagging_once_confirmed(self):
        client, user = self.register()
        email_verification.spend(email_verification.issue(user["id"], user["email"]))
        page = client.get("/account")
        self.assertNotIn("not confirmed yet", page.text)
        self.assertIn("confirmed", page.text)

    def test_a_bad_link_explains_itself(self):
        reply = self.client().get("/verify", params={"token": "nonsense"})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("did not work", reply.text)

    def test_the_verify_page_is_reachable_while_signed_out(self):
        _, user = self.register()
        token = email_verification.issue(user["id"], user["email"])
        signed_out = self.client()
        reply = signed_out.get("/verify", params={"token": token},
                               follow_redirects=False)
        self.assertEqual(reply.status_code, 200)

    def test_an_unconfirmed_account_can_still_use_the_studio(self):
        """Refusing everything until a link is clicked loses people at the
        door, especially where the link goes to a log file."""
        client, _ = self.register()
        reply = client.post("/api/studio/clean",
                            files={"dataset": ("a.csv", b"id,v\n1,2\n", "text/csv")})
        self.assertEqual(reply.status_code, 200, reply.text[:300])

    def test_resending_is_rate_limited(self):
        with patch.dict(os.environ, {"AUTH_MAX_ATTEMPTS": "2"}):
            client, _ = self.register()
            client.post("/account/resend-verification")
            client.post("/account/resend-verification")
            self.assertEqual(client.post("/account/resend-verification").status_code, 429)

    def test_it_can_be_turned_off_entirely(self):
        with patch.dict(os.environ, {"REQUIRE_EMAIL_VERIFICATION": "false"}):
            self.assertFalse(email_verification.required())
        self.assertTrue(email_verification.required())


if __name__ == "__main__":
    unittest.main()
