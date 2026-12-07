"""Proving that the address on an account belongs to the person using it.

Password reset proves control of a mailbox at reset time. Nothing proved it
at signup, so anyone could register with someone else's address — and then
that person receives mail about an account they never made, or finds their
address taken when they try to sign up themselves.

What being unverified costs you
-------------------------------
The decision here is how hard to push. Refusing to let someone in until they
click a link is the strictest option and the most likely to lose them at the
door, particularly with no mail server configured, where the link goes to a
log file.

So an unverified account can sign in and use the Studio on its own data, and
cannot do the two things where a wrongly-held address causes harm to someone
else: it cannot invite anyone, and it cannot be invited into someone else's
workspace. Those are the paths by which an unverified address would reach
another person. The restriction is stated on screen rather than discovered.

Tokens work exactly as the reset tokens do, for the same reasons: only the
hash is stored, single use, expiring, and a new request retires the old one.
"""
import hashlib
import logging
import os
import secrets
import time

logger = logging.getLogger(__name__)

TOKEN_BYTES = 32
DEFAULT_TTL_SECONDS = 7 * 24 * 3600  # A week: this link is often opened later.

_SCHEMA = """
CREATE TABLE IF NOT EXISTS email_verifications (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    email TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used_at REAL
);
CREATE INDEX IF NOT EXISTS email_verifications_user ON email_verifications (user_id);
"""


def ttl_seconds():
    try:
        return max(300, min(30 * 24 * 3600,
                            int(os.getenv("EMAIL_VERIFICATION_TTL_SECONDS",
                                          str(DEFAULT_TTL_SECONDS)))))
    except ValueError:
        return DEFAULT_TTL_SECONDS


def required():
    """Whether verification is enforced at all.

    On by default. A local copy with no mail server can turn it off rather
    than leaving people stuck behind a link they will never receive.
    """
    return os.getenv("REQUIRE_EMAIL_VERIFICATION", "true").strip().lower() not in (
        "0", "false", "no")


def _connect():
    from engineer_runtime import user_accounts
    connection = user_accounts._connect()
    connection.executescript(_SCHEMA)
    return connection


def _hash(token):
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def issue(user_id, email):
    """A verification token, retiring any outstanding one for this account."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    now = time.time()
    with _connect() as connection:
        connection.execute(
            "UPDATE email_verifications SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
            (now, str(user_id)))
        connection.execute(
            "INSERT INTO email_verifications "
            "(token_hash, user_id, email, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
            (_hash(token), str(user_id), str(email), now, now + ttl_seconds()))
        connection.execute("DELETE FROM email_verifications WHERE expires_at < ?",
                           (now - 86400,))
    return token


def check(token):
    """The account this token verifies, or None with a reason."""
    from engineer_runtime import user_accounts

    if not token or not isinstance(token, str) or len(token) > 512:
        return None, "That verification link is not valid."
    with _connect() as connection:
        row = connection.execute(
            "SELECT * FROM email_verifications WHERE token_hash = ?", (_hash(token),)
        ).fetchone()
    if row is None:
        return None, "That verification link is not valid."
    if row["used_at"] is not None:
        return None, "That link has already been used. Your email is confirmed."
    if row["expires_at"] < time.time():
        return None, "That link has expired. Sign in and ask for a new one."
    user = user_accounts.by_id(row["user_id"])
    if user is None:
        return None, "That account no longer exists."
    if user["email"] != row["email"]:
        # The address changed after the link was sent, so it would confirm
        # something nobody asked for.
        return None, "That link was sent to a different address. Ask for a new one."
    return user, None


def spend(token):
    """Mark the address confirmed, once."""
    from engineer_runtime import user_accounts

    user, reason = check(token)
    if user is None:
        raise user_accounts.AccountError(reason)

    now = time.time()
    with _connect() as connection:
        claimed = connection.execute(
            "UPDATE email_verifications SET used_at = ? "
            "WHERE token_hash = ? AND used_at IS NULL", (now, _hash(token)))
        if claimed.rowcount != 1:
            raise user_accounts.AccountError("That link has already been used.")
    logger.info("Email address confirmed for an account")
    return user_accounts.mark_email_verified(user["id"])


SUBJECT = "Confirm your email address"

BODY = """Confirm this address so we know the account reaches you.

    {link}

The link works once. If you did not create an account, somebody typed your
address by mistake — ignore this and nothing more will happen.
"""


def compose(email, link):
    from email.message import EmailMessage
    message = EmailMessage()
    message["Subject"] = SUBJECT
    message["From"] = os.getenv("SMTP_FROM", "no-reply@localhost")
    message["To"] = email
    message.set_content(BODY.format(link=link))
    return message


def send(email, link):
    """Deliver it, or log it when there is nowhere to send it."""
    from engineer_runtime import password_reset

    if not password_reset.smtp_configured():
        logger.warning("No SMTP_HOST configured, so no email was sent. The "
                       "verification link for this account is: %s", link)
        return {"delivered": False, "method": "log", "link": link}
    return password_reset.send_message(compose(email, link))


def restriction_notice():
    return ("Confirm your email address to invite people or join another "
            "workspace. Everything else works in the meantime.")
