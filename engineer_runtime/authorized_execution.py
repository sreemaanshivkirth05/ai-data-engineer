"""Phase 2C: conservative, explicitly authorized cleaning execution.

This module is intentionally small. It only implements the numeric cast that
the deterministic policy currently permits. Previously proposed but unapproved
operations (imputation, clipping, date guessing, text changes, row deletion)
cannot reach a hidden mutation branch here.

Review-impact estimates are advisory and do not transform the source.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

import pandas as pd

from engineer_runtime.cleaning_policy import assess_step

EXECUTION_ENGINE_VERSION = "safe-cast-v1"


def _missing_count(series: pd.Series) -> int:
    return int(series.isna().sum())


def _observed_duplicate_count(frame: pd.DataFrame) -> int:
    # A duplicate-looking row is not necessarily a duplicate business event.
    return int(frame.duplicated().sum())


def estimate_review_impact(frame: pd.DataFrame, step: dict[str, Any]) -> dict[str, Any]:
    """Expose grounded candidate counts without guessing business intent."""
    action = step.get("action")
    column = step.get("column")
    if action in {"map_declared_category", "normalize_declared_date", "cast_fixed_decimal", "replace_declared_placeholder"}:
        return {"candidate_rows": None, "basis": "See the explicit approval preview"}
    if action == "trim_whitespace":
        # Lazy import keeps the isolated automatic executor independent of the
        # reviewed mutation/audit module until an explicit review is requested.
        from engineer_runtime.review_approvals import _trim_pairs
        try:
            count = len(_trim_pairs(frame, column))
            return {"candidate_rows": count, "basis": "Outer-space edits; not applied"}
        except (ValueError, TypeError):
            return {"candidate_rows": None, "basis": "Rule requires a sensitive-field review"}
    if action == "remove_duplicates":
        try:
            count = _observed_duplicate_count(frame)
        except (TypeError, ValueError):
            return {"candidate_rows": None, "basis": "duplicate comparison unavailable"}
        return {
            "candidate_rows": count,
            "basis": "Exact duplicate row candidates; none removed",
        }
    if column not in frame.columns or list(frame.columns).count(column) != 1:
        return {"candidate_rows": None, "basis": "Column unavailable"}
    if action == "fill_missing":
        return {
            "candidate_rows": _missing_count(frame[column]),
            "basis": "Null cells only; literal placeholders not automatically considered null",
        }
    # Categories, dates, outliers and sentinel values require a business
    # contract: we cannot determine their *correct* mutation count here.
    return {
        "candidate_rows": None,
        "basis": "Impact requires a verified source-data contract",
    }


def execute_verified_cast(frame: pd.DataFrame, step: dict[str, Any]) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Perform a policy-authorized exact numeric cast; reject everything else.

    Rechecks authorization inside the executor to prevent callers from
    bypassing the policy. Never uses errors='coerce'.
    """
    allowed, explanation = assess_step(frame, step)
    if not allowed:
        raise ValueError(f"Cleaning operation is not authorized: {explanation}")
    if step.get("action") != "cast_type":
        raise ValueError("Only exact numeric casts are implemented")
    column = step["column"]
    params = step.get("parameters") or {}
    if str(params.get("target_type", "")).lower().strip() != "number":
        raise ValueError("Numeric target is required")

    original = frame[column]
    converted = pd.to_numeric(original, errors="raise")
    # An all-integer column containing blanks must not be rendered as
    # float 10.0 when the source contained integer 10.
    present = converted.dropna()
    if (
        len(present)
        and pd.api.types.is_float_dtype(converted)
        and all(float(value).is_integer() for value in present)
        and all(Decimal(str(value)) == Decimal(int(value)) for value in present)
    ):
        converted = converted.astype("Int64")
    # The policy enforces exact decimal equivalence before this function.
    # Re-running it on the original state before publication prevents bypass.
    output = frame.copy()
    output[column] = converted
    converted_cells = int(original.notna().sum())
    return output, {
        "action": "cast_type",
        "column": column,
        "status": "applied",
        "reason": step.get("reason") or "Policy-authorized, exact numeric conversion",
        "dtype_before": str(original.dtype),
        "dtype_after": str(converted.dtype),
        "cells_converted": converted_cells,
        "engine_version": EXECUTION_ENGINE_VERSION,
    }
