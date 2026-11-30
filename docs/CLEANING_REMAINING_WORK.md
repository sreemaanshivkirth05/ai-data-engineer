# Cleaning module remaining work (after strict date contract v1)

This is a **planning estimate**, not a claim that a fixed number of commits
will complete the module. Each area needs implementation, frontend/API
integration, adversarial tests, and validation. Avoid publishing any
claim of 100% data correction accuracy until measured on labeled datasets.

## Nine remaining workstreams

1. **Exact monetary/decimal contracts** — opt-in decimal precision/scale,
   reject overflow, and safe serialization (e.g. preserving 19.99).
2. **Categorical mapping contracts** — explicit allowlists and approved
   mapping previews, protecting status/code meaning.
3. **Missing-value and placeholder policies** — per-column distinction
   between empty, null, UNKNOWN, and legitimate business values.
4. **Duplicate review and business row identity** — safe composite keys and
   transaction semantics before any row deletion is allowed.
5. **Numeric bounds and outlier policies** — domain-approved ranges,
   quarantines and never assuming large values are invalid.
6. **Planner safety and reliability** — strict response parsing,
   timeouts, truncation/error reporting, provider opt-in and privacy controls.
7. **Approval, audit and security hardening** — authenticated approvers,
   consistent storage transactions, retention, access policies, and robust PII protection.
8. **Scalability and housekeeping** — datasets larger than RAM,
   async jobs, resource budgets, deletion/retention and performance evaluation.
9. **Final release verification** — full browser/manual accessibility flows,
   large-file load tests, labeled cleaning benchmarks, threat review, and
   final regression pass. Do this after the other workstreams, as requested.

## Completed in this iteration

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
