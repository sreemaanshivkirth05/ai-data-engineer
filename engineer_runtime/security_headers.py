"""Response headers that close off whole classes of attack.

None of these are a substitute for the checks in the application. They are
the cheap, blanket defences that stop a mistake elsewhere from becoming an
incident.

Why each one is here:

frame-ancestors / X-Frame-Options
    The Studio has buttons that apply changes to data and approve them. If
    another site can load it in an invisible frame, it can line that frame up
    under something the person means to click and have them approve a change
    they never saw. Nothing in this product needs to be embedded anywhere.

X-Content-Type-Options
    An uploaded file served back with a guessable content type can be sniffed
    into something executable. This turns off the guessing.

Content-Security-Policy
    Limits where scripts may come from, so an injected string cannot pull in
    code from elsewhere. Styles still allow inline, because the charting
    libraries write element styles directly; scripts do not.

Referrer-Policy
    URLs here can carry a dataset or run identifier. Those should not be sent
    to other sites in a Referer header.

Strict-Transport-Security
    Production only, and only meaningful over TLS: once seen, the browser
    refuses to talk to this host over plain HTTP.
"""
import base64
import hashlib
import os
import re
from pathlib import Path

# Pages carry one or two small inline scripts that have to run before the
# page paints — setting the theme from storage, so there is no flash of the
# wrong one. Moving them to a file would bring the flash back, and allowing
# 'unsafe-inline' would undo most of what the policy is for.
#
# So their hashes are computed from the files themselves at import. A script
# that changes without its hash being recomputed simply stops running, which
# is a visible, harmless failure rather than a silent hole in the policy.
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S | re.I)

HTML_SOURCES = (
    Path("frontend/dist/index.html"),
    Path("frontend/index.html"),
    Path("templates/layout.html"),
    Path("templates/login.html"),
    Path("templates/account.html"),
)


def inline_script_hashes(paths=HTML_SOURCES):
    digests = set()
    for path in paths:
        try:
            markup = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for body in INLINE_SCRIPT.findall(markup):
            digest = hashlib.sha256(body.encode("utf-8")).digest()
            digests.add("'sha256-" + base64.b64encode(digest).decode("ascii") + "'")
    return sorted(digests)


SCRIPT_SRC = " ".join(["'self'", *inline_script_hashes()])

CSP = "; ".join((
    "default-src 'self'",
    "base-uri 'self'",
    "frame-ancestors 'none'",
    "object-src 'none'",
    "form-action 'self'",
    "img-src 'self' data: blob:",
    # Chart and diagram libraries set element styles directly.
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self' data:",
    "script-src " + SCRIPT_SRC,
    "connect-src 'self'",
))

HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=(), payment=()",
}


def is_production():
    return os.getenv("ENVIRONMENT", "").lower() == "production"


class SecurityHeadersMiddleware:
    """Adds the headers above to every response, without overwriting one a
    route set deliberately."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                existing = {key.decode("latin-1").lower()
                            for key, _ in message.get("headers", [])}
                extra = []
                for name, value in HEADERS.items():
                    if name.lower() not in existing:
                        extra.append((name.encode("latin-1"), value.encode("latin-1")))
                if is_production() and "strict-transport-security" not in existing:
                    extra.append((b"Strict-Transport-Security",
                                  b"max-age=31536000; includeSubDomains"))
                message = dict(message)
                message["headers"] = list(message.get("headers", [])) + extra
            await send(message)

        await self.app(scope, receive, send_with_headers)
