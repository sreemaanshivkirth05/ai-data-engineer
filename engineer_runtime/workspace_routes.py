"""Managing a workspace: who is in it, what they may do, and inviting people.

Kept apart from the auth routes because this is about a shared thing rather
than about one person's credentials.
"""
import logging
import os
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from engineer_runtime import email_verification, password_reset, user_accounts, workspaces
from engineer_runtime.studio_access import session_user

logger = logging.getLogger(__name__)
router = APIRouter()

_templates = None


def attach_templates(templates):
    global _templates
    _templates = templates


def _render(request, page, status_code=200, **context):
    return _templates.TemplateResponse(
        request, page, {"request": request, **context},
        status_code=status_code, headers={"Cache-Control": "no-store"})


def _signed_in(request):
    user = session_user(request)
    if not user:
        return None, RedirectResponse("/login?next=%2Fworkspace", status_code=303)
    return user, None


def _page(request, user, **extra):
    """Everything the workspace page shows, for whichever workspace is active."""
    workspace_id = user["workspace_id"]
    role = user["role"]
    account = user_accounts.by_id(user["user_id"])
    return _render(request, "workspace.html",
                   workspace=workspaces.by_id(workspace_id),
                   role=role,
                   can_manage=workspaces.may(role, "manage"),
                   can_invite=workspaces.may(role, "invite"),
                   members=workspaces.members(workspace_id),
                   invitations=workspaces.pending_invitations(workspace_id),
                   mine=workspaces.list_for_user(user["user_id"]),
                   account=account,
                   roles=[(name, workspaces.ROLE_DESCRIPTION[name])
                          for name in workspaces.ROLES],
                   **extra)


@router.get("/workspace")
async def workspace_page(request: Request):
    user, redirect = _signed_in(request)
    if redirect:
        return redirect
    return _page(request, user)


@router.post("/workspace/switch")
async def switch_workspace(request: Request, workspace_id: str = Form(...)):
    """Move this browser into another workspace this person belongs to."""
    user, redirect = _signed_in(request)
    if redirect:
        return redirect
    if not workspaces.role_of(workspace_id, user["user_id"]):
        return _page(request, user, status_code=403,
                     error="You are not a member of that workspace.")
    request.session["workspace_id"] = str(workspace_id)
    return RedirectResponse("/studio/", status_code=303)


@router.post("/workspace/create")
async def create_workspace(request: Request, name: str = Form("")):
    user, redirect = _signed_in(request)
    if redirect:
        return redirect
    try:
        created = workspaces.create_workspace(name, user["user_id"])
    except workspaces.WorkspaceError as error:
        return _page(request, user, status_code=400, error=str(error))
    request.session["workspace_id"] = created["id"]
    return RedirectResponse("/workspace", status_code=303)


@router.post("/workspace/invite")
async def invite_member(request: Request, email: str = Form(""), role: str = Form("viewer")):
    user, redirect = _signed_in(request)
    if redirect:
        return redirect
    try:
        token = workspaces.invite(user["workspace_id"], email, role, user["user_id"])
    except (workspaces.WorkspaceError, user_accounts.AccountError) as error:
        return _page(request, user, status_code=400, error=str(error))

    link = str(request.base_url).rstrip("/") + "/invite?token=" + quote(token, safe="")
    outcome = _send_invitation(email, link, user)
    notice = f"Invitation sent to {email}."
    hint = None
    if not outcome["delivered"] and outcome.get("method") == "log":
        notice = "No mail server is configured, so nothing was sent. The link is below."
        hint = link
    return _page(request, user, notice=notice, invite_link=hint)


def _send_invitation(email, link, inviter):
    from email.message import EmailMessage
    if not password_reset.smtp_configured():
        logger.warning("No SMTP_HOST configured, so no invitation was sent: %s", link)
        return {"delivered": False, "method": "log", "link": link}
    message = EmailMessage()
    message["Subject"] = f"{inviter['name']} invited you to a workspace"
    message["From"] = os.getenv("SMTP_FROM", "no-reply@localhost")
    message["To"] = email
    message.set_content(
        f"{inviter['name']} has invited you to the "
        f"\"{inviter['workspace_name']}\" workspace in Data Quality Studio.\n\n"
        f"    {link}\n\n"
        "The link works once. If you were not expecting this, ignore it.\n")
    return password_reset.send_message(message)


@router.post("/workspace/role")
async def change_role(request: Request, user_id: str = Form(...), role: str = Form(...)):
    user, redirect = _signed_in(request)
    if redirect:
        return redirect
    try:
        workspaces.set_role(user["workspace_id"], user_id, role, user["user_id"])
    except workspaces.WorkspaceError as error:
        return _page(request, user, status_code=400, error=str(error))
    return _page(request, user, notice="Role updated.")


@router.post("/workspace/remove")
async def remove_member(request: Request, user_id: str = Form(...)):
    user, redirect = _signed_in(request)
    if redirect:
        return redirect
    leaving = str(user_id) == str(user["user_id"])
    try:
        workspaces.remove_member(user["workspace_id"], user_id, user["user_id"])
    except workspaces.WorkspaceError as error:
        return _page(request, user, status_code=400, error=str(error))
    if leaving:
        # They are no longer in it, so the session must not keep pointing there.
        request.session.pop("workspace_id", None)
        return RedirectResponse("/workspace", status_code=303)
    return _page(request, user, notice="Removed from this workspace.")


@router.post("/workspace/revoke")
async def revoke_invitation(request: Request, email: str = Form(...)):
    user, redirect = _signed_in(request)
    if redirect:
        return redirect
    try:
        workspaces.revoke_invitations(user["workspace_id"], email, user["user_id"])
    except workspaces.WorkspaceError as error:
        return _page(request, user, status_code=400, error=str(error))
    return _page(request, user, notice="Invitation withdrawn.")


@router.get("/invite")
async def invitation_page(request: Request, token: str = ""):
    details, reason = workspaces.check_invite(token)
    if details is None:
        return _render(request, "invite.html", error=reason)

    user = session_user(request)
    return _render(request, "invite.html", invitation=details, token=token,
                   signed_in_as=user["name"] if user else None,
                   needs_verification=bool(
                       user and not user.get("email_verified")))


@router.post("/invite")
async def accept_invitation(request: Request, token: str = Form(...)):
    user = session_user(request)
    if not user:
        return RedirectResponse("/login?next=" + quote("/invite?token=" + token, safe=""),
                                status_code=303)
    try:
        workspace = workspaces.accept_invite(token, user["user_id"])
    except workspaces.WorkspaceError as error:
        details, _ = workspaces.check_invite(token)
        return _render(request, "invite.html", invitation=details, token=token,
                       error=str(error), signed_in_as=user["name"],
                       status_code=400)
    request.session["workspace_id"] = workspace["id"]
    return RedirectResponse("/studio/", status_code=303)
