# Cleaner dataset integrity verification — blank records

CSV and TSV ingestion, streaming validation, and streaming correction previews
now reject blank records rather than silently omitting them. An explicit row
containing empty fields remains a valid record. A rejected upload does not
publish a cleaning output or replace the active dataset; streaming previews
do not publish partial reports or candidate files. Tests cover each path.

Local verification: 161 backend tests passed. The synthetic cleaning and
streaming benchmarks passed. These tests establish fidelity for the tested
formats and fixtures, not correctness for every dataset or business meaning.

Remaining Cleaner checks: broader dataset/format accuracy and security,
real-world and stress measurements, the full Cleaner approval/rollback/download
flow, manual browser verification, and live provider verification.

---

# Cleaner-only verification — queued source integrity

Scope: Data Cleaner only. Data Analysis development and integration are deferred.

Validation jobs now record the staged source hash at submission and verify it
before scanning and before report publication. Changed sources fail the job;
unpublished reports are removed. The existing job error display explains that
the original file must be uploaded as a new scan. Older queued validation jobs
without a recorded source hash fail closed and must be resubmitted. These checks
do not provide filesystem locking against concurrent hostile writers.

Local verification: 157 backend tests and the React production build passed.
New tests cover modifications while queued and during scanning, report denial,
failed-job messaging and removal of the unpublished report. Both existing
synthetic benchmarks passed; the JavaScript bundle-size warning remains.

Remaining Cleaner work areas: broader security checks; real-world accuracy and
stress measurements; Cleaner-only end-to-end verification (upload, validation,
review, approval, rollback, audit and download); manual browser walkthrough;
and live model-provider verification. No Data Analysis changes in this batch.

---

# Security verification update — background report integrity and access boundaries

Background validation reports now store a SHA-256 digest when the worker
publishes them. Downloads verify that digest, just as correction change-log
downloads do. Altered reports and legacy reports without a stored digest are
unavailable; submit a new scan for a verified report. The jobs page explains
this recovery path. Existing files are not deleted or silently re-trusted.

Added regression coverage for altered and legacy validation reports, authenticated
account switching, credential rotation, and analyst restrictions on correction
submission and approval. These tests verify existing ownership and role controls;
they do not establish comprehensive security certification.

Local verification: 155 backend tests passed; React production build passed.
Both synthetic benchmarks passed. The build still warns about a JavaScript chunk
larger than 500 kB. Live providers and manual browser testing were not run.

Five release work areas remain: broader security verification, real-world and
stress measurements, end-to-end Analysis integration, comprehensive manual browser
verification, and live AI provider verification. The first three precede the
planned manual walkthrough. Counts refer to work areas, not a guaranteed number
of commits; additional findings can require fixes.

---

# Release hardening: job retention, provider diagnostics and streaming benchmark

## Implemented

- Jobs have a storage admission budget (CLEANER_JOB_STORAGE_BYTES, default
  2 GiB). Admission includes staged and retained files. This is not a
  hard aggregate disk quota during execution. Existing job databases
  migrate to include retirement state.
- Offline job retirement and recognized orphan cleanup default to dry run.
  Jobs older than 30 days (configurable, minimum 7) can be retired, their
  old private artifacts removed, and downloads/approval disabled while
  job and approval metadata remains. Queued/running artifacts and
  unrelated files are protected. Stop the web server and all workers
  before using this utility. Interrupted retirement can be rerun.
- Planner diagnostics now report bounded, non-secret failure categories
  and elapsed milliseconds in both Cleaner and React. The live smoke
  command can exercise up to three synthetic metadata scenarios and
  stops on the first fallback. Ollama and Hugging Face are covered by
  mocked success and failure tests; no real provider connection is
  established by those tests.
- A labeled streaming benchmark exercises exact duplicates, conflicting
  key groups, incomplete keys, explicit empty-field fills, UTF-8/BOM,
  multilingual and multiline text, precise decimal spelling, signed
  zero, leading zeros and formula-like strings. It independently
  compares expected row-level actions with the change log and checks
  each output field. It reports elapsed time, throughput and output
  sizes; it does not measure peak memory or prove real-world accuracy.

## Commands

```text
python -m engineer_runtime.job_retention --days 30
python -m engineer_runtime.cleaner_provider_smoke --live --cases 3
python -m engineer_runtime.streaming_benchmark --groups 5000
python -m unittest discover -s tests -p "test_*.py"
```

Use retention --apply only after inspecting its dry run and stopping
all application processes. No actual project data was deleted.

## Remaining release gates

Live provider verification requires configured credentials or local model
access. Independent real-world datasets, peak-memory and sustained load
measurements, deployment-level resource isolation and security review,
and final manual/browser verification remain open. The streaming engine
still implements only explicitly supported text rules, with cooperative
cancellation, local storage and no distributed execution.

---

# Release gate: background large-file correction previews

The separate worker now also executes disk-backed CSV/TSV correction
previews. This is a deliberately narrow out-of-core correction engine,
not a general distributed transformation system.

- Duplicate removal is opt-in and requires 1–8 declared business keys.
  A complete key group is eligible only if **every original record in
  that group is identical across all columns**. Keep the first record
  in input order. Conflicting groups and incomplete keys are retained
  in full, including identical repetitions inside conflicting groups.
- Optional explicit imputation fills exactly empty CSV fields in one
  named non-key, non-protected column with a user-entered nonempty text
  literal. Whitespace, undeclared placeholders and nonempty values
  remain unchanged. Sensitive-looking values and formula-like fill
  literals are rejected. This is not statistical imputation or a
  business-meaning inference engine.
- The first pass builds a bounded SQLite key index; the second streams
  candidate rows and a position-only change log to private files.
  The Parquet candidate retains all fields as text, including numeric
  spelling and empty strings. The verifier checks schema, row count,
  ordered row digest and source hash before marking preview complete.
- Explicit confirmation is required to queue a correction preview;
  a second approval by the owner/approver is required before releasing
  the exact output. Approval checks source, candidate and change-log
  hashes. Approval identity/time and correction counts are persisted
  in the SQLite job record. The report includes row positions and
  reason codes, not original cell values. No existing file is replaced.
- The Cleaner job UI shows proposed counts, the exact configured rules,
  change-log download and explicit approval. The React overview shows
  whether a correction preview is private or approved. Approved
  Parquet downloads are separate from the shared dataset.

## Usage

Start the normal web app and the separate worker
(`python -m engineer_runtime.cleaner_jobs`), then use /clean/large.
Select the correction preview form, declare the rules, and review the
result on /clean/jobs before approving release.

## Limits and remaining work

The default scan/upload budgets still apply. The key index and candidate
output each have a disk budget; they are not a hard aggregate filesystem
quota. Cancellation and deadlines remain cooperative. Job input, preview
and report retention, crash/orphan recovery and representative load
testing remain necessary. Source fields are text, not inferred numeric
or typed null fields. Blank-field imputation assumes the user explicitly
defines empty fields as missing; it does not resolve CSV lexical ambiguity.
Duplicate eligibility does not prove business event equivalence without
the user's authorization. Real provider tests, independent benchmarks,
full security review and manual browser testing remain open.

Regression coverage: tests/test_streaming_corrections.py.

---

# Release gate: persistent Cleaner validation jobs

Large CSV/TSV validation now supports a separately launched worker and a
SQLite-backed queue. The synchronous scan remains available. The standard
Cleaner and reviewed corrections still execute synchronously.

## Local operation

Start the existing web application and, in a second terminal from the same
repository and virtual environment, start:

```powershell
python -m engineer_runtime.cleaner_jobs
```

The worker polls for queued scans. Use `--once` for a single claim attempt.
Configure a stable SESSION_SECRET_KEY before starting the web process to
preserve signed browser sessions across web restarts. Both processes need
the same PRIVATE_CLEANER_JOB_DIR (default private/cleaner_jobs), filesystem
and upload limits. Keep job storage private. The UI is at /clean/large and
/clean/jobs; Studio displays the latest job's status and processed rows.

Jobs are isolated by session/account, use a transactionally claimed lease,
and have attempt-specific report paths. The execution deadline defaults to
600 seconds (CLEANER_JOB_TIMEOUT_SECONDS, clamped to 30–3600). Expired leases
are recovered on worker polling, up to three attempts. A stale worker
cannot publish a newer attempt's result. Pending jobs can be cancelled
immediately; running cancellation and deadlines are cooperative checkpoints,
not hard process termination. The stage/row count is actual progress,
not an estimated percent. Reports never replace the active dataset.

The queue caps concurrent active jobs at 16 globally and two per owner.
Only one running job is normally claimed globally; a stale process may
still execute after lease expiry until it reaches a checkpoint. This is
a local SQLite queue, not a distributed scheduler. Worker supervision,
hard execution isolation, capacity testing and retention for job inputs,
reports and orphaned attempt files remain necessary for deployment. No
production worker was started during development.

Regression coverage: tests/test_cleaner_jobs.py.

---

# Release gate: Studio authentication and role-bound Cleaner approvals

## Implemented

Optional operator-provisioned authentication now protects Studio HTTP routes,
including Cleaner downloads. Production requires both configured accounts and
the existing session signing secret; it fails closed without configuration.
The local development default remains anonymous.

- Accounts use unique, randomly generated high-entropy tokens, not
  human-chosen passwords. Only SHA-256 token digests and roles are configured.
- An analyst can run validation and obtain normal validated exports but
  cannot execute reviewed corrections or rollback. Approvers can approve
  their own session's eligible corrections and restore its original export.
- Review permissions are checked at both the route and execution boundaries.
  Session cookies are reset on account switch or credential rotation.
- Authenticated approval and rollback events record the configured account
  identifier. No credential is written to an audit event.
- The Cleaner and React overview display access mode and role. Mutating
  authenticated requests with a mismatched Origin or cross-site fetch
  metadata are rejected.

## Operator setup (do not commit credentials)

Generate separate random tokens locally:

```powershell
python -m engineer_runtime.studio_access reviewer --role approver
python -m engineer_runtime.studio_access analyst --role analyst
```

Store the printed login tokens privately. Combine the printed configuration
objects into a single JSON object and supply it as the environment variable
CLEANER_AUTH_ACCOUNTS. Each entry contains a role and token_sha256 digest.
Use the account name and its private token in the browser's HTTP Basic
authentication dialog. Use TLS, a stable strong SESSION_SECRET_KEY,
STUDIO_PUBLIC_ORIGIN matching the deployed HTTPS origin, reverse-proxy rate
limits, and protected private storage for a deployment. Changing the token
or removing an account invalidates its ability to use existing session data.

No live credentials were created or configured in the project by this
change. Development without account configuration still works as before.
Do not expose anonymous development mode to untrusted networks.

## Remaining security and release work

This is an operator-managed account mechanism, not enterprise SSO, MFA,
a login/logout experience, or delegated approval between distinct users.
Shared visualization paths outside the Cleaner and other modules still
need a full multi-tenant authorization review. Reverse-proxy enforcement,
secret management, durable jobs, cross-store crash recovery, out-of-core
correction, safe destructive rules, real-provider tests, independent
benchmarks and final browser testing remain release gates.

Regression coverage: tests/test_studio_access.py.

---

# Cleaner release hardening — rollback, large-file validation and retention

## Latest additions

- Reviewed edits can be rolled back to the initial hash-verified validated export, with an append-only rollback event. The review closes and tokens rotate; automatic casts in the initial export are retained. Recovery across SQLite and the session file is still not a single crash-atomic transaction.
- The `/clean/large` workflow scans CSV/TSV without loading a dataframe. It supports exact text composite keys and explicit decimal bounds, reports every flagged row in a downloadable quarantine index, and never deletes rows or replaces the shared dataset. Its temporary disk-backed index is discarded after scanning. It is a validation-only, synchronous request flow, not a distributed correction engine or persistent job queue.
- The streaming file limit is the lower of CLEANER_STREAM_MAX_BYTES (default 256 MiB) and MAX_UPLOAD_BYTES (default 100 MiB). Default scan budgets: 2 million rows, 200 columns, 50 million cells, 512 MiB SQLite main database. One scan per worker is allowed; deployment-level quotas and peak temporary-disk measurement remain necessary.
- New runs register hashes of source and every reviewed output. An offline retention command can remove old, inactive registered files, skipping active session references, shared ownership, changed hashes and legacy untracked runs. Audit metadata and cell digests remain. Stop the app first; the default is dry-run. Interrupted purges require operator review.
- A live provider smoke command is available, requiring explicit opt-in and configured model credentials. It sends synthetic metadata only. Real-provider runs have not been verified by this change.

## Commands

```text
python -m engineer_runtime.cleaner_retention --days 30
python -m engineer_runtime.cleaner_provider_smoke --live
python -m engineer_runtime.cleaner_benchmark
python -m unittest discover -s tests -p "test_*.py"
```

Only use `--apply` for retention after inspecting the dry run and stopping the app. No actual project data was deleted during development.

## Release status

Local single-user development: rollback, bounded cleaning, streaming validation and retention implementations are available for automated and final manual verification.

Production remains **not ready**: enterprise authentication/authorization is not integrated (production approvals remain disabled); real distributed/out-of-core correction, a durable job queue, safe duplicate deletion and explicit-value imputation are not implemented; live provider verification, representative independent labeled benchmarks and final manual/browser checks remain open. Storage retention requires an operator-selected policy and deployment-specific backup/recovery. Do not claim universal cleaning accuracy.

The previous roadmap below is historical; this section supersedes its release status.

---

# Cleaning module — combined batches 3 and 4

## Implemented in this batch

- Approval state and audit events commit together in SQLite. The JSON manifest is now only a diagnostic mirror. Approvals expire (default 1 hour); production mutation approvals fail closed until identity and permission controls exist. Local sessions remain anonymous. This is not enterprise authentication or tamper-evident auditing.
- File, expanded data, row, column, cell and dataframe budgets are configurable. CSV and JSONL scans enforce shape limits before building full dataframes; Parquet metadata and XLSX expanded sizes are checked. Redundant copies were removed and round-trip verification can fast-path equal non-object columns. The engine remains bounded, in-memory pandas, not an out-of-core processor.
- Session state uses atomic file replacement. Failed uploads and unpublished outputs are removed where safe. The maintenance CLI removes only recognized old temporary files, dry-run by default, and must be used with the app stopped. Source, published output and audit retention are not automated.
- The AI planner has a caller-side deadline (default 30 seconds) and at most one outstanding provider request per process, in addition to provider request timeouts. A timed-out network operation cannot be forcibly cancelled; the occupied slot prevents accumulating workers. Live provider validation remains separate.
- The local, explicitly opted-in approval workflow supports exact category mapping, declared date normalization to ISO, exact fixed-point DECIMAL(p,s) Parquet conversion and explicit placeholder-to-null conversion. It rejects protected fields, overlapping contracts and unprovable decimals; invalid dates remain untouched. Each rule is separately previewed and approved. Original source-contract findings remain source findings, not recomputed output guarantees.
- The synthetic benchmark runs the pipeline, approval flow and round-trip reload against a labeled fixture. It measures correct/incorrect/missed cell edits, protected field changes, precision, recall, elapsed time and loaded dataframe bytes. It is not a claim about arbitrary datasets.
- The Cleaner and React overview show the new user-visible states, including approval choices, current export format and resource usage.

## Commands

`python -m engineer_runtime.cleaner_benchmark` — isolated synthetic benchmark; no model call.

`python -m engineer_runtime.cleaner_maintenance` — dry-run abandoned temporary output cleanup. Stop the application first; add `--apply` to delete only the listed class of temporary files.

`python -m unittest discover -s tests -p "test_*.py"` — regression suite.

## Open release gates

1. Real authentication, role-based authorization, authenticated audit identities, rollback UI and operational recovery across DB, session and filesystem boundaries.
2. A genuinely out-of-core or distributed engine, async jobs, concurrency and throughput/load benchmarks on representative large datasets, and deployment memory limits.
3. Retention policy for published outputs, source datasets and audit records, with safe reference tracking and user deletion controls.
4. Live Ollama/Hugging Face verification with configured credentials/models; broader security and privacy threat review.
5. Dedicated business-authorized duplicate removal/quarantine and imputation policies; no guessing or destructive corrections are enabled. Confirm declared correction eligibility and output fidelity for each dataset.
6. Independent labeled real-world benchmarks and final manual/browser verification, including accessibility, download/analysis integration and error states.

The previous roadmap is preserved below for context. Its earlier status labels are historical; use the open release gates above for current status.

---

# Cleaning module remaining work (after business contract batch 2)

This is a **planning estimate**, not a claim that a fixed number of commits
will complete the module. Each area needs implementation, frontend/API
integration, adversarial tests, and validation. Avoid publishing any
claim of 100% data correction accuracy until measured on labeled datasets.

## Remaining workstreams

1. **Exact monetary/decimal contracts — validation implemented.** Remaining:
   explicitly authorized fixed-point type conversion and exact Parquet decimal serialization.
2. **Categorical mapping contracts — validation and candidate preview implemented.**
   Remaining: dedicated reviewed mapping executor and full value-level preview.
3. **Missing-value and placeholder policies — validation implemented.** Remaining:
   explicitly authorized placeholder replacement/imputation with contract-aware validation.
4. **Duplicate review and business row identity — detection implemented.** Remaining:
   verified transaction semantics and a dedicated approval/deletion executor.
5. **Numeric bounds and outlier policies — validation implemented.** Remaining:
   quarantine and any separately authorized corrections.
6. **Planner safety and reliability — baseline implemented.** Remaining:
   real-provider smoke tests, hard wall-clock job deadlines, and deeper privacy/threat review.
7. **Approval, audit and security hardening** — authenticated approvers,
   consistent storage transactions, retention, access policies, and robust PII protection.
8. **Scalability and housekeeping** — datasets larger than RAM,
   async jobs, resource budgets, deletion/retention and performance evaluation.
9. **Final release verification** — full browser/manual accessibility flows,
   large-file load tests, labeled cleaning benchmarks, threat review, and
   final regression pass. Do this after the other workstreams, as requested.

## Completed in business contract batch 2

- Business-key checks support 1–8 exact loaded column names. They report
  missing key components, all members of repeated-key groups and additional
  occurrences; no rows are deleted. The declared key fields are read-only.
- Numeric range checks compare loaded exact represented values against one
  or two explicit inclusive decimal bounds. They report below/above-bound
  counts, unparseable values, nulls and example row positions. No clipping.
- Cleaner AI planning defaults to deterministic. Per-run opt-in sends
  only bounded schema metadata and aggregate counts to the configured
  provider. Raw samples, statistics, protected fields, free-text notes and
  declared business-rule values are excluded. This is data minimization,
  not comprehensive PII prevention. Ollama and Hugging Face have request
  timeouts, strict JSON/schema checks, parameter-aware deduplication,
  bounded plan sizes with omitted-item counts, and a visible fallback
  status. No blanket missing-value imputation or heuristic clipping is
  proposed by the deterministic fallback.

The Cleaner form/results, session summary and React dashboard display the
new rules and planner status. Tests in `tests/test_cleaning_batch_two.py`
cover the new behavior, including mocked provider failures and read-only
contract column preservation. No live model request or browser manual
verification has been performed in this batch.

## Completed in business contract batch 1

Three **read-only** source rules are available in `engineer_runtime/business_contracts.py`:
- Exact decimal fit checks use Decimal, validate precision/scale (maximum 38 digits),
  and never round binary floats or silently change source representation.
- Case-sensitive category allowlists and explicit direct mappings provide violation
  counts and example candidate row positions. No mapping is applied.
- Missing-value policy distinguishes loaded nulls, explicitly named literal
  placeholders and undeclared blank text; requiredness is optional.

The Cleaner page and React overview report these rule findings independently of
file integrity. The declared source columns cannot be automatically cast or
offered for whitespace approval in that run. Configured mappings and placeholder
strings are not sent to the planner or stored in the overview response. Invalid
rule configuration rejects the upload before publishing.

The remaining original workstreams and executable correction follow-ups are
listed above. Validation and preview do not imply correction.

## Completed in the previous iteration

**Strict, explicit date-only contract v1.** Users can specify one column
and one of four formats: `YYYY-MM-DD`, `MM/DD/YYYY`, `DD/MM/YYYY`,
`YYYY/MM/DD`. The engine checks every populated value against the
declared format and real calendar constraints, counts valid/invalid/missing
and returns up to five example row positions. It never guesses dates,
converts them or changes data. Typed datetime values cannot prove their
original text format, so they are not certified by this source-text rule.

Invalid date values are **contract violations**, not corruption of the
output file. File-integrity validation can still pass, while business
quality for the overall dataset remains unassessed. The Cleaner result,
session view, and React dashboard display the rule and findings. An
incomplete/unsupported contract rejects the attempt before publication.

Related files:
- `engineer_runtime/date_contracts.py`
- `engineer_runtime/cleaning_pipeline.py`
- `engineer_runtime/cleaning_contract.py`
- `templates/engineer.html`
- `frontend/src/components/ui/app-1.tsx`
- `tests/test_date_contracts.py`

## Principle

Every backend update that affects user behavior must be reflected in the
Cleaner interface and, where appropriate, the React overview, with
automated checks of consistent status. Never replace the remaining
manual browser verification with a claim that CI verifies visual behavior.
