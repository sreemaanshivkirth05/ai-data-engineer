"""Workspaces, roles and invitations.

An account used to be a silo, and the only role was "signed in", who could
approve anything. These check the two things that matter: a viewer cannot
change data, and an invitation cannot be used by anyone but the person it
was sent to.
"""
import os
import re
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["MODEL_PROVIDER"] = "deterministic"
from app import app
from engineer_runtime import email_verification, user_accounts, workspaces

PASSWORD = "a-long-enough-passphrase"
CSV = b"order_id,status\nA1,  open\nA2,closed \n"


class WorkspaceTestCase(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = root.name
        env = patch.dict(os.environ, {
            "PRIVATE_USER_DB": os.path.join(self.root, "users.db"),
            "PRIVATE_SESSION_DIR": os.path.join(self.root, "state"),
            "PRIVATE_CLEANING_REVIEW_DIR": os.path.join(self.root, "reviews"),
            "PRIVATE_CLEANER_JOB_DIR": os.path.join(self.root, "jobs"),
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

    def join(self, email, verify=True):
        client = TestClient(app)
        reply = client.post("/signup", data={"email": email, "password": PASSWORD,
                                             "confirm_password": PASSWORD},
                            follow_redirects=False)
        self.assertEqual(reply.status_code, 303, reply.text[:300])
        user = user_accounts.by_email(email)
        if verify:
            email_verification.spend(email_verification.issue(user["id"], user["email"]))
        return client, user_accounts.by_email(email)


class PersonalWorkspaceTests(WorkspaceTestCase):
    def test_everyone_gets_one_and_owns_it(self):
        _, user = self.join("solo@example.com")
        mine = workspaces.list_for_user(user["id"])
        self.assertEqual(len(mine), 1)
        self.assertTrue(mine[0]["personal"])
        self.assertEqual(mine[0]["role"], workspaces.OWNER)

    def test_its_state_key_is_the_one_the_account_already_used(self):
        """Nothing that exists today should have to move."""
        _, user = self.join("solo@example.com")
        personal = workspaces.personal_workspace(user["id"], user["email"])
        self.assertEqual(personal["state_key"], "u-" + user["id"])

    def test_a_single_user_notices_nothing(self):
        client, _ = self.join("solo@example.com")
        self.assertEqual(client.post(
            "/api/studio/clean",
            files={"dataset": ("a.csv", CSV, "text/csv")}).status_code, 200)


class RoleTests(WorkspaceTestCase):
    def setUp(self):
        super().setUp()
        self.owner_client, self.owner = self.join("owner@example.com")
        self.other_client, self.other = self.join("member@example.com")
        self.workspace = workspaces.create_workspace("Shared", self.owner["id"])

    def add(self, role):
        token = workspaces.invite(self.workspace["id"], self.other["email"],
                                  role, self.owner["id"])
        workspaces.accept_invite(token, self.other["id"])
        self.other_client.post("/workspace/switch",
                               data={"workspace_id": self.workspace["id"]})

    def test_a_viewer_cannot_upload(self):
        self.add(workspaces.VIEWER)
        reply = self.other_client.post("/api/studio/clean",
                                       files={"dataset": ("a.csv", CSV, "text/csv")})
        self.assertEqual(reply.status_code, 403)
        self.assertIn("viewer cannot", reply.json()["error"])

    def test_a_viewer_cannot_approve(self):
        self.add(workspaces.VIEWER)
        reply = self.other_client.post("/api/studio/plan/approve",
                                       data={"decisions": '["whitespace:status"]',
                                             "confirm": "yes"})
        self.assertEqual(reply.status_code, 403)

    def test_a_viewer_can_still_look(self):
        self.add(workspaces.VIEWER)
        self.assertEqual(self.other_client.get("/api/studio/overview").status_code, 200)

    def test_an_approver_can_upload(self):
        self.add(workspaces.APPROVER)
        reply = self.other_client.post("/api/studio/clean",
                                       files={"dataset": ("a.csv", CSV, "text/csv")})
        self.assertEqual(reply.status_code, 200, reply.text[:300])

    def test_an_approver_cannot_invite(self):
        self.add(workspaces.APPROVER)
        with self.assertRaises(workspaces.WorkspaceError):
            workspaces.invite(self.workspace["id"], "third@example.com",
                              workspaces.VIEWER, self.other["id"])

    def test_members_share_the_same_data(self):
        """The point of a workspace: a colleague sees the file, not an empty
        studio."""
        self.add(workspaces.APPROVER)
        self.owner_client.post("/workspace/switch",
                               data={"workspace_id": self.workspace["id"]})
        self.owner_client.post("/api/studio/clean",
                               files={"dataset": ("shared.csv", CSV, "text/csv")})
        overview = self.other_client.get("/api/studio/overview").json()
        self.assertIsNotNone(overview["latest_cleaning_run"])

    def test_a_workspace_always_keeps_an_owner(self):
        self.add(workspaces.VIEWER)
        with self.assertRaises(workspaces.WorkspaceError):
            workspaces.set_role(self.workspace["id"], self.owner["id"],
                                workspaces.VIEWER, self.owner["id"])

    def test_removal_takes_effect_even_with_the_old_cookie(self):
        """The role is read from membership on every request, so a cookie
        cannot keep access that has been taken away."""
        self.add(workspaces.APPROVER)
        self.assertEqual(self.other_client.get("/api/studio/overview").status_code, 200)
        workspaces.remove_member(self.workspace["id"], self.other["id"], self.owner["id"])
        # Still signed in, but now back in their own workspace.
        overview = self.other_client.get("/api/studio/overview").json()
        self.assertIsNone(overview["latest_cleaning_run"])


class InvitationTests(WorkspaceTestCase):
    def setUp(self):
        super().setUp()
        self.owner_client, self.owner = self.join("owner@example.com")
        self.workspace = workspaces.create_workspace("Shared", self.owner["id"])

    def test_an_invitation_cannot_be_used_by_someone_else(self):
        """Forwarding the link must not let the wrong person in."""
        token = workspaces.invite(self.workspace["id"], "intended@example.com",
                                  workspaces.VIEWER, self.owner["id"])
        _, interloper = self.join("interloper@example.com")
        with self.assertRaises(workspaces.WorkspaceError) as caught:
            workspaces.accept_invite(token, interloper["id"])
        self.assertIn("intended@example.com", str(caught.exception))
        self.assertIsNone(workspaces.role_of(self.workspace["id"], interloper["id"]))

    def test_it_works_once(self):
        _, guest = self.join("guest@example.com")
        token = workspaces.invite(self.workspace["id"], "guest@example.com",
                                  workspaces.VIEWER, self.owner["id"])
        workspaces.accept_invite(token, guest["id"])
        with self.assertRaises(workspaces.WorkspaceError):
            workspaces.accept_invite(token, guest["id"])

    def test_only_the_hash_is_stored(self):
        token = workspaces.invite(self.workspace["id"], "guest@example.com",
                                  workspaces.VIEWER, self.owner["id"])
        raw = b""
        for name in os.listdir(self.root):
            if name.startswith("users.db"):
                with open(os.path.join(self.root, name), "rb") as handle:
                    raw += handle.read()
        self.assertNotIn(token.encode(), raw)

    def test_an_unconfirmed_inviter_is_refused(self):
        """An unconfirmed address must not send mail in this product's name."""
        unverified_client, unverified = self.join("unsure@example.com", verify=False)
        space = workspaces.create_workspace("Theirs", unverified["id"])
        with self.assertRaises(workspaces.WorkspaceError) as caught:
            workspaces.invite(space["id"], "someone@example.com",
                              workspaces.VIEWER, unverified["id"])
        self.assertIn("Confirm your own email", str(caught.exception))

    def test_an_unconfirmed_guest_cannot_join(self):
        _, guest = self.join("guest@example.com", verify=False)
        token = workspaces.invite(self.workspace["id"], "guest@example.com",
                                  workspaces.VIEWER, self.owner["id"])
        with self.assertRaises(workspaces.WorkspaceError) as caught:
            workspaces.accept_invite(token, guest["id"])
        self.assertIn("Confirm your email", str(caught.exception))

    def test_a_withdrawn_invitation_stops_working(self):
        _, guest = self.join("guest@example.com")
        token = workspaces.invite(self.workspace["id"], "guest@example.com",
                                  workspaces.VIEWER, self.owner["id"])
        workspaces.revoke_invitations(self.workspace["id"], "guest@example.com",
                                      self.owner["id"])
        with self.assertRaises(workspaces.WorkspaceError):
            workspaces.accept_invite(token, guest["id"])

    def test_the_page_shows_the_link_when_there_is_no_mail_server(self):
        reply = self.owner_client.post("/workspace/switch",
                                       data={"workspace_id": self.workspace["id"]})
        reply = self.owner_client.post("/workspace/invite",
                                       data={"email": "guest@example.com",
                                             "role": "viewer"})
        self.assertEqual(reply.status_code, 200, reply.text[:400])
        self.assertIsNotNone(re.search(r"/invite\?token=", reply.text))

    def test_an_invented_token_is_refused(self):
        for hostile in ("", "x", "a" * 600, None):
            with self.subTest(hostile=hostile):
                self.assertIsNone(workspaces.check_invite(hostile)[0])


class DeletionTests(WorkspaceTestCase):
    def test_deleting_an_account_leaves_no_ghost_member(self):
        owner_client, owner = self.join("owner@example.com")
        _, guest = self.join("guest@example.com")
        space = workspaces.create_workspace("Shared", owner["id"])
        token = workspaces.invite(space["id"], "guest@example.com",
                                  workspaces.APPROVER, owner["id"])
        workspaces.accept_invite(token, guest["id"])
        self.assertEqual(len(workspaces.members(space["id"])), 2)

        guest_client = TestClient(app)
        guest_client.post("/login", data={"email": "guest@example.com",
                                          "password": PASSWORD})
        guest_client.post("/account/delete", data={"confirm_email": "guest@example.com",
                                                   "password": PASSWORD})
        self.assertEqual([member["user_id"] for member in workspaces.members(space["id"])],
                         [owner["id"]])


if __name__ == "__main__":
    unittest.main()
