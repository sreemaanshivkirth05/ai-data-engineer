"""Explicit source-data contracts. No inference, imputation or mutation.

All results are counts and row positions, not raw cell values or user-supplied
category/placeholder values. Decimal validation uses Decimal rather than float.
"""
import json
import math
import numbers
import re
from decimal import Decimal

import pandas as pd

_DECIMAL_TEXT = re.compile(r"^[+-]?[0-9]+(?:\.[0-9]+)?$")
MAX_CONFIG_LENGTH = 16000
MAX_ITEMS = 100


def _parse_json(raw, label):
    if not isinstance(raw, str) or len(raw) > MAX_CONFIG_LENGTH:
        raise ValueError(f"{label} exceeds the supported configuration size")
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"{label} contains a duplicate key")
            result[key] = value
        return result
    try:
        return json.loads(raw, object_pairs_hook=unique_object)
    except (json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f"{label} must be valid JSON") from error


def _strings(raw, label, allow_empty_list=False):
    values = _parse_json(raw, label)
    if (not isinstance(values, list) or len(values) > MAX_ITEMS
            or (not values and not allow_empty_list)
            or any(not isinstance(x, str) or len(x) > 256 for x in values)):
        raise ValueError(f"{label} must be a JSON array of up to 100 strings")
    if len(values) != len(set(values)):
        raise ValueError(f"{label} contains duplicate values")
    return set(values)


def _field(frame, name):
    if not name or name not in frame.columns or list(frame.columns).count(name) != 1:
        raise ValueError("Declared contract column was not found or is ambiguous")
    return frame[name]


def _result(rule, title, column, checked, valid, missing, invalid_positions, **extra):
    invalid = checked - valid
    return {
        "rule_id": rule, "title": title, "column": column,
        "status": "violations" if invalid else ("valid" if checked else "no_values"),
        "checked_rows": checked, "valid_rows": valid, "invalid_rows": invalid,
        "missing_rows": missing, "example_invalid_rows": invalid_positions[:5],
        "changes_applied": False, **extra,
    }


def _conforms(exact, p, s):
    """Whether a decimal fits DECIMAL(p, s) without rounding."""
    if exact is None:
        return False
    fractional = max(0, -exact.as_tuple().exponent)
    integer = max(0, exact.adjusted() + 1) if exact else 0
    return fractional <= s and integer <= p - s


def _shortest_decimal(value):
    """The decimal a float round-trips through: 19.99, not 19.9899999..."""
    try:
        return Decimal(repr(float(value)))
    except (ValueError, ArithmeticError, TypeError):
        return None


def _decimal(value):
    """Use exact represented values, never round binary floats to a decimal."""
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, numbers.Integral):
        return Decimal(int(value))
    if isinstance(value, numbers.Real):
        return Decimal.from_float(float(value)) if math.isfinite(value) else None
    if isinstance(value, str) and len(value) <= 256 and _DECIMAL_TEXT.fullmatch(value):
        return Decimal(value)
    return None


def evaluate_decimal(frame, column="", precision="", scale=""):
    if not any((column, precision, scale)):
        return None
    if not column or not re.fullmatch(r"[0-9]{1,2}", str(precision)) or not re.fullmatch(r"[0-9]{1,2}", str(scale)):
        raise ValueError("Decimal contract requires a column, integer precision and scale")
    p, s = int(precision), int(scale)
    if not 1 <= p <= 38 or not 0 <= s <= p:
        raise ValueError("Decimal precision must be 1–38 and scale must be 0–precision")
    series = _field(frame, column)
    checked = valid = missing = unverified = 0
    invalid = []
    for row, value in enumerate(series, 1):
        if pd.isna(value):
            missing += 1
            continue
        checked += 1
        exact = _decimal(value)
        # Enforce declared scale without quantization or rounding. Trailing
        # decimal zeros count towards scale, matching a strict source contract.
        fits = False
        if exact is not None:
            fractional = max(0, -exact.as_tuple().exponent)
            integer = max(0, exact.adjusted() + 1) if exact else 0
            fits = fractional <= s and integer <= p - s
        if not fits and isinstance(value, numbers.Real) and not isinstance(value, numbers.Integral):
            # A binary float cannot prove an exact decimal: from_float(19.99)
            # carries 50 fractional digits. When its shortest round-tripping
            # form does conform, the value is unverifiable rather than in
            # breach, so report it separately instead of as a violation.
            unverified += 1
            if _conforms(_shortest_decimal(value), p, s):
                checked -= 1
                continue
        if fits:
            valid += 1
        elif len(invalid) < 5:
            invalid.append(row)
    return _result("decimal-v1", "Exact decimal check", column, checked, valid, missing, invalid,
                   detail=f"DECIMAL({p},{s}); no rounding or float conversion",
                   unverified_numeric_rows=unverified, candidate_rows=0,
                   precision=p, scale=s)


def evaluate_category(frame, column="", allowed_json="", mappings_json=""):
    if not any((column, allowed_json, mappings_json)):
        return None
    if not column or not allowed_json:
        raise ValueError("Category contract requires a column and allowed values")
    series = _field(frame, column)
    allowed = _strings(allowed_json, "Allowed categories")
    mappings = _parse_json(mappings_json or "{}", "Category mappings")
    if (not isinstance(mappings, dict) or len(mappings) > MAX_ITEMS
            or any(not isinstance(k, str) or len(k) > 256
                   or not isinstance(v, str) or v not in allowed
                   or k in allowed for k, v in mappings.items())):
        raise ValueError("Mappings must map non-allowed strings directly to an allowed category")
    checked = valid = missing = candidates = 0
    invalid, candidate_positions = [], []
    for row, value in enumerate(series, 1):
        if pd.isna(value):
            missing += 1
            continue
        checked += 1
        if isinstance(value, str) and value in allowed:
            valid += 1
        else:
            if isinstance(value, str) and value in mappings:
                candidates += 1
                if len(candidate_positions) < 5:
                    candidate_positions.append(row)
            if len(invalid) < 5:
                invalid.append(row)
    return _result("category-v1", "Category allowlist check", column, checked, valid, missing, invalid,
                   detail=f"{len(allowed)} allowed categories; {len(mappings)} explicit mappings (preview only)",
                   candidate_rows=candidates, example_candidate_rows=candidate_positions)


def evaluate_missing(frame, column="", placeholders_json="", required=False):
    if not any((column, placeholders_json, required)):
        return None
    if not column:
        raise ValueError("Missing-value contract requires a column")
    series = _field(frame, column)
    tokens = _strings(placeholders_json or "[]", "Missing placeholders", allow_empty_list=True)
    nulls = placeholders = blanks = valid = 0
    invalid, candidate_positions = [], []
    for row, value in enumerate(series, 1):
        is_null = bool(pd.isna(value))
        is_placeholder = not is_null and isinstance(value, str) and value in tokens
        is_blank = not is_null and isinstance(value, str) and not value.strip()
        nulls += int(is_null)
        placeholders += int(is_placeholder)
        if is_placeholder and len(candidate_positions) < 5:
            candidate_positions.append(row)
        blanks += int(is_blank and not is_placeholder)
        # Nulls and exact declared tokens are missing; undeclared blanks
        # stay literal data. Requiredness is an explicit business decision.
        if required and (is_null or is_placeholder):
            if len(invalid) < 5:
                invalid.append(row)
        elif not is_null:
            valid += 1
    # Keep checked = valid + invalid. When values are optional, a null is not
    # something this rule checked, so counting it as both "checked" and
    # "conforming" alongside "missing" made the four numbers contradict.
    checked = len(series) if required else len(series) - nulls
    return _result("missing-v1", "Missing-value policy check", column, checked, valid, nulls, invalid,
                   detail="Required values" if required else "Missing values permitted",
                   candidate_rows=placeholders, placeholder_rows=placeholders,
                   undeclared_blank_rows=blanks, required=bool(required),
                   example_candidate_rows=candidate_positions)


def evaluate_business_key(frame, keys_json=""):
    """Check exact composite keys, including missing components and collisions.

    All rows in a repeated-key group are flagged, not just later occurrences.
    Key equality preserves value type and text spelling; no normalization or
    inference about which record represents a legitimate event is performed.
    """
    if not keys_json:
        return None
    keys = _parse_json(keys_json, "Business key columns")
    if (not isinstance(keys, list) or not 1 <= len(keys) <= 8
            or any(not isinstance(k, str) or not k or len(k) > 256 for k in keys)
            or len(set(keys)) != len(keys)):
        raise ValueError("Business key must be a JSON array of 1–8 distinct column names")
    for key in keys:
        _field(frame, key)
    groups = {}
    missing_positions = []
    for row, values in enumerate(frame[keys].itertuples(index=False, name=None), 1):
        if any(pd.isna(v) or (isinstance(v, str) and not v.strip()) for v in values):
            missing_positions.append(row)
            continue
        # Separate strings, numbers and booleans, including mixed object data.
        typed = tuple((type(v).__name__, v) for v in values)
        groups.setdefault(typed, []).append(row)
    collisions = [positions for positions in groups.values() if len(positions) > 1]
    repeated = sorted(row for group in collisions for row in group)
    invalid = sorted(missing_positions + repeated)
    return _result("business-key-v1", "Business-key uniqueness check", ", ".join(keys),
                   len(frame), len(frame) - len(invalid), len(missing_positions), invalid,
                   detail="Exact composite-key matches; all repeated-key rows flagged; no rows deleted",
                   columns=keys, duplicate_groups=len(collisions),
                   duplicate_key_rows=len(repeated), candidate_rows=len(repeated),
                   example_candidate_rows=repeated[:5],
                   extra_occurrences=sum(len(group) - 1 for group in collisions))


def evaluate_numeric_range(frame, column="", lower="", upper=""):
    """Flag violations of inclusive, explicitly declared exact numeric bounds."""
    if not any((column, lower, upper)):
        return None
    if not column or (lower == "" and upper == ""):
        raise ValueError("Range contract requires a column and at least one numeric bound")
    if ((lower != "" and (not isinstance(lower, str) or not _DECIMAL_TEXT.fullmatch(lower) or len(lower) > 128))
            or (upper != "" and (not isinstance(upper, str) or not _DECIMAL_TEXT.fullmatch(upper) or len(upper) > 128))):
        raise ValueError("Range bounds must be finite decimal text without exponent notation")
    low = Decimal(lower) if lower != "" else None
    high = Decimal(upper) if upper != "" else None
    if low is not None and high is not None and low > high:
        raise ValueError("Range minimum must not exceed maximum")
    series = _field(frame, column)
    checked = valid = missing = below = above = unparseable = 0
    invalid, candidates = [], []
    for row, value in enumerate(series, 1):
        if pd.isna(value):
            missing += 1
            continue
        checked += 1
        exact = _decimal(value)
        if exact is None:
            unparseable += 1
        elif low is not None and exact < low:
            below += 1
            if len(candidates) < 5:
                candidates.append(row)
        elif high is not None and exact > high:
            above += 1
            if len(candidates) < 5:
                candidates.append(row)
        else:
            valid += 1
            continue
        if len(invalid) < 5:
            invalid.append(row)
    return _result("numeric-range-v1", "Numeric range check", column,
                   checked, valid, missing, invalid,
                   detail="Inclusive declared bounds; exact represented numeric comparison; no clipping",
                   below_minimum=below, above_maximum=above, unparseable_rows=unparseable,
                   candidate_rows=below + above, example_candidate_rows=candidates)


MAX_DECLARATIONS = 40


def _evaluate_one(frame, config):
    return [item for item in (
        evaluate_decimal(frame, config.get("decimal_column", ""), config.get("decimal_precision", ""), config.get("decimal_scale", "")),
        evaluate_category(frame, config.get("category_column", ""), config.get("category_allowed", ""), config.get("category_mappings", "")),
        evaluate_missing(frame, config.get("missing_column", ""), config.get("missing_placeholders", ""), config.get("missing_required", False)),
        evaluate_business_key(frame, config.get("business_keys", "")),
        evaluate_numeric_range(frame, config.get("range_column", ""), config.get("range_min", ""), config.get("range_max", "")),
    ) if item is not None]


def evaluate_business_contracts(frame, config=None):
    """Validate optional contracts; configuration is never sent to an AI.

    A config may carry one declaration of each kind in its own keys, and any
    number more under "declarations" — each of those being a config of the
    same shape. One file usually has more than one column worth declaring
    something about, and only being able to say it about one of them per run
    made the feature close to useless on a real file.

    A column is only ever declared once across the whole set: two contracts
    of different kinds on one column need a joint output policy that does not
    exist here, so the second is dropped rather than quietly fighting the
    first.
    """
    config = config or {}
    if not isinstance(config, dict):
        raise ValueError("Business contract configuration must be an object")

    results = _evaluate_one(frame, config)

    extra = config.get("declarations")
    if isinstance(extra, list):
        claimed = {column for item in results
                   for column in item.get("columns", [item.get("column")])}
        for declaration in extra[:MAX_DECLARATIONS]:
            if not isinstance(declaration, dict):
                continue
            for item in _evaluate_one(frame, declaration):
                columns = set(item.get("columns", [item.get("column")]))
                if columns & claimed:
                    continue
                claimed |= columns
                results.append(item)
    return results
