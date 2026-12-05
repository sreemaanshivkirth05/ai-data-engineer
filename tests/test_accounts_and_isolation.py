"""Accounts, sign-in, and the wall between two accounts' data.

Every test here turns anonymous access off, which is how the product actually
runs. The suite's conftest allows it so that the feature tests written before
accounts existed still exercise cleaning rather than a login form.
"""
import glob
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app
from engineer_runtime import user_accounts

CSV = b"order_id,status,units\nA100,  active,3\nA101,Closed ,5\nA102,active,2\n"

# Signing in costs a real scrypt hash. Lower the cost for the tests that only
# need the plumbing checked; the parameters themselves are tested separately.
FAST = {"n": 2 ** 8, "r": 8, "p": 1}


class AuthTestCase(unittest.TestCase):
    """A fresh user store and state directory per test."""

    extra_env = {}

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = root.name
        env = patch.dict(os.environ, {
            "PRIVATE_USER_DB": os.path.join(self.root, "users.db"),
            "PRIVATE_SESSION_DIR": os.path.join(self.root, "state"),
            "PRIVATE_CLEANING_REVIEW_DIR": os.path.join(self.root, "review"),
            "STUDIO_ALLOW_ANONYMOUS": "false",
            "CLEANER_AUTH_ACCOUNTS": "",
            "ENVIRONMENT": "development",
            **self.extra_env,
        })
        env.start()
        self.addCleanup(env.stop)
        os.makedirs(os.path.join(self.root, "state"), exist_ok=True)
        cheap = patch.object(user_accounts, "SCRYPT_N", FAST["n"])
        cheap.start()
        self.addCleanup(cheap.stop)

    def client(self):
        return TestClient(app)

    def register(self, email, password="a-long-enough-passphrase", client=None):
        client = client or self.client()
        reply = client.post("/signup", data={"email": email, "password": password,
                                             "confirm_password": password},
                            follow_redirects=False)
        self.assertEqual(reply.status_code, 303, reply.text[:400])
        return client


class SignUpTests(AuthTestCase):
    def test_signup_signs_you_in_and_lands_in_the_studio(self):
        client = self.client()
        reply = client.post("/signup", data={"email": "owner@example.com",
                                             "password": "a-long-enough-passphrase",
                                             "confirm_password": "a-long-enough-passphrase"},
                            follow_redirects=False)
        self.assertEqual(reply.status_code, 303)
        self.assertEqual(reply.headers["location"], "/studio/")
        self.assertEqual(client.get("/api/studio/overview").status_code, 200)

    def test_password_is_never_stored_in_the_clear(self):
        self.register("stored@example.com", "a-long-enough-passphrase")
        # SQLite is in WAL mode, so a just-written row may still be in
        # users.db-wal rather than users.db. Check every file it uses.
        written = sorted(glob.glob(os.path.join(self.root, "users.db*")))
        self.assertTrue(written)
        combined = b""
        for path in written:
            with open(path, "rb") as handle:
                combined += handle.read()
        self.assertNotIn(b"a-long-enough-passphrase", combined)
        self.assertIn(b"scrypt$", combined)

    def test_weak_and_mismatched_passwords_are_refused_with_a_reason(self):
        cases = (
            ({"password": "short", "confirm_password": "short"}, "at least 10"),
            ({"password": "password123", "confirm_password": "password123"}, "first ones guessed"),
            ({"password": "a-long-enough-passphrase", "confirm_password": "something-else-entirely"},
             "do not match"),
            ({"password": "weak@example.com", "confirm_password": "weak@example.com"},
             "cannot be your email"),
        )
        for index, (payload, expected) in enumerate(cases):
            with self.subTest(expected=expected):
                reply = self.client().post("/signup", data={"email": "weak@example.com", **payload})
                self.assertEqual(reply.status_code, 400)
                self.assertIn(expected, reply.text)
        self.assertEqual(user_accounts.count(), 0)

    def test_email_shape_is_checked(self):
        for address in ("not-an-email", "no@domain", "two@@at.com", "sp ace@example.com", ""):
            with self.subTest(address=address):
                reply = self.client().post("/signup", data={
                    "email": address, "password": "a-long-enough-passphrase",
                    "confirm_password": "a-long-enough-passphrase"})
                self.assertEqual(reply.status_code, 400)
        self.assertEqual(user_accounts.count(), 0)

    def test_email_case_and_spacing_do_not_create_a_second_account(self):
        self.register("Owner@Example.COM ")
        reply = self.client().post("/signup", data={
            "email": "owner@example.com", "password": "a-long-enough-passphrase",
            "confirm_password": "a-long-enough-passphrase"})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("already exists", reply.text)
        self.assertEqual(user_accounts.count(), 1)


class SignInTests(AuthTestCase):
    def test_wrong_password_and_unknown_email_are_indistinguishable(self):
        """Different messages here would turn the form into a way to ask
        whether an address has an account."""
        self.register("real@example.com", "a-long-enough-passphrase")
        wrong = self.client().post("/login", data={"email": "real@example.com",
                                                   "password": "not-the-password"})
        unknown = self.client().post("/login", data={"email": "ghost@example.com",
                                                     "password": "not-the-password"})
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(unknown.status_code, 401)
        self.assertIn("do not match an account", wrong.text)
        self.assertIn("do not match an account", unknown.text)

    def test_right_password_signs_in(self):
        self.register("real@example.com", "a-long-enough-passphrase")
        fresh = self.client()
        reply = fresh.post("/login", data={"email": "real@example.com",
                                           "password": "a-long-enough-passphrase"},
                           follow_redirects=False)
        self.assertEqual(reply.status_code, 303)
        self.assertEqual(fresh.get("/api/studio/overview").status_code, 200)

    def test_logout_ends_the_session(self):
        client = self.register("bye@example.com")
        self.assertEqual(client.get("/api/studio/overview").status_code, 200)
        client.post("/logout", follow_redirects=False)
        self.assertEqual(client.get("/api/studio/overview").status_code, 401)

    def test_signing_in_does_not_keep_anything_from_the_previous_session(self):
        """A session id chosen before sign-in must not survive into the
        signed-in session."""
        self.register("fixation@example.com")
        client = self.client()
        client.get("/login")  # issues a pre-login cookie
        before = client.cookies.get("session")
        client.post("/login", data={"email": "fixation@example.com",
                                    "password": "a-long-enough-passphrase"},
                    follow_redirects=False)
        self.assertNotEqual(before, client.cookies.get("session"))


class LockoutTests(AuthTestCase):
    extra_env = {"AUTH_MAX_ATTEMPTS": "3", "AUTH_LOCKOUT_WINDOW_SECONDS": "900"}

    def test_repeated_failures_are_locked_out(self):
        self.register("target@example.com", "a-long-enough-passphrase")
        client = self.client()
        for _ in range(3):
            self.assertEqual(client.post("/login", data={
                "email": "target@example.com", "password": "wrong"}).status_code, 401)
        locked = client.post("/login", data={"email": "target@example.com", "password": "wrong"})
        self.assertEqual(locked.status_code, 429)
        self.assertIn("Too many sign-in attempts", locked.text)

    def test_lockout_does_not_block_the_real_password_forever(self):
        """The counter is cleared by a successful sign-in, so a person who
        mistypes twice and then gets it right is not punished."""
        self.register("recover@example.com", "a-long-enough-passphrase")
        client = self.client()
        client.post("/login", data={"email": "recover@example.com", "password": "wrong"})
        client.post("/login", data={"email": "recover@example.com", "password": "wrong"})
        ok = client.post("/login", data={"email": "recover@example.com",
                                         "password": "a-long-enough-passphrase"},
                         follow_redirects=False)
        self.assertEqual(ok.status_code, 303)
        self.assertEqual(user_accounts.attempts_remaining(
            f"testclient|recover@example.com"), 3)


class LoginRequiredTests(AuthTestCase):
    def test_pages_redirect_and_apis_answer_401(self):
        client = self.client()
        page = client.get("/studio/", follow_redirects=False)
        self.assertEqual(page.status_code, 303)
        self.assertTrue(page.headers["location"].startswith("/login"))
        api = client.get("/api/studio/overview")
        self.assertEqual(api.status_code, 401)
        self.assertEqual(api.json()["login_url"], "/login")

    def test_the_way_back_is_remembered(self):
        reply = self.client().get("/clean/jobs", follow_redirects=False)
        self.assertIn("next=%2Fclean%2Fjobs", reply.headers["location"])

    def test_the_login_page_itself_is_reachable(self):
        for path in ("/login", "/signup"):
            with self.subTest(path=path):
                self.assertEqual(self.client().get(path).status_code, 200)

    def test_next_cannot_send_you_to_another_site(self):
        """An open redirect on a sign-in page is how a convincing phishing
        link is built."""
        self.register("redirect@example.com")
        for hostile in ("//evil.example.com", "https://evil.example.com",
                        "/\\evil.example.com", "http://evil.example.com/path"):
            with self.subTest(hostile=hostile):
                fresh = self.client()
                reply = fresh.post("/login", data={
                    "email": "redirect@example.com",
                    "password": "a-long-enough-passphrase",
                    "next": hostile}, follow_redirects=False)
                self.assertEqual(reply.headers["location"], "/studio/")

    def test_a_same_site_next_is_honoured(self):
        self.register("inside@example.com")
        fresh = self.client()
        reply = fresh.post("/login", data={"email": "inside@example.com",
                                           "password": "a-long-enough-passphrase",
                                           "next": "/clean/jobs"}, follow_redirects=False)
        self.assertEqual(reply.headers["location"], "/clean/jobs")


class IsolationTests(AuthTestCase):
    def test_one_account_cannot_see_another_accounts_dataset(self):
        first = self.register("first@example.com")
        cleaned = first.post("/api/studio/clean",
                             files={"dataset": ("first.csv", CSV, "text/csv")})
        self.assertEqual(cleaned.status_code, 200, cleaned.text[:400])
        self.assertIsNotNone(first.get("/api/studio/overview").json()["latest_cleaning_run"])

        second = self.register("second@example.com")
        overview = second.get("/api/studio/overview").json()
        self.assertIsNone(overview["latest_cleaning_run"])
        self.assertIsNone(overview["dataset"])
        self.assertIsNone(overview["latest_cleaner_job"])

    def test_the_first_account_still_has_its_work_afterwards(self):
        first = self.register("keeper@example.com")
        first.post("/api/studio/clean", files={"dataset": ("k.csv", CSV, "text/csv")})
        self.register("other@example.com")
        self.assertIsNotNone(first.get("/api/studio/overview").json()["latest_cleaning_run"])

    def test_state_follows_the_account_onto_another_device(self):
        """Signing in elsewhere must show your own datasets, not an empty studio."""
        first = self.register("roaming@example.com")
        first.post("/api/studio/clean", files={"dataset": ("r.csv", CSV, "text/csv")})
        other_device = self.client()
        other_device.post("/login", data={"email": "roaming@example.com",
                                          "password": "a-long-enough-passphrase"})
        self.assertIsNotNone(
            other_device.get("/api/studio/overview").json()["latest_cleaning_run"])

    def test_jobs_are_listed_per_account(self):
        first = self.register("jobs-a@example.com")
        queued = first.post("/api/studio/jobs",
                            files={"dataset": ("a.csv", CSV, "text/csv")})
        self.assertIn(queued.status_code, (200, 202), queued.text[:300])
        second = self.register("jobs-b@example.com")
        self.assertEqual(second.get("/api/studio/jobs").json()["jobs"], [])


class PasswordChangeTests(AuthTestCase):
    def test_changing_the_password_signs_other_devices_out(self):
        here = self.register("rotate@example.com", "the-original-passphrase")
        elsewhere = self.client()
        elsewhere.post("/login", data={"email": "rotate@example.com",
                                       "password": "the-original-passphrase"})
        self.assertEqual(elsewhere.get("/api/studio/overview").status_code, 200)

        changed = here.post("/account/password", data={
            "current_password": "the-original-passphrase",
            "new_password": "a-brand-new-passphrase",
            "confirm_password": "a-brand-new-passphrase"})
        self.assertEqual(changed.status_code, 200, changed.text[:400])

        self.assertEqual(elsewhere.get("/api/studio/overview").status_code, 401)
        self.assertEqual(here.get("/api/studio/overview").status_code, 200)

    def test_the_old_password_stops_working(self):
        client = self.register("old@example.com", "the-original-passphrase")
        client.post("/account/password", data={
            "current_password": "the-original-passphrase",
            "new_password": "a-brand-new-passphrase",
            "confirm_password": "a-brand-new-passphrase"})
        fresh = self.client()
        self.assertEqual(fresh.post("/login", data={
            "email": "old@example.com", "password": "the-original-passphrase"}).status_code, 401)
        self.assertEqual(fresh.post("/login", data={
            "email": "old@example.com", "password": "a-brand-new-passphrase"},
            follow_redirects=False).status_code, 303)

    def test_a_wrong_current_password_changes_nothing(self):
        client = self.register("careful@example.com", "the-original-passphrase")
        reply = client.post("/account/password", data={
            "current_password": "not-it", "new_password": "a-brand-new-passphrase",
            "confirm_password": "a-brand-new-passphrase"})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("not your current password", reply.text)
        fresh = self.client()
        self.assertEqual(fresh.post("/login", data={
            "email": "careful@example.com", "password": "the-original-passphrase"},
            follow_redirects=False).status_code, 303)


class HashingTests(unittest.TestCase):
    """Parameters at their real strength, on one password only — scrypt is
    deliberately slow, which is the whole point of using it."""

    def test_round_trip_and_rejection(self):
        stored = user_accounts.hash_password("a-long-enough-passphrase")
        self.assertTrue(user_accounts.verify_password("a-long-enough-passphrase", stored))
        self.assertFalse(user_accounts.verify_password("a-long-enough-passphras", stored))

    def test_the_same_password_hashes_differently_each_time(self):
        """Per-password salts: identical passwords must not look identical in
        the database, or one cracked hash reveals every account using it."""
        first = user_accounts.hash_password("a-long-enough-passphrase")
        second = user_accounts.hash_password("a-long-enough-passphrase")
        self.assertNotEqual(first, second)

    def test_a_corrupt_stored_hash_fails_closed(self):
        for broken in ("", "nonsense", "scrypt$bad$8$1$aa$bb", "md5$1$1$1$aa$bb", None):
            with self.subTest(broken=broken):
                self.assertFalse(user_accounts.verify_password("anything", broken))

    def test_unicode_composition_does_not_lock_you_out(self):
        composed = "café-passphrase-long"
        decomposed = "café-passphrase-long"
        stored = user_accounts.hash_password(composed)
        self.assertTrue(user_accounts.verify_password(decomposed, stored))


if __name__ == "__main__":
    unittest.main()
