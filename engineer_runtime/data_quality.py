"""Read-only, source-value-aware data-quality diagnostics.

Diagnostics describe observed anomalies. They never authorize a modification.
"""
import re

import pandas as pd

from engineer_runtime.cleaning_policy import column_tokens
from engineer_runtime.column_semantics import classify_column, ISO_DATE_RE, EMAIL_RE

AMBIGUOUS_DATE = re.compile(
    r"^(0?[1-9]|1[0-2])[/.-](0?[1-9]|1[0-2])[/.-]\d{2,4}$"
)


def diagnose_column(name, series):
    """Report explainable, non-mutating diagnostics for a single column."""
    classification = classify_column(name, series)
    role = classification["semantic_type"]
    result = {
        "column": str(name),
        "physical_type": str(series.dtype),
        "semantic_hint": "identifier" if role == "id" else role,
        "semantic_confidence": classification["semantic_confidence"],
        "semantic_evidence": classification["semantic_evidence"],
        "protected": classification["protected"],
        "issues": [],
        "recommendations": [],
    }
    non_null = series.dropna()
    tokens = set(column_tokens(name))

    if len(non_null) == 0:
        result["semantic_hint"] = "empty"
        result["issues"].append({"type": "all_missing", "count": int(series.isna().sum())})
        result["recommendations"].append("Declare the column's intended meaning before imputation")
        return result

    values = non_null.astype(str).str.strip()

    if "email" in tokens:
        result["semantic_hint"] = "email"
        result["protected"] = True
        invalid = int((~values.map(lambda value: bool(EMAIL_RE.fullmatch(value)))).sum())
        if invalid:
            result["issues"].append({"type": "invalid_email_format", "count": invalid})
        return result

    if role == "id":
        result["recommendations"].append(
            "Preserve exact source values, including leading zeros and formatting"
        )
        return result

    if role == "datetime_candidate" or (role == "datetime" and not pd.api.types.is_datetime64_any_dtype(series)):
        ambiguous = int(values.map(lambda value: bool(AMBIGUOUS_DATE.fullmatch(value))).sum())
        if ambiguous:
            result["issues"].append({"type": "ambiguous_date", "count": ambiguous})
            result["recommendations"].append(
                "Require an explicit source date format and timezone before conversion"
            )
        iso = int(values.map(lambda value: bool(ISO_DATE_RE.fullmatch(value))).sum())
        result["iso_format_count"] = iso
        invalid_shapes = len(values) - iso - ambiguous
        if invalid_shapes > 0:
            result["issues"].append({"type": "unrecognized_date_format", "count": int(invalid_shapes)})
        return result

    if role == "datetime":
        result["recommendations"].append("Preserve timestamp precision and timezone")
        return result

    if role in {"metric", "numeric"}:
        result["recommendations"].append(
            "Review anomalous values against declared business ranges; never auto-clip"
        )
        return result

    blank = int((values == "").sum())
    if blank:
        result["issues"].append({"type": "blank_string", "count": blank})
    result["recommendations"].append(
        "Review categorical mappings and placeholder meaning before normalizing text"
    )
    return result


def diagnose_dataframe(df):
    """Describe data quality without including raw personally identifying values."""
    labels = list(map(str, df.columns))
    if len({label.strip().casefold() for label in labels}) != len(labels):
        raise ValueError("Duplicate column labels require explicit resolution")
    columns = [diagnose_column(column, df[column]) for column in df.columns]
    return {
        "row_count": int(len(df)),
        "column_count": int(len(df.columns)),
        "columns": columns,
        "requires_review": any(item["issues"] for item in columns),
    }
