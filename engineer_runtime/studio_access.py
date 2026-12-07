"""Who is making this request.

Two ways in, and one answer. Everything downstream — data isolation, who may
approve a cleaning run, what the audit log records — reads `actor()` and does
not care which way was used.

1. Signed-in users (engineer_runtime.user_accounts): email and password, self
   service. This is how customers use the product.
2. Operator-provisioned HTTP Basic tokens (CLEANER_AUTH_ACCOUNTS): a random
   token per account, digest in an environment variable. Kept for automation
   and for anyone already deployed this way. When configured, it takes
   precedence and the login form is not used.

Require TLS in deployment. This is not SSO.
"""
import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import logging
import secrets
from contextvars import ContextVar
from urllib.parse import quote

from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse

logger = logging.getLogger(__name__)

_ACTOR = ContextVar("cleaner_actor", default=None)
_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_DIGEST = re.compile(r"^[a-f0-9]{64}$")


def accounts():
    raw = os.getenv("CLEANER_AUTH_ACCOUNTS", "")
    if not raw:
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict) or not parsed or len(parsed) > 1000:
        raise ValueError("Invalid account configuration")
    for name, account in parsed.items():
        if (not _NAME.fullmatch(name) or not isinstance(account, dict)
                or set(account) != {"token_sha256", "role"}
                or account["role"] not in {"analyst", "approver"}
                or not isinstance(account["token_sha256"], str)
                or not _DIGEST.fullmatch(account["token_sha256"])):
            raise ValueError("Invalid account configuration")
    return parsed


def actor():
    return _ACTOR.get()


def login_required():
    """Whether anonymous use is refused.

    On by default once anyone can sign in, and always on in production. Set
    STUDIO_ALLOW_ANONYMOUS=true to run a throwaway local copy with no account.
    """
    if os.getenv("ENVIRONMENT", "").lower() == "production":
        return True
    return os.getenv("STUDIO_ALLOW_ANONYMOUS", "").strip().lower() not in {"1", "true", "yes"}


def permitted(permission):
    """Whether the current actor may do this in the workspace they are in."""
    from engineer_runtime import workspaces

    current = actor()
    if current is None:
        # Anonymous local use, where that is allowed at all, can do anything.
        return not login_required()
    if current.get("kind") == "token":
        # Operator-provisioned accounts keep their configured two-role model.
        return current["role"] == "approver" or permission == "read"
    return workspaces.may(current.get("role"), permission)


def approval_permitted():
    if os.getenv("CLEANER_AUTH_ACCOUNTS") or os.getenv("ENVIRONMENT", "").lower() == "production":
        current = actor()
        if current is not None and current.get("kind") == "token":
            return current["role"] == "approver"
    return permitted("approve")


def actor_label():
    current = actor()
    return "authenticated_account:" + current["name"] if current else "anonymous_session"


def access_summary():
    current = actor()
    return {"mode": "authenticated" if current else "local_session",
            "account": current["name"] if current else None,
            "role": current["role"] if current else None,
            "kind": current.get("kind") if current else None,
            "workspace": current.get("workspace_name") if current else None,
            "workspace_id": current.get("workspace_id") if current else None,
            "email_verified": current.get("email_verified") if current else None,
            "can_upload": permitted("upload"),
            "can_invite": permitted("invite"),
            "can_review": approval_permitted()}


def owner_digest(name, credential_id):
    """The value the session cookie carries to tie state to a credential.

    It folds in the credential, so a rotated token or a changed password no
    longer resolves to the same owner and cannot reach the old data.
    """
    return hashlib.sha256((str(name) + ":" + str(credential_id)).encode()).hexdigest()


def session_user(request):
    """Resolve the signed-in user named by the session cookie, or None.

    The cookie is signed, so its contents are not attacker-chosen — but it
    still has to be checked against the store, because the account may have
    been deleted or its password changed since the cookie was issued.
    """
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    from engineer_runtime import user_accounts
    try:
        record = user_accounts.by_id(user_id)
    except Exception:  # A broken user store must not become an open door.
        return None
    if not record:
        return None
    if not hmac.compare_digest(str(request.session.get("credential_id", "")),
                               record["credential_id"]):
        # The password changed after this cookie was issued: sign this one out.
        return None
    # Which workspace this browser is working in, and what this person may do
    # in it. The role is read from membership, never from the session, so a
    # cookie cannot grant a permission.
    from engineer_runtime import workspaces
    try:
        workspace, role = _active_workspace(request, record)
    except Exception:  # A broken workspace store must not become an open door.
        logger.warning("Workspace lookup failed; falling back to the personal workspace")
        return None

    return {"name": record["email"], "role": role,
            "credential_id": record["credential_id"],
            "user_id": record["id"], "kind": "user",
            "workspace_id": workspace["id"], "workspace_name": workspace["name"],
            "workspace_key": workspace["state_key"],
            "email_verified": bool(record.get("email_verified"))}


def _active_workspace(request, record):
    """The workspace in the session, or the person's own.

    A workspace id in the cookie is checked against membership every time. If
    they have been removed from it since, they fall back to their personal
    workspace rather than keeping access the cookie remembers.
    """
    from engineer_runtime import workspaces

    chosen = request.session.get("workspace_id")
    if chosen:
        role = workspaces.role_of(chosen, record["id"])
        if role:
            workspace = workspaces.by_id(chosen)
            if workspace:
                return workspace, role
        request.session.pop("workspace_id", None)

    personal = workspaces.personal_workspace(record["id"], record["email"])
    return personal, workspaces.role_of(personal["id"], record["id"]) or workspaces.OWNER


def authenticate(header, configured):
    try:
        scheme, encoded = header.split(" ", 1)
        if scheme.lower() != "basic" or len(encoded) > 1024:
            return None
        name, token = base64.b64decode(encoded, validate=True).decode("ascii").split(":", 1)
        digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    except (ValueError, UnicodeError, binascii.Error):
        return None
    record = configured.get(name)
    expected = record["token_sha256"] if record else "0" * 64
    if not hmac.compare_digest(digest, expected) or not record:
        return None
    return {"name": name, "role": record["role"], "credential_id": expected, "kind": "token"}


# Reachable without an account: the way in, and the assets the way in needs.
# Reachable without an account: the ways in, and the assets they need.
# Forgetting a password is, by definition, something you do while signed out.
PUBLIC_PATHS = ("/login", "/signup", "/forgot", "/reset", "/verify", "/invite")
PUBLIC_PREFIXES = ("/static/", "/studio/assets/", "/favicon.ico", "/healthz")


def is_public_path(path):
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


def wants_json(request):
    path = request.url.path
    if path.startswith("/api/"):
        return True
    return "application/json" in request.headers.get("accept", "") and "text/html" not in request.headers.get("accept", "")


class StudioAccessMiddleware:
    """Session middleware must wrap this middleware."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from starlette.requests import Request
        request = Request(scope)
        try:
            configured = accounts()
        except (ValueError, TypeError):
            return await PlainTextResponse("Authentication configuration invalid.", status_code=503)(scope, receive, send)

        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            blocked = self._cross_origin(request)
            if blocked:
                return await blocked(scope, receive, send)

        if configured:
            current = authenticate(request.headers.get("authorization", ""), configured)
            if not current:
                return await PlainTextResponse(
                    "Studio authentication required.", status_code=401,
                    headers={"WWW-Authenticate": 'Basic realm="Studio", charset="UTF-8"',
                             "Cache-Control": "no-store"})(scope, receive, send)
        else:
            current = session_user(request)
            if current is None:
                if request.session.get("user_id") or request.session.get("account_owner"):
                    # A cookie for an account that no longer resolves.
                    request.session.clear()
                if login_required() and not is_public_path(request.url.path):
                    return await self._unauthenticated(request)(scope, receive, send)

        if current:
            # A signed session cookie cannot transfer another account's data.
            owner = owner_digest(current["name"], current["credential_id"])
            if request.session.get("account_owner") != owner:
                preserved = {key: request.session[key]
                             for key in ("user_id", "credential_id")
                             if key in request.session}
                request.session.clear()
                request.session.update(preserved)
                request.session["account_owner"] = owner

        marker = _ACTOR.set(current)
        try:
            await self.app(scope, receive, send)
        finally:
            _ACTOR.reset(marker)

    def _cross_origin(self, request):
        """Refuse a state-changing request that another site caused.

        The session cookie is SameSite=lax, so a cross-site POST arrives
        without it; this is the second lock on the same door.
        """
        origin = request.headers.get("origin")
        expected = os.getenv("STUDIO_PUBLIC_ORIGIN", str(request.base_url).rstrip("/"))
        if request.headers.get("sec-fetch-site") == "cross-site" or (origin and origin != expected):
            return PlainTextResponse("Cross-origin mutation blocked.", status_code=403)
        return None

    def _unauthenticated(self, request):
        if wants_json(request):
            return JSONResponse({"error": "Sign in to continue.", "login_url": "/login"},
                                status_code=401, headers={"Cache-Control": "no-store"})
        destination = request.url.path
        if request.url.query:
            destination += "?" + request.url.query
        target = "/login" if destination in ("/", "") else "/login?next=" + quote(destination, safe="")
        return RedirectResponse(target, status_code=303)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Generate a random Studio account token and its configuration digest")
    parser.add_argument("username")
    parser.add_argument("--role", choices=["analyst", "approver"], default="approver")
    args = parser.parse_args()
    if not _NAME.fullmatch(args.username):
        parser.error("Invalid username")
    token = secrets.token_urlsafe(32)
    print("Private login token (save securely; never commit):", token)
    print("Account configuration:", json.dumps({args.username: {
        "role": args.role, "token_sha256": hashlib.sha256(token.encode()).hexdigest()}}))
