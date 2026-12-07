"""Self-service accounts: email and password, stored locally.

The Studio's original access model was operator-provisioned Basic tokens — an
administrator generated a token and pasted a digest into an environment
variable. That works for one internal team and not at all for customers, who
need to sign themselves up.

This module is the user store. It deliberately holds no web framework
knowledge so it can be tested without a server.

Passwords are hashed with scrypt, which is memory-hard: an attacker holding a
stolen database cannot trade memory for speed the way they can against plain
SHA-256. Parameters are stored alongside each hash so they can be raised later
without invalidating existing passwords.
"""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
import unicodedata
import uuid

# n=2**14 with r=8 needs ~16 MB per hash: costly for an attacker, unnoticeable
# for one login. Stored per hash, so these can be raised later.
SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1
DK_LEN = 32

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 1024  # A megabyte password would be a cheap way to burn CPU.
MAX_EMAIL_LENGTH = 254  # RFC 5321.

# Not an email validator — a shape check. Anything subtler belongs to delivery.
EMAIL_SHAPE = re.compile(r"^[^@\s,;:<>\"]+@[^@\s,;:<>\"]+\.[A-Za-z]{2,}$")

# The passwords guessed first. Length alone does not save "password123".
COMMON_PASSWORDS = frozenset("""
password password1 password123 123456789 1234567890 qwertyuiop qwerty123
letmein123 welcome123 admin12345 iloveyou1 football123 dragon1234 monkey1234
abc123456 passw0rd1 trustno1234 sunshine12 princess12 qwertyui12 000000000
""".split())

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_login_at REAL,
    email_verified_at REAL
);
CREATE TABLE IF NOT EXISTS login_attempts (
    key TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS login_attempts_key ON login_attempts (key, at);
"""


class AccountError(ValueError):
    """A problem the person can fix, with a message written for them."""


def database_path():
    return os.getenv("PRIVATE_USER_DB", os.path.join("private", "users.db"))


def _connect():
    path = database_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.executescript(_SCHEMA)
    _add_missing_columns(connection)
    return connection


def _add_missing_columns(connection):
    """Bring an existing database up to the current schema.

    CREATE TABLE IF NOT EXISTS does nothing to a table that already exists,
    so a column added later never appears on a database created before it.
    """
    present = {row["name"] for row in connection.execute("PRAGMA table_info(users)")}
    for name, definition in (("email_verified_at", "REAL"),):
        if name not in present:
            connection.execute(f"ALTER TABLE users ADD COLUMN {name} {definition}")


# ----------------------------------------------------------------------
# Password hashing
# ----------------------------------------------------------------------

def _normalize_password(password):
    """NFKC, so a password typed on another keyboard layout still matches.

    Without this, the same characters entered with different Unicode
    composition hash differently and the person is locked out of their
    own account with no way to tell why.
    """
    if not isinstance(password, str):
        raise AccountError("Enter a password.")
    return unicodedata.normalize("NFKC", password)


def hash_password(password, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P):
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(_normalize_password(password).encode("utf-8"),
                             salt=salt, n=n, r=r, p=p, dklen=DK_LEN,
                             maxmem=n * r * 256)
    return f"scrypt${n}${r}${p}${salt.hex()}${derived.hex()}"


def verify_password(password, stored):
    """Compare in constant time; never raise on a malformed stored hash."""
    try:
        scheme, n, r, p, salt_hex, expected_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n), int(r), int(p)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
    except (AttributeError, ValueError):
        return False
    try:
        derived = hashlib.scrypt(_normalize_password(password).encode("utf-8"),
                                 salt=salt, n=n, r=r, p=p, dklen=len(expected),
                                 maxmem=n * r * 256)
    except (AccountError, ValueError):
        return False
    return hmac.compare_digest(derived, expected)


# A hash of a password nobody holds. Verifying against it on an unknown email
# costs the same as a real check, so response time does not reveal which
# addresses have accounts.
_DUMMY_HASH = None


def _dummy_hash():
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(32))
    return _DUMMY_HASH


# ----------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------

def normalize_email(email):
    if not isinstance(email, str):
        raise AccountError("Enter an email address.")
    cleaned = unicodedata.normalize("NFKC", email).strip().lower()
    if not cleaned:
        raise AccountError("Enter an email address.")
    if len(cleaned) > MAX_EMAIL_LENGTH or not EMAIL_SHAPE.fullmatch(cleaned):
        raise AccountError("That does not look like an email address.")
    return cleaned


def normalize_email_or_blank(email):
    """Normalize for comparison, returning "" rather than raising.

    Used where a typed address is being checked against a known one: a
    malformed entry is simply not a match, which is not an error worth
    interrupting the person for.
    """
    try:
        return normalize_email(email)
    except AccountError:
        return ""


def check_password_strength(password, email=None):
    password = _normalize_password(password)
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AccountError(
            f"Use at least {MIN_PASSWORD_LENGTH} characters. A short phrase you "
            "will remember beats a short word with symbols in it."
        )
    if len(password) > MAX_PASSWORD_LENGTH:
        raise AccountError("That password is too long.")
    if password.lower() in COMMON_PASSWORDS:
        raise AccountError("That password is one of the first ones guessed. Choose another.")
    if email and password.lower() == str(email).strip().lower():
        raise AccountError("Your password cannot be your email address.")
    return password


# ----------------------------------------------------------------------
# Rate limiting
# ----------------------------------------------------------------------

def _window_seconds():
    return max(1, int(os.getenv("AUTH_LOCKOUT_WINDOW_SECONDS", "900")))


def _max_attempts():
    return max(1, int(os.getenv("AUTH_MAX_ATTEMPTS", "10")))


def record_attempt(key):
    window = _window_seconds()
    with _connect() as connection:
        connection.execute("INSERT INTO login_attempts VALUES (?, ?)", (str(key)[:200], time.time()))
        # Opportunistic cleanup: the table never needs to outlive the window.
        connection.execute("DELETE FROM login_attempts WHERE at < ?", (time.time() - window,))


def attempts_remaining(key):
    window = _window_seconds()
    with _connect() as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS c FROM login_attempts WHERE key = ? AND at >= ?",
            (str(key)[:200], time.time() - window),
        ).fetchone()
    return max(0, _max_attempts() - row["c"])


def rate_limited(key):
    return attempts_remaining(key) <= 0


def clear_attempts(key):
    with _connect() as connection:
        connection.execute("DELETE FROM login_attempts WHERE key = ?", (str(key)[:200],))


def lockout_message():
    minutes = max(1, _window_seconds() // 60)
    return (f"Too many sign-in attempts. Wait {minutes} minutes and try again, "
            "or reset your password.")


# ----------------------------------------------------------------------
# Accounts
# ----------------------------------------------------------------------

def _public(row):
    keys = row.keys()
    verified = row["email_verified_at"] if "email_verified_at" in keys else None
    return {"id": row["id"], "email": row["email"],
            "created_at": row["created_at"], "last_login_at": row["last_login_at"],
            "email_verified_at": verified,
            "email_verified": verified is not None,
            "credential_id": credential_id(row["password_hash"])}


def credential_id(password_hash):
    """An identifier for the *current* credential.

    The session cookie carries this. Changing a password changes it, so
    sessions opened with the old password stop resolving to the account —
    which is what signs other devices out after a password change.
    """
    return hashlib.sha256(str(password_hash).encode()).hexdigest()


def create_user(email, password):
    email = normalize_email(email)
    check_password_strength(password, email=email)
    user_id = str(uuid.uuid4())
    try:
        with _connect() as connection:
            connection.execute(
                "INSERT INTO users (id, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (user_id, email, hash_password(password), time.time()),
            )
    except sqlite3.IntegrityError:
        # Someone already holds this address. Saying so is a small disclosure,
        # but refusing without a reason makes signup unusable, and the signup
        # route is rate limited.
        raise AccountError("An account already exists for that email. Sign in instead.") from None
    return by_id(user_id)


def by_id(user_id):
    with _connect() as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ?", (str(user_id),)).fetchone()
    return _public(row) if row else None


def by_email(email):
    try:
        email = normalize_email(email)
    except AccountError:
        return None
    with _connect() as connection:
        row = connection.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    return _public(row) if row else None


def authenticate(email, password):
    """Return the user, or None. Does not rate limit — the caller does."""
    try:
        email = normalize_email(email)
    except AccountError:
        # Still spend the time, so a malformed address is not measurably faster.
        verify_password(str(password), _dummy_hash())
        return None
    with _connect() as connection:
        row = connection.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if row is None:
        verify_password(str(password), _dummy_hash())
        return None
    if not verify_password(password, row["password_hash"]):
        return None
    with _connect() as connection:
        connection.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (time.time(), row["id"]))
    return _public(row)


def set_password(user_id, new_password):
    """Set a password without knowing the old one.

    For the reset flow, which has already proved control of the mailbox. The
    strength check is the caller's to make; change_password does its own.
    """
    with _connect() as connection:
        connection.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                           (hash_password(new_password), str(user_id)))
    return by_id(user_id)


def change_password(user_id, current_password, new_password):
    with _connect() as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ?", (str(user_id),)).fetchone()
    if row is None:
        raise AccountError("That account no longer exists.")
    if not verify_password(current_password, row["password_hash"]):
        raise AccountError("That is not your current password.")
    check_password_strength(new_password, email=row["email"])
    if verify_password(new_password, row["password_hash"]):
        raise AccountError("That is the password you are already using.")
    with _connect() as connection:
        connection.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                           (hash_password(new_password), str(user_id)))
    return by_id(user_id)


def delete_user(user_id):
    """Remove the account row and anything keyed to its address.

    The caller removes the account's data first; see
    engineer_runtime.account_deletion for why that order matters.
    """
    with _connect() as connection:
        row = connection.execute("SELECT email FROM users WHERE id = ?",
                                 (str(user_id),)).fetchone()
        if row is None:
            return False
        connection.execute("DELETE FROM users WHERE id = ?", (str(user_id),))
        # Failed-attempt counters are keyed by client and address, so they
        # would otherwise outlive the account they refer to.
        connection.execute("DELETE FROM login_attempts WHERE key LIKE ?",
                           ("%|" + row["email"],))
    return True


def mark_email_verified(user_id):
    with _connect() as connection:
        connection.execute("UPDATE users SET email_verified_at = ? WHERE id = ?",
                           (time.time(), str(user_id)))
    return by_id(user_id)


def count():
    with _connect() as connection:
        return connection.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
