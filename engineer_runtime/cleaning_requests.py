"""The cleaning flow, as a person experiences it.

Upload a file, say what you want in your own words, look at what the engine
proposes to do, tick what you agree with, submit once. Undo if you change
your mind.

What changed, and why
---------------------
The Studio used to ask for business declarations — decimal precision, allowed
categories, date formats — on the upload form, before it had shown anybody
anything about their file. You had to know the answers before you could see
the questions, and the reason was an implementation detail: the engine's
approvable rules are all "declared" rules, so the declaration had to exist
before a rule could be built.

That reason is real, but the form was the wrong place for it. This module
asks for each declaration at the decision it belongs to, once the person can
see the column and the count it applies to. The engine underneath is
unchanged: the same policy gate, the same approval binding, the same audit
trail, the same rollback.

Nothing here executes anything. It assembles what to show and translates
answers into the contract the pipeline already accepts.
"""
import json

from engineer_runtime.cleaning_intent import (
    BLOCKED, OFFERED, READY, UNSUPPORTED, build_plan, parse_request,
)

# The engine takes a format *label* from a fixed list, not a strftime string,
# because it refuses to guess day-first versus month-first. These are the
# labels engineer_runtime.date_contracts.DATE_FORMATS accepts.
DATE_ORDER_FORMATS = {
    "DMY": "DD/MM/YYYY",
    "MDY": "MM/DD/YYYY",
    "ISO": "YYYY-MM-DD",
    "ISO_SLASH": "YYYY/MM/DD",
}

MAX_ANSWERS = 50
MAX_ANSWER_LENGTH = 2000


def _blank_contract():
    return {
        "decimal_column": "", "decimal_precision": "", "decimal_scale": "",
        "category_column": "", "category_allowed": "", "category_mappings": "",
        "missing_column": "", "missing_placeholders": "", "missing_required": "",
        "business_keys": "", "range_column": "", "range_min": "", "range_max": "",
        "allow_ai_planner": False, "enable_reviewed_corrections": "true",
    }


def parse_answers(raw):
    """Read the answers the person has given so far.

    Accepts the JSON the browser sends. Anything malformed is treated as no
    answer at all rather than raising, because a half-typed answer must not
    cost somebody their upload.
    """
    if not raw:
        return {}
    if isinstance(raw, dict):
        candidate = raw
    else:
        try:
            candidate = json.loads(str(raw)[:MAX_ANSWER_LENGTH * MAX_ANSWERS])
        except (ValueError, TypeError):
            return {}
    if not isinstance(candidate, dict):
        return {}
    answers = {}
    for key, value in list(candidate.items())[:MAX_ANSWERS]:
        if isinstance(key, str) and isinstance(value, dict):
            answers[key[:200]] = value
    return answers


def contract_from_answers(answers):
    """Translate decision answers into the contract the pipeline accepts.

    Every answered decision becomes a declaration. The first of each kind
    goes in the config's own keys, and the rest under "declarations", which
    is the shape the evaluator and the correction survey both walk.

    Previously only one declaration of each kind survived a run and the rest
    were deferred to a run nobody went back and did, which meant a file with
    two date columns could never be finished.

    Returns the contract, the first date column and format (kept for callers
    that take one), and the answers that could not be used at all.
    """
    contract = _blank_contract()
    declarations = []
    date_declarations = []
    date_column, date_format = "", ""
    unusable = []
    claimed_columns = set()
    claimed_kinds = set()

    for decision_id, answer in sorted(answers.items()):
        issue_type, _, column = str(decision_id).partition(":")
        if not column or column == "@rows":
            continue

        kind = _contract_kind(issue_type)
        if kind is None:
            continue

        if column in claimed_columns:
            # Two declarations on one column need a joint output policy that
            # does not exist, so say so rather than letting them fight.
            unusable.append({
                "id": decision_id, "column": column, "kind": kind,
                "reason": "Another declaration already applies to this column. "
                          "Only one kind of correction can be declared per column.",
            })
            continue

        entry = _declaration(kind, column, answer)
        if entry is None:
            continue

        if kind == "date":
            date_declarations.append(entry)
            if not date_column:
                date_column, date_format = entry["column"], entry["format"]
        elif kind in claimed_kinds:
            declarations.append(entry)
        else:
            contract.update(entry)
            claimed_kinds.add(kind)
        claimed_columns.add(column)

    if declarations:
        contract["declarations"] = declarations
    # The first is passed separately for callers that take a single column;
    # the rest ride along here.
    if len(date_declarations) > 1:
        contract["date_declarations"] = date_declarations[1:]

    return contract, date_column, date_format, unusable


def _declaration(kind, column, answer):
    """One declaration, or None when the answer does not carry enough."""
    if kind == "date":
        order = str(answer.get("date_order", "")).upper()
        chosen = DATE_ORDER_FORMATS.get(order) or str(answer.get("date_format", ""))[:64]
        return {"column": column, "format": chosen} if chosen else None

    if kind == "decimal":
        precision = str(answer.get("precision", "")).strip()
        scale = str(answer.get("scale", "")).strip()
        if not precision.isdigit() or not scale.isdigit():
            return None
        return {"decimal_column": column, "decimal_precision": precision,
                "decimal_scale": scale}

    if kind == "category":
        allowed = answer.get("allowed")
        if not isinstance(allowed, list) or not allowed:
            return None
        mappings = answer.get("mappings") or {}
        return {
            "category_column": column,
            "category_allowed": json.dumps([str(item)[:200] for item in allowed[:200]]),
            "category_mappings": json.dumps(
                {str(k)[:200]: str(v)[:200] for k, v in list(mappings.items())[:200]}),
        }

    if kind == "missing":
        placeholders = answer.get("placeholders")
        if not isinstance(placeholders, list) or not placeholders:
            return None
        return {"missing_column": column,
                "missing_placeholders": json.dumps(
                    [str(item)[:200] for item in placeholders[:50]]),
                "missing_required": "true" if answer.get("required") else ""}
    return None


def _contract_kind(issue_type):
    return {
        "ambiguous_date": "date",
        "unrecognized_date_format": "date",
        "type_mismatch": "decimal",
        "invalid_category": "category",
        "blank_string": "missing",
        "missing_values": "missing",
    }.get(issue_type)


# ----------------------------------------------------------------------
# The screen
# ----------------------------------------------------------------------
# Each decision the engine can actually carry out is matched to the
# approvable rule that would carry it out. A decision with no rule behind it
# is still shown, but it is shown as something the engine will not do rather
# than as an offer, because an offer that cannot be honoured is worse than
# no offer.

# Rules that act on whole rows rather than on a named column.
ROW_RULE_ACTIONS = {"drop_duplicate_rows"}

ACTION_FOR_ISSUE = {
    "whitespace": "trim_whitespace",
    "duplicates": "drop_duplicate_rows",
    "type_mismatch": "cast_fixed_decimal",
    "invalid_category": "map_declared_category",
    "ambiguous_date": "normalize_declared_date",
    "unrecognized_date_format": "normalize_declared_date",
    "blank_string": "replace_declared_placeholder",
    "missing_values": "replace_declared_placeholder",
}

# What each kind of decision needs before a rule can exist for it. Shown
# inline on the decision rather than asked for on the upload form.
ANSWER_FORMS = {
    "ambiguous_date": {
        "kind": "date_order",
        "question": "Which order does this file use?",
        "options": [{"value": "DMY", "label": "Day first — 03/04 is 3 April"},
                    {"value": "MDY", "label": "Month first — 03/04 is March 4th"}],
    },
    "unrecognized_date_format": {
        "kind": "date_order",
        "question": "Which order does this file use?",
        "options": [{"value": "DMY", "label": "Day first — 03/04 is 3 April"},
                    {"value": "MDY", "label": "Month first — 03/04 is March 4th"},
                    {"value": "ISO", "label": "Year first — 2026-04-03"}],
    },
    "type_mismatch": {
        "kind": "decimal",
        "question": "How many digits should these numbers keep?",
        "fields": [{"name": "precision", "label": "Total digits", "placeholder": "10"},
                   {"name": "scale", "label": "Digits after the point", "placeholder": "2"}],
    },
    "invalid_category": {
        "kind": "category",
        "question": "Which values are allowed, and what should the others become?",
        "fields": [{"name": "allowed", "label": "Allowed values, one per line"},
                   {"name": "mappings", "label": "Rewrite rules, one per line as wrong = right"}],
    },
    "blank_string": {
        "kind": "missing",
        "question": "Which values in this column mean 'missing'?",
        "fields": [{"name": "placeholders", "label": "Values that mean missing, one per line"}],
    },
    "missing_values": {
        "kind": "missing",
        "question": "Which values in this column mean 'missing'?",
        "fields": [{"name": "placeholders", "label": "Values that mean missing, one per line"}],
    },
}


def plan_payload(result, review, request_text, answers=None, deferred=None):
    """Assemble the one screen the person works from."""
    answers = answers or {}
    diagnosis = result.get("quality_diagnostics") or {}
    profile = result.get("dataset_profile") or {}
    columns = [str(item.get("column")) for item in diagnosis.get("columns", [])]
    hints = {str(item.get("column")): item.get("semantic_hint")
             for item in diagnosis.get("columns", [])}

    choices = list((review or {}).get("choices") or [])
    # The engine's own count of affected cells, per column and action.
    by_rule = {(choice.get("column"), choice.get("action")): choice for choice in choices}
    whitespace_counts = {choice["column"]: choice.get("candidate_cells", 0)
                         for choice in choices if choice.get("action") == "trim_whitespace"}

    intent = parse_request(request_text, columns=columns, hints=hints)
    plan = build_plan(diagnosis, intent,
                      duplicate_rows=int(profile.get("duplicate_rows") or 0),
                      whitespace_counts=whitespace_counts)

    matched = 0
    for decision in plan["decisions"]:
        decision["answer_form"] = None
        decision["fingerprint"] = None
        decision["examples"] = []
        decision["answered"] = decision["id"] in answers

        action = ACTION_FOR_ISSUE.get(decision["type"])
        rule = by_rule.get((decision["column"], action)) if action else None

        if decision["state"] == OFFERED and not decision["selectable"] and decision.get("asked"):
            # Reported-only findings (a damaged identifier, say) that the
            # person actually asked about.
            decision["state"] = UNSUPPORTED

        if rule:
            decision["fingerprint"] = rule.get("fingerprint")
            decision["examples"] = rule.get("examples", [])[:4]
            matched += 1
            if decision["state"] == BLOCKED:
                # The declaration has been given and the engine built a rule
                # from it: this is now something that can simply be approved.
                decision["state"] = READY
                decision["selected"] = True
                decision["reason"] = "You answered the question, so this can now run."
        elif decision["state"] in (READY, BLOCKED) and decision["selectable"]:
            form = ANSWER_FORMS.get(decision["type"])
            if form:
                decision["state"] = BLOCKED
                decision["selected"] = False
                decision["answer_form"] = form
                decision["reason"] = ("The engine needs this answer before it can "
                                      "build a rule it is able to check.")
            else:
                decision["state"] = UNSUPPORTED if decision.get("asked") else OFFERED
                decision["selected"] = False
                decision["selectable"] = False
                # The proposal described what you might reasonably expect. Since
                # it will not happen, say so here rather than leaving a sentence
                # on screen that reads like a plan.
                decision["proposal"] = "Nothing. This engine cannot do it."
                decision["reason"] = (
                    "You asked for this, and this engine has no verified way to "
                    "carry it out. It will not pretend otherwise."
                    if decision.get("asked") else
                    "Reported, but this engine has no verified way to carry it out.")

    plan["counts"] = {state: sum(1 for item in plan["decisions"] if item["state"] == state)
                      for state in set(item["state"] for item in plan["decisions"])}
    plan["approvable"] = matched
    plan["deferred_answers"] = list(deferred or [])  # answers that could not be used at all
    plan["withheld"] = list(result.get("declined_corrections") or [])
    plan["summary"] = _restate(plan)
    return plan


def _restate(plan):
    """Say where things stand now that rules have been matched up."""
    ready = plan["counts"].get(READY, 0)
    blocked = plan["counts"].get(BLOCKED, 0)
    offered = plan["counts"].get(OFFERED, 0)
    unsupported = plan["counts"].get(UNSUPPORTED, 0)

    if not plan["decisions"]:
        return "Nothing in this file needs attention."
    if plan.get("asked_for_nothing") and not ready:
        return ("Here is what the file looks like. Tell me what you want done, "
                "or tick anything below.")

    parts = []
    if ready:
        parts.append(f"{ready} change{'' if ready == 1 else 's'} ready to apply")
    if blocked:
        parts.append(f"{blocked} waiting on an answer from you")
    # Said in the summary, not only in the list below it. Something the person
    # asked for and is not getting should not need scrolling to discover.
    if unsupported:
        parts.append(f"{unsupported} this tool cannot do")
    if offered:
        parts.append(f"{offered} found but not selected")
    if not parts:
        return "Nothing matched what you asked for. The list below shows what was found."
    if len(parts) == 1:
        sentence = parts[0]
    else:
        sentence = ", ".join(parts[:-1]) + f", and {parts[-1]}"
    return sentence[0].upper() + sentence[1:] + "."


def resolve_from_review(review, approved_ids):
    """Map ticked decision ids onto the rules the server already registered.

    Approval does not need the plan rebuilt: the review manifest is the
    authority on which rules exist for this run, and approve_trim re-checks
    each fingerprint against it anyway. This only has to turn the ids the
    browser sent back into those rules, and refuse anything that does not
    correspond to one.
    """
    wanted = {str(item) for item in (approved_ids or [])}
    by_rule = {(choice.get("column"), choice.get("action")): choice
               for choice in (review or {}).get("choices") or []}

    approved, refused = [], []
    for decision_id in sorted(wanted):
        issue_type, _, column = str(decision_id).partition(":")
        action = ACTION_FOR_ISSUE.get(issue_type)
        # A whole-row rule has no column; the id spells that "@rows" so it
        # still reads as an identifier, and it resolves back to None here.
        if column == "@rows":
            column = None
        if not action or (column is None and action not in ROW_RULE_ACTIONS) or (
                column is not None and not column):
            refused.append({"id": decision_id,
                            "reason": "That is not something this run can approve."})
            continue
        rule = by_rule.get((column, action))
        if rule is None:
            refused.append({
                "id": decision_id, "column": column,
                "reason": "No approvable rule exists for this one. It may already "
                          "have been applied, or it still needs an answer.",
            })
            continue
        approved.append({"id": decision_id, "column": column, "action": action,
                         "fingerprint": rule.get("fingerprint"),
                         "cells": rule.get("candidate_cells", 0)})
    return approved, refused


def fingerprints_for(plan, approved_ids):
    """Map the ticked decisions onto rules, and say what was refused.

    The browser sends decision ids, never rules. The rule for an id is looked
    up in the plan the server just built from the file itself, so a tampered
    request cannot introduce a transformation the engine did not propose.
    """
    wanted = {str(item) for item in (approved_ids or [])}
    by_id = {decision["id"]: decision for decision in plan["decisions"]}

    approved, refused = [], []
    for decision_id in sorted(wanted):
        decision = by_id.get(decision_id)
        if decision is None:
            refused.append({"id": decision_id,
                            "reason": "That decision is not part of this plan."})
            continue
        if not decision.get("selectable"):
            refused.append({"id": decision_id, "column": decision.get("column"),
                            "reason": decision.get("reason")
                                      or "This decision cannot be approved."})
            continue
        if not decision.get("fingerprint"):
            refused.append({"id": decision_id, "column": decision.get("column"),
                            "reason": "This one still needs an answer before it can run."})
            continue
        approved.append({"id": decision_id, "column": decision.get("column"),
                         "fingerprint": decision["fingerprint"],
                         "proposal": decision.get("proposal")})
    return approved, refused
