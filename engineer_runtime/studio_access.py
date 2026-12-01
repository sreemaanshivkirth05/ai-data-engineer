"""Optional token-based HTTP Basic authentication for the Studio.

Accounts are operator-provisioned; only SHA-256 digests of randomly generated
256-bit tokens are configured. Never use human-selected passwords as tokens.
Require TLS and reverse-proxy rate limits in deployment. This is not SSO.
"""
import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
from contextvars import ContextVar

from starlette.responses import PlainTextResponse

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


def approval_permitted():
    current = actor()
    if os.getenv("CLEANER_AUTH_ACCOUNTS") or os.getenv("ENVIRONMENT", "").lower() == "production":
        return bool(current and current["role"] == "approver")
    return True


def actor_label():
    current = actor()
    return "authenticated_account:" + current["name"] if current else "anonymous_session"


def access_summary():
    current = actor()
    return {"mode": "authenticated" if current else "local_session",
            "account": current["name"] if current else None,
            "role": current["role"] if current else None,
            "can_review": approval_permitted()}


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
    return {"name": name, "role": record["role"], "credential_id": expected}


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
        if not configured:
            # Production startup refuses missing accounts. Also fail closed if
            # runtime configuration is unexpectedly removed.
            if os.getenv("ENVIRONMENT", "").lower() == "production":
                code = 409 if request.url.path.startswith("/clean/review") else 503
                return await PlainTextResponse("Approvals disabled: authentication required.", status_code=code)(scope, receive, send)
            if request.session.get("account_owner"):
                request.session.clear()
            return await self.app(scope, receive, send)
        current = authenticate(request.headers.get("authorization", ""), configured)
        if not current:
            return await PlainTextResponse("Studio authentication required.", status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Studio", charset="UTF-8"', "Cache-Control": "no-store"})(scope, receive, send)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            expected = os.getenv("STUDIO_PUBLIC_ORIGIN", str(request.base_url).rstrip("/"))
            if request.headers.get("sec-fetch-site") == "cross-site" or (origin and origin != expected):
                return await PlainTextResponse("Cross-origin mutation blocked.", status_code=403)(scope, receive, send)
        # A signed session cookie cannot transfer another account's dataset.
        owner = hashlib.sha256((current["name"] + ":" + current["credential_id"]).encode()).hexdigest()
        if request.session.get("account_owner") != owner:
            request.session.clear()
            request.session["account_owner"] = owner
        marker = _ACTOR.set(current)
        try:
            await self.app(scope, receive, send)
        finally:
            _ACTOR.reset(marker)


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
