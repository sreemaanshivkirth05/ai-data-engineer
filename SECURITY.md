# Security

What this protects against, what it does not, and what you must do before
putting it in front of customers. The limits are the important part — a list
of things that are covered, with no mention of what is not, is how people end
up surprised.

## Accounts and sessions

Passwords are hashed with **scrypt** (n=2^14, r=8), which is memory-hard: an
attacker with a stolen database cannot trade memory for speed the way they can
against plain SHA-256. The cost parameters are stored alongside each hash, so
they can be raised later without invalidating anyone's password.

- A wrong password and an unknown address produce the **same answer**, and an
  unknown address still spends a real hash. Neither the message nor the
  response time says whether an address has an account.
- Sign-in **clears the session first**, so a session id chosen before login
  cannot survive into the authenticated one.
- Failed attempts are counted **per address and per client**, so one cannot be
  used to lock out the other. A successful sign-in clears the count.
- The session cookie carries a digest of the current password hash. Changing a
  password therefore signs out every other device, immediately.
- `next=` is restricted to same-site paths. Backslashes and control characters
  are refused too, because a browser reads `/\evil.com` as protocol-relative
  and leaves the site.

## Data isolation

Every dataset, cleaning run, approval, queued job and analysis thread is scoped
to an owner derived from the account **and its current credential**. Rotating a
credential changes the owner key, so an old session cannot reach the data.
`tests/test_accounts_and_isolation.py` holds this down, including the case of a
second account seeing nothing of the first.

## Requests

- **Cross-origin writes are refused** for every request, authenticated or not,
  by Origin and `Sec-Fetch-Site`. The session cookie is `SameSite=lax` and
  `HttpOnly`, and `Secure` in production.
- **Clickjacking**: `X-Frame-Options: DENY` and `frame-ancestors 'none'`. This
  matters here because the Studio has buttons that apply and approve changes to
  data; framed, those clicks can be stolen.
- **CSP**: `script-src 'self'` plus hashes for the two small inline scripts that
  must run before paint. Never `unsafe-inline` or `unsafe-eval` for scripts.
  The hashes are computed from the HTML files at startup, so a changed script
  stops running — a visible, harmless failure rather than a silent hole.
- Responses carry `nosniff`, `Referrer-Policy: same-origin`, and HSTS in
  production.

## What the browser is never sent

Server paths, raw tracebacks, and provider error text are stripped before they
reach a response. The cleaning planner never emits raw provider output or
prompt text, and failures are reduced to a small set of named categories.
`tests/test_security_posture.py` asserts that a successful run and a rejected
upload both come back free of filesystem paths.

## What the model is sent

With a remote provider configured, **column metadata leaves the machine** —
names, types, counts. Raw cell values and your free-text requirements do not.
Protected and identifier-like columns are excluded from prompts entirely.

If that is still too much, set `MODEL_PROVIDER=ollama` to run the model on your
own hardware, or `MODEL_PROVIDER=deterministic` to use no model at all. Cleaning
is fully functional with no model; analysis works but reads questions literally
rather than with a model's help.

## Not covered

Read this part twice.

- **No email verification.** Someone can sign up with an address they do not
  own. Password reset now exists and proves control of the mailbox at reset
  time, but nothing proves it at signup.
- **No roles within an account.** Anyone signed in to an account can approve
  changes to that account's data. There is no viewer-only user, no audit of who
  invited whom, and no organisation or team concept.
- **No multi-factor authentication.**
- **Rate limiting is per process, in memory.** Sign-in, uploads, cleaning,
  analysis and design are each limited per account, but the counts live in the
  process: two workers allow twice the traffic and a restart forgets
  everything. It guards against one account running away with the machine, not
  against a distributed flood — that belongs in front of the application.
- **Uploaded files are stored unencrypted** on the server's disk, under
  `datasets/` and `outputs/`, and nothing deletes them on a schedule. A person
  can now delete their account and its data themselves (see below), and the
  offline retention tools exist, but there is no automatic sweep.
- **No backups** of the user database or of stored datasets.
- **Session storage is a signed cookie**, not server-side. Sessions cannot be
  revoked centrally other than by changing a password.
- **TLS is not provided.** Run it behind a reverse proxy that terminates HTTPS.
  Nothing here is safe over plain HTTP.

## Deleting an account

A signed-in person can delete their account and its data from `/account`. It
needs their password and their own address typed out, because a deletion
cannot be undone and should not be reachable by one stray click.

The routine removes files whose paths it reads from saved state, so every path
is resolved and checked to be inside a directory this application manages.
Anything else is reported as refused rather than removed — tested against `..`,
against a symlink pointing out of the managed roots, and against system paths.

The cleaning audit trail is kept, and the page says so: it holds run
identifiers, policy versions and per-cell digests — hashes, never values, and
no email address — and the integrity claims about already-exported runs rest on
it.

## Password reset

Reset tokens are random 256-bit values, and only their hash is stored, so a
stolen database does not hand over working links. A token is single use,
expires (an hour by default), and asking for a new one invalidates any
outstanding link for that account. Using one rotates the credential, which
signs every other session out — the behaviour you want if someone else had got
in.

The forgot-password form gives the same answer whether or not the address has
an account, for the same reason the sign-in form does.

Delivery is pluggable. With no `SMTP_HOST` configured the link is written to
the log and shown on the page, so the flow works in development without a mail
server; that notice never appears once SMTP is configured. A failing mail
server is never reported as a sent message.

## Before deploying

1. Set `ENVIRONMENT=production` and a real `SESSION_SECRET_KEY`
   (`python -c "import secrets;print(secrets.token_urlsafe(48))"`).
   Changing it signs everyone out.
2. Set `STUDIO_PUBLIC_ORIGIN` to the real public URL, so cross-origin writes are
   compared against the right thing.
3. Terminate TLS in front of the app.
4. Put a rate limit in front of the upload, cleaning and analysis endpoints.
5. Configure `SMTP_HOST` and the rest of the SMTP settings, or password reset
   links will be written to the log instead of being sent.
6. Rotate any API key that has ever been pasted into a screenshot, a chat, or a
   commit. Keys in `.env` are gitignored; keys in screenshots are not.
7. Decide a retention policy for `datasets/` and `outputs/`. Per-account
   deletion exists; a scheduled sweep does not.

## Reporting a problem

Open a private security advisory on the repository rather than a public issue.
