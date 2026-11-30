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
