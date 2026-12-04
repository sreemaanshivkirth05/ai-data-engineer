"""Turn "fix the dates and trim the spaces, leave the IDs alone" into a plan.

Why this exists
---------------
The Studio used to ask for business contracts up front — decimal precision,
allowed categories, date formats — before it had shown the person anything
about their file. You had to know the answers before you could see the
questions.

This module inverts that. The engine reads the file and reports what it found.
The person says, in their own words, what they want done. This module maps
those words onto the finite set of actions the engine can already perform
safely, and every mapped action is shown for approval before anything runs.

The hard rule
-------------
Intent *selects from* findings. It never creates a transformation. The model,
where one is configured, chooses among the same closed vocabulary; it cannot
widen it. So nothing here can produce an edit the safety engine has not
already judged and explained, which is what keeps the existing guarantees
intact no matter what someone types.

Anything that could not be mapped is reported back as unmatched. Silently
ignoring a request is the one failure this module must not have: a person who
asked for something and was not refused will assume it happened.
"""
import re

# ----------------------------------------------------------------------
# What the engine can actually do
# ----------------------------------------------------------------------
# Keep this in step with the actions the cleaning pipeline implements. An
# entry here is a promise that the pipeline can carry it out and explain it.

TRIM = "trim_whitespace"
DEDUPE = "drop_duplicate_rows"
FILL = "fill_missing"
CATEGORY = "normalize_category"
CAST = "cast_numeric"
DATE = "standardize_date"

ACTIONS = (TRIM, DEDUPE, FILL, CATEGORY, CAST, DATE)

# Phrases people actually type. Matched as whole words against the lowercased
# request. Order does not matter; several actions can be requested at once.
VOCABULARY = {
    TRIM: ("trim", "whitespace", "white space", "spaces", "spacing", "padding",
           "padded", "leading space", "trailing space", "extra space", "strip"),
    DEDUPE: ("duplicate", "duplicates", "duplicated", "dedupe", "deduplicate",
             "repeated rows", "same row twice", "double entries"),
    FILL: ("missing", "blank", "blanks", "empty", "empties", "null", "nulls",
           "nan", "gaps", "fill in", "no value"),
    CATEGORY: ("category", "categories", "categorical", "inconsistent",
               "standardize text", "standardise text", "spelling", "casing",
               "upper case", "lower case", "same thing written"),
    CAST: ("number", "numbers", "numeric", "type", "types", "stored as text",
           "text instead of number", "convert to number", "data type"),
    DATE: ("date", "dates", "datetime", "timestamp", "timestamps", "format of the date",
           "date format"),
}

# "clean it up", with nothing more specific, means: offer everything you found.
EVERYTHING = ("everything", "all of it", "all the issues", "clean it up",
              "clean everything", "whatever you find", "whatever needs",
              "all problems", "fix it all", "do what you think", "you decide",
              "full clean", "the usual")

# The verbs that put something out of bounds. What follows is scanned rather
# than matched in one piece: "and" is ambiguous — in "keep order_id and
# customer_email as is" it continues a list of columns, and in "keep the ids
# and trim the spaces" it starts a new instruction. Only a scanner that checks
# whether each piece names a real column can tell those apart.
EXCLUSION_VERB = re.compile(
    r"(?:but\s+)?(?:please\s+)?"
    r"(?:leave|keep|don'?t touch|do not touch|dont touch|never touch|exclude|skip|ignore|"
    r"don'?t change|do not change|dont change|preserve|avoid)\s+",
    re.IGNORECASE,
)

# Words that may sit around a column name without being part of it.
EXCLUSION_FILLER = frozenset((
    "the", "my", "our", "all", "any", "alone", "as", "is", "as-is", "be",
    "untouched", "unchanged", "column", "columns", "field", "fields", "values",
    "exactly", "they", "them", "it", "are", "please",
))

# Words that name a kind of column rather than one column.
COLUMN_KINDS = {
    "id": ("identifier",), "ids": ("identifier",), "identifier": ("identifier",),
    "identifiers": ("identifier",), "key": ("identifier",), "keys": ("identifier",),
    "primary key": ("identifier",), "email": ("email",), "emails": ("email",),
    "date": ("datetime", "datetime_candidate"), "dates": ("datetime", "datetime_candidate"),
    "number": ("numeric",), "numbers": ("numeric",), "numeric": ("numeric",),
    "metric": ("numeric",), "metrics": ("numeric",), "amount": ("numeric",),
    "amounts": ("numeric",), "price": ("numeric",), "prices": ("numeric",),
    "category": ("categorical",), "categories": ("categorical",),
    "text": ("categorical",),
}

_WORD = re.compile(r"[a-z0-9_]+")
MAX_REQUEST_LENGTH = 2000


def _normalize(text):
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text).strip().lower()[:MAX_REQUEST_LENGTH]


def _mentions(haystack, phrase):
    """Whole-phrase match, so "identity" does not match "id"."""
    return re.search(r"(?<![a-z0-9_])" + re.escape(phrase) + r"(?![a-z0-9_])", haystack) is not None


# ----------------------------------------------------------------------
# Parsing
# ----------------------------------------------------------------------

def parse_request(text, columns=(), hints=None):
    """Read a plain-English request.

    `columns` are the dataset's real column names and `hints` maps each to its
    semantic role, so "leave the IDs alone" can be resolved to actual columns
    rather than guessed at.

    Returns a dict with:
      actions          the requested actions, as a set drawn from ACTIONS
      wants_everything True if the request was "clean it up" with no specifics
      excluded         column names the person put out of bounds
      unmatched        phrases that named nothing this engine can do
      empty            True if nothing at all was said
    """
    hints = hints or {}
    request = _normalize(text)
    if not request:
        return {"actions": set(), "wants_everything": False, "excluded": set(),
                "unmatched": [], "empty": True, "request": ""}

    excluded, exclusion_spans = _parse_exclusions(request, columns, hints)

    # Actions are read from the request with the exclusion clauses removed, so
    # "leave the dates alone" does not also register as "fix the dates".
    actionable = request
    for start, end in sorted(exclusion_spans, reverse=True):
        actionable = actionable[:start] + " " + actionable[end:]

    actions = {action for action, phrases in VOCABULARY.items()
               if any(_mentions(actionable, phrase) for phrase in phrases)}
    wants_everything = any(_mentions(actionable, phrase) for phrase in EVERYTHING)
    if wants_everything and re.search(r"\beverything\s+else\b", actionable):
        # "trim everything else" scopes a named action to the remaining
        # columns; it does not ask for every action the engine has.
        wants_everything = any(_mentions(actionable, phrase) for phrase in EVERYTHING
                               if phrase not in ("everything", "all of it"))

    return {
        "actions": actions,
        "wants_everything": wants_everything,
        "excluded": excluded,
        "unmatched": _unmatched_phrases(actionable, actions, wants_everything, columns),
        "empty": False,
        "request": request,
    }


def _resolve_target(piece, columns, hints, lowered):
    """Which real columns a phrase names, or an empty set if it names none."""
    piece = piece.strip(" ,")
    if not piece:
        return set()
    if piece in lowered:
        return {lowered[piece]}
    roles = COLUMN_KINDS.get(piece)
    if roles:
        return {str(column) for column in columns if hints.get(str(column)) in roles}
    # A bare word that is one word of a column's name: "leave zip alone".
    matched = set()
    for low, original in lowered.items():
        if piece in _WORD.findall(low):
            matched.add(original)
    return matched


def _parse_exclusions(request, columns, hints):
    """Find what the person put out of bounds, and where they said it.

    Scans forward from each exclusion verb, taking comma- and "and"-separated
    pieces for as long as they keep naming real columns. The first piece that
    names none ends the exclusion, so the rest of the sentence is still read
    as an instruction.
    """
    excluded = set()
    spans = []
    lowered = {str(column).lower(): str(column) for column in columns}

    position = 0
    while True:
        verb = EXCLUSION_VERB.search(request, position)
        if not verb:
            break
        cursor = verb.end()
        last_accepted = cursor
        found_any = False

        while cursor < len(request):
            boundary = re.compile(r"\s*(?:,|\band\b|\bor\b|\bnor\b|\bbut\b|[.;])\s*")
            separator = boundary.search(request, cursor)
            end = separator.start() if separator else len(request)
            piece = request[cursor:end].strip()

            words = [word for word in piece.split() if word not in EXCLUSION_FILLER]
            resolved = set()
            # Try the whole phrase, then its individual words, so both
            # "signup_date" and "the ids" resolve.
            for candidate in [" ".join(words)] + words:
                resolved = _resolve_target(candidate, columns, hints, lowered)
                if resolved:
                    break

            if not resolved:
                break
            excluded.update(resolved)
            found_any = True
            last_accepted = end
            if not separator or request[separator.start():separator.end()].strip() in (".", ";", "but"):
                break
            cursor = separator.end()

        spans.append((verb.start(), last_accepted) if found_any else verb.span())
        position = max(verb.end(), last_accepted)

    return excluded, spans


def _unmatched_phrases(request, actions, wants_everything, columns):
    """What the person asked for that this engine cannot do.

    Deliberately conservative: it only reports a sentence when that sentence
    contained no recognizable instruction at all. A false "I could not do
    this" is nearly as bad as silence, because it teaches people to ignore the
    warning.
    """
    if wants_everything:
        return []
    known = tuple(phrase for action in actions for phrase in VOCABULARY[action])
    column_words = {word for column in columns for word in _WORD.findall(str(column).lower())}
    unmatched = []
    for sentence in re.split(r"[.;\n]+|\band then\b", request):
        sentence = sentence.strip(" ,")
        if len(sentence) < 8:
            continue
        if any(_mentions(sentence, phrase) for phrase in known):
            continue
        if any(_mentions(sentence, phrase)
               for phrases in VOCABULARY.values() for phrase in phrases):
            continue
        if EXCLUSION_VERB.search(sentence):
            continue
        words = set(_WORD.findall(sentence))
        if words & column_words and len(words) <= 4:
            # Naming a column and nothing else is not an instruction we can
            # act on, but it is not a complaint either.
            continue
        unmatched.append(sentence)
    return unmatched[:6]


# ----------------------------------------------------------------------
# Findings, in plain language
# ----------------------------------------------------------------------
# Each entry: the action it belongs to, how to describe the finding, and what
# the engine proposes to do about it. Written for someone who did not build
# this and should not have to read the code to understand the offer.

def _plural(count, singular, plural=None):
    return f"{count:,} {singular if count == 1 else (plural or singular + 's')}"


FINDINGS = {
    "whitespace": {
        "action": TRIM,
        "finding": lambda c: f"{_plural(c, 'value')} have spaces at the start or end.",
        "proposal": lambda c: "Remove those spaces. The visible text does not change.",
        "why": "Values that look identical but differ by a space are counted as "
               "two different things by every tool downstream.",
        "reversible": True,
    },
    "missing_values": {
        "action": FILL,
        "finding": lambda c: f"{_plural(c, 'value is', 'values are')} empty.",
        "proposal": lambda c: "Nothing, until you say what an empty value means here.",
        "why": "An empty value can mean zero, not applicable, or not collected. "
               "Guessing wrong changes what the data says, so this needs your decision.",
        "reversible": True,
        "needs_decision": True,
    },
    "all_missing": {
        "action": FILL,
        "finding": lambda c: "Every value in this column is empty.",
        "proposal": lambda c: "Nothing. An empty column cannot be repaired from itself.",
        "why": "Worth checking whether this column should have been exported at all.",
        "reversible": True,
        "needs_decision": True,
    },
    "blank_string": {
        "action": FILL,
        "finding": lambda c: f"{_plural(c, 'value is', 'values are')} an empty piece of text "
                             "rather than a missing value.",
        "proposal": lambda c: "Nothing, until you say whether these count as missing.",
        "why": "An empty text value and a missing value are different things, and "
               "most tools count them differently.",
        "reversible": True,
        "needs_decision": True,
    },
    "duplicates": {
        "action": DEDUPE,
        "finding": lambda c: f"{_plural(c, 'row is', 'rows are')} an exact copy of another row.",
        "proposal": lambda c: "Keep the first of each and drop the later copies.",
        "why": "Exact duplicate rows usually come from a load that ran twice. "
               "Every total built on this data is inflated until they are removed.",
        "reversible": True,
    },
    "ambiguous_date": {
        "action": DATE,
        "finding": lambda c: f"{_plural(c, 'date')} could be read two ways — "
                             "03/04 is either 3 April or March 4th.",
        "proposal": lambda c: "Nothing, until you say which order the source uses.",
        "why": "Choosing wrong silently moves dates by months. This is the one "
               "thing the engine will never guess.",
        "reversible": True,
        "needs_decision": True,
        "decision": {"kind": "date_order",
                     "question": "Which order does this file use?",
                     "options": [{"value": "DMY", "label": "Day first (03/04 = 3 April)"},
                                 {"value": "MDY", "label": "Month first (03/04 = March 4th)"}]},
    },
    "unrecognized_date_format": {
        "action": DATE,
        "finding": lambda c: f"{_plural(c, 'value')} in this date column are not in a "
                             "shape the engine recognizes.",
        "proposal": lambda c: "Nothing. These are reported so you can look at them.",
        "why": "Forcing an unrecognized value into a date either fails or invents one.",
        "reversible": True,
        "needs_decision": True,
    },
    "invalid_email_format": {
        "action": CATEGORY,
        "finding": lambda c: f"{_plural(c, 'value does', 'values do')} not look like an "
                             "email address.",
        "proposal": lambda c: "Nothing. They are flagged, not altered.",
        "why": "An address cannot be repaired without knowing what it should have "
               "been, and a wrong correction is worse than a flagged one.",
        "reversible": True,
    },
    "numeric_identifier_suffix": {
        "action": None,  # Not fixable here; reported so it is not mistaken for clean.
        "finding": lambda c: f"{_plural(c, 'identifier')} end in '.0', which means they "
                             "passed through a number somewhere before this file.",
        "proposal": lambda c: "Nothing here. This has to be fixed where the file was exported.",
        "why": "The damage happened upstream. Trimming the '.0' here would hide it "
               "without recovering anything that was already lost.",
        "reversible": True,
    },
    "type_mismatch": {
        "action": CAST,
        "finding": lambda c: "Numbers in this column are stored as text.",
        "proposal": lambda c: "Convert to a number, but only if every value converts "
                              "exactly, with nothing rounded or dropped.",
        "why": "Text sorts as text: 100 comes before 20. Conversion only runs when "
               "it provably changes no value.",
        "reversible": True,
    },
    "invalid_category": {
        "action": CATEGORY,
        "finding": lambda c: f"{_plural(c, 'value')} are outside the list of expected "
                             "values for this column.",
        "proposal": lambda c: "Nothing, until you say what each should become.",
        "why": "Mapping one spelling onto another is a business decision, not a "
               "technical one.",
        "reversible": True,
        "needs_decision": True,
    },
}

# Columns with these roles are never edited, whatever anyone asks.
PROTECTED_ROLES = ("identifier", "id", "email")

PROTECTION_REASON = {
    "identifier": "Identifiers are kept exactly as they arrived. Editing one "
                  "breaks the link to every other system that uses it.",
    "id": "Identifiers are kept exactly as they arrived. Editing one breaks the "
          "link to every other system that uses it.",
    "email": "Email addresses are kept exactly as they arrived, because a "
             "corrected address silently sends mail to the wrong person.",
}


def describe_finding(issue_type, count, column=None):
    """One finding, in plain language. Returns None for an unknown type."""
    entry = FINDINGS.get(issue_type)
    if entry is None:
        return None
    return {
        "type": issue_type,
        "action": entry["action"],
        "finding": entry["finding"](count),
        "proposal": entry["proposal"](count),
        "why": entry["why"],
        "needs_decision": bool(entry.get("needs_decision")),
        "decision": entry.get("decision"),
        "reversible": entry.get("reversible", True),
        "count": int(count),
        "column": None if column is None else str(column),
    }


# ----------------------------------------------------------------------
# The plan
# ----------------------------------------------------------------------
# Four states, and the difference between them is the whole point of the
# screen the person is looking at:
#
#   ready      selected, will run when you approve
#   offered    found, but you did not ask for it — one click away
#   blocked    you asked, but the engine needs an answer from you first
#   protected  will not be changed, whoever asks

READY = "ready"
OFFERED = "offered"
BLOCKED = "blocked"
PROTECTED = "protected"
EXCLUDED = "excluded"
# You asked for it and the engine cannot do it. This is its own state because
# filing it under "found, but you did not ask for it" is a lie, and the person
# who asked would reasonably assume it had been handled.
UNSUPPORTED = "unsupported"


def _decision_id(column, issue_type):
    return f"{issue_type}:{column}"


def build_plan(diagnosis, intent, duplicate_rows=0, whitespace_counts=None):
    """Lay every finding against what the person asked for.

    `whitespace_counts` maps a column to how many of its values carry
    surrounding spaces, which the diagnosis does not report on its own.
    """
    whitespace_counts = whitespace_counts or {}
    decisions = []

    for column in diagnosis.get("columns", []):
        name = str(column.get("column", ""))
        role = column.get("semantic_hint")
        protected = bool(column.get("protected")) or role in PROTECTED_ROLES

        issues = list(column.get("issues", []))
        padded = int(whitespace_counts.get(name, 0) or 0)
        if padded:
            issues.append({"type": "whitespace", "count": padded})

        for issue in issues:
            described = describe_finding(issue.get("type"), issue.get("count", 0), name)
            if described is None:
                continue
            decisions.append(_classify(described, name, role, protected, intent))

    if duplicate_rows:
        described = describe_finding("duplicates", duplicate_rows, None)
        decisions.append(_classify(described, None, None, False, intent))

    # Blocked first — they are the only ones that need something from the
    # person — then what will run, then what is merely available.
    order = {UNSUPPORTED: 0, BLOCKED: 1, READY: 2, OFFERED: 3, PROTECTED: 4, EXCLUDED: 5}
    decisions.sort(key=lambda item: (order.get(item["state"], 9),
                                     -item["count"], item["column"] or ""))

    return {
        "decisions": decisions,
        "counts": {state: sum(1 for item in decisions if item["state"] == state)
                   for state in (READY, OFFERED, BLOCKED, PROTECTED, EXCLUDED, UNSUPPORTED)},
        "unmatched": list(intent.get("unmatched", [])),
        "request": intent.get("request", ""),
        "asked_for_nothing": bool(intent.get("empty")),
        "summary": _summarize(decisions, intent),
    }


def _classify(described, column, role, protected, intent):
    """Decide which of the four states a finding is in, and say why."""
    asked = (described["action"] is not None
             and (described["action"] in intent.get("actions", set())
                  or intent.get("wants_everything")))
    item = dict(described, id=_decision_id(column or "@rows", described["type"]),
                column=column, role=role, selected=False, protected=protected,
                asked=asked, reason=None)

    if protected:
        item.update(state=PROTECTED, selectable=False,
                    reason=PROTECTION_REASON.get(role,
                           "This column is kept exactly as it arrived."))
        return item

    if column and column in intent.get("excluded", set()):
        item.update(state=EXCLUDED, selectable=False,
                    reason="You asked for this column to be left alone.")
        return item

    if described["action"] is None:
        item.update(state=OFFERED, selectable=False,
                    reason="Reported so it is not mistaken for clean. "
                           "The engine cannot fix this one.")
        return item

    if described["needs_decision"]:
        item.update(state=BLOCKED if asked else OFFERED, selectable=True,
                    reason="Needs an answer from you before it can run."
                           if asked else "Available, but it needs a decision from you.")
        return item

    item.update(state=READY if asked else OFFERED, selectable=True, selected=asked,
                reason="You asked for this." if asked
                       else "Found, but you did not ask for it.")
    return item


def _summarize(decisions, intent):
    """One or two sentences a person can read instead of counting rows."""
    if not decisions:
        return "Nothing needs attention in this file."

    ready = [item for item in decisions if item["state"] == READY]
    blocked = [item for item in decisions if item["state"] == BLOCKED]
    offered = [item for item in decisions if item["state"] == OFFERED]
    protected = [item for item in decisions if item["state"] == PROTECTED]

    if intent.get("empty"):
        parts = [f"Found {_plural(len(decisions), 'thing')} worth looking at."]
        if protected:
            parts.append(f"{_plural(len(protected), 'column')} will not be "
                         "changed whatever you choose.")
        parts.append("Tell me what you want done, or pick from the list.")
        return " ".join(parts)

    parts = []
    if ready:
        parts.append(f"{_plural(len(ready), 'change')} ready to apply")
    if blocked:
        parts.append(f"{_plural(len(blocked), 'needs', 'need')} a decision from you first")
    if offered:
        parts.append(f"{_plural(len(offered), 'other thing')} found but not selected")
    if not parts:
        return "Nothing matched what you asked for. The list below shows what was found."
    sentence = parts[0]
    if len(parts) > 1:
        sentence += ", " + ", ".join(parts[1:-1] + [f"and {parts[-1]}"]) if len(parts) > 2 \
            else f", and {parts[1]}"
    return sentence[0].upper() + sentence[1:] + "."
