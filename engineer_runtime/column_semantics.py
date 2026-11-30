"""Conservative, evidence-backed semantic column classification.

Names are split into whole tokens; values/dtype must corroborate numeric/date
roles. An inferred role is advisory and never authorizes a cleaning mutation.
"""
import re

import pandas as pd
from pandas.api.types import is_bool_dtype, is_datetime64_any_dtype, is_numeric_dtype

from engineer_runtime.cleaning_policy import column_tokens, is_identifier
from engineer_runtime.sensitive_data import has_sensitive_text


DATE_TOKENS = frozenset({"date", "datetime", "timestamp", "time"})
METRIC_TOKENS = frozenset({
    "sales", "revenue", "profit", "cost", "price", "amount", "discount",
    "quantity", "qty", "total", "salary", "age", "score", "rate", "count",
    "spend", "margin", "income", "balance", "units", "value", "views",
})
CATEGORY_TOKENS = frozenset({
    "region", "country", "state", "city", "category", "segment", "product",
    "channel", "department", "status", "location", "payment", "method",
    "item", "mode", "type", "class", "currency", "gender",
})
PII_TOKENS = frozenset({
    "name", "email", "phone", "ssn", "address", "passport", "dob",
    "birthdate", "iban", "person", "contact",
})
ISO_DATE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def _sample(series, limit=200):
    return series.dropna().head(limit)


def _iso_ratio(series):
    sample = _sample(series)
    if len(sample) == 0:
        return 0.0
    values = sample.astype(str).str.strip()
    lexically_iso = values.map(lambda s: bool(ISO_DATE_RE.fullmatch(s)))
    if not lexically_iso.all():
        return float(lexically_iso.mean())
    try:
        parsed = pd.to_datetime(values, errors="coerce", format="ISO8601")
        return float(parsed.notna().mean())
    except (TypeError, ValueError):
        return 0.0


def numeric_evidence(series):
    """Advisory numeric match rate, never a permission to cast."""
    sample = _sample(series)
    if len(sample) == 0:
        return 0.0
    if is_numeric_dtype(series):
        return 1.0
    try:
        return float(pd.to_numeric(sample, errors="coerce").notna().mean())
    except (TypeError, ValueError):
        return 0.0


def has_sensitive_values(series):
    """Flag email-like contents independent of the header."""
    sample = _sample(series)
    if len(sample) == 0:
        return False
    # A single matching example may indicate a sensitive mixed-content column.
    # The sample values are intended for prompts and previews: fail closed.
    return bool(sample.map(has_sensitive_text).any())


def classify_column(name, series):
    """Return semantic role, confidence and evidence; never mutate data."""
    tokens = set(column_tokens(name))
    name_protected = is_identifier(name, series)
    value_protected = has_sensitive_values(series)
    possible_pii = bool(tokens & PII_TOKENS) or name_protected or value_protected

    if name_protected or value_protected:
        return {
            "semantic_type": "id",
            "semantic_confidence": "high",
            "semantic_evidence": "Protected field name" if name_protected else "Sensitive-looking source values",
            "protected": True,
            "possible_pii": possible_pii,
        }
    if is_bool_dtype(series):
        return _role("boolean", "high", "Boolean source type", possible_pii)
    if is_datetime64_any_dtype(series):
        return _role("datetime", "high", "Datetime source type", possible_pii)
    if len(series.dropna()) == 0:
        return _role("unknown", "low", "No non-null values to classify", possible_pii)

    if tokens & DATE_TOKENS:
        if _iso_ratio(series) >= 0.95:
            return _role("datetime", "high", "Date/time field name and ISO-style values", possible_pii)
        return _role("datetime_candidate", "low", "Date/time field name; source format needs review", possible_pii)

    # Categories precede numeric evidence: a numeric country code is a label.
    if tokens & CATEGORY_TOKENS:
        return _role("categorical", "medium", "Categorical whole-word field name", possible_pii)

    numeric_ratio = numeric_evidence(series)
    if is_numeric_dtype(series):
        if tokens & METRIC_TOKENS:
            return _role("metric", "high", "Numeric source type and measure name", possible_pii)
        return _role("numeric", "high", "Numeric source type", possible_pii)
    if numeric_ratio >= 0.98:
        if tokens & METRIC_TOKENS:
            return _role("metric", "medium", "Measure name and numeric-like source values", possible_pii)
        return _role("numeric", "medium", "Numeric-like source values; conversion not assumed safe", possible_pii)

    if tokens & METRIC_TOKENS:
        return _role("unknown", "low", "Measure-like field name conflicts with nonnumeric values", possible_pii)
    if pd.api.types.is_string_dtype(series) or str(series.dtype) == "object":
        return _role("categorical", "medium", "Text source values without numeric evidence", possible_pii)
    return _role("unknown", "low", "No reliable semantic evidence", possible_pii)


def _role(name, confidence, evidence, possible_pii):
    return {
        "semantic_type": name,
        "semantic_confidence": confidence,
        "semantic_evidence": evidence,
        "protected": False,
        "possible_pii": possible_pii,
    }
