import hashlib
import numbers
import os
import uuid
from decimal import Decimal, InvalidOperation
import pandas as pd

from agents.engineer_agents.dataset_profiler import DatasetProfilerAgent
from agents.engineer_agents.cleaning_planner_agent import CleaningPlannerAgent
from engineer_runtime.cleaning_policy import assess_step
from engineer_runtime.data_quality import diagnose_dataframe
from engineer_runtime.cleaning_review import preview_plan, validate_result, audit_record
from data_access.loaders import load_dataset, save_dataframe


SENTINEL_VALUES = {"ERROR", "UNKNOWN", "N/A", "NULL", "?", ""}


def replace_sentinel_values(df: pd.DataFrame) -> pd.DataFrame:
    """Replace common placeholder strings with NaN before profiling."""
    cleaned = df.copy()
    for col in cleaned.columns:
        cleaned[col] = cleaned[col].apply(
            lambda x: None if str(x).strip().upper() in SENTINEL_VALUES else x
        )
    return cleaned


def preview_records(df: pd.DataFrame):
    """Render a small null-safe preview without coercing numeric columns."""
    sample = df.head(10).copy().astype(object)
    sample = sample.where(pd.notna(sample), "")
    return sample.to_dict(orient="records")


def safe_missing_pct(df: pd.DataFrame) -> float:
    if len(df) == 0 or len(df.columns) == 0:
        return 0.0
    value = float(df.isna().mean().mean() * 100)
    return 0.0 if pd.isna(value) else round(value, 2)


def smart_title(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    value = str(value).strip()
    if not value or value.upper() in SENTINEL_VALUES:
        return None
    # Preserve all-caps short codes (e.g. "US", "CA")
    if value.upper() == value and len(value) <= 4:
        return value
    return value.title()


def _parse_date_series(series: pd.Series) -> pd.Series:
    """
    Robustly parse a date column that may contain mixed formats.
    Tries dayfirst=False first, then dayfirst=True for any failures.
    """
    # First pass: standard ISO / US format
    parsed = pd.to_datetime(series, errors="coerce", dayfirst=False)
    # Second pass: for values that still failed, try dayfirst
    failed_mask = parsed.isna() & series.notna() & (series.astype(str).str.strip() != "")
    if failed_mask.any():
        retry = pd.to_datetime(series[failed_mask], errors="coerce", dayfirst=True)
        parsed = parsed.copy()
        parsed[failed_mask] = retry
    return parsed


def apply_cleaning_steps(df: pd.DataFrame, steps: list):
    cleaned = df.copy()
    execution_log = []

    for step in steps:
        action = step.get("action")
        col    = step.get("column")
        params = step.get("parameters", {}) or {}

        allowed, policy_reason = assess_step(cleaned, step)
        if not allowed:
            execution_log.append({"action": action, "column": col, "status": "review_required", "reason": policy_reason})
            continue

        try:
            if action == "replace_invalid_values" and col in cleaned.columns:
                invalid_values = {
                    str(v).strip().upper()
                    for v in params.get("invalid_values", ["ERROR", "UNKNOWN", "N/A", "NULL", "?", ""])
                }
                cleaned[col] = cleaned[col].apply(
                    lambda x: None if str(x).strip().upper() in invalid_values else x
                )
                execution_log.append({
                    "action": action, "column": col,
                    "status": "applied", "reason": step.get("reason", "")
                })

            elif action == "fill_missing" and col in cleaned.columns:
                strategy = str(params.get("strategy", "mode")).lower().strip()

                if pd.api.types.is_datetime64_any_dtype(cleaned[col]):
                    mode_val = cleaned[col].dropna().mode()
                    if len(mode_val) > 0:
                        cleaned[col] = cleaned[col].fillna(mode_val.iloc[0])
                else:
                    numeric_version  = pd.to_numeric(cleaned[col], errors="coerce")
                    non_null_count   = int(cleaned[col].notna().sum())
                    numeric_hit_rate = numeric_version.notna().sum() / max(non_null_count, 1)
                    is_numeric_like  = non_null_count > 0 and numeric_hit_rate >= 0.5

                    if strategy == "median" and is_numeric_like:
                        cleaned[col] = numeric_version.fillna(numeric_version.median())
                    elif strategy == "mean" and is_numeric_like:
                        cleaned[col] = numeric_version.fillna(numeric_version.mean())
                    else:
                        mode_val = cleaned[col].dropna().mode()
                        if len(mode_val) > 0:
                            cleaned[col] = cleaned[col].fillna(mode_val.iloc[0])

                execution_log.append({
                    "action": action, "column": col,
                    "status": "applied", "reason": step.get("reason", "")
                })

            elif action == "cast_type" and col in cleaned.columns:
                target_type = str(params.get("target_type", "string")).lower().strip()

                if target_type == "number":
                    cleaned[col] = pd.to_numeric(cleaned[col], errors="coerce")
                elif target_type == "datetime":
                    cleaned[col] = _parse_date_series(cleaned[col])
                else:
                    cleaned[col] = cleaned[col].astype(str)

                execution_log.append({
                    "action": action, "column": col,
                    "status": "applied", "reason": step.get("reason", "")
                })

            elif action == "standardize_text" and col in cleaned.columns:
                # Strip + collapse whitespace first
                cleaned[col] = (
                    cleaned[col]
                    .astype(str)
                    .str.strip()
                    .str.replace(r"\s+", " ", regex=True)
                )
                style = str(params.get("style", "title")).lower().strip()
                if style == "lower":
                    cleaned[col] = cleaned[col].str.lower()
                elif style == "upper":
                    cleaned[col] = cleaned[col].str.upper()
                else:
                    cleaned[col] = cleaned[col].apply(smart_title)

                # Replace sentinel strings that survived as strings
                cleaned[col] = cleaned[col].replace(
                    {"Nan": None, "None": None, "nan": None, "": None,
                     "N/A": None, "Null": None, "NULL": None}
                )
                execution_log.append({
                    "action": action, "column": col,
                    "status": "applied", "reason": step.get("reason", "")
                })

            elif action == "standardize_date" and col in cleaned.columns:
                output_format = str(params.get("format", "%Y-%m-%d")).strip() or "%Y-%m-%d"
                # Use robust parser so mixed-format dates don't silently become NaT
                dt_series = _parse_date_series(cleaned[col])
                cleaned[col] = dt_series.dt.strftime(output_format)
                # Where the original was null/NaT, put None back rather than "NaT"
                cleaned[col] = cleaned[col].where(dt_series.notna(), None)
                execution_log.append({
                    "action": action, "column": col,
                    "status": "applied", "reason": step.get("reason", "")
                })

            elif action == "remove_duplicates":
                before_rows = len(cleaned)
                subset = params.get("subset")
                cleaned = cleaned.drop_duplicates(subset=subset if subset else None)
                execution_log.append({
                    "action": action, "column": col,
                    "status": "applied",
                    "rows_removed": int(before_rows - len(cleaned)),
                    "reason": step.get("reason", "")
                })

            elif action == "clip_outliers" and col in cleaned.columns:
                numeric_series = pd.to_numeric(cleaned[col], errors="coerce")
                valid = numeric_series.dropna()
                if len(valid) > 0:
                    q1    = valid.quantile(0.25)
                    q3    = valid.quantile(0.75)
                    iqr   = q3 - q1
                    lower = q1 - 1.5 * iqr
                    upper = q3 + 1.5 * iqr
                    cleaned[col] = numeric_series.clip(lower=lower, upper=upper)
                execution_log.append({
                    "action": action, "column": col,
                    "status": "applied", "reason": step.get("reason", "")
                })

            else:
                execution_log.append({
                    "action": action, "column": col,
                    "status": "skipped",
                    "reason": f"Unsupported action or column not found: {action} / {col}"
                })

        except Exception as e:
            execution_log.append({
                "action": action, "column": col,
                "status": "failed", "error": str(e)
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
        for row_index, (original, recovered) in enumerate(
            zip(expected[column], restored[column]), start=1
        ):
            if not matches(original, recovered):
                # Don't disclose source values in logs or exceptions.
                raise ValueError(
                    f"Saved output failed round-trip fidelity check for column "
                    f"{column!s} at data row {row_index}"
                )


def run_cleaning_pipeline(dataset_path: str, business_requirements: str = ""):
    os.makedirs("outputs/cleaner/cleaned_files", exist_ok=True)

    # ── Load raw data ────────────────────────────────────────────
    source_digest = source_sha256(dataset_path)
    dataset_bundle = load_dataset(dataset_path)
    raw_df = dataset_bundle.dataframe

    # Replace obvious placeholder strings with NaN before profiling
    # Preserve source values: placeholder detection is advisory, not an irreversible edit.
    working_df = raw_df.copy()
    quality_diagnostics = diagnose_dataframe(working_df)

    # ── Profile the working (pre-clean) dataframe ────────────────
    profiler        = DatasetProfilerAgent(df=working_df)
    profile_result  = profiler.run()
    dataset_profile = profile_result["profile"]   # full enriched dict
    dataset_markdown = profile_result["markdown"]

    # ── Generate cleaning plan ───────────────────────────────────
    planner = CleaningPlannerAgent()
    plan    = planner.run(dataset_profile, business_requirements)

    # ── Execute cleaning steps ───────────────────────────────────
    cleaning_preview = preview_plan(working_df, plan.get("cleaning_steps", []))
    cleaned_df, execution_log = apply_cleaning_steps(
        working_df,
        plan.get("cleaning_steps", [])
    )

    validation = validate_result(working_df, cleaned_df, execution_log)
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

    duplicates_removed = max(
        0,
        int(dataset_profile.get("duplicate_rows", 0)) - int(cleaned_profile.get("duplicate_rows", 0))
    )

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
    cleaning_summary = {
        "outcome": outcome,
        "applied_steps": int(validation["applied_steps"]),
        "review_required_steps": pending_reviews,
        "failed_steps": int(validation["failed_steps"]),
        "changed_columns": list(validation["changed_columns"]),
        "changes_applied": actual_changes,
        "validation_passed": bool(validation["passed"]),
        "quality_assessed": False,
        "quality_rating": None,
        "review_executable": False,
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
        "dataset_profile":         dataset_profile,
        "quality_diagnostics":     quality_diagnostics,
        "source_warnings":         dataset_bundle.warnings,
        "cleaning_preview":        cleaning_preview,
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