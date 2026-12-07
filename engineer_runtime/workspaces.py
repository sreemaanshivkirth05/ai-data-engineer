"""Workspaces: who can see a dataset, and who can change it.

Until now an account was a silo. Everything belonged to one person, and the
only role was "whoever is signed in", who could approve anything. That is
wrong for the people this is built for: a two-person company still wants the
analyst to be able to look without being able to rewrite the file, and a
third person joining should see the same data rather than starting empty.

So data belongs to a **workspace**, and people are members of it with a role.

    owner      everything, including inviting, changing roles, and deleting
    approver   upload, clean, and approve changes to the data
    viewer     look at it and ask questions; cannot change anything

Everyone gets a personal workspace when they first sign in, so a single user
notices nothing.

About the state key
-------------------
Saved state is filed under a key. It used to be "u-<user id>", and a personal
workspace keeps exactly that key, so every file, run and approval that exists
today stays reachable with nothing to migrate. Workspaces created afterwards
get "w-<workspace id>". The prefixes keep the two apart.
"""
import hashlib
import logging
import os
import secrets
import time
import uuid

logger = logging.getLogger(__name__)

OWNER, APPROVER, VIEWER = "owner", "approver", "viewer"
ROLES = (OWNER, APPROVER, VIEWER)

ROLE_DESCRIPTION = {
    OWNER: "Can do everything, including inviting people and changing roles.",
    APPROVER: "Can upload files, clean them, and approve changes.",
    VIEWER: "Can look at the data and ask questions. Cannot change anything.",
}

# What each role is allowed to do. Checked by name so a new permission has to
# be added deliberately rather than inherited by accident.
PERMISSIONS = {
    OWNER: {"read", "upload", "approve", "invite", "manage", "delete_workspace"},
    APPROVER: {"read", "upload", "approve"},
    VIEWER: {"read"},
}

MAX_MEMBERS = 100
MAX_WORKSPACES_PER_USER = 20
INVITE_TTL_SECONDS = 14 * 24 * 3600

_SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    state_key TEXT NOT NULL UNIQUE,
    personal_for TEXT,
    created_at REAL NOT NULL,
    created_by TEXT
);
CREATE TABLE IF NOT EXISTS memberships (
    workspace_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL,
    joined_at REAL NOT NULL,
    invited_by TEXT,
    PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX IF NOT EXISTS memberships_user ON memberships (user_id);
CREATE TABLE IF NOT EXISTS invitations (
    token_hash TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    email TEXT NOT NULL,
    role TEXT NOT NULL,
    invited_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used_at REAL
);
CREATE INDEX IF NOT EXISTS invitations_workspace ON invitations (workspace_id);
"""


class WorkspaceError(ValueError):
    """Something the person can fix, phrased for them."""


def _connect():
    from engineer_runtime import user_accounts
    connection = user_accounts._connect()
    connection.executescript(_SCHEMA)
    return connection


def _hash(token):
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def _row(row):
    if row is None:
        return None
    return {"id": row["id"], "name": row["name"], "state_key": row["state_key"],
            "personal": row["personal_for"] is not None,
            "created_at": row["created_at"]}


# ----------------------------------------------------------------------
# Workspaces and membership
# ----------------------------------------------------------------------

def personal_workspace(user_id, email=""):
    """The workspace a person has on their own, creating it if needed.

    Its state key is the legacy "u-<user id>", so everything that account
    already had stays exactly where it was.
    """
    with _connect() as connection:
        row = connection.execute(
            "SELECT * FROM workspaces WHERE personal_for = ?", (str(user_id),)).fetchone()
        if row is not None:
            return _row(row)

        workspace_id = str(uuid.uuid4())
        name = (str(email).split("@")[0] or "My") + "'s workspace"
        connection.execute(
            "INSERT INTO workspaces (id, name, state_key, personal_for, created_at, created_by) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (workspace_id, name[:120], "u-" + str(user_id), str(user_id),
             time.time(), str(user_id)))
        connection.execute(
            "INSERT INTO memberships (workspace_id, user_id, role, joined_at) "
            "VALUES (?, ?, ?, ?)", (workspace_id, str(user_id), OWNER, time.time()))
        row = connection.execute("SELECT * FROM workspaces WHERE id = ?",
                                 (workspace_id,)).fetchone()
    return _row(row)


def create_workspace(name, user_id):
    name = str(name or "").strip()[:120]
    if not name:
        raise WorkspaceError("Give the workspace a name.")
    if len(list_for_user(user_id)) >= MAX_WORKSPACES_PER_USER:
        raise WorkspaceError("You are in as many workspaces as this allows.")

    workspace_id = str(uuid.uuid4())
    with _connect() as connection:
        connection.execute(
            "INSERT INTO workspaces (id, name, state_key, personal_for, created_at, created_by) "
            "VALUES (?, ?, ?, NULL, ?, ?)",
            (workspace_id, name, "w-" + workspace_id, time.time(), str(user_id)))
        connection.execute(
            "INSERT INTO memberships (workspace_id, user_id, role, joined_at) "
            "VALUES (?, ?, ?, ?)", (workspace_id, str(user_id), OWNER, time.time()))
    return by_id(workspace_id)


def by_id(workspace_id):
    with _connect() as connection:
        return _row(connection.execute("SELECT * FROM workspaces WHERE id = ?",
                                       (str(workspace_id),)).fetchone())


def list_for_user(user_id):
    """Every workspace this person belongs to, with their role in each."""
    with _connect() as connection:
        rows = connection.execute(
            "SELECT w.*, m.role FROM workspaces w "
            "JOIN memberships m ON m.workspace_id = w.id "
            "WHERE m.user_id = ? ORDER BY w.personal_for IS NULL, w.created_at",
            (str(user_id),)).fetchall()
    return [{**_row(row), "role": row["role"]} for row in rows]


def role_of(workspace_id, user_id):
    with _connect() as connection:
        row = connection.execute(
            "SELECT role FROM memberships WHERE workspace_id = ? AND user_id = ?",
            (str(workspace_id), str(user_id))).fetchone()
    return row["role"] if row else None


def may(role, permission):
    return permission in PERMISSIONS.get(str(role), set())


def members(workspace_id):
    from engineer_runtime import user_accounts
    with _connect() as connection:
        rows = connection.execute(
            "SELECT * FROM memberships WHERE workspace_id = ? ORDER BY joined_at",
            (str(workspace_id),)).fetchall()
    listed = []
    for row in rows:
        account = user_accounts.by_id(row["user_id"])
        listed.append({
            "user_id": row["user_id"],
            "email": account["email"] if account else "(deleted account)",
            "role": row["role"], "joined_at": row["joined_at"],
        })
    return listed


def set_role(workspace_id, user_id, role, acting_user_id):
    if role not in ROLES:
        raise WorkspaceError("That is not a role this supports.")
    if not may(role_of(workspace_id, acting_user_id), "manage"):
        raise WorkspaceError("Only an owner can change what people may do here.")
    if role_of(workspace_id, user_id) is None:
        raise WorkspaceError("That person is not a member of this workspace.")
    if str(user_id) == str(acting_user_id) and role != OWNER:
        # Otherwise an owner can demote themselves and lock the workspace.
        if _owner_count(workspace_id) <= 1:
            raise WorkspaceError(
                "You are the only owner. Make someone else an owner first.")
    if role != OWNER and _owner_count(workspace_id) <= 1 \
            and role_of(workspace_id, user_id) == OWNER:
        raise WorkspaceError("A workspace needs at least one owner.")

    with _connect() as connection:
        connection.execute(
            "UPDATE memberships SET role = ? WHERE workspace_id = ? AND user_id = ?",
            (role, str(workspace_id), str(user_id)))
    return members(workspace_id)


def remove_member(workspace_id, user_id, acting_user_id):
    acting_role = role_of(workspace_id, acting_user_id)
    leaving = str(user_id) == str(acting_user_id)
    if not leaving and not may(acting_role, "manage"):
        raise WorkspaceError("Only an owner can remove people.")
    if role_of(workspace_id, user_id) == OWNER and _owner_count(workspace_id) <= 1:
        raise WorkspaceError("A workspace needs at least one owner.")
    with _connect() as connection:
        connection.execute(
            "DELETE FROM memberships WHERE workspace_id = ? AND user_id = ?",
            (str(workspace_id), str(user_id)))
    return True


def _owner_count(workspace_id):
    with _connect() as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS c FROM memberships WHERE workspace_id = ? AND role = ?",
            (str(workspace_id), OWNER)).fetchone()
    return row["c"]


# ----------------------------------------------------------------------
# Invitations
# ----------------------------------------------------------------------

def invite(workspace_id, email, role, inviting_user_id):
    """Create an invitation. Returns the token, which exists only now."""
    from engineer_runtime import user_accounts

    if role not in (APPROVER, VIEWER, OWNER):
        raise WorkspaceError("That is not a role this supports.")
    if not may(role_of(workspace_id, inviting_user_id), "invite"):
        raise WorkspaceError("Only an owner can invite people here.")

    inviter = user_accounts.by_id(inviting_user_id)
    if inviter is None:
        raise WorkspaceError("That account no longer exists.")
    if not inviter.get("email_verified"):
        # An unconfirmed address must not be able to send mail to somebody
        # else in this product's name.
        raise WorkspaceError(
            "Confirm your own email address before inviting anyone.")

    email = user_accounts.normalize_email(email)
    if len(members(workspace_id)) >= MAX_MEMBERS:
        raise WorkspaceError("This workspace already has as many people as it allows.")

    existing = user_accounts.by_email(email)
    if existing and role_of(workspace_id, existing["id"]):
        raise WorkspaceError("That person is already a member of this workspace.")

    token = secrets.token_urlsafe(32)
    now = time.time()
    with _connect() as connection:
        connection.execute(
            "UPDATE invitations SET used_at = ? "
            "WHERE workspace_id = ? AND email = ? AND used_at IS NULL",
            (now, str(workspace_id), email))
        connection.execute(
            "INSERT INTO invitations (token_hash, workspace_id, email, role, "
            "invited_by, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_hash(token), str(workspace_id), email, role, str(inviting_user_id),
             now, now + INVITE_TTL_SECONDS))
        connection.execute("DELETE FROM invitations WHERE expires_at < ?", (now - 86400,))
    return token


def check_invite(token):
    """The invitation this token names, or None with a reason."""
    if not token or not isinstance(token, str) or len(token) > 512:
        return None, "That invitation link is not valid."
    with _connect() as connection:
        row = connection.execute("SELECT * FROM invitations WHERE token_hash = ?",
                                 (_hash(token),)).fetchone()
    if row is None:
        return None, "That invitation link is not valid."
    if row["used_at"] is not None:
        return None, "That invitation has already been used."
    if row["expires_at"] < time.time():
        return None, "That invitation has expired. Ask for a new one."
    workspace = by_id(row["workspace_id"])
    if workspace is None:
        return None, "That workspace no longer exists."
    return {"workspace": workspace, "email": row["email"], "role": row["role"]}, None


def accept_invite(token, user_id):
    """Join the workspace the invitation names.

    The invitation is for an address, so the person accepting has to be
    signed in as that address and have confirmed it. Otherwise an invitation
    forwarded to somebody else would let them in instead.
    """
    from engineer_runtime import user_accounts

    details, reason = check_invite(token)
    if details is None:
        raise WorkspaceError(reason)

    account = user_accounts.by_id(user_id)
    if account is None:
        raise WorkspaceError("That account no longer exists.")
    if account["email"] != details["email"]:
        raise WorkspaceError(
            f"This invitation was sent to {details['email']}. Sign in as that "
            "address to accept it.")
    if not account.get("email_verified"):
        raise WorkspaceError(
            "Confirm your email address before joining a workspace.")

    now = time.time()
    with _connect() as connection:
        claimed = connection.execute(
            "UPDATE invitations SET used_at = ? WHERE token_hash = ? AND used_at IS NULL",
            (now, _hash(token)))
        if claimed.rowcount != 1:
            raise WorkspaceError("That invitation has already been used.")
        connection.execute(
            "INSERT OR REPLACE INTO memberships "
            "(workspace_id, user_id, role, joined_at, invited_by) VALUES (?, ?, ?, ?, ?)",
            (details["workspace"]["id"], str(user_id), details["role"], now, None))
    logger.info("A person joined a workspace by invitation")
    return details["workspace"]


def pending_invitations(workspace_id):
    with _connect() as connection:
        rows = connection.execute(
            "SELECT email, role, created_at, expires_at FROM invitations "
            "WHERE workspace_id = ? AND used_at IS NULL AND expires_at >= ? "
            "ORDER BY created_at", (str(workspace_id), time.time())).fetchall()
    return [dict(row) for row in rows]


def revoke_invitations(workspace_id, email, acting_user_id):
    if not may(role_of(workspace_id, acting_user_id), "invite"):
        raise WorkspaceError("Only an owner can withdraw an invitation.")
    with _connect() as connection:
        connection.execute(
            "UPDATE invitations SET used_at = ? "
            "WHERE workspace_id = ? AND email = ? AND used_at IS NULL",
            (time.time(), str(workspace_id), str(email).strip().lower()))
    return True


def delete_memberships_for_user(user_id):
    """Called when an account goes, so no workspace lists a ghost."""
    with _connect() as connection:
        connection.execute("DELETE FROM memberships WHERE user_id = ?", (str(user_id),))
        connection.execute("DELETE FROM workspaces WHERE personal_for = ?", (str(user_id),))
