import hashlib
import numbers
import os
import uuid
from decimal import Decimal, InvalidOperation
import pandas as pd

from agents.engineer_agents.dataset_profiler import DatasetProfilerAgent
from agents.engineer_agents.cleaning_planner_agent import CleaningPlannerAgent
from engineer_runtime.cleaning_policy import assess_step
from engineer_runtime.authorized_execution import (
    EXECUTION_ENGINE_VERSION, estimate_review_impact, execute_verified_cast,
)
from engineer_runtime.data_quality import diagnose_dataframe
from engineer_runtime.cleaning_review import preview_plan, validate_result, audit_record
from data_access.loaders import load_dataset, save_dataframe
from engineer_runtime.output_safety import spreadsheet_formula_columns
from engineer_runtime.column_semantics import classify_column
from engineer_runtime.sensitive_data import has_sensitive_text
from engineer_runtime.date_contracts import evaluate_date_contract
from engineer_runtime.business_contracts import evaluate_business_contracts
from engineer_runtime.resource_limits import preflight, check_frame


def preview_records(df: pd.DataFrame):
    """Show a small preview, withholding columns with sensitive values or names."""
    sample = df.head(10).copy().astype(object)
    sample = sample.where(pd.notna(sample), "")
    for column in df.columns:
        classification = classify_column(column, df[column])
        if classification["possible_pii"] or classification["protected"]:
            sample[column] = "[redacted]"
        else:
            sample[column] = sample[column].map(
                lambda value: "[redacted]" if has_sensitive_text(value) else value
            )
    return sample.to_dict(orient="records")


def safe_missing_pct(df: pd.DataFrame) -> float:
    if len(df) == 0 or len(df.columns) == 0:
        return 0.0
    value = float(df.isna().mean().mean() * 100)
    return 0.0 if pd.isna(value) else round(value, 2)


def apply_cleaning_steps(df: pd.DataFrame, steps: list):
    """Execute ONLY transformations authorized by the deterministic policy.

    Review-required steps are never passed to any mutation function. The old
    unsafe branches for imputation, text/date guessing, clipping and deletion
    have been removed. A failed *authorized* transformation triggers the
    validation gate and prevents output publication.
    """
    cleaned = df.copy()
    execution_log = []

    for step in steps:
        if not isinstance(step, dict):
            execution_log.append({
                "action": None, "column": None, "status": "failed",
                "error": "Invalid cleaning-plan step structure",
            })
            continue
        action = step.get("action")
        column = step.get("column")
        allowed, policy_reason = assess_step(cleaned, step)
        if not allowed:
            impact = estimate_review_impact(cleaned, step)
            execution_log.append({
                "action": action,
                "column": column,
                "status": "review_required",
                "reason": policy_reason,
                "candidate_rows": impact["candidate_rows"],
                "impact_basis": impact["basis"],
            })
            continue

        try:
            # Executor independently rechecks the policy. Its only implemented
            # action is lossless numeric casting; there is no generic "force".
            cleaned, operation = execute_verified_cast(cleaned, step)
            execution_log.append(operation)
        except (ValueError, TypeError, OverflowError, ArithmeticError) as exc:
            execution_log.append({
                "action": action,
                "column": column,
                "status": "failed",
                "error": f"Verified execution rejected: {type(exc).__name__}",
            })

    return cleaned, execution_log


def source_sha256(path: str) -> str:
    """Hash the uploaded source as a non-PII input integrity fingerprint."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_serialized_output(expected: pd.DataFrame, path: str) -> None:
    """Read the pending file back and reject any unexpected value loss.

    This is intentionally stricter than schema-only validation. Numeric
    values may be rendered as text by conservative CSV parsing, but they must
    preserve their decimal meaning. Text and protected values must match
    exactly, including leading zeros and significant formatting.
    """
    restored = load_dataset(path).dataframe
    if list(expected.columns) != list(restored.columns) or len(expected) != len(restored):
        raise ValueError("Saved dataset changed its schema or row count")

    def missing(value):
        try:
            return bool(pd.isna(value))
        except (TypeError, ValueError):
            return False

    def matches(original, recovered):
        original_missing, recovered_missing = missing(original), missing(recovered)
        if original_missing or recovered_missing:
            return original_missing and recovered_missing
        if isinstance(original, str):
            return isinstance(recovered, str) and original == recovered
        if isinstance(original, numbers.Number):
            if isinstance(original, bool) or isinstance(recovered, bool):
                return original == recovered and type(original) is type(recovered)
            if not isinstance(recovered, (numbers.Number, str)):
                return False
            try:
                return Decimal(str(original)) == Decimal(str(recovered))
            except (InvalidOperation, ValueError):
                return False
        try:
            return bool(original == recovered)
        except (TypeError, ValueError):
            return False

    for column in expected.columns:
        if not pd.api.types.is_object_dtype(expected[column]) and expected[column].equals(restored[column]):
            continue
        for row_index, (original, recovered) in enumerate(
            zip(expected[column], restored[column]), start=1
        ):
            if not matches(original, recovered):
                # Don't disclose source values in logs or exceptions.
                raise ValueError(
                    f"Saved output failed round-trip fidelity check for column "
                    f"{column!s} at data row {row_index}"
                )


def run_cleaning_pipeline(dataset_path: str, business_requirements: str = "", text_encoding: str = "utf-8-sig", date_column: str = "", date_format: str = "", business_contracts: dict | None = None, allow_ai_planner: bool = False):
    os.makedirs("outputs/cleaner/cleaned_files", exist_ok=True)

    # ── Load raw data ────────────────────────────────────────────
    budget = preflight(dataset_path)
    source_digest = source_sha256(dataset_path)
    dataset_bundle = load_dataset(dataset_path, text_encoding=text_encoding, budget=budget)
    raw_df = dataset_bundle.dataframe

    # Replace obvious placeholder strings with NaN before profiling
    # Preserve source values: placeholder detection is advisory, not an irreversible edit.
    resource_usage = check_frame(raw_df, budget)
    working_df = raw_df  # read-only until the isolated executor creates its copy
    # An explicit source contract reports violations but NEVER mutates data.
    # One date declaration can be given in date_column/date_format, and any
    # number more under "date_declarations" — a file often has more than one
    # date column, and only being able to declare one per run meant the rest
    # waited for a later run that nobody ran.
    date_contracts = []
    for column, fmt in ([(date_column, date_format)] +
                        [(item.get("column"), item.get("format"))
                         for item in (business_contracts or {}).get("date_declarations", [])
                         if isinstance(item, dict)]):
        if not column:
            continue
        if any(existing["column"] == column for existing in date_contracts):
            continue
        evaluated = evaluate_date_contract(working_df, column, fmt)
        if evaluated:
            date_contracts.append(evaluated)
    # Kept singular for every caller that reads one; the list carries the rest.
    date_contract = date_contracts[0] if date_contracts else None

    contract_results = evaluate_business_contracts(working_df, business_contracts)
    contract_columns = {column for item in contract_results for column in item.get('columns', [item['column']])}
    for evaluated in date_contracts:
        contract_columns.add(evaluated['column'])
    quality_diagnostics = diagnose_dataframe(working_df)

    # ── Profile the working (pre-clean) dataframe ────────────────
    profiler        = DatasetProfilerAgent(df=working_df)
    profile_result  = profiler.run()
    dataset_profile = profile_result["profile"]   # full enriched dict
    dataset_markdown = profile_result["markdown"]

    # ── Generate cleaning plan ───────────────────────────────────
    planner = CleaningPlannerAgent(allow_ai=allow_ai_planner)
    plan    = planner.run(dataset_profile, business_requirements)

    # Deterministically identify review-only text whitespace issues even when
    # the LLM planner overlooks them. No automatic execution is granted.
    from engineer_runtime.review_approvals import (
        survey_whitespace_rules, survey_contract_corrections, survey_duplicate_rows,
        review_enabled,
    )
    whitespace_survey = survey_whitespace_rules(working_df)
    duplicate_survey = survey_duplicate_rows(working_df)
    whitespace_suggestions = [step for step in whitespace_survey["rules"]
                              if step['column'] not in contract_columns]
    declined_corrections = [item for item in whitespace_survey["declined"]
                            if item['column'] not in contract_columns]
    duplicate_suggestions = duplicate_survey["rules"]
    declined_corrections = declined_corrections + duplicate_survey["declined"]
    if not review_enabled():
        whitespace_suggestions = []
        duplicate_suggestions = []
        declined_corrections = []
    contract_survey = survey_contract_corrections(working_df, business_contracts, date_contracts, contract_results)
    contract_suggestions = contract_survey["suggestions"]
    # A correction the engine refused to offer is withheld work, not absence of
    # work: report it so "no eligible corrections" never stands in for "blocked".
    declined_corrections = (declined_corrections + contract_survey["declined"])[:20]
    reviewable_suggestions = whitespace_suggestions + duplicate_suggestions + contract_suggestions
    plan.setdefault("cleaning_steps", []).extend(reviewable_suggestions)
    # Declared source checks are read-only: even policy-safe casts must not
    # change their columns or invalidate the findings later through review.
    for step in plan['cleaning_steps']:
        if isinstance(step, dict) and step.get('column') in contract_columns:
            step['contract_read_only'] = True

    # ── Execute cleaning steps ───────────────────────────────────
    cleaning_preview = preview_plan(working_df, plan.get("cleaning_steps", []))
    cleaned_df, execution_log = apply_cleaning_steps(
        working_df,
        plan.get("cleaning_steps", [])
    )

    validation = validate_result(working_df, cleaned_df, execution_log)
    for column in contract_columns:
        if not working_df[column].equals(cleaned_df[column]):
            validation["passed"] = False
            validation["errors"].append("A read-only contract column was changed")
    audit = audit_record(plan.get("cleaning_steps", []), execution_log, validation)

    # Fail closed: never publish partial or invalid transformations, even when
    # a proposed model step returns without raising an exception.
    if not validation["passed"]:
        raise ValueError("Cleaning validation failed: " + "; ".join(validation["errors"]))
    if source_sha256(dataset_path) != source_digest:
        raise ValueError("Source file changed during cleaning; output was not published")

    # ── Publish a versioned output atomically ───────────────────
    base_name = os.path.splitext(os.path.basename(dataset_path))[0]
    source_ext = os.path.splitext(dataset_path)[1].lower()
    result_ext = source_ext if source_ext in {".csv", ".xlsx", ".json", ".jsonl", ".parquet"} else ".csv"
    # Never export potentially executable spreadsheet formula strings as CSV
    # or Excel. Parquet retains exact source text without turning it into a
    # live spreadsheet expression.
    risky_columns = spreadsheet_formula_columns(cleaned_df)
    if result_ext in {".csv", ".xlsx"} and risky_columns:
        result_ext = ".parquet"
        dataset_bundle.warnings.append(
            "Spreadsheet-formula-like text detected. Exported as Parquet for "
            "safety without changing the source values."
        )
    run_id = audit["run_id"]
    output_path = os.path.join(
        "outputs/cleaner/cleaned_files",
        f"cleaned_{base_name}_{run_id}{result_ext}"
    )
    temporary_path = os.path.join(
        "outputs/cleaner/cleaned_files",
        f".pending_{uuid.uuid4().hex}{result_ext}"
    )
    try:
        saved_path = save_dataframe(cleaned_df, temporary_path)
        if saved_path != temporary_path:
            raise ValueError("Unexpected output format during cleaning publication")
        verify_serialized_output(cleaned_df, saved_path)
        if source_sha256(dataset_path) != source_digest:
            raise ValueError("Source file changed during output serialization")
        # Only after in-memory and disk round-trip checks pass do we publish.
        os.replace(saved_path, output_path)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)

    # ── Cleaned profile summary ──────────────────────────────────
    cleaned_profile = {
        "row_count":           int(len(cleaned_df)),
        "column_count":        int(len(cleaned_df.columns)),
        "duplicate_rows":      int(cleaned_df.duplicated().sum()),
        "overall_missing_pct": safe_missing_pct(cleaned_df)
    }

    duplicates_removed = max(0, len(working_df) - len(cleaned_df))

    # Execution and integrity are separate from business data quality.
    # A safely exported dataset may have zero modifications or pending reviews.
    actual_changes = bool(validation["changed_columns"])
    pending_reviews = int(validation["review_required_steps"])
    if pending_reviews and actual_changes:
        outcome = "changes_applied_pending_review"
    elif pending_reviews:
        outcome = "no_changes_pending_review"
    elif actual_changes:
        outcome = "changes_applied"
    else:
        outcome = "no_changes"
    converted_cells = sum(
        int(item.get("cells_converted", 0))
        for item in execution_log if item.get("status") == "applied"
    )
    cleaning_summary = {
        "outcome": outcome,
        "execution_engine": EXECUTION_ENGINE_VERSION,
        "converted_cells": converted_cells,
        "applied_steps": int(validation["applied_steps"]),
        "review_required_steps": pending_reviews,
        "failed_steps": int(validation["failed_steps"]),
        "changed_columns": list(validation["changed_columns"]),
        "changes_applied": actual_changes,
        "validation_passed": bool(validation["passed"]),
        "date_contract": date_contract,
        "date_contracts": date_contracts,
        "quality_assessed": False,
        "quality_rating": None,
        "review_executable": False,
        "declined_corrections": len(declined_corrections),
    }

    # ── Return full result dict ──────────────────────────────────
    # dataset_profile now contains all fields the engineer.html template
    # needs for the Dataset Intelligence section:
    #   row_count, column_count, duplicate_rows, overall_missing_pct
    #   numeric_column_count, categorical_column_count, datetime_column_count
    #   date_range_start, date_range_end
    #   metric_candidates (list[str])
    #   column_profiles   (list[dict])
    #   columns           (list[dict])  ← kept for planner compatibility
    return {
        "status":                  "success",
        "execution_outcome":       outcome,
        "cleaning_summary":        cleaning_summary,
        "publication_status":      (
            "validated_pending_review" if validation["review_required_steps"]
            else "validated"
        ),
        "source_sha256":           source_digest,
        "original_dataset_path":  dataset_path,
        "dataset_profile":         dataset_profile,
        "quality_diagnostics":     quality_diagnostics,
        "date_contract":           date_contract,
        "business_contracts":      contract_results,
        "source_warnings":         dataset_bundle.warnings,
        "output_format":          result_ext.lstrip("."),
        "text_encoding":          text_encoding,
        "spreadsheet_risk_detected": bool(risky_columns),
        "cleaning_preview":        cleaning_preview,
        "reviewable_suggestions": reviewable_suggestions,
        "declined_corrections":    declined_corrections,
        "resource_usage": resource_usage,
        "cleaning_validation":     validation,
        "cleaning_audit":          audit,
        "dataset_profile_markdown": dataset_markdown,
        "cleaning_plan":           plan,
        "execution_log":           execution_log,
        "cleaned_file_path":       output_path.replace("\\", "/"),
        "cleaned_profile":         cleaned_profile,
        "rows_before_cleaning":    int(len(working_df)),
        "rows_after_cleaning":     int(len(cleaned_df)),
        "duplicates_removed":      duplicates_removed,
        "preview_before":          preview_records(working_df),
        "preview_after":           preview_records(cleaned_df),
    }