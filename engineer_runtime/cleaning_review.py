"""Non-mutating review of proposed cleaning actions."""
import hashlib
import json
from engineer_runtime.cleaning_policy import assess_step
from engineer_runtime.authorized_execution import estimate_review_impact


def fingerprint(step):
    fields = {key: step.get(key) for key in ('action', 'column', 'parameters')}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()


def review_plan(frame, steps):
    reviews = []
    for index, step in enumerate(steps):
        allowed, reason = assess_step(frame, step)
        impact = (
            {"candidate_rows": None, "basis": "Exact numeric conversion" }
            if allowed else estimate_review_impact(frame, step)
        )
        reviews.append({
            'index': index,
            'fingerprint': fingerprint(step),
            'action': step.get('action'),
            'column': step.get('column'),
            'decision': 'auto' if allowed else 'review_required',
            'reason': reason,
            'candidate_rows': impact["candidate_rows"],
            'impact_basis': impact["basis"],
        })
    return reviews


def approved_steps(frame, steps, approvals=None):
    """Return executable steps; approved requests still obey the safety policy.

    Destructive operations require a separate, purpose-built executor.
    """
    approvals = set(approvals or [])
    accepted, deferred = [], []
    for item in review_plan(frame, steps):
        step = steps[item['index']]
        if item['decision'] == 'auto':
            accepted.append(step)
        else:
            deferred.append({**item, 'user_approved': item['fingerprint'] in approvals,
                             'reason': item['reason'] + '; safe executor unavailable'})
    return accepted, deferred


def validate_result(before, after, execution_log):
    """Enforce invariants before any output may be published.

    Review-required steps are deferred, not validation failures. An actually
    failed mutation, changed key, new null, changed row/schema, or mutation
    outside a verified automatic action is a hard validation failure.
    """
    from engineer_runtime.cleaning_policy import is_identifier
    import pandas as pd

    errors = []
    same_schema = list(before.columns) == list(after.columns)
    same_rows = len(before) == len(after)
    if not same_rows:
        errors.append("Row count changed without an authorized row operation")
    if not same_schema:
        errors.append("Column names or order changed")
    if not before.index.equals(after.index):
        errors.append("Row order or index changed")

    failed = sum(x.get("status") == "failed" for x in execution_log)
    review = sum(x.get("status") == "review_required" for x in execution_log)
    applied = sum(x.get("status") == "applied" for x in execution_log)
    if failed:
        errors.append(f"{failed} cleaning steps failed; output cannot be published")
    if any(x.get("status") not in {"applied", "review_required"} for x in execution_log):
        errors.append("Unknown or skipped steps were not successfully authorized")

    approved_columns = {
        x.get("column")
        for x in execution_log
        if x.get("status") == "applied" and x.get("action") == "cast_type"
    }
    if any(x.get("status") == "applied" and x.get("action") != "cast_type" for x in execution_log):
        errors.append("An unapproved mutation type was executed")
    # Trust no execution log alone: verify that even an apparently authorized
    # cast kept the exact numeric meaning of every source value. This is a
    # second safety gate independent of the execution function.
    from decimal import Decimal, InvalidOperation
    for item in execution_log:
        if item.get("status") != "applied":
            continue
        column = item.get("column")
        if column not in before.columns or column not in after.columns:
            errors.append("Applied operation references a missing column")
            continue
        if not pd.api.types.is_numeric_dtype(after[column]):
            errors.append(f"Applied numeric cast did not produce numeric data: {column}")
            continue
        if not before[column].isna().equals(after[column].isna()):
            errors.append(f"Applied numeric cast changed the missing-value mask: {column}")
            continue
        if item.get("cells_converted") != int(before[column].notna().sum()):
            errors.append(f"Applied numeric cast reported an incorrect conversion count: {column}")
        for original, converted in zip(before[column], after[column]):
            if pd.isna(original):
                continue
            try:
                if not isinstance(original, str):
                    raise InvalidOperation()
                source_decimal = Decimal(original)
                if pd.api.types.is_float_dtype(after[column]):
                    actual_decimal = Decimal.from_float(float(converted))
                elif pd.api.types.is_integer_dtype(after[column]):
                    actual_decimal = Decimal(int(converted))
                else:
                    raise InvalidOperation()
                if source_decimal != actual_decimal:
                    errors.append(f"Numeric conversion lost precision or changed values: {column}")
                    break
            except (InvalidOperation, TypeError, ValueError, OverflowError):
                errors.append(f"Unverifiable numeric conversion: {column}")
                break
    protected_columns = []
    changed_columns = []
    if same_schema and same_rows and before.index.equals(after.index):
        for column in before.columns:
            original, result = before[column], after[column]
            if is_identifier(column, original):
                protected_columns.append(str(column))
                if not original.equals(result):
                    errors.append(f"Protected column changed: {column}")
            # No missing value may be introduced by a safe cast.
            introduced_null = int((original.notna() & result.isna()).sum())
            if introduced_null:
                errors.append(f"New missing values in {column}: {introduced_null}")
            if not original.equals(result):
                changed_columns.append(str(column))
                if column not in approved_columns:
                    errors.append(f"Column changed without an approved safe cast: {column}")

    return {
        "passed": not errors,
        "errors": errors,
        "rows_before": int(len(before)),
        "rows_after": int(len(after)),
        "columns_preserved": same_schema,
        "protected_columns": protected_columns,
        "changed_columns": changed_columns,
        "failed_steps": failed,
        "review_required_steps": review,
        "applied_steps": applied,
    }

def audit_record(steps, execution_log, validation):
    """Record operation metadata without storing row-level personal information."""
    import uuid
    return {
        'run_id': str(uuid.uuid4()),
        'steps': [{'fingerprint': fingerprint(s), 'action': s.get('action'),
                   'column': s.get('column')} for s in steps],
        'execution': execution_log,
        'validation': validation,
    }


def preview_plan(frame, steps):
    """Provide non-destructive preview metadata and risk classification."""
    return {
        'row_count': int(len(frame)),
        'column_count': int(len(frame.columns)),
        'reviews': review_plan(frame, steps),
        'source_unchanged': True,
    }
