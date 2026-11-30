"""Strict, read-only contracts for date-only source columns.

Users choose a field and an explicit date format. We never guess MM/DD versus
DD/MM, alter values, coerce invalid strings, or claim that a partial contract
establishes overall dataset quality.
"""
from datetime import date, datetime

import pandas as pd


DATE_FORMATS = {
    "YYYY-MM-DD": "%Y-%m-%d",
    "MM/DD/YYYY": "%m/%d/%Y",
    "DD/MM/YYYY": "%d/%m/%Y",
    "YYYY/MM/DD": "%Y/%m/%d",
}
DATE_CONTRACT_VERSION = "date-format-v1"


def evaluate_date_contract(frame: pd.DataFrame, column: str = "", format_label: str = "") -> dict | None:
    """Validate an explicitly named column without mutating the dataset.

    Returns None if the user did not configure a contract. Any partial or
    unsupported request fails before publishing an output. Rows are identified
    by one-based data position; source values are never included in the result.
    """
    column = (column or "").strip()
    format_label = (format_label or "").strip()
    if not column and not format_label:
        return None
    if not column or not format_label:
        raise ValueError("Date contract requires both a column and a date format")
    if format_label not in DATE_FORMATS:
        raise ValueError("Unsupported date format; choose one from the available formats")
    if column not in frame.columns or list(frame.columns).count(column) != 1:
        raise ValueError("Date contract column was not found or is ambiguous")

    pattern = DATE_FORMATS[format_label]
    checked, valid, missing = 0, 0, 0
    invalid_rows = []
    for row_number, value in enumerate(frame[column], start=1):
        if pd.isna(value):
            missing += 1
            continue
        checked += 1
        if isinstance(value, pd.Timestamp):
            # Excel/datetime sources can be validated without changing them.
            is_valid = (not pd.isna(value) and value.strftime(pattern) == str(value.date()))
        elif isinstance(value, (datetime, date)):
            is_valid = value.strftime(pattern) == value.isoformat()[:10]
        elif isinstance(value, str):
            try:
                parsed = datetime.strptime(value, pattern)
                is_valid = parsed.strftime(pattern) == value
            except (ValueError, OverflowError):
                is_valid = False
        else:
            is_valid = False
        if is_valid:
            valid += 1
        elif len(invalid_rows) < 5:
            invalid_rows.append(row_number)

    return {
        "rule_id": DATE_CONTRACT_VERSION,
        "column": column,
        "format": format_label,
        "status": "valid" if valid == checked and checked > 0 else (
            "no_values" if not checked else "violations"
        ),
        "checked_rows": checked,
        "valid_rows": valid,
        "invalid_rows": checked - valid,
        "missing_rows": missing,
        "example_invalid_rows": invalid_rows,
        "changes_applied": False,
        "source_values_preserved": True,
    }
