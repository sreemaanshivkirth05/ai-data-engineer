# Backend → Frontend UI Contract

Every backend change that affects an end-user workflow must have a corresponding
visible frontend result. This is a development rule, **not** a claim that arbitrary
new Python fields appear automatically in React.

## Cleaner presentation contract (v1)

Source of truth: `engineer_runtime/cleaning_contract.py`.

- `/clean` (Jinja) renders `result.cleaning_ui` from this contract.
- `/api/studio/overview` includes `latest_cleaning_run` from the same contract,
  stored in the private session state, without raw values, row previews or
  free-text user instructions.
- `frontend/src/components/ui/app-1-utils/app-1-data.ts` declares the
  `CleaningRunStatus` type.
- `frontend/src/components/ui/app-1.tsx` displays the latest run's actual
  status and applied/deferred/failed counts.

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

## Mandatory change checklist

When adding or changing a Cleaner backend feature:

1. Implement its execution and validation rules, retaining fail-closed safety.
2. Add any user-visible outcome or state in `cleaning_contract.py`.
   Increase `CONTRACT_VERSION` for breaking response changes.
3. Update `templates/engineer.html` to expose applicable controls and states.
   Keep secondary/technical information behind expandable details.
4. Update `CleaningRunStatus` and its rendering in React if the overview
   should display that state. New optional fields must have a safe fallback.
5. Add backend-to-template and backend-to-JSON assertions in
   `tests/test_cleaner_ui_contract.py`, including failure and zero-change cases.
6. Run `python -m unittest discover -s tests -p 'test_*.py'` and
   `cd frontend && npm install && npm run build`.
7. Manually verify desktop/mobile, form submissions, error states,
   navigation and post-download round-trip behavior.

**Technical boundary:** `/clean` still uses server-rendered Jinja while the
overview uses React. They share visual tokens and a data contract, not a single
React component tree. The latest run *summary* survives navigation; full
row-level details are shown only on the POST result page and are not persisted
as an interactive review/approval workflow.

## Free templates and visual changes

Avoid replacing the entire app with multiple incompatible templates. Use
individual free shadcn/ui blocks for the React application, and the shared
Studio tokens/CSS for Jinja. The Cleaner page uses
`static/cleaner-simple.css` with the existing shell and no paid UI dependency.
