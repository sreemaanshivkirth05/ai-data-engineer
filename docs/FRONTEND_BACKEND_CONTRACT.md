# Backend → Frontend UI Contract

Every backend change that affects an end-user workflow must have a corresponding
visible frontend result. This is a development rule, **not** a claim that arbitrary
new Python fields appear automatically in React.

## Cleaner presentation contract (v2)

Source of truth: `engineer_runtime/cleaning_contract.py`.

- `/clean` (Jinja) renders `result.cleaning_ui` from this contract.
- `/api/studio/overview` includes `latest_cleaning_run` from the same contract,
  stored in the private session state, without raw values, row previews or
  free-text user instructions.
- `frontend/src/lib/types.ts` declares the `CleaningRunStatus` type.
- `frontend/src/pages/Overview.tsx` and
  `frontend/src/components/cleaner/TrustLedger.tsx` display the latest run's
  actual status and applied/deferred/failed counts.

The status contract separates:
1. **Integrity:** whether source/output invariants passed.
2. **Execution:** whether steps actually changed data, were held for review,
   or failed.
3. **Business quality:** unassessed until a separately validated business
   contract exists.

A validated but unchanged output must never be labeled "cleaned" or "high quality".
A deferred transformation must never appear to have run.
Only show approval controls when an authorized executor is implemented, guarded
by source hash + run ID + exact policy/step fingerprint.

## Phase 2C safe execution

The only authorized runtime transformation remains **an exact numeric cast**.
`engineer_runtime/authorized_execution.py` rechecks the deterministic policy
independently before using `pd.to_numeric(errors="raise")` and preserves
nullable integer columns as integer dtype rather than writing `10.0`.
No field containing `19.99`, ambiguous dates, or format-sensitive IDs becomes
automatically eligible; business contracts and safe approvals are separate work.

The previous dormant mutation branches in `cleaning_pipeline.py` have been
removed. No call path can silently run imputation, outlier clipping, text
title-casing, date fallback parsing, or duplicate deletion. Such suggestions
stay `review_required` with *read-only* impact estimates when grounded:
- `fill_missing`: source null count, excluding literal placeholders.
- `remove_duplicates`: exact duplicate row candidates, not deletions.
- other actions: impact unknown until a business contract is provided.

An independent post-execution validator compares exact decimal values,
missing-value masks, target types, and the number of converted cells. Errors
fail publication. The `cleaning_summary` and versioned `cleaning_ui` include
`converted_cells` and `execution_engine="safe-cast-v1"`. The Cleaner UI and
React dashboard show the same verified count; neither claims business quality.

Tests in `tests/test_cleaning_execution_phase2c.py` and
`tests/test_cleaner_ui_contract.py` guard the restricted execution policy,
source immutability, honest review counts and UI/API consistency.

## Phase 2D — explicit, session-bound corrections and private audit

The conservative automatic rule engine is unchanged: **only exact numeric casts
are automatic**. Phase 2D introduces one separate, user-confirmed action:
`trim_whitespace` removes **ASCII outer spaces** from eligible *non-sensitive
text* columns. It never removes all-whitespace values, converts types, modifies
protected fields, deletes rows, guesses dates, imputes nulls or clips outliers.
Values that could expose spreadsheet formulas and columns containing common
PII-like patterns are blocked. Large changes are limited to 10,000 cells
per reviewed rule.

The backend detects eligible rows deterministically; they appear as
`review_required` until the user opens `/clean/review`, sees quoted
before/after examples and ticks an explicit confirmation checkbox.

An approval is bound to the **current browser session, immutable run UUID,
original source SHA-256, policy version and full step fingerprint**. A
one-time review token prevents ordinary cross-site form submissions; the
executor checks source and current-output hashes again immediately before
saving. Replay and cross-session requests are rejected. Every execution
creates a new validated output file and appends a SQLite audit event plus
private per-cell salted before/after digests (row positions, field names,
not the raw contents). Previous validated outputs are not overwritten.

`engineer_runtime/review_approvals.py` owns this narrow executor and review
manifest. The session only keeps the active review ID/token and the privacy-
minimal `CleaningRunStatus` **v2**. `templates/cleaner_review.html` provides
approval and history; `templates/engineer.html` and the React overview show
review availability and approved-cell counts.

**Scope and limits:** Approval is by the bearer of the existing anonymous
browser session; this is NOT an authenticated enterprise approver, RBAC,
an organizational audit identity or legal authorization. The SQLite trail
is append-only through this application but has no tamper-evident external
retention or crash-atomic transaction spanning database and file storage.
Production deployment requires authentication, key management, storage
retention/cleanup, stronger PII classification, encryption at rest and
access-controlled review authorization. For now only run this as a local
or trusted single-user development workspace.

Test via `tests/test_cleaner_review_approvals.py` and the regular backend/React
CI workflows. Browser visuals and accessibility require a manual pass.

## File-boundary hardening (ingestion, export and privacy)

The Cleaner form provides an explicit `UTF-8` (default) or `Latin-1`
text-file decoding choice; CSV delimiter sniffing handles common comma,
semicolon, pipe and tab separators, while TSV uses its declared tab format.
Ambiguous, malformed or nested records remain fail-closed. Legacy `.xls`
files are not safely supported and must be converted to `.xlsx` or CSV.
Excel formula cells are rejected before any value may be silently lost.
Blank integer cells are handled with pandas' nullable `Int64` when the
input is safely representable, avoiding accidental `10.0` output.

Untrusted CSV/Excel text beginning with a spreadsheet formula prefix is
never exported directly as an executable spreadsheet cell. When present in
a validated CSV/Excel cleaning run, the output format switches to Parquet
**without altering source values**. The normal `save_dataframe` CSV/XLSX
paths independently reject these unsafe values. Ordinary signed numeric text
is not treated as an executable formula.

`cleaning_contract.py` exposes `output_format`,
`spreadsheet_risk_detected`, and bounded `source_warnings` so both
`templates/engineer.html` and the React overview explain a Parquet
fallback. The UI shows the chosen text encoding and output format.

`engineer_runtime/sensitive_data.py` detects some email, phone, tax-ID
and long-account-number-like values. A single match in the classifier's
sample now withholds that column's example values from AI-facing profiles;
rendered source/output previews also mask matching values individually.
This is **best-effort masking, not comprehensive PII detection**. It does
not constitute proof that an external AI request contains no sensitive
information.

Regression tests: `tests/test_cleaner_input_export_hardening.py`.

## Mandatory change checklist

When adding or changing a Cleaner backend feature:

1. Implement its execution and validation rules, retaining fail-closed safety.
2. Add any user-visible outcome or state in `cleaning_contract.py`.
   Increase `CONTRACT_VERSION` for breaking response changes.
3. Update `templates/engineer.html` to expose applicable controls and states.
   Keep secondary/technical information behind expandable details.
4. Update `CleaningRunStatus` in `frontend/src/lib/types.ts` and its rendering
   in React if the overview
   should display that state. New optional fields must have a safe fallback.
5. Add backend-to-template and backend-to-JSON assertions in
   `tests/test_cleaner_ui_contract.py`, including failure and zero-change cases.
6. Run `python -m unittest discover -s tests -p 'test_*.py'` and
   `cd frontend && npm install && npm run build`.
7. Manually verify desktop/mobile, form submissions, error states,
   navigation and post-download round-trip behavior.

**Technical boundary:** `/clean` still uses server-rendered Jinja while the
overview uses React. They share visual tokens and a data contract, not a single
React component tree. The latest run *summary* survives navigation; raw row-level source previews are only shown on the POST result page;
review examples and anonymized audit metadata are available on the dedicated
session-bound approval page.

## Free templates and visual changes

Avoid replacing the entire app with multiple incompatible templates. Use
individual free shadcn/ui blocks for the React application, and the shared
Studio tokens/CSS for Jinja. The Cleaner page uses
`static/cleaner-simple.css` with the existing shell and no paid UI dependency.

## Studio JSON API (React workspaces)

The React app at `/studio/` is a full workspace UI, not only the read-only
overview. It calls the endpoints below, declared in `frontend/src/lib/api.ts`
and typed in `frontend/src/lib/types.ts`.

The Jinja routes are unchanged. `/clean`, `/design`, `/clean/review/apply` and
`/clean/review/rollback` now delegate to `perform_clean`, `perform_design`,
`perform_review_apply` and `perform_review_rollback`, which the JSON endpoints
call as well, so both surfaces share one execution and validation path.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/studio/overview` | Active dataset stats, latest run, latest job, access summary |
| POST | `/api/studio/dataset` | Set the session dataset (rejects anything the loader cannot read) |
| POST | `/api/studio/clear-dataset` | Clear the active dataset |
| POST | `/api/studio/clean` | Run the cleaner; returns the public result |
| GET | `/api/studio/clean/review` | Reviewable corrections, token, audit events, rollback state |
| POST | `/api/studio/clean/review/apply` | Apply one approved correction |
| POST | `/api/studio/clean/review/rollback` | Restore the original validated export |
| GET | `/api/studio/jobs` | Queued jobs, queue limits and the job review token |
| POST | `/api/studio/jobs` | Queue a streaming CSV/TSV scan |
| POST | `/api/studio/jobs/{id}/cancel` | Request cancellation at the next checkpoint |
| POST | `/api/studio/jobs/{id}/approve` | Release an approved correction preview |
| POST | `/analyze` | Analyst (existing JSON endpoint) |
| POST | `/api/studio/design` | Architect sections plus the Mermaid diagram |
| GET | `/api/studio/reports` | Latest stored analysis and architecture payloads |

Rules these endpoints keep:

- **No server paths.** `public_dataset()` strips `path`; cleaning responses drop
  `original_dataset_path`, `cleaned_file_path` and `reviewable_suggestions`.
- **Errors are JSON**, never an HTML page: `{"error": "..."}` with a 4xx/5xx status.
- **Strictly serializable.** `json_safe()` converts NaN/Infinity to `null` and
  numpy/pandas scalars to plain values, so `JSON.parse` never fails.
- **`Cache-Control: no-store`** on every response.
- **The same gates as Jinja.** Approval and rollback go through
  `approval_permitted()` and the run ID, source hash, policy version, step
  fingerprint and one-time token; a replay or a foreign session is rejected.
- **A rejected upload never becomes the active dataset**, and a queued scan never
  becomes one either.

`/studio/<route>` serves the React shell so client-side routes survive a refresh,
while `/studio/assets/...` still 404s instead of returning HTML.

Tests: `tests/test_studio_json_api.py` covers the public shapes, the approval and
rollback round trip, role gating, queue submission and the Jinja routes the
refactor touched.

## Withheld corrections (`declined_corrections`)

A reviewable rule can be found and then deliberately not offered: the column
holds formula-like text, the candidate count exceeds `MAX_APPROVED_CHANGES`,
the column mixes types or looks like identifiers/contact details, or the
per-run column cap is reached. Previously each of those dropped the rule
silently, so the review tab showed nothing and "no eligible corrections" was
indistinguishable from "this data is clean".

`run_cleaning_pipeline` now returns `declined_corrections`, and
`build_cleaning_run_status` carries it in the versioned status (bounded to 20
entries). Each entry is `{action, column, reason, candidate_cells}` — a count
and an explanation, never a source value.

- `survey_whitespace_rules()` and `survey_contract_corrections()` return both
  the offered rules and the withheld ones. `propose_whitespace_rules()` and
  `propose_contract_corrections()` remain as thin wrappers.
- `RuleDeclined` (a `ValueError` subclass) carries the grounded count, so
  existing fail-closed `except ValueError` handlers are unaffected.
- Shown in `templates/engineer.html` (Transformation review) and in the React
  cleaner under Findings, plus a "Found but not offered" stat.

## Undo outlives the approval window

`CLEANER_REVIEW_TTL_SECONDS` bounds how long new consent may be *granted*. It
no longer bounds *withdrawing* consent already given: rollback restores the
original validated export, which is a hash-verified file still on disk.
Letting the undo expire made an approved change permanent while the data
needed to reverse it sat unused.

- `_require_active()` (TTL enforced) still gates `approve_trim`.
- `_require_restorable()` (no TTL) gates `rollback_review`.
- `review_page_data` returns `expired: true` with `choices: []` instead of
  raising, so the undo stays reachable after the window closes.
- Session binding, token rotation, hash checks and replay protection are
  unchanged; only the clock-based gate moved.

## Export safety covers column labels

`spreadsheet_formula_columns` screens each column *name* with
`is_formula_risk` as well as its values: a header is written into the same
sheet as the data, so `=cmd` as a column name executes exactly like `=cmd` in
a cell. It also compares categorical columns as plain objects, which
`.map(...).any()` does not support directly.

`load_dataset` rejects numpy arrays as nested values. Parquet list columns
arrive as `ndarray` rather than `list`, so a type-only check let them through
and CSV export wrote the unrecoverable string `[1 2]`.

`evaluate_missing` keeps `checked_rows = valid_rows + invalid_rows`. With
optional values a null is no longer counted as both "checked"/"conforming"
and "missing"; with required values nulls and declared placeholders are
counted as violations.

## Queued job liveness

`CLEANER_JOB_TIMEOUT_SECONDS` is a **lease**, not a total runtime budget.
`checkpoint()` renews the deadline on every heartbeat, so expiry means "this
worker stopped reporting" and `claim()`'s reclaim path retries it as
documented. Previously the deadline was fixed at claim time, so a healthy
scan that simply ran longer than the timeout was failed by its own worker and
the `attempt` retry never engaged.

`claim()` allows one running scan across all workers, so a worker that dies
inside its own failure handler strands every queued job until the lease
expires. Terminal states are now recorded through `_finish_safely()`, which
retries on `sqlite3.Error` and then leaves the job to lease expiry instead of
taking the process down; the worker loop also survives a poisoned job.

`cancel()` returns `None` for a job that already finished, so the route
answers 409 rather than redirecting and reporting a cancellation that did
not happen.

## Excel numeric cells, float decimals and retention robustness

`_guard_excel_formatted_identifiers` now screens **every** column, not only
identifier-named ones: leading zeros that exist solely as a cell number format
are lost whatever the column is called, so a column displaying `00067` that
loads as `67` is rejected with instructions to store the value as text.
Identifier columns additionally reject stored numbers above `2**53`, where a
double cannot hold every integer and rendering it as text invents digits that
were never in the source.

`evaluate_decimal` separates *unverifiable* from *violating*. A binary float
cannot prove an exact decimal — `from_float(19.99)` carries 50 fractional
digits — so when the value's shortest round-tripping form conforms, it is
counted in `unverified_numeric_rows` and excluded from both `valid_rows` and
`invalid_rows` (and from `example_invalid_rows`). A float whose shortest form
still breaches the contract, such as `0.125` under scale 2, remains a
violation. `checked_rows = valid_rows + invalid_rows` holds either way.

`retain_inactive` skips a record with an unreadable `created_at` instead of
aborting part-way through a destructive run, so the returned report always
accounts for what was deleted. An unreadable session file still stops the run
before anything is removed, since it may name files that are still in use.

Malformed `keys_json` raises the module's own "Keys must be a JSON array of up
to eight distinct column names" rather than leaking a parser error to the user.

`sensitive_data` documents its text-only boundary; see the module docstring
for why it is not widened to numeric cells.

## Findings, steps and the automatic-cast path

**Issues and steps are different quantities.** `cleaning_plan.issues` is what
the planner observed; `cleaning_plan.cleaning_steps` is what it proposed.
A step can exist with no matching observation, and one observation can
produce several steps, so the two counts are not expected to agree. They are
now labelled so the UI does not invite the comparison.

**Refusal reasons name their own cause.** `cast_type` with `target_type`
`datetime` or `string` previously reported "Only exact numeric casts can run
automatically", which reads as a numeric failure for a date conversion. Each
target now states its own reason.

**One numeric role, one label.** `metric` and `numeric` are handled
identically everywhere, so `diagnose_column` presents both as `numeric`;
`semantic_evidence` still carries the distinction.

**Row counters are not clipped.** A whole-number column with one distinct
value per row counts positions, so a model-proposed `clip_outliers` on it is
dropped rather than shown as deferred work.

**Rejections name what to fix.** An unnamed column reports its position and
the usual cause (`to_csv()` without `index=False`); duplicate labels name the
repeated ones.

**The automatic-cast path rarely fires, by construction.** `load_dataset`
either parses a numeric column into a numeric dtype, leaving nothing to
convert, or pins it to text precisely because its values are noncanonical,
which `assess_step` then refuses. Real exports therefore report zero
converted cells, and `cleaner_benchmark`'s edit count comes from the
*approval* path, not from `safe-cast-v1`. This is the conservative behaviour
the design intends, but it means automatic conversion has almost no live
coverage; `tests/test_cleaner_report_clarity.py` pins both sides so a change
to either is deliberate.
