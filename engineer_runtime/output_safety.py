"""Prevent untrusted text from becoming spreadsheet formulas on CSV/Excel export.

For datasets with dangerous spreadsheet strings the cleaner can select Parquet
without changing the original values. This is deliberately NOT apostrophe
prefixing: prefixing would break lossless roundtrip and source integrity.
"""
import re

import pandas as pd

_NUMERIC = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def is_formula_risk(value):
    if not isinstance(value, str):
        return False
    text = value.lstrip(" \t\r\n")
    if not text:
        return False
    if text[0] not in "=+-@":
        return False
    # Signed numerical values are literal data, not formulas.
    return not (text[0] in "+-" and bool(_NUMERIC.fullmatch(text.strip())))


def spreadsheet_formula_columns(frame):
    """Return only field names, never sensitive source values.

    A header is written into the same sheet as the values, so a formula-like
    column label is executed just as readily as a formula-like cell.
    """
    flagged = []
    for column in frame.columns:
        if is_formula_risk(str(column)):
            flagged.append(str(column))
            continue
        series = frame[column]
        if pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
            # A Categorical of strings reports as a string dtype but does not
            # support .any(); compare as plain objects instead.
            if bool(series.astype(object).map(is_formula_risk).any()):
                flagged.append(str(column))
    return flagged


def assert_safe_spreadsheet_export(frame):
    risky = spreadsheet_formula_columns(frame)
    if risky:
        raise ValueError(
            "CSV/Excel output is blocked because source text could execute as "
            "a spreadsheet formula. Use a Parquet output instead."
        )
