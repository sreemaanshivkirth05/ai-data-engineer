"""Session-bound, review-only whitespace cleaning with durable audit metadata.

Security scope: this is an *anonymous browser session* approval, NOT an
authenticated enterprise approver. Review only ASCII outer spaces, never
protected/sensitive fields; no imputation, date guessing, clipping or deletion.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timezone, timedelta
import logging
from decimal import Decimal, localcontext
from engineer_runtime.business_contracts import _decimal
from engineer_runtime.date_contracts import DATE_FORMATS
from engineer_runtime.output_safety import is_formula_risk
from engineer_runtime.sensitive_data import has_sensitive_text
from engineer_runtime.studio_access import approval_permitted, actor_label

logger = logging.getLogger(__name__)

import pandas as pd

from engineer_runtime.cleaning_policy import is_identifier, column_tokens
from engineer_runtime.column_semantics import classify_column
from engineer_runtime.cleaning_pipeline import source_sha256, verify_serialized_output
from data_access.loaders import load_dataset, save_dataframe

POLICY_VERSION = "review-rules-v2"
MAX_APPROVED_CHANGES = 10000
SENSITIVE_TOKENS = {"password", "secret", "token", "credential", "api", "auth", "private", "key"}
EMAIL_PATTERN = re.compile(r"(?i)[a-z0-9_.+-]+@[a-z0-9-]+\.[a-z]{2,}")
PHONE_PATTERN = re.compile(r"(?:\+?\d[\s().-]*){10,14}")
SSN_PATTERN = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
CARD_PATTERN = re.compile(r"(?<!\d)\d{13,19}(?!\d)")
FORMULA_PREFIXES = ("=", "+", "-", "@")
ALLOWED_STEP = "trim_whitespace"
# Removing duplicate rows is the one reviewable action that deletes rows
# rather than editing cells, so it takes a separate path through approval.
DEDUPE_STEP = "drop_duplicate_rows"
ROW_ACTIONS = {DEDUPE_STEP}
REVIEW_ACTIONS = {ALLOWED_STEP, DEDUPE_STEP, "map_declared_category", "normalize_declared_date", "cast_fixed_decimal", "replace_declared_placeholder"}

# A run that would delete more rows than this is not a cleaning run; it is a
# different dataset, and it should be looked at rather than approved.
MAX_REMOVED_ROWS = 100000


class RuleDeclined(ValueError):
    """A reviewable rule is unavailable. Carries a grounded candidate count.

    Subclasses ValueError so existing fail-closed handlers keep working; the
    extra fields let the interface explain the refusal instead of hiding it.
    """

    def __init__(self, message, candidates=None):
        super().__init__(message)
        self.candidates = candidates


def review_enabled():
    return approval_permitted()


def review_ttl_seconds():
    return max(60, min(86400, int(os.getenv("CLEANER_REVIEW_TTL_SECONDS", "3600"))))


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def storage_root():
    return os.path.abspath(os.getenv("PRIVATE_CLEANING_REVIEW_DIR", "private/cleaning_reviews"))


def _review_id(value):
    return str(uuid.UUID(str(value)))


def manifest_path(run_id):
    return os.path.join(storage_root(), _review_id(run_id) + ".json")


def _session_digest(session_id):
    return hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()


def _canonical_step(step):
    return {
        "action": step["action"],
        "column": step["column"],
        "parameters": step.get("parameters") or {},
    }


def bound_fingerprint(step, run_id, source_sha256_value, session_id):
    """A rule is identified by exact parameters AND its run, file and policy."""
    payload = {
        "run_id": _review_id(run_id),
        "source_sha256": source_sha256_value,
        "session_digest": _session_digest(session_id),
        "policy": POLICY_VERSION,
        "step": _canonical_step(step),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _sensitive_series(column, series):
    if is_identifier(column) or set(column_tokens(column)) & SENSITIVE_TOKENS:
        return True
    classification = classify_column(column, series)
    if classification["protected"] or classification["possible_pii"]:
        return True
    values = series.dropna()
    if values.empty:
        return False
    # Even a single email/phone-like value is enough to block *reviewed* edits.
    return any(
        bool(EMAIL_PATTERN.search(v) or PHONE_PATTERN.search(v) or SSN_PATTERN.search(v) or CARD_PATTERN.search(v))
        for v in values if isinstance(v, str)
    )


def _trim_pairs(frame, column):
    """Derive exact non-destructive candidates without changing any source."""
    if column not in frame.columns or list(frame.columns).count(column) != 1:
        raise ValueError("Review column is unavailable or ambiguous")
    series = frame[column]
    if not (pd.api.types.is_string_dtype(series) or series.dtype == object):
        raise ValueError("Whitespace review requires a text column")
    if _sensitive_series(column, series):
        raise RuleDeclined(
            "Values look like identifiers or contact details, so reviewed edits are blocked here.",
            candidates=_outer_space_count(series),
        )
    edits = []
    for position, original in enumerate(series):
        if pd.isna(original):
            continue
        if not isinstance(original, str):
            raise RuleDeclined(
                "The column mixes text with other types, which needs an explicit contract.",
                candidates=_outer_space_count(series),
            )
        # All-whitespace text (including spaces around tabs/newlines) is an
        # ambiguous placeholder, not a safe formatting correction.
        if original.strip() == "":
            continue
        new = original.strip(" ")
        if new == original or new.strip() == "":
            continue   # Empty/whitespace-only values need a distinct rule.
        if new.startswith(FORMULA_PREFIXES):
            raise RuleDeclined(
                "Trimming would expose text that spreadsheets run as a formula.",
                candidates=_outer_space_count(series),
            )
        edits.append((position, original, new))
        if len(edits) > MAX_APPROVED_CHANGES:
            raise RuleDeclined(
                f"More than {MAX_APPROVED_CHANGES:,} cells qualify, which is above the "
                "per-rule approval limit. Split the file or declare a contract for this column.",
                candidates=_outer_space_count(series),
            )
    return edits


def _outer_space_count(series):
    """Count cells with ASCII outer spaces. Read-only; reports no values."""
    total = 0
    for value in series:
        if isinstance(value, str) and value.strip() != "" and value.strip(" ") != value:
            total += 1
    return total


def _decline(action, column, reason, candidates):
    return {"action": action, "column": str(column), "reason": str(reason),
            "candidate_cells": candidates}


def survey_whitespace_rules(frame, max_columns=8):
    """Return offered whitespace rules AND the ones deliberately withheld.

    A refusal that the interface cannot show reads to the user as "this data is
    clean", which is the opposite of what happened. Declines are reported with
    a grounded count so held-back work stays visible.
    """
    rules, declined = [], []
    for column in frame.columns:
        if is_identifier(column):
            continue
        try:
            edits = _trim_pairs(frame, column)
        except RuleDeclined as refusal:
            if refusal.candidates:
                declined.append(_decline(ALLOWED_STEP, column, refusal, refusal.candidates))
            continue
        except (ValueError, TypeError):
            continue  # Not a reviewable text column at all.
        if not edits:
            continue
        if len(rules) >= max_columns:
            declined.append(_decline(
                ALLOWED_STEP, column,
                f"Only the first {max_columns} columns are offered per run; rerun after approving these.",
                len(edits)))
            continue
        rules.append({
            "action": ALLOWED_STEP,
            "column": str(column),
            "parameters": {"mode": "outer_spaces", "policy_version": POLICY_VERSION},
            "reason": f"{len(edits)} text cells have outer spaces; explicit review required",
        })
    return {"rules": rules, "declined": declined}


def duplicate_positions(frame):
    """Positions of rows that exactly repeat an earlier row.

    First occurrence is kept, later copies are the candidates. That choice is
    stable and predictable, and it is the one people mean by "remove the
    duplicates" — the row stays where it first appeared.

    Comparison is on the rendered value of every column, so two rows that
    differ only by how a number happens to be stored are still duplicates,
    and two that differ in any visible way are not.
    """
    if frame is None or frame.empty or not len(frame.columns):
        return []
    rendered = frame.astype(object).map(_display_value)
    marked = rendered.duplicated(keep="first")
    return [position for position, flag in enumerate(marked.tolist()) if flag]


def survey_duplicate_rows(frame):
    """Offer a duplicate-removal rule, or say why there is none.

    Like the whitespace survey: a refusal the interface cannot show reads as
    "this data is clean", so a withheld rule is reported with its count.
    """
    rules, declined = [], []
    try:
        positions = duplicate_positions(frame)
    except (ValueError, TypeError, MemoryError):
        return {"rules": [], "declined": []}

    if not positions:
        return {"rules": [], "declined": []}

    if len(positions) > MAX_REMOVED_ROWS:
        declined.append(_decline(
            DEDUPE_STEP, None,
            f"{len(positions):,} rows repeat earlier rows, which is more than this "
            "will remove in one run. A file that is mostly duplicates is worth "
            "looking at rather than approving.",
            len(positions)))
        return {"rules": [], "declined": declined}

    rules.append({
        "action": DEDUPE_STEP,
        "column": None,
        "parameters": {"keep": "first", "policy_version": POLICY_VERSION},
        "reason": f"{len(positions)} rows exactly repeat an earlier row; explicit review required",
    })
    return {"rules": rules, "declined": declined}


def _validate_row_drop(original, modified, positions):
    """Check that exactly the intended rows went, and nothing else moved.

    Three things have to hold, and all three are checked against the frames
    themselves rather than trusted from the plan: the schema is unchanged,
    every surviving row is identical to the row it came from, and every row
    removed was genuinely an exact copy of a row that survived. The last one
    is what stops a bug here deleting the only copy of something.
    """
    if list(original.columns) != list(modified.columns):
        raise ValueError("Reviewed operation changed the schema")
    if len(modified) != len(original) - len(positions):
        raise ValueError("Reviewed operation removed a different number of rows")

    dropped = set(positions)
    kept = [position for position in range(len(original)) if position not in dropped]
    if len(kept) != len(modified):
        raise ValueError("Reviewed operation kept a different set of rows")

    rendered = original.astype(object).map(_display_value)
    survivors = set()
    for position in kept:
        survivors.add(tuple(rendered.iloc[position]))

    # Every surviving row must be exactly the row it was, in order.
    original_rows = rendered.iloc
    modified_rendered = modified.astype(object).map(_display_value)
    for offset, position in enumerate(kept):
        if tuple(original_rows[position]) != tuple(modified_rendered.iloc[offset]):
            raise ValueError("Reviewed operation altered a row it kept")

    # And nothing was removed that did not still exist.
    for position in positions:
        if tuple(original_rows[position]) not in survivors:
            raise ValueError("Reviewed operation would remove the only copy of a row")


def propose_whitespace_rules(frame, max_columns=8):
    """Generate review-only deterministic suggestions; never execute them."""
    return survey_whitespace_rules(frame, max_columns)["rules"]


def _rule_pairs(frame, step):
    action, column, params = step["action"], step["column"], step["parameters"]
    if action == ALLOWED_STEP:
        if params != {"mode": "outer_spaces", "policy_version": POLICY_VERSION}:
            raise ValueError("Invalid whitespace rule")
        return _trim_pairs(frame, column)
    if column not in frame.columns or list(frame.columns).count(column) != 1:
        raise ValueError("Review column unavailable")
    series = frame[column]
    if _sensitive_series(column, series):
        raise ValueError("Protected or sensitive column cannot be corrected")
    if params.get("policy_version") != POLICY_VERSION:
        raise ValueError("Review policy changed")
    if action == "map_declared_category":
        mapping = params.get("mapping")
        if (set(params) != {"policy_version", "mapping"} or not isinstance(mapping, dict)
                or not 1 <= len(mapping) <= 100
                or any(not isinstance(k, str) or not isinstance(v, str)
                       or len(k) > 256 or len(v) > 256 or not v.strip()
                       or k == v or k in mapping.values()
                       or has_sensitive_text(k) or has_sensitive_text(v)
                       or is_formula_risk(k) or is_formula_risk(v) for k, v in mapping.items())):
            raise ValueError("Invalid or unsafe category mapping")
    elif action == "normalize_declared_date":
        if set(params) != {"policy_version", "format"} or params.get("format") not in DATE_FORMATS:
            raise ValueError("Invalid declared date format")
    elif action == "replace_declared_placeholder":
        tokens = params.get("tokens")
        if (set(params) != {"policy_version", "tokens"} or not isinstance(tokens, list)
                or not 1 <= len(tokens) <= 100
                or any(not isinstance(t, str) or len(t) > 256 or has_sensitive_text(t) for t in tokens)):
            raise ValueError("Invalid placeholder rule")
    elif action == "cast_fixed_decimal":
        precision, scale = params.get("precision"), params.get("scale")
        if (set(params) != {"policy_version", "precision", "scale"}
                or type(precision) is not int or type(scale) is not int
                or not 1 <= precision <= 38 or not 0 <= scale <= precision):
            raise ValueError("Invalid fixed-decimal rule")
    else:
        raise ValueError("Rule is not implemented")
    edits = []
    for pos, value in enumerate(series):
        if pd.isna(value):
            continue
        if action == "cast_fixed_decimal":
            exact = _decimal(value)
            if exact is None:
                raise ValueError("Decimal conversion requires exact, finite numeric evidence")
            fractional = max(0, -exact.as_tuple().exponent)
            integral = max(0, exact.adjusted() + 1) if exact else 0
            if fractional > scale or integral > precision - scale:
                raise ValueError("Decimal value would need rounding or exceed declared precision")
            with localcontext() as context:
                context.prec = 80
                new = exact.quantize(Decimal(1).scaleb(-scale))
            if new != exact:
                raise ValueError("Decimal conversion would change numeric meaning")
        elif not isinstance(value, str):
            raise ValueError("Correction requires original text values")
        elif action == "map_declared_category":
            new = mapping.get(value, value)
        elif action == "replace_declared_placeholder":
            new = None if value in tokens else value
        else:
            try:
                pattern = DATE_FORMATS[params["format"]]
                parsed = datetime.strptime(value, pattern)
                new = parsed.date().isoformat() if parsed.strftime(pattern) == value else value
            except (ValueError, OverflowError):
                new = value  # Never infer or repair an invalid date.
        if new != value or (action == "cast_fixed_decimal" and not isinstance(value, Decimal)):
            edits.append((pos, value, new))
            if len(edits) > MAX_APPROVED_CHANGES:
                raise ValueError("Review exceeds the per-step change limit")
    return edits


def _declared_corrections(config, date_contracts):
    """Every (action, column, parameters) the configuration declares.

    Walks the config's own keys and each entry under "declarations", so a run
    can carry a declaration for every column that needs one rather than for
    one column per kind.
    """
    configs = [config]
    extra = config.get("declarations")
    if isinstance(extra, list):
        configs += [item for item in extra if isinstance(item, dict)]

    for item in configs:
        if item.get("category_column"):
            yield ("map_declared_category", item["category_column"],
                   {"mapping": json.loads(item.get("category_mappings") or "{}")})
        if item.get("decimal_column"):
            yield ("cast_fixed_decimal", item["decimal_column"],
                   {"precision": int(item.get("decimal_precision") or 0),
                    "scale": int(item.get("decimal_scale") or 0)})
        if item.get("missing_column"):
            yield ("replace_declared_placeholder", item["missing_column"],
                   {"tokens": json.loads(item.get("missing_placeholders") or "[]")})

    for evaluated in date_contracts:
        yield ("normalize_declared_date", evaluated["column"],
               {"format": evaluated["format"]})


def survey_contract_corrections(frame, config, date_contracts, results):
    """Declared corrections that are offered, plus the ones withheld and why.

    `date_contracts` may be one evaluated contract or a list of them.
    """
    if not config or not config.get("enable_reviewed_corrections") or not review_enabled():
        return {"suggestions": [], "declined": []}
    if isinstance(date_contracts, dict):
        date_contracts = [date_contracts]
    date_contracts = [item for item in (date_contracts or []) if item]

    counts = {}
    declined = []
    for result in results + date_contracts:
        for column in result.get("columns", [result["column"]]):
            counts[column] = counts.get(column, 0) + 1
    suggestions = []
    seen = set()
    for action, column, params in _declared_corrections(config, date_contracts):
        if (action, column) in seen:
            continue
        seen.add((action, column))
        # Multiple declared contracts on one field need a joint output policy.
        if not column or counts.get(column) != 1:
            continue
        if action == "cast_fixed_decimal" and not any(r["rule_id"] == "decimal-v1" and r["status"] == "valid" for r in results):
            continue
        step = {"action": action, "column": column,
                "parameters": {"policy_version": POLICY_VERSION, **params},
                "reason": "Explicitly configured correction; approval required"}
        try:
            if _rule_pairs(frame, step):
                suggestions.append(step)
        except RuleDeclined as refusal:
            declined.append(_decline(action, column, refusal, refusal.candidates))
        except (ValueError, TypeError) as refusal:
            # A declared rule that cannot run is the user's own configuration
            # coming back as a finding, so it must reach the interface.
            declined.append(_decline(action, column, refusal, None))
    return {"suggestions": suggestions, "declined": declined}


def propose_contract_corrections(frame, config, date_contract, results):
    """Only user-declared, explicitly enabled rules; never AI-provided mappings."""
    return survey_contract_corrections(frame, config, date_contract, results)["suggestions"]


def _display_value(value):
    if value is None or pd.isna(value):
        return "null"
    if isinstance(value, Decimal):
        return str(value) + " (fixed decimal)"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=True)
    return str(value)


def _preview(frame, step, limit=5):
    if step["action"] in ROW_ACTIONS:
        positions = duplicate_positions(frame)
        rendered = frame.astype(object).map(_display_value)
        examples = []
        for position in positions[:limit]:
            row = rendered.iloc[position]
            # Enough of the row to recognise it, and the row it repeats, so a
            # removal can be judged rather than taken on trust.
            summary = ", ".join(f"{name}={value}" for name, value in
                                list(row.items())[:4])
            examples.append({"row": position + 1, "before": summary,
                             "after": "removed as a repeat of an earlier row"})
        return {"candidate_cells": len(positions), "examples": examples,
                "candidate_rows": len(positions)}

    edits = _rule_pairs(frame, step)
    return {
        "candidate_cells": len(edits),
        "examples": [
            {"row": pos + 1, "before": _display_value(old),
             "after": _display_value(new)}
            for pos, old, new in edits[:limit]
        ],
    }


def _db():
    os.makedirs(storage_root(), exist_ok=True)
    connection = sqlite3.connect(os.path.join(storage_root(), "audit.sqlite3"), timeout=15)
    connection.execute("PRAGMA busy_timeout=15000")
    connection.execute("CREATE TABLE IF NOT EXISTS review_state (run_id TEXT PRIMARY KEY, record_json TEXT NOT NULL)")
    connection.execute("CREATE TABLE IF NOT EXISTS rollback_actors (run_id TEXT PRIMARY KEY, actor TEXT NOT NULL)")
    connection.execute("""CREATE TABLE IF NOT EXISTS rollback_events (
        run_id TEXT PRIMARY KEY, occurred_at TEXT NOT NULL, session_digest TEXT NOT NULL,
        before_hash TEXT NOT NULL, restored_hash TEXT NOT NULL, reverted_cells INTEGER NOT NULL,
        reverted_steps INTEGER NOT NULL)""")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS runs (
          run_id TEXT PRIMARY KEY, session_digest TEXT NOT NULL,
          source_hash TEXT NOT NULL, initial_output_hash TEXT NOT NULL,
          policy_version TEXT NOT NULL, created_at TEXT NOT NULL,
          proposed_steps INTEGER NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS approval_events (
          event_id INTEGER PRIMARY KEY AUTOINCREMENT,
          run_id TEXT NOT NULL, occurred_at TEXT NOT NULL,
          actor_kind TEXT NOT NULL, session_digest TEXT NOT NULL,
          rule_fingerprint TEXT NOT NULL, source_hash TEXT NOT NULL,
          before_output_hash TEXT NOT NULL, after_output_hash TEXT NOT NULL,
          changed_cells INTEGER NOT NULL, change_log_path TEXT NOT NULL,
          policy_version TEXT NOT NULL,
          UNIQUE(run_id, rule_fingerprint)
        )
    """)
    return connection


def _atomic_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pending = path + "." + uuid.uuid4().hex + ".tmp"
    try:
        with open(pending, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=True, indent=2)
        os.replace(pending, path)
    finally:
        if os.path.exists(pending):
            os.remove(pending)


def register_review(run_id, session_id, source_path, output_path, steps, source_hash):
    """Store the server-created allowlist and a one-time secret hash."""
    run_id = _review_id(run_id)
    if source_sha256(source_path) != source_hash:
        raise ValueError("Source changed before registering review")
    output_hash = source_sha256(output_path)
    frame = load_dataset(output_path).dataframe
    allowed = []
    seen = set()
    for item in steps:
        if not review_enabled() or item.get("action") not in REVIEW_ACTIONS:
            continue
        step = _canonical_step(item)
        try:
            # A whole-row rule has no column, so it cannot be checked by
            # _rule_pairs — which was silently dropping it here, leaving the
            # rule offered by the planner and absent from the manifest.
            if step["action"] in ROW_ACTIONS:
                if not duplicate_positions(frame):
                    continue
            elif not _rule_pairs(frame, step):
                continue
        except (ValueError, TypeError):
            continue
        fp = bound_fingerprint(step, run_id, source_hash, session_id)
        if fp in seen:
            continue
        seen.add(fp)
        allowed.append({"step": step, "fingerprint": fp, "status": "pending"})
    token = secrets.token_urlsafe(32)
    record = {
        "run_id": run_id, "session_digest": _session_digest(session_id),
        "owner_actor": actor_label(),
        "source_path": source_path, "source_hash": source_hash,
        "output_path": output_path, "output_hash": output_hash,
        "initial_output_path": output_path, "initial_output_hash": output_hash,
        "rolled_back": False,
        "retention_files": {source_path: source_hash, output_path: output_hash},
        "policy_version": POLICY_VERSION, "created_at": utcnow(),
        "token_hash": hashlib.sha256(token.encode()).hexdigest(),
        "audit_salt": secrets.token_hex(32),
        "steps": allowed, "approved_cells": 0, "approved_steps": 0,
    }
    connection = _db()
    try:
        connection.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?)",
            (run_id, record["session_digest"], source_hash, output_hash,
             POLICY_VERSION, record["created_at"], len(allowed)),
        )
        connection.execute("INSERT INTO review_state VALUES (?, ?)", (run_id, json.dumps(record)))
        connection.commit()
        # JSON is a diagnostic mirror, never authority for approvals.
        _write_mirror(run_id, record)
    finally:
        connection.close()
    return {"token": token, "reviewable_steps": len(allowed)}


def _write_mirror(run_id, record):
    try:
        _atomic_json(manifest_path(run_id), record)
    except OSError:
        logger.warning("Review diagnostic mirror unavailable")


def _read_manifest(run_id, session_id, connection=None):
    owned = connection is None
    connection = connection or _db()
    try:
        row = connection.execute("SELECT record_json FROM review_state WHERE run_id = ?", (_review_id(run_id),)).fetchone()
    finally:
        if owned:
            connection.close()
    if not row:
        raise ValueError("Review run unavailable; rerun cleaning")
    record = json.loads(row[0])
    if record.get("retired"):
        raise ValueError("Review run retired by retention policy")
    if record.get("session_digest") != _session_digest(session_id):
        raise ValueError("Review belongs to a different browser session")
    if record.get("owner_actor", "anonymous_session") != actor_label():
        raise ValueError("Review belongs to a different account; rerun cleaning")
    if record.get("policy_version") != POLICY_VERSION:
        raise ValueError("Review policy version changed; rerun cleaning")
    return record


def _expired(record):
    deadline = datetime.fromisoformat(record["created_at"]) + timedelta(seconds=review_ttl_seconds())
    return datetime.now(timezone.utc) > deadline


def _require_active(record):
    """Gate for granting NEW consent: approvals must be fresh."""
    _require_restorable(record)
    if _expired(record):
        raise ValueError("Review expired; rerun cleaning")


def _require_restorable(record):
    """Gate for undoing consent already given.

    Restoring the original validated export is a return to a hash-verified
    file that is still on disk, so it stays available after the approval
    window closes. Letting the undo expire would make an approved change
    permanent while the data needed to reverse it sits unused.
    """
    if not review_enabled():
        raise ValueError("Approvals disabled without an authorized approver")

def review_page_data(run_id, session_id, token):
    """Calculate examples fresh in-memory; no source values stored in audit."""
    record = _read_manifest(run_id, session_id)
    _require_restorable(record)
    expired = _expired(record)
    if not token or not secrets.compare_digest(
        hashlib.sha256(token.encode()).hexdigest(), record["token_hash"]
    ):
        raise ValueError("Review session token is missing or stale")
    current = record["output_path"]
    if source_sha256(record["source_path"]) != record["source_hash"]:
        raise ValueError("Source changed since planning")
    if source_sha256(current) != record["output_hash"]:
        raise ValueError("Validated output changed since planning")
    frame = load_dataset(current).dataframe
    choices = []
    for item in [] if expired else record["steps"]:
        if item["status"] != "pending":
            continue
        try:
            preview = _preview(frame, item["step"])
        except (ValueError, TypeError):
            continue
        if preview["candidate_cells"]:
            choices.append({
                "column": item["step"]["column"],
                "action": item["step"]["action"],
                "fingerprint": item["fingerprint"],
                **preview,
            })
    return {
        "run_id": record["run_id"], "choices": choices,
        "expired": expired,
        "approved_steps": record["approved_steps"],
        "approved_cells": record["approved_cells"],
        "can_rollback": bool(record.get("initial_output_path") and record["approved_steps"] and not record.get("rolled_back")),
        "rolled_back": bool(record.get("rolled_back")),
        "actor": actor_label(),
        "policy_version": POLICY_VERSION,
        "expires_at": (datetime.fromisoformat(record["created_at"]) + timedelta(seconds=review_ttl_seconds())).isoformat(),
    }


def _same_value(old, current):
    if pd.isna(old) or pd.isna(current):
        return bool(pd.isna(old) and pd.isna(current))
    if isinstance(old, Decimal):
        return isinstance(current, Decimal) and old == current and old.as_tuple().exponent == current.as_tuple().exponent
    if isinstance(old, str):
        return isinstance(current, str) and old == current
    return bool(old == current)


def _validate_trim(original, modified, column, edits):
    if len(original) != len(modified) or list(original.columns) != list(modified.columns):
        raise ValueError("Reviewed operation unexpectedly changed rows or schema")
    if not original.index.equals(modified.index):
        raise ValueError("Reviewed operation changed row indexes")
    expected = {position: new for position, old, new in edits}
    for name in original.columns:
        if name == column:
            for pos, (old, current) in enumerate(zip(original[name], modified[name])):
                if not _same_value(expected.get(pos, old), current):
                    raise ValueError("Reviewed operation changed an unexpected cell or representation")
        elif not original[name].equals(modified[name]):
            raise ValueError("Reviewed operation changed a different column")


def _save_review_output(frame, path, decimal_types):
    if not decimal_types:
        return save_dataframe(frame, path)
    import pyarrow as pa
    import pyarrow.parquet as pq
    table = pa.Table.from_pandas(frame, preserve_index=False)
    for name, spec in decimal_types.items():
        dtype = pa.decimal128(spec["precision"], spec["scale"])
        index = table.schema.get_field_index(name)
        array = pa.array(frame[name], type=dtype, from_pandas=True)
        table = table.set_column(index, pa.field(name, dtype), array)
    pq.write_table(table, path)
    schema = pq.read_schema(path)
    for name, spec in decimal_types.items():
        if schema.field(name).type != pa.decimal128(spec["precision"], spec["scale"]):
            raise ValueError("Saved decimal storage type does not match the declared contract")
    return path


def approve_trim(run_id, session_id, token, fingerprint, current_dataset_path):
    """Apply one reviewed step once, with SQLite serialization and hash checks."""
    run_id = _review_id(run_id)
    connection = _db()
    pending_path = None
    new_path = None
    log_path = None
    try:
        connection.execute("BEGIN IMMEDIATE")
        record = _read_manifest(run_id, session_id, connection)
        _require_active(record)
        digest = hashlib.sha256((token or "").encode()).hexdigest()
        if not token or not secrets.compare_digest(digest, record["token_hash"]):
            raise ValueError("Review token expired or invalid")
        if current_dataset_path != record["output_path"]:
            raise ValueError("Dataset changed since review; rerun cleaning")
        item = next((i for i in record["steps"] if i["fingerprint"] == fingerprint), None)
        if item is None or item["status"] != "pending":
            raise ValueError("Unknown or previously approved rule")
        if record.get("rolled_back"):
            raise ValueError("Review closed by rollback; rerun cleaning")
        step = item["step"]
        if step["action"] not in REVIEW_ACTIONS:
            raise ValueError("Rule is not allowed by current policy")
        if fingerprint != bound_fingerprint(step, run_id, record["source_hash"], session_id):
            raise ValueError("Rule fingerprint mismatch")
        if source_sha256(record["source_path"]) != record["source_hash"]:
            raise ValueError("Source changed; approval blocked")
        if source_sha256(record["output_path"]) != record["output_hash"]:
            raise ValueError("Validated output changed; approval blocked")

        before = load_dataset(record["output_path"]).dataframe
        column = step["column"]
        removed_rows = []

        if step["action"] in ROW_ACTIONS:
            # Row removal, not a cell edit. The positions are recomputed from
            # the file as it stands now, never taken from the plan, so a rule
            # approved after something else changed cannot delete the wrong
            # rows.
            if step["parameters"] != {"keep": "first", "policy_version": POLICY_VERSION}:
                raise ValueError("Invalid duplicate-row rule")
            removed_rows = duplicate_positions(before)
            if not removed_rows:
                raise ValueError("No eligible changes remain for this rule")
            if len(removed_rows) > MAX_REMOVED_ROWS:
                raise ValueError("Too many rows would be removed for one approval")
            edits = []
            after = before.drop(index=[before.index[pos] for pos in removed_rows])
            _validate_row_drop(before, after, removed_rows)
        else:
            edits = _rule_pairs(before, step)
            if not edits:
                raise ValueError("No eligible changes remain for this rule")
            after = before.copy()
            if step["action"] == "cast_fixed_decimal":
                after[column] = after[column].astype(object)
            idx = [before.index[pos] for pos, _, _ in edits]
            after.loc[idx, column] = [new for _, _, new in edits]
            _validate_trim(before, after, column, edits)

        stem, extension = os.path.splitext(record["output_path"])
        decimal_types = dict(record.get("decimal_types") or {})
        if step["action"] == "cast_fixed_decimal":
            decimal_types[column] = {k: step["parameters"][k] for k in ("precision", "scale")}
        if decimal_types or step["action"] == "replace_declared_placeholder":
            extension = ".parquet"
        new_path = stem + "_review_" + uuid.uuid4().hex + extension
        pending_path = stem + "_pending_" + uuid.uuid4().hex + extension
        saved = _save_review_output(after, pending_path, decimal_types)
        if saved != pending_path:
            raise ValueError("Output format changed during review")
        verify_serialized_output(after, pending_path)
        if decimal_types:
            restored = load_dataset(pending_path).dataframe
            for decimal_column in decimal_types:
                if any(not _same_value(old, new) for old, new in zip(after[decimal_column], restored[decimal_column])):
                    raise ValueError("Fixed decimal failed exact typed round-trip")
        if source_sha256(record["source_path"]) != record["source_hash"]:
            raise ValueError("Source changed during review")
        if source_sha256(record["output_path"]) != record["output_hash"]:
            raise ValueError("Output changed during review")
        os.replace(pending_path, new_path)
        pending_path = None
        new_hash = source_sha256(new_path)

        # Audit includes per-cell indices and salted value digests, NEVER raw PII.
        log_dir = os.path.join(storage_root(), "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, run_id + "_" + uuid.uuid4().hex + ".jsonl")
        salt = record["audit_salt"]  # Private per-run salt enables authorized later verification.
        def value_digest(v):
            return hashlib.sha256((salt + "\x00" + type(v).__name__ + ":" + _display_value(v)).encode("utf-8")).hexdigest()

        with open(log_path, "x", encoding="utf-8") as handle:
            for pos, old, new in edits:
                handle.write(json.dumps({
                    "row": pos + 1, "column": column,
                    "before_digest": value_digest(old), "after_digest": value_digest(new),
                    "rule_fingerprint": fingerprint, "policy_version": POLICY_VERSION,
                }, ensure_ascii=True) + "\n")
            # A removed row is recorded by a digest of the whole row, so a
            # deletion can be verified later without the audit ever holding
            # the values that were deleted.
            for pos in removed_rows:
                row = before.iloc[pos]
                digest = hashlib.sha256(
                    (salt + "\x00" + "\x1f".join(_display_value(v) for v in row))
                    .encode("utf-8")).hexdigest()
                handle.write(json.dumps({
                    "row": pos + 1, "column": None, "operation": "row_removed",
                    "before_digest": digest, "after_digest": None,
                    "rule_fingerprint": fingerprint, "policy_version": POLICY_VERSION,
                }, ensure_ascii=True) + "\n")

        connection.execute("""
            INSERT INTO approval_events
            (run_id, occurred_at, actor_kind, session_digest, rule_fingerprint,
             source_hash, before_output_hash, after_output_hash, changed_cells,
             change_log_path, policy_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            run_id, utcnow(), actor_label(), record["session_digest"],
            fingerprint, record["source_hash"], record["output_hash"], new_hash,
            len(edits) + len(removed_rows), log_path, POLICY_VERSION,
        ))
        item["status"] = "applied"
        record["approved_steps"] += 1
        record["approved_cells"] += len(edits)
        # Counted apart from cells: rows removed and values rewritten are
        # different quantities, and adding them together would report a
        # number that means nothing.
        record["approved_rows_removed"] = record.get("approved_rows_removed", 0) + len(removed_rows)
        record["output_path"] = new_path
        record["output_hash"] = new_hash
        record["decimal_types"] = decimal_types
        if "retention_files" in record:
            record["retention_files"][new_path] = new_hash
        next_token = secrets.token_urlsafe(32)
        record["token_hash"] = hashlib.sha256(next_token.encode()).hexdigest()
        connection.execute("UPDATE review_state SET record_json = ? WHERE run_id = ?", (json.dumps(record), run_id))
        connection.commit()
        _write_mirror(run_id, record)
        return {
            "action": step["action"],
            "output_path": new_path,
            "output_format": extension.lstrip("."),
            "changed_cells": len(edits),
            "approved_steps": record["approved_steps"],
            "approved_cells": record["approved_cells"],
            "pending_reviewable": sum(item["status"] == "pending" for item in record["steps"]),
            "token": next_token,
        }
    except Exception:
        connection.rollback()
        # On failure, leave the previously validated dataset selected.
        if new_path and os.path.isfile(new_path):
            try:
                os.remove(new_path)
            except OSError:
                pass
        if log_path and os.path.isfile(log_path):
            try:
                os.remove(log_path)
            except OSError:
                pass
        raise
    finally:
        connection.close()
        if pending_path and os.path.isfile(pending_path):
            try:
                os.remove(pending_path)
            except OSError:
                pass


def rollback_review(run_id, session_id, token, current_dataset_path):
    """Restore the original validated export; retain all files and audit history.

    The review is closed after rollback so its previous approvals cannot replay.
    This reverts reviewed edits only, not original automatically verified casts.
    """
    connection = _db()
    try:
        connection.execute("BEGIN IMMEDIATE")
        record = _read_manifest(run_id, session_id, connection)
        _require_restorable(record)
        if not token or not secrets.compare_digest(hashlib.sha256(token.encode()).hexdigest(), record["token_hash"]):
            raise ValueError("Review token expired or invalid")
        if record.get("rolled_back") or not record.get("approved_steps") or not record.get("initial_output_path"):
            raise ValueError("No reviewed corrections available to restore")
        if current_dataset_path != record["output_path"]:
            raise ValueError("Dataset changed since review")
        original = record["initial_output_path"]
        if source_sha256(record["source_path"]) != record["source_hash"]:
            raise ValueError("Source changed; rollback blocked")
        if source_sha256(record["output_path"]) != record["output_hash"]:
            raise ValueError("Current output changed; rollback blocked")
        if source_sha256(original) != record["initial_output_hash"]:
            raise ValueError("Original validated output changed; rollback blocked")
        reverted_steps, reverted_cells = record["approved_steps"], record["approved_cells"]
        connection.execute("INSERT INTO rollback_events VALUES (?, ?, ?, ?, ?, ?, ?)",
            (record["run_id"], utcnow(), record["session_digest"], record["output_hash"],
             record["initial_output_hash"], reverted_cells, reverted_steps))
        connection.execute("INSERT INTO rollback_actors VALUES (?, ?)", (record["run_id"], actor_label()))
        record["output_path"] = original
        record["output_hash"] = record["initial_output_hash"]
        record["approved_steps"] = record["approved_cells"] = 0
        record["decimal_types"] = {}
        record["rolled_back"] = True
        for item in record["steps"]:
            item["status"] = "closed"
        next_token = secrets.token_urlsafe(32)
        record["token_hash"] = hashlib.sha256(next_token.encode()).hexdigest()
        connection.execute("UPDATE review_state SET record_json=? WHERE run_id=?",
                           (json.dumps(record), record["run_id"]))
        connection.commit()
        _write_mirror(record["run_id"], record)
        return {"output_path": original, "output_format": os.path.splitext(original)[1][1:],
                "reverted_steps": reverted_steps, "reverted_cells": reverted_cells,
                "token": next_token}
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def list_run_events(run_id, session_id):
    record = _read_manifest(run_id, session_id)
    connection = _db()
    try:
        rows = connection.execute(
            """SELECT occurred_at, actor_kind, changed_cells, rule_fingerprint,
                      policy_version FROM approval_events WHERE run_id = ?
               ORDER BY event_id ASC""", (_review_id(run_id),),
        ).fetchall()
        rollback = connection.execute("SELECT r.occurred_at, r.reverted_cells, COALESCE(a.actor, 'anonymous_session') FROM rollback_events r LEFT JOIN rollback_actors a ON r.run_id=a.run_id WHERE r.run_id=?", (_review_id(run_id),)).fetchone()
    finally:
        connection.close()
    events = [
        {"at": row[0], "actor": row[1], "changed_cells": row[2],
         "fingerprint": row[3][:16], "policy_version": row[4]}
        for row in rows
    ]
    if rollback:
        events.append({"at": rollback[0], "actor": rollback[2], "changed_cells": rollback[1], "fingerprint": "rollback", "policy_version": POLICY_VERSION})
    return events
