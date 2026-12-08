<div align="center">

# Data Quality Studio

**AI Data Engineer · Data quality · Analytics · Architecture**

Clean data with approval. Ask questions with computed answers. Design pipelines with explicit assumptions.

`Python` · `Pandas` · `FastAPI` · `LLMs`

[Modules](#what-it-does) · [Architecture](#architecture) · [Getting started](#getting-started) · [Testing](#testing)

</div>

![Data Quality Studio review screen](docs/images/cleaner-plan.png)

## Platform at a glance

| Module | Capability |
| --- | --- |
| Data Cleaner | Inspect quality issues, preview changes, approve corrections and undo applied operations |
| Data Analyst | Natural-language questions translated into validated queries and computed results |
| Data Architect | Pipeline and technology recommendations based on explicit requirements |

**Design principle:** the model proposes; validated code executes. The original dataset is preserved, and unsupported operations are reported rather than silently guessed.

<table>
<tr><td width="50%"><b>Cleaning and rollback</b><br><img src="docs/images/cleaner-applied.png" alt="Applied cleaning and undo"></td><td width="50%"><b>Data analysis</b><br><img src="docs/images/analysis-thread.png" alt="Analysis thread"></td></tr>
</table>

## Contents

- [What it does](#what-it-does)
- [The idea underneath](#the-idea-underneath)
- [Architecture](#architecture)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [How cleaning stays safe](#how-cleaning-stays-safe)
- [Accounts, workspaces and roles](#accounts-workspaces-and-roles)
- [Supported files](#supported-files)
- [Project layout](#project-layout)
- [Testing](#testing)
- [Security](#security)
- [What this does not do](#what-this-does-not-do)

---

## What it does

### 1. Clean a dataset

Upload a file and say what you want in your own words — *"trim the extra
spaces and remove duplicate rows, but leave the IDs alone"*. The engine
reports what it found, shows exactly what it proposes to do about each
finding, and changes nothing until you tick it and submit.

Every row on the review screen answers the same three questions in the same
order: **what was found, what would be done, and why**. Findings are grouped
by what you can do about them:

| Group | Meaning |
| --- | --- |
| **Needs an answer from you** | The engine will not guess. Answer the question and it becomes a rule it can check. |
| **Ready to apply** | You asked for it, and it will run when you submit. |
| **Also found** | Not what you asked for, so not selected. One click away. |
| **Cannot be done here** | You asked, and there is no verified way to carry it out. Said plainly. |
| **Will not be changed** | Identifier and contact columns, whoever asks. |

Anything applied can be undone, and the original file is never overwritten.

![After applying: an undo button and a record of what ran](docs/images/cleaner-applied.png)

Questions that need a business decision — which order a date is written in,
what counts as missing, how many decimal places a number keeps — are asked
**on the decision they belong to**, once you can see the column and the count,
rather than on the upload form before you have seen anything.

### 2. Ask questions about your data

Plain-English questions against the file you have active, each answer
building on the one before it.

![An analysis thread: an exact count, an average by region with a chart, and a refusal](docs/images/analysis-thread.png)

The important property is that **the words cannot disagree with the
arithmetic**. A model turns your question into a query spec; the spec is
validated against your real columns and types; pandas executes it; the
sentence is assembled from that result. No figure can reach an answer without
having been computed, and a test parses every number out of every sentence
and fails if it was not.

A chart appears only where the result has a shape worth looking at — several
groups to compare, or a series over time. One number is not a picture. A
question that cannot be answered is refused with the reason, never answered
with something else.

### 3. Design a pipeline

Describe what you are building. It asks only the questions whose answers
change the design, each saying why it is being asked, then proposes a stack
with the tools named, a diagram, and the monthly bill.

![A costed architecture proposal with a diagram and a cost table](docs/images/architecture-proposal.png)

Costs are **arithmetic over a dated table of published list prices**, not a
model's recollection of them — models are confidently wrong about pricing and
pricing changes. Every line shows what it assumed, and the total is checked
against your budget if you gave one.

---

## The idea underneath

Three rules the whole thing is built on.

**Plain English selects; it never invents.** Your request is mapped onto the
finite set of actions the engine can already perform and explain. A model,
where one is configured, chooses from the same closed vocabulary and cannot
widen it. So no phrasing can produce an edit the safety engine has not
already judged.

**Numbers are computed, never written.** Anything that reads like a figure in
an answer came out of a calculation on your file. Prose is assembled from the
result, not alongside it.

**Silence is the one unacceptable failure.** Something you asked for that
cannot be done is reported, with the reason. A refusal the interface cannot
show reads to a person as "your data is fine", which is the opposite of what
happened.

---

## Architecture

### The system

```mermaid
flowchart TB
    subgraph browser["Your browser"]
        studio["React Studio<br/>/studio"]
        pages["Server pages<br/>sign in · account · workspace"]
    end

    subgraph fastapi["FastAPI application"]
        headers["Security headers"]
        session["Signed session cookie"]
        access["Access control<br/>who you are · which workspace · what you may do"]
        api["JSON API<br/>/api/studio/*"]
    end

    subgraph engines["Engines"]
        cleaner["Cleaning<br/>engineer_runtime"]
        analyst["Analysis<br/>analyst_runtime"]
        architect["Architecture<br/>architect_runtime"]
    end

    subgraph stores["On disk"]
        audit[("audit.sqlite3<br/>approvals · rollbacks")]
        state[("session state<br/>per workspace")]
        files[("datasets/ and outputs/")]
        users[("users.db<br/>accounts · workspaces<br/>invitations · rate limits")]
    end

    provider["Model provider<br/>Gemini · OpenAI · Ollama · none"]

    studio --> headers
    pages --> headers
    headers --> session --> access --> api
    api --> cleaner & analyst & architect
    cleaner --> audit
    cleaner --> files
    analyst --> files
    api --> state
    access --> users
    analyst -.column names only.-> provider
    architect -.-> provider
    cleaner -.-> provider
```

Only column **metadata** ever reaches a remote model — names, types, counts.
Raw cell values and your free-text requirements do not. Set
`MODEL_PROVIDER=ollama` to keep even that on your own hardware, or
`MODEL_PROVIDER=deterministic` to use no model at all.

### Cleaning, end to end

The path a file takes, and where it is allowed to stop.

```mermaid
flowchart TD
    upload["Upload + what you want"]
    load["Loader — fail-closed"]
    diagnose["Diagnostics"]
    intent["Intent → known actions"]
    plan["Plan: every finding,<br/>its state, and why"]
    answer{"Needs a business<br/>decision?"}
    ask["Asked on the<br/>decision itself"]
    manifest["Review manifest<br/>rules bound to run, file,<br/>session and policy"]
    tick["You tick what you agree with"]
    approve["Approve, one rule at a time"]
    verify["Verify against the data itself"]
    publish["Atomic publish + audit entry"]
    undo["Undo restores the<br/>pre-run output"]

    upload --> load --> diagnose --> intent --> plan --> answer
    answer -- yes --> ask --> plan
    answer -- no --> manifest --> tick --> approve --> verify
    verify -- "anything unexpected" --> stop["Refuse. Nothing is written."]
    verify -- ok --> publish --> undo
```

### What binds an approval

A rule you approve cannot be swapped for another one. Its fingerprint folds
in everything that would make it a different change:

```mermaid
flowchart LR
    step["The rule itself<br/>action · column · parameters"] --> fp["Fingerprint"]
    run["Run id"] --> fp
    source["SHA-256 of the source file"] --> fp
    sess["Session digest"] --> fp
    policy["Policy version"] --> fp
    fp --> check{"Matches at<br/>approval time?"}
    check -- no --> refuse["Refused"]
    check -- yes --> apply["Applied once, then retired"]
```

The browser sends **decision ids, never rules**. Ids are resolved against the
manifest the server built from your file, so a tampered request cannot
introduce a step the engine did not propose. The approval token is single-use
and rotates on every applied rule.

---

## Getting started

Python 3.11+ and Node 18+.

```bash
git clone https://github.com/sreemaanshivkirth05/ai-data-engineer.git
cd ai-data-engineer

python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt

cd frontend && npm install && npm run build && cd ..
```

Create a `.env` in the project root — it is gitignored:

```ini
MODEL_PROVIDER=gemini
GEMINI_API_KEY=your-key
SESSION_SECRET_KEY=generate-one-see-below
```

Generate a session key with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Check the model answers — one short prompt, none of your data in it:

```bash
python -m llm.check
```

Run it:

```bash
python -m uvicorn app:app --reload
```

Open <http://127.0.0.1:8000>, create an account, and upload a file.

> **No API key?** Everything works with `MODEL_PROVIDER=deterministic`.
> Cleaning is fully functional without a model; analysis reads your questions
> literally rather than with a model's help.

### Frontend development

```bash
cd frontend
npm run dev     # Vite dev server, proxying the API to :8000
```

---

## Configuration

Every setting lives in `.env`. See `.env.example` for the full list.

### Choosing a model

One setting decides which model every feature uses.

| `MODEL_PROVIDER` | Needs | Notes |
| --- | --- | --- |
| `gemini` *(default)* | `GEMINI_API_KEY` | Free tier, no card. Key from [AI Studio](https://aistudio.google.com/apikey). |
| `openai` | `OPENAI_API_KEY` | Paid. |
| `ollama` | Ollama running locally | Nothing leaves your machine. |
| `huggingface` | `HF_TOKEN` | Hosted inference. |
| `deterministic` | nothing | No model at all. |

### The settings that matter most

| Setting | Default | What it does |
| --- | --- | --- |
| `SESSION_SECRET_KEY` | — | **Required in production.** Changing it signs everyone out. |
| `STUDIO_PUBLIC_ORIGIN` | request host | Your real public URL, so cross-origin writes are refused. |
| `STUDIO_ALLOW_ANONYMOUS` | `false` | Set `true` only for a throwaway local copy with no account. |
| `REQUIRE_EMAIL_VERIFICATION` | `true` | Unconfirmed accounts cannot invite or be invited. |
| `RETENTION_DAYS` | `0` | `0` never deletes. Otherwise sweeps workspaces untouched for that long. |
| `SMTP_HOST` | — | Without it, reset and invitation links are written to the log. |
| `THROTTLE_UPLOADS_PER_MINUTE` | `12` | Per-account limits; see also questions, design, approvals. |

### Operations

```bash
# Take a verified backup: snapshots live databases, checks every copy opens
python -m engineer_runtime.backup /path/to/backups

# See what retention would remove, then do it
python -m engineer_runtime.retention_sweep
python -m engineer_runtime.retention_sweep --apply
```

---

## How cleaning stays safe

The guarantees are structural, not best-effort.

**Reading is fail-closed.** A file the loader cannot read *exactly* is
rejected rather than approximated.

- Delimited files: every row must match the header width. Duplicate or
  unnamed column labels are rejected.
- Leading-zero strings, trailing decimal zeros, long numerics and inexact
  decimals are read as **text**, never silently normalised. `02127` stays
  `02127`.
- JSONL: a malformed line rejects the whole upload. No record is skipped
  quietly.
- JSON and Excel: a file with several possible tables or sheets is rejected
  until one is chosen, rather than guessing.
- Excel: zero padding supplied only by cell formatting causes rejection
  instead of silently dropping the displayed zeros.

**Only provably lossless changes happen automatically.** A numeric cast runs
only when every value converts exactly. `10.5` and `20` pass; `00123`,
`10.50`, scientific notation and high-precision numerics are deferred to you.

**Identifier and contact columns are never modified** — by name, by shape,
and including camelCase. `account_number`, `name`, `dob`, `contactEmail` are
protected; `account_balance` and `country_code` are correctly *not* treated as
identifiers.

**Every applied change is verified against the data itself**, not trusted from
the plan: row count, row order, schema, protected values, and that no cell
changed except the ones the rule named. Row removals are checked separately —
every removed row must have been an exact copy of a row that survived, so the
only copy of something can never be deleted.

**Nothing is published before it verifies.** Each pending output is written to
a temporary path, loaded back from disk, checked for value loss, and only then
atomically moved into place. The source file's SHA-256 is re-checked before
publication.

**Three claims are kept separate** and never merged into one score: file
*integrity*, what was actually *executed*, and *business quality*, which the
engine does not assess. No High/Medium/Low rating is inferred from missingness
or duplicate counts.

**The audit trail holds digests, never values** — per-cell hashes with a
per-run salt, so a change can be verified later without the log ever
containing your data.

---

## Accounts, workspaces and roles

![The workspace page: members, roles, invitations](docs/images/workspace-roles.png)

Data belongs to a **workspace**, not to a person. Everyone gets a personal one
automatically; a single user notices nothing.

| Role | Can do |
| --- | --- |
| **owner** | Everything, including inviting people and changing roles. |
| **approver** | Upload files, clean them, approve changes. |
| **viewer** | Look at the data and ask questions. Cannot change anything. |

The role is read from membership on **every request**, never from the session,
so a cookie cannot grant a permission and someone removed loses access on
their next request. A workspace always keeps at least one owner.

Invitations are for one address: forwarding the link does not let someone else
in. Both inviting and accepting need a confirmed email address.

![Sign in](docs/images/sign-in.png)

Passwords are hashed with **scrypt**, which is memory-hard. A wrong password
and an unknown address give the same answer — and take the same time — so the
form cannot be used to ask which addresses are registered. Changing a password
signs out every other device immediately.

People can delete their account and its data themselves. The cleaning audit
trail is kept, and the page says so.

---

## Supported files

CSV, TSV, XLSX, JSON, JSONL/NDJSON and Parquet. Legacy XLS may need an extra
reader.

CSV and TSV explicitly preserve identifier-like text fields and literal
placeholders such as `NULL` until a policy-approved change is made. Cleaned
files are written in the source format where a writer exists, otherwise CSV.

---

## Project layout

```
app.py                      FastAPI application, routes, session state
llm/                        Model providers behind one factory
  check.py                  python -m llm.check — does the model answer?
engineer_runtime/           Cleaning, accounts, safety
  cleaning_intent.py        Plain English → the engine's known actions
  cleaning_requests.py      The review screen's payload
  review_approvals.py       Fingerprints, approval, rollback, audit
  cleaning_policy.py        What may never be touched
  user_accounts.py          scrypt password storage
  workspaces.py             Workspaces, roles, invitations
  account_deletion.py       Delete an account and its data
  retention_sweep.py        Remove what nobody came back for
  backup.py                 Verified backups of live databases
  security_headers.py       CSP, framing, nosniff, HSTS
analyst_runtime/
  question_engine.py        Question → validated query → pandas → sentence
architect_runtime/
  design_dialogue.py        Questions, stack choice, costed proposal
frontend/                   React + TypeScript + Vite + Tailwind
templates/                  Server-rendered pages: sign in, account, workspace
tests/                      543 tests
docs/
  CLEANING_REMAINING_WORK.md   Cleaning scope and open release gates
  FRONTEND_BACKEND_CONTRACT.md The JSON the Studio depends on
  images/                      Screenshots used here
```

---

## Testing

```bash
python -m unittest discover -s tests -p 'test_*.py'
# or
python -m pytest tests/ -q
```

543 tests covering the cleaning safety rules, the approval chain, analysis
grounding, account isolation, workspace permissions, rate limiting, retention,
backups and the HTTP surface. The Gemini client is tested over real HTTP
against a server replaying its documented responses.

```bash
python -m compileall -q app.py agents engineer_runtime analyst_runtime architect_runtime
```

---

## Security

Full detail — and, more usefully, what is *not* covered — is in
[SECURITY.md](SECURITY.md).

In short: scrypt password hashing, per-account data isolation, cross-origin
writes refused everywhere, `frame-ancestors 'none'` and `X-Frame-Options:
DENY` (the Studio has buttons that approve changes to data — framed, those
clicks can be stolen), a CSP with `script-src 'self'` and hashed inline
scripts, and per-account rate limits shared across workers.

Before deploying: set `ENVIRONMENT=production` and a real
`SESSION_SECRET_KEY`, set `STUDIO_PUBLIC_ORIGIN`, terminate TLS in front of
the app, configure SMTP, and decide a `RETENTION_DAYS`.

---

## What this does not do

Stated plainly, because a list of features with no limits attached is how
people get surprised.

**Not built yet**

- Uploaded files are **not encrypted at rest**.
- **No multi-factor authentication.**
- Membership changes are not audited — roles and invitations work, but who
  invited or removed whom is not recorded.
- Backups are not scheduled. The command exists; cron is yours.
- **No TLS.** Run it behind a reverse proxy. Nothing here is safe over plain
  HTTP, and that cannot be fixed inside the application.
- Rate limits guard one account from running away with the machine. A
  distributed flood belongs in front of the application.

**Deliberate engine limits**

- A column can carry **one** declaration. Two kinds of correction on one
  column would need a joint output policy that does not exist, so the second
  is refused and says why.
- Business quality is not assessed. The engine reports what it can verify.
- Excel sheet selection and JSON table selection are not implemented — such
  files are rejected rather than guessed at.

**Verify for yourself**

- The Gemini provider is tested over real HTTP against replayed responses, but
  has not been verified against Google's live API by its author. Run
  `python -m llm.check` on a machine that can reach it.
- Check values against source-system documentation before making decisions on
  them. This tool is careful; it is not an accuracy guarantee.
