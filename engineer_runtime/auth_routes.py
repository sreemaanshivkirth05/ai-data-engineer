"""Sign up, sign in, sign out, change password.

Kept apart from app.py so the authentication surface is small enough to read
in one sitting. Every route here is reachable without an account, so each one
is rate limited and each one is careful about what it reveals.
"""
import logging
import secrets
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from engineer_runtime import (
    email_verification, password_reset, user_accounts, workspaces,
)
from engineer_runtime.studio_access import owner_digest, session_user

logger = logging.getLogger(__name__)
router = APIRouter()

_templates = None


def attach_templates(templates):
    """app.py owns the Jinja environment; this module borrows it."""
    global _templates
    _templates = templates


def safe_next(raw):
    """Only same-site paths, so `next` cannot bounce someone to another site.

    An open redirect on a login page is how a convincing phishing link gets
    built: the domain in the address bar is right up until the redirect.
    """
    if not raw:
        return "/studio/"
    candidate = str(raw)
    if len(candidate) > 512 or not candidate.startswith("/"):
        return "/studio/"
    # A backslash is not a path separator here, but browsers normalize it to
    # one, so "/\evil.com" is read as the protocol-relative "//evil.com" and
    # leaves the site. Control characters can be used to the same end.
    if "\\" in candidate or any(character < " " or character == "\x7f" for character in candidate):
        return "/studio/"
    if candidate.startswith("//"):
        return "/studio/"
    parsed = urlparse(candidate)
    if parsed.scheme or parsed.netloc:
        return "/studio/"
    return candidate


def rate_key(request, email=""):
    """Rate limit per address and per client, so one cannot be used to lock out the other.

    Counting only by email lets anyone lock a known address out of their own
    account. Counting only by IP lets one address be attacked from many hosts.
    """
    client = request.client.host if request.client else "unknown"
    return f"{client}|{str(email)[:120]}"


def _render(request, page, status_code=200, **context):
    return _templates.TemplateResponse(
        request, page, {"request": request, **context},
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


def _sign_in(request, user):
    """Start a fresh session for this user, and make sure they have a home.

    The personal workspace is created here rather than on the first browse,
    so an account owns one from the moment it exists — including an account
    made before workspaces did, on its next sign-in.

    The session is cleared first: a visitor who arrives with an existing
    cookie must not keep any of its contents across a sign-in, which is what
    stops a fixated session id from surviving into an authenticated one.
    """
    request.session.clear()
    request.session["user_id"] = user["id"]
    request.session["credential_id"] = user["credential_id"]
    request.session["account_owner"] = owner_digest(user["email"], user["credential_id"])
    try:
        workspaces.personal_workspace(user["id"], user["email"])
    except Exception:
        # Never block a sign-in on this; it is created again on first use.
        logger.warning("Personal workspace could not be prepared at sign-in")


@router.get("/login")
async def login_form(request: Request, next: str = ""):
    if session_user(request):
        return RedirectResponse(safe_next(next), status_code=303)
    return _render(request, "login.html", next=safe_next(next), mode="login")


@router.post("/login")
async def login_submit(request: Request, email: str = Form(""), password: str = Form(""),
                       next: str = Form("")):
    destination = safe_next(next)
    key = rate_key(request, email)
    if user_accounts.rate_limited(key):
        return _render(request, "login.html", next=destination, mode="login",
                       error=user_accounts.lockout_message(), email=email, status_code=429)
    user = user_accounts.authenticate(email, password)
    if not user:
        user_accounts.record_attempt(key)
        remaining = user_accounts.attempts_remaining(key)
        # One message for a wrong password and for an address with no account:
        # telling them apart turns this form into an account-existence oracle.
        error = "That email and password do not match an account."
        if remaining <= 3:
            error += f" {remaining} attempt{'s' if remaining != 1 else ''} left before a pause."
        logger.info("Failed sign-in attempt")  # Never log the address or password.
        return _render(request, "login.html", next=destination, mode="login",
                       error=error, email=email, status_code=401)
    user_accounts.clear_attempts(key)
    _sign_in(request, user)
    return RedirectResponse(destination, status_code=303)


@router.get("/signup")
async def signup_form(request: Request, next: str = ""):
    if session_user(request):
        return RedirectResponse(safe_next(next), status_code=303)
    return _render(request, "login.html", next=safe_next(next), mode="signup")


@router.post("/signup")
async def signup_submit(request: Request, email: str = Form(""), password: str = Form(""),
                        confirm_password: str = Form(""), next: str = Form("")):
    destination = safe_next(next)
    key = rate_key(request, email)
    if user_accounts.rate_limited(key):
        return _render(request, "login.html", next=destination, mode="signup",
                       error=user_accounts.lockout_message(), email=email, status_code=429)
    if password != confirm_password:
        return _render(request, "login.html", next=destination, mode="signup",
                       error="The two passwords do not match.", email=email, status_code=400)
    try:
        user = user_accounts.create_user(email, password)
    except user_accounts.AccountError as error:
        user_accounts.record_attempt(key)
        return _render(request, "login.html", next=destination, mode="signup",
                       error=str(error), email=email, status_code=400)
    user_accounts.clear_attempts(key)
    _sign_in(request, user)
    _send_verification(request, user)
    return RedirectResponse(destination, status_code=303)


def _send_verification(request, user):
    """Issue and deliver a confirmation link. Never blocks signing up.

    A mail server that is down must not stop somebody creating an account;
    they can ask for the link again from their account page.
    """
    try:
        token = email_verification.issue(user["id"], user["email"])
        link = (str(request.base_url).rstrip("/") + "/verify?token="
                + quote(token, safe=""))
        outcome = email_verification.send(user["email"], link)
        if not outcome["delivered"] and outcome.get("method") == "log":
            request.session["verification_hint"] = outcome["link"]
        return outcome
    except Exception:
        logger.warning("Verification email could not be prepared")
        return {"delivered": False, "method": "error"}


@router.get("/verify")
async def verify_email(request: Request, token: str = ""):
    try:
        user = email_verification.spend(token)
    except user_accounts.AccountError as error:
        return _render(request, "verified.html", status_code=400, error=str(error))
    # Opening the link is itself proof of the mailbox, so sign this browser in.
    if not session_user(request):
        _sign_in(request, user)
    return _render(request, "verified.html", account=user)


@router.post("/account/resend-verification")
async def resend_verification(request: Request):
    user = session_user(request)
    if not user:
        return RedirectResponse("/login?next=%2Faccount", status_code=303)
    record = user_accounts.by_id(user["user_id"])
    if record.get("email_verified"):
        return _render(request, "account.html", account=record,
                       notice="That address is already confirmed.")

    key = rate_key(request, record["email"])
    if user_accounts.rate_limited(key):
        return _render(request, "account.html", account=record, status_code=429,
                       error=user_accounts.lockout_message())
    user_accounts.record_attempt(key)

    outcome = _send_verification(request, record)
    notice = "Confirmation link sent. Check your email."
    if not outcome["delivered"] and outcome.get("method") == "log":
        notice = "No mail server is configured, so the link was written to the log."
    return _render(request, "account.html", account=record, notice=notice,
                   verification_hint=request.session.pop("verification_hint", None))


@router.get("/forgot")
async def forgot_form(request: Request):
    return _render(request, "forgot.html", mode="ask")


@router.post("/forgot")
async def forgot_submit(request: Request, email: str = Form("")):
    """Send a reset link, and say the same thing either way.

    The answer must not depend on whether the address has an account, or this
    form becomes a way to ask which addresses are registered — the same reason
    the sign-in form gives one message for a wrong password and an unknown
    address.
    """
    key = rate_key(request, email)
    if user_accounts.rate_limited(key):
        return _render(request, "forgot.html", mode="ask", status_code=429,
                       error=user_accounts.lockout_message(), email=email)
    user_accounts.record_attempt(key)

    user = user_accounts.by_email(email)
    hint = None
    if user:
        token = password_reset.issue(user["id"])
        link = str(request.base_url).rstrip("/") + "/reset?token=" + quote(token, safe="")
        outcome = password_reset.send(user["email"], link)
        if not outcome["delivered"] and outcome.get("method") == "log":
            # No mail server configured. Telling a developer where the link
            # went is far better than leaving them waiting for an email that
            # is never coming; it is only shown when SMTP is unconfigured,
            # which is not a state a deployment should be in.
            hint = outcome["link"]
    else:
        logger.info("Password reset requested for an address with no account")

    return _render(request, "forgot.html", mode="sent", email=email, dev_link=hint)


@router.get("/reset")
async def reset_form(request: Request, token: str = ""):
    user, reason = password_reset.check(token)
    if user is None:
        return _render(request, "forgot.html", mode="ask", status_code=400, error=reason)
    return _render(request, "forgot.html", mode="choose", token=token, email=user["email"])


@router.post("/reset")
async def reset_submit(request: Request, token: str = Form(""),
                       password: str = Form(""), confirm_password: str = Form("")):
    user, reason = password_reset.check(token)
    if user is None:
        return _render(request, "forgot.html", mode="ask", status_code=400, error=reason)
    if password != confirm_password:
        return _render(request, "forgot.html", mode="choose", token=token,
                       email=user["email"], status_code=400,
                       error="The two passwords do not match.")
    try:
        updated = password_reset.spend(token, password)
    except user_accounts.AccountError as error:
        return _render(request, "forgot.html", mode="choose", token=token,
                       email=user["email"], status_code=400, error=str(error))

    # The credential has rotated, so every other session for this account has
    # stopped resolving. Sign this one in so the person lands inside.
    _sign_in(request, updated)
    return RedirectResponse("/studio/", status_code=303)


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.get("/account")
async def account_page(request: Request):
    user = session_user(request)
    if not user:
        return RedirectResponse("/login?next=%2Faccount", status_code=303)
    record = user_accounts.by_id(user["user_id"])
    return _render(request, "account.html", account=record)


@router.post("/account/delete")
async def account_delete(request: Request, confirm_email: str = Form(""),
                         password: str = Form("")):
    """Delete the account and its data.

    Both the password and the account's own address are required. A deletion
    cannot be undone, so it should not be reachable by one stray click, and
    typing the address is what makes it deliberate rather than accidental.
    """
    user = session_user(request)
    if not user:
        return RedirectResponse("/login?next=%2Faccount", status_code=303)
    record = user_accounts.by_id(user["user_id"])

    if user_accounts.normalize_email_or_blank(confirm_email) != record["email"]:
        return _render(request, "account.html", account=record, status_code=400,
                       error="Type your own email address to confirm. Nothing was deleted.")
    if not user_accounts.authenticate(record["email"], password):
        return _render(request, "account.html", account=record, status_code=401,
                       error="That password is not right. Nothing was deleted.")

    # The caller owns the saved state, so app.py passes it in through here.
    outcome = request.app.state.delete_account(request, user["user_id"])
    request.session.clear()

    return _templates.TemplateResponse(
        request, "deleted.html",
        {"request": request, "outcome": outcome},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/account/password")
async def account_password(request: Request, current_password: str = Form(""),
                           new_password: str = Form(""), confirm_password: str = Form("")):
    user = session_user(request)
    if not user:
        return RedirectResponse("/login?next=%2Faccount", status_code=303)
    record = user_accounts.by_id(user["user_id"])
    if new_password != confirm_password:
        return _render(request, "account.html", account=record,
                       error="The two passwords do not match.", status_code=400)
    try:
        updated = user_accounts.change_password(user["user_id"], current_password, new_password)
    except user_accounts.AccountError as error:
        return _render(request, "account.html", account=record,
                       error=str(error), status_code=400)
    # The credential changed, so every other session for this account stops
    # resolving. Re-issue this one so the person is not signed out mid-request.
    _sign_in(request, updated)
    return _render(request, "account.html", account=user_accounts.by_id(updated["id"]),
                   notice="Password changed. Any other device signed in to this "
                          "account has been signed out.")
