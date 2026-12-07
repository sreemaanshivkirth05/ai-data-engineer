"""Resetting a forgotten password.

Without this, forgetting a password means losing the account and everything
in it, with no way back. That makes it the second thing to fix after being
able to leave.

How the token works
-------------------
A reset token is a random 256-bit value. Only its **hash** is stored, the
same way a password is, so a stolen database does not hand over working reset
links. The token is single use and expires, and requesting a new one
invalidates any outstanding token for that account — so a link someone found
in an old email cannot be used after a newer one has been asked for.

Using a token changes the password, which rotates the credential, which signs
every existing session for that account out. That is the behaviour you want
after a reset: if someone else had got in, they are now out.

Sending the email
-----------------
Delivery is deliberately pluggable. Out of the box the message is written to
the log, which means the whole flow can be exercised with no mail server at
all — in development you copy the link out of the console. Configure SMTP and
the same code posts it instead.

What this does not do
---------------------
It does not confirm that an address belongs to the person who typed it at
signup. Email verification is a separate thing and is still missing; a reset
link proves control of the mailbox at reset time, not at signup.
"""
import hashlib
import hmac
import logging
import os
import secrets
import smtplib
import sqlite3
import time
from email.message import EmailMessage

logger = logging.getLogger(__name__)

TOKEN_BYTES = 32
DEFAULT_TTL_SECONDS = 3600

_SCHEMA = """
CREATE TABLE IF NOT EXISTS password_resets (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used_at REAL
);
CREATE INDEX IF NOT EXISTS password_resets_user ON password_resets (user_id);
"""


def ttl_seconds():
    try:
        return max(60, min(86400, int(os.getenv("PASSWORD_RESET_TTL_SECONDS",
                                                str(DEFAULT_TTL_SECONDS)))))
    except ValueError:
        return DEFAULT_TTL_SECONDS


def _connect():
    from engineer_runtime import user_accounts
    connection = user_accounts._connect()
    connection.executescript(_SCHEMA)
    return connection


def _hash(token):
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


# ----------------------------------------------------------------------
# Issuing and spending a token
# ----------------------------------------------------------------------

def issue(user_id):
    """Create a token for this account and invalidate any earlier one.

    Returns the token itself. It is not stored anywhere, so this is the only
    moment it exists — if it is not sent now it is gone.
    """
    token = secrets.token_urlsafe(TOKEN_BYTES)
    now = time.time()
    with _connect() as connection:
        # An outstanding link must stop working once a newer one is asked for,
        # or an old email stays a way in indefinitely.
        connection.execute(
            "UPDATE password_resets SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
            (now, str(user_id)))
        connection.execute(
            "INSERT INTO password_resets (token_hash, user_id, created_at, expires_at) "
            "VALUES (?, ?, ?, ?)",
            (_hash(token), str(user_id), now, now + ttl_seconds()))
        connection.execute("DELETE FROM password_resets WHERE expires_at < ?",
                           (now - 86400,))
    return token


def _lookup(token):
    with _connect() as connection:
        return connection.execute(
            "SELECT * FROM password_resets WHERE token_hash = ?", (_hash(token),)
        ).fetchone()


def check(token):
    """The account this token is for, or None with a reason.

    Returns (user, reason). Exactly one is set.
    """
    from engineer_runtime import user_accounts

    if not token or not isinstance(token, str) or len(token) > 512:
        return None, "That reset link is not valid."
    row = _lookup(token)
    if row is None:
        return None, "That reset link is not valid. It may already have been used."
    if row["used_at"] is not None:
        return None, "That reset link has already been used. Ask for a new one."
    if row["expires_at"] < time.time():
        return None, "That reset link has expired. Ask for a new one."
    user = user_accounts.by_id(row["user_id"])
    if user is None:
        return None, "That account no longer exists."
    return user, None


def spend(token, new_password):
    """Set the new password and retire the token, or explain why not.

    The token is marked used in the same transaction that would let it be
    used again, so two simultaneous submissions cannot both succeed.
    """
    from engineer_runtime import user_accounts

    user, reason = check(token)
    if user is None:
        raise user_accounts.AccountError(reason)

    user_accounts.check_password_strength(new_password, email=user["email"])

    now = time.time()
    with _connect() as connection:
        claimed = connection.execute(
            "UPDATE password_resets SET used_at = ? WHERE token_hash = ? AND used_at IS NULL",
            (now, _hash(token)))
        if claimed.rowcount != 1:
            raise user_accounts.AccountError(
                "That reset link has already been used. Ask for a new one.")

    updated = user_accounts.set_password(user["id"], new_password)
    logger.info("Password reset completed for an account")
    return updated


def outstanding(user_id):
    with _connect() as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS c FROM password_resets "
            "WHERE user_id = ? AND used_at IS NULL AND expires_at >= ?",
            (str(user_id), time.time())).fetchone()
    return row["c"]


# ----------------------------------------------------------------------
# Delivery
# ----------------------------------------------------------------------

SUBJECT = "Reset your Data Quality Studio password"

BODY = """Someone asked to reset the password for this account.

Open this link to choose a new one:

    {link}

The link works once and expires in {minutes} minutes. If this was not you,
nothing has changed and you can ignore this message — but it is worth knowing
that somebody knows your address.
"""


def compose(email, link):
    message = EmailMessage()
    message["Subject"] = SUBJECT
    message["From"] = os.getenv("SMTP_FROM", "no-reply@localhost")
    message["To"] = email
    message.set_content(BODY.format(link=link, minutes=ttl_seconds() // 60))
    return message


def smtp_configured():
    return bool(os.getenv("SMTP_HOST"))


def send(email, link):
    """Deliver the link, or log it when there is nowhere to send it.

    Returns how it went, so the route can tell a developer the link is in the
    console rather than leaving them waiting for mail that will never come.
    """
    if not smtp_configured():
        logger.warning(
            "No SMTP_HOST configured, so no email was sent. The reset link "
            "for this request is: %s", link)
        return {"delivered": False, "method": "log", "link": link}

    return send_message(compose(email, link))


def send_message(message):
    """Post one already-composed message over SMTP.

    Shared with email verification, so both kinds of mail go out the same way
    and both fail the same way.
    """
    host = os.getenv("SMTP_HOST")
    port = int(os.getenv("SMTP_PORT", "587"))
    try:
        with smtplib.SMTP(host, port, timeout=15) as server:
            if os.getenv("SMTP_STARTTLS", "true").strip().lower() in ("1", "true", "yes"):
                server.starttls()
            user = os.getenv("SMTP_USER")
            if user:
                server.login(user, os.getenv("SMTP_PASSWORD", ""))
            server.send_message(message)
    except Exception as error:
        # Never report a message as sent when it was not, and never put the
        # provider's error in front of the person who asked for it.
        logger.error("Mail could not be sent: %s", type(error).__name__)
        return {"delivered": False, "method": "smtp", "error": type(error).__name__}
    return {"delivered": True, "method": "smtp"}
