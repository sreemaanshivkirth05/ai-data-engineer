"""Fail-closed rules for automatic dataframe mutations.

A model can propose operations, but cannot relax these deterministic checks.
Phase 1 permits ONLY an exact, demonstrably safe numeric conversion. The rest
require explicit review; approval execution is a separate future phase.
"""
from decimal import Decimal, InvalidOperation
import math
import re

import pandas as pd


# Only identity-bearing field names are protected by default. Business measures
# such as account_balance, country_code and key_metric must remain eligible for
# non-destructive analysis rather than being mistaken for personal identifiers.
PROTECTED_TOKENS = {
    "id", "uuid", "guid", "zip", "zipcode", "postal", "postcode",
    "ssn", "iban", "sku", "phone", "passport", "vin",
    "serial", "tracking", "email", "barcode", "dob", "address",
    "birthdate",
}
PROTECTED_PHRASES = {
    ("invoice", "number"), ("order", "number"), ("customer", "number"),
    ("transaction", "number"), ("row", "number"), ("part", "number"),
    ("account", "number"), ("account", "ref"), ("account", "key"),
    ("customer", "key"), ("order", "key"),
    ("first", "name"), ("last", "name"), ("full", "name"),
    ("person", "name"), ("customer", "name"), ("contact", "name"),
    ("employee", "name"), ("date", "birth"), ("birth", "date"),
}
STANDALONE_PROTECTED = {"name", "code", "key", "ref", "reference", "account"}
# These field names describe labels, not quantities. Even perfectly parseable
# numeric category codes must not be coerced without a declared column contract.
CATEGORICAL_FIELD_TOKENS = {
    "country", "state", "region", "status", "category", "segment",
    "department", "location", "currency", "channel", "gender", "code",
}
SUPPORTED_ACTIONS = {
    "replace_invalid_values", "fill_missing", "cast_type", "standardize_text",
    "standardize_date", "remove_duplicates", "clip_outliers",
    "trim_whitespace", "map_declared_category", "normalize_declared_date", "cast_fixed_decimal", "replace_declared_placeholder",
}
_CANONICAL_DECIMAL = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?$")


def column_tokens(column):
    """Return whole, lowercase tokens for snake, spaced and camelCase names."""
    name = str(column).strip()
    name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return tuple(filter(None, re.split(r"[^a-z0-9]+", name.lower())))


def is_identifier(column, series=None):
    """Protect identity/contact columns without broad token false positives."""
    tokens = column_tokens(column)
    items = set(tokens)
    if not items:
        return False
    if items & PROTECTED_TOKENS or (len(tokens) == 1 and tokens[0] in STANDALONE_PROTECTED):
        return True
    if any(set(phrase).issubset(items) for phrase in PROTECTED_PHRASES):
        return True
    if "name" in items and (items & {"person", "employee", "customer", "contact", "first", "last", "full"}):
        return True
    return False


def _safe_numeric_cast(series):
    """Prove that each value survives conversion without semantic loss.

    Return (allowed, reason). String decimals are accepted only when
    canonical and exactly representable in the resulting numeric type.
    This intentionally defers decimal fractions such as 0.1 and ambiguous
    numeric-looking strings such as 0012, 10.50, 1e3, and +10.
    """
    if pd.api.types.is_bool_dtype(series):
        return False, "Boolean fields cannot be automatically cast to numeric"
    if pd.api.types.is_numeric_dtype(series):
        return False, "Column is already numeric; casting is unnecessary"

    non_null = series.dropna()
    if non_null.empty:
        return False, "All-missing columns have no evidence for a numeric cast"
    try:
        for value in non_null:
            if not isinstance(value, str) or not _CANONICAL_DECIMAL.fullmatch(value):
                return False, "Noncanonical numeric text requires review (format/leading zeros/precision)"
            if value.startswith("-0") and Decimal(value) == 0:
                return False, "Signed zero needs review"
        converted = pd.to_numeric(series, errors="raise")
    except (ValueError, TypeError, OverflowError, InvalidOperation):
        return False, "Numeric conversion failed or exceeded a supported range"
    if not converted.notna().equals(series.notna()):
        return False, "Numeric conversion changes which values are missing"

    for source, output in zip(series, converted):
        if pd.isna(source):
            continue
        decimal = Decimal(source)
        if len(decimal.as_tuple().digits) > 15:
            return False, "Large numeric values require explicit precision approval"
        if isinstance(output, (float,)):
            if not math.isfinite(output):
                return False, "Non-finite conversion result"
            converted_decimal = Decimal.from_float(output)
        elif isinstance(output, (int,)):
            converted_decimal = Decimal(int(output))
        else:
            # Handle NumPy scalar types without letting unknown objects pass.
            if pd.api.types.is_integer_dtype(converted.dtype):
                converted_decimal = Decimal(int(output))
            elif pd.api.types.is_float_dtype(converted.dtype):
                finite = float(output)
                if not math.isfinite(finite):
                    return False, "Non-finite conversion result"
                converted_decimal = Decimal.from_float(finite)
            else:
                return False, "Numeric target dtype could not be verified"
        if decimal != converted_decimal:
            return False, "Numeric conversion would change exact decimal precision"
    return True, "Exact, canonical numeric conversion verified"


def assess_step(df, step):
    """Default-deny operation authorization. Returns (allowed, reason)."""
    if not isinstance(step, dict):
        return False, "Invalid cleaning step"
    action, column = step.get("action"), step.get("column")
    if step.get("contract_read_only") is True:
        return False, "Declared source contract is read-only; this column must not change"
    if action not in SUPPORTED_ACTIONS:
        return False, "Unknown cleaning action"
    if action == "remove_duplicates":
        return False, "Row deletion requires review of business keys and event semantics"
    if column not in df.columns:
        return False, "Column not found"
    if list(df.columns).count(column) != 1:
        return False, "Duplicate column labels must be resolved first"
    series = df[column]
    if is_identifier(column, series):
        return False, "Identifier or protected field cannot be automatically changed"
    if action in {"map_declared_category", "normalize_declared_date", "cast_fixed_decimal", "replace_declared_placeholder"}:
        return False, "Declared correction requires run-bound explicit approval"
    if action == "trim_whitespace":
        return False, "Outer-space trimming requires a run-bound, explicit review approval"
    if action == "clip_outliers":
        return False, "Outlier clipping requires domain-approved bounds"
    if action == "fill_missing":
        return False, "Missing-value imputation requires a documented business contract"
    if action == "replace_invalid_values":
        return False, "Placeholder tokens may be legitimate business values"
    if action == "standardize_text":
        return False, "Text normalization requires a verified category mapping"
    if action == "standardize_date":
        return False, "Date normalization requires an explicit format and timezone policy"
    if action == "cast_type":
        params = step.get("parameters") or {}
        if not isinstance(params, dict):
            return False, "Invalid conversion parameters"
        if str(params.get("target_type", "")).strip().lower() == "number":
            if set(column_tokens(column)) & CATEGORICAL_FIELD_TOKENS:
                return False, "Categorical or code-like field requires an explicit numeric contract"
            return _safe_numeric_cast(series)
        target = str(params.get("target_type", "")).strip().lower()
        if target == "datetime":
            return False, ("Date conversion needs an explicit source format and timezone, "
                           "so it is never automatic")
        if target == "string":
            return False, "Converting values to text can hide their type, so it needs review"
        return False, "Only exact numeric casts can run automatically"
    return False, "Action requires review"
