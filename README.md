# AI Data Engineer 2.0

**An interactive workspace for data quality, analysis, and architecture design.**

This is an upgrade of an existing FastAPI / Jinja application. The interface provides interconnected Data Cleaner, Analysis, and Architecture workspaces with a shared-session dataset workflow. The cleaner uses deterministic safeguards even when an LLM proposes transformations.

## What currently works

| Workspace | Functionality |
| --- | --- |
| Data Cleaner | Upload, profile, propose cleaning steps, review decisions, validate results, compare previews and download outputs |
| Data Analysis | Ask dataset questions, generate insights and view reports through the existing analytics runtime |
| Data Architecture | Request data architecture recommendations and view architecture reports |
| Shared dataset | Pass the active file between workspaces within the current browser session |

The Data Quality Studio assesses likely identifiers, ambiguous dates, booleans, email formats, blank text, numeric values and missing fields. It preserves original data when an operation requires review. Eligible reviewed corrections require an explicit approval; approval and rollback are recorded in the audit history. The large-file correction preview has a separate approval before its Parquet output can be downloaded.

## One application shell across all workspaces

The **enterprise dark Studio navigation is now consistent** across the React overview and every server-rendered workspace. It has the same product branding, ordered navigation, reports section, active-dataset controls, header height, colors, surfaces, typography, and mobile drawer behavior.

- **React overview:** `frontend/src/components/ui/app-1.tsx` and `frontend/src/components/ui/app-1-utils/app-1-sidebar.tsx`
- **Shared Jinja shell:** `templates/layout.html` — used by Cleaner, Analyst, Architect, both reports and the fallback home page
- **Unified design tokens and overrides:** `static/studio-unified.css` — loaded last to prevent legacy page CSS from changing the shell
- **Mobile navigation and form states:** `static/studio-ux.js`
- **Analyst migration:** `templates/analyst.html` now extends `templates/layout.html` rather than defining a second HTML document
- **Consistency regression tests:** `tests/test_unified_studio_shell.py` checks the shared navigation/header/style on every route

When a React production build exists, both `/` and `/home` redirect to `/studio/` instead of exposing a competing homepage. Without a build, the existing Jinja home remains as a fallback.

**Important architecture note:** This is one consistent product shell, but the underlying page technologies are still React for the overview and Jinja for existing feature pages. It does not yet mean all page-specific feature panels have been rewritten in React.

## New React Studio dashboard (enterprise dark UI)

The supplied 21st.dev-inspired App1 component has been adapted into `frontend/src/components/ui/app-1.tsx`. The original paste referred to an `app-1-sidebar` and `app-1-data` module that were not included, so this repository implements those dependencies, backed by real session metadata.

The new frontend is **Vite + React + TypeScript + Tailwind CSS**, with shadcn-compatible `components.json`, standard `src/components/ui/` primitives, and reusable sidebar/layout helpers.

The dashboard includes live row/column counts, missing-value profiling, duplicates, dataset metadata, real report availability, filtering, responsive sidebar, and direct links to the existing Cleaner, Analyst and Architect modules. Empty accounts show honest empty states, not invented project statistics.

### Run the React UI in development

Start the FastAPI backend at port 8000 using the instructions below, then run:

```bash
cd frontend
npm ci
npm run dev
```

Open **http://localhost:5173/studio/**. Vite proxies `/api` to FastAPI. Links to legacy workspaces use `http://localhost:8000` unless `VITE_BACKEND_ORIGIN` is set to a different backend origin.

### Run the integrated frontend from FastAPI

```bash
cd frontend
npm ci
npm run build
cd ..
uvicorn app:app --reload
```

Open **http://localhost:8000/studio/**. The compiled `frontend/dist` bundle is served by FastAPI; it is intentionally not committed to Git. Without a build, this route returns an explanatory 503 response. The existing FastAPI/Jinja workspaces remain available at their original routes.

See `frontend/components.json` for the shadcn aliases and `frontend/src/index.css` for styles. To add components, run `npx shadcn@latest add COMPONENT` from the `frontend` directory. The standard `src/components/ui` location is important because imports use `@/components/ui/*` and the component registry expects that alias.

## Quick start

Requires Python 3.11 and optional Ollama for locally hosted planning.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

For local LLM planning:

```bash
ollama pull qwen2.5:3b
ollama serve
```

In a separate terminal:

```bash
uvicorn app:app --reload
```

Open http://127.0.0.1:8000, create an account, and upload a file.

### The three sections

**Clean a dataset.** Upload a file and say what you want in plain English —
"trim the extra spaces and remove duplicate rows, but leave the IDs alone". It
reports what it found, shows exactly what it proposes to do about each thing,
and changes nothing until you approve it. Anything applied can be undone, and
the original file is never overwritten. Identifier and email columns are never
altered, whatever is requested.

**Ask questions about your data.** Plain-English questions against the file you
have active, each answer building on the one before. Every figure in an answer
is computed by pandas from the file; the sentence is assembled from that result,
so the words cannot disagree with the arithmetic. A chart appears only when the
result has a shape worth looking at. A question it cannot answer is refused with
the reason, never answered with something else.

**Design a pipeline.** Describe what you are building. It asks the few questions
whose answers change the design, each with its reason, then proposes a stack
with the tools named, a diagram, and the monthly bill worked out from a dated
table of published list prices. Push back and it revises.

Sign-in is required by default. For a throwaway local copy with no account, set
`STUDIO_ALLOW_ANONYMOUS=true`. See [SECURITY.md](SECURITY.md) for what the
security posture covers and — more usefully — what it does not.

### Checking the model works

    python -m llm.check

Sends one short prompt with none of your data in it and says plainly what
happened. Worth running once after setting a key.

### Choosing a model

One setting, `MODEL_PROVIDER` in `.env`, decides which model every feature uses
— cleaning, analysis and architecture alike:

| Value | What it needs | Notes |
| --- | --- | --- |
| `gemini` (default) | `GEMINI_API_KEY` | Free tier, no card. Key from [AI Studio](https://aistudio.google.com/apikey). |
| `openai` | `OPENAI_API_KEY` | Paid. |
| `ollama` | Ollama running locally | Nothing leaves your machine. |
| `huggingface` | `HF_TOKEN` | Hosted inference. |
| `deterministic` | nothing | No model at all. |

With `deterministic`, cleaning runs on its own rules and needs no key or
network. Analysis and architecture need a model and will tell you so rather
than failing quietly. Remote providers receive sanitized column metadata only;
raw cell values and your free-text requirements never leave the planner.

## Phase 2A/2B — honest results and semantic column evidence

The Cleaner now distinguishes **file integrity** from **actual applied changes** and from **unassessed business quality**. The server continues to return `status=success` for a successfully validated export for backwards compatibility, while `execution_outcome` and `cleaning_summary` expose whether data changed and how many steps remain deferred. No High/Medium/Low quality rating is inferred solely from missingness or duplicate counts.

The server-rendered Cleaner page (`templates/engineer.html`) was updated **in the same backend change set**. It now presents truthful no-change/changed outcomes, applied/deferred step counts, and the read-only source diagnostics from `engineer_runtime/data_quality.py`. The planner-proposed validation checklist is labeled as suggestions rather than checks automatically executed by the validator.

`engineer_runtime/column_semantics.py` provides one evidence-based classifier for both the profiler and quality diagnostics. It splits snake_case and camelCase fields into whole tokens and combines name hints with source dtype and value evidence. For example, `country` is categorical, `account_balance` is a numeric metric, `page_views` is not an age field, `update` is not inferred to be a date, and ambiguous `order_date` values stay date candidates. Classification includes an evidence statement and confidence, but **does not grant permission to modify values**. Protected/PII-like fields have their sample values suppressed in the profile.

Protected-field rules now distinguish identity-bearing names from general business fields: `account_number`, `name`, `dob`, and `contactEmail` are protected, while `account_balance` and `country_code` are not misclassified as identifiers. Numeric category codes still require explicit review before any numeric cast.

Regression suite: `tests/test_cleaner_semantics_and_results.py`. Run `python -m unittest discover -s tests -p 'test_*.py'`.

**Still intentionally deferred:** automatic changes without a supported rule or explicit approval, broader decimal representation support (`19.99` is not automatically cast), source-system business contracts, and distributed execution. Phase 2A/2B does not claim 100% data accuracy. Later phases added reviewed corrections, role-bound approvals, rollback, and a narrow disk-backed large-file correction preview; see `docs/CLEANING_REMAINING_WORK.md` for their current scope.

## Phase 1 — fail-closed cleaning safety

The cleaner now enforces **source-preserving, conservative defaults**. This is the first backend safety phase, not an accuracy guarantee.

- **Delimited files:** all rows must match the header width; duplicate or unnamed column labels are rejected. Leading-zero numeric strings, trailing decimal zeros, long numerics, and inexact decimal representations are read as text rather than silently normalized.
- **JSONL:** malformed lines and non-object records reject the **entire** upload; no records are silently skipped.
- **JSON:** files containing multiple possible record tables are rejected until the user selects a table (a table selector is planned for a later phase).
- **Excel:** multiple sheets require explicit selection (selector not yet implemented). Identifier columns are held as strings and zero-padding supplied only by Excel cell formatting causes rejection instead of silently dropping displayed zeros.
- **Numeric conversion:** only canonical numeric strings that can be represented without changing exact decimal value may be automatically cast. For example `10.5` and `20` can pass, whereas `00123`, `10.50`, `0.1`, scientific notation, ambiguous signs, and high-precision numerics are deferred.
- **Protected fields:** identifier and contact columns, including camelCase names and common code/reference formats, must remain unchanged.
- **Validation:** row count, row order, schema, protected values, missing-value state, failed steps, and unauthorized operations are checked. A failed gate raises an error **before publication**.
- **Disk fidelity:** each pending output is loaded back from disk and checked for value loss, then atomically moved to a unique run-ID filename only after validation. Source-file SHA-256 is checked before publication.
- **Upload failures:** FastAPI returns HTTP 422 and does not replace the active shared dataset with rejected content.
- **Status:** `publication_status=validated_pending_review` indicates a structurally validated output with deferred transformations. This is **not** a claim that every detected issue was cleaned.

Run the adversarial tests with:

```bash
python -m unittest tests.test_phase1_cleaning_safety
```

Or run the complete backend suite using the validation command below.

**Deliberately not yet implemented in this initial safety phase:** Excel sheet selection, JSON table selection, business-aware column contracts, and exhaustive semantics for missing values. Later phases added explicitly approved correction rules and synthetic benchmarks. Their scope and remaining release gates are documented in `docs/CLEANING_REMAINING_WORK.md`. Data values in the output should be checked against source-system documentation before using them for decisions.

## Supported data input

The shared data loader supports CSV, TSV, XLSX, JSON, JSONL/NDJSON and Parquet; legacy XLS compatibility may require an additional reader. CSV and TSV explicitly preserve identifier-like text fields and literal placeholder strings such as `NULL` until policy-approved changes are made. The cleaning workflow writes the cleaned file in the source format where a writer is supported, otherwise CSV.

## Validation

```bash
python -m compileall -q app.py agents engineer_runtime analyst_runtime architect_runtime
python -m unittest discover -s tests -p 'test_*.py'
```

GitHub Actions runs these checks for the upgrade branch and pull requests. The integration suite exercises UI rendering, secure download routing, parser behavior and no-key deterministic cleaning.

## Safe handling

- Source values are not silently overwritten when cleaning steps are deferred.
- Identifier-like fields are protected from automatic modification.
- Public static output serving is restricted to visualization assets; raw cleaned files use a session-scoped download endpoint.
- Production mode requires `SESSION_SECRET_KEY`; enable HTTPS in deployment.
- Raw samples may contain sensitive information. Use synthetic or suitably sanitized datasets for public demonstrations.

## Current limitations

This is a portfolio-oriented work in progress, **not yet production-ready or multi-tenant secure**. Reviewed corrections and role-bound approvals are available, but deployment-level isolation, live provider verification, independent real-world benchmarks, browser verification and a broader security review remain open. Some upstream analysis/architecture agents still depend on older model-client implementations. Dependency pinning and cleanup of previously tracked generated files remain outstanding. Avoid deploying it with private datasets until a fuller security audit is complete.
