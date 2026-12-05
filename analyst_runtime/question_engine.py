"""Answer questions about a dataset without inventing anything.

The problem this replaces
-------------------------
The older analysis path assembled its answers from sentence templates filled
in beside the computation rather than from it. The two drifted. Asked which
*region* had the highest average order total, it answered "closed is currently
the leading status" — the wrong column, stated with complete confidence. Asked
for a count of 1,240 rows it said "1.04K records" and referred to a trend chart
that was not on the page.

Fluent, confident and wrong is the worst thing a data tool can be, because
there is nothing in the output to warn you.

How this works instead
----------------------
Three steps, each doing only what it is good at.

1. Understand. The question becomes a QuerySpec: which column, which
   aggregation, grouped by what, over what period. A model does this when one
   is configured, because mapping language onto column names is exactly what
   models are good at. Every spec is then validated against the real columns
   and dtypes, so a model that invents a column gets its answer thrown away
   rather than passed on.

2. Compute. pandas executes the spec. This is the only thing in the module
   that produces a number.

3. Say it. The sentence is built *from the computed result* — the numbers in
   the prose are the same objects that came out of step 2. There is no path
   by which a number can appear in an answer without having been computed,
   which is the property the old pipeline lacked.

A chart is drawn only when the result has a shape worth looking at: several
groups to compare, or a series over time. One number does not need a picture.
"""
import re

import pandas as pd

MAX_GROUPS_CHARTED = 30
MAX_ROWS_RETURNED = 100
MAX_QUESTION_LENGTH = 500

AGGREGATIONS = {
    "sum": ("total", "sum of"),
    "mean": ("average", "average"),
    "median": ("median", "median"),
    "min": ("lowest", "minimum"),
    "max": ("highest", "maximum"),
    "count": ("count", "number of"),
    "nunique": ("distinct count", "number of distinct"),
}

OPERATIONS = ("count", "aggregate", "rank", "trend", "describe", "distribution")


class QuestionRefused(ValueError):
    """The question cannot be answered from this dataset, and here is why."""


# ----------------------------------------------------------------------
# The spec
# ----------------------------------------------------------------------

def _is_numeric(series):
    return pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series)


def _is_temporal(series):
    return pd.api.types.is_datetime64_any_dtype(series)


def describe_columns(frame):
    """What the planner is allowed to refer to."""
    columns = []
    for name in frame.columns:
        series = frame[name]
        kind = ("number" if _is_numeric(series)
                else "date" if _is_temporal(series)
                else "text")
        columns.append({
            "name": str(name),
            "kind": kind,
            "distinct": int(series.nunique(dropna=True)),
            "missing": int(series.isna().sum()),
        })
    return columns


def validate_spec(spec, frame):
    """Reject anything that does not correspond to this dataset.

    This is the gate that makes a model's answer safe to use: a hallucinated
    column name or an average over a text column is refused here rather than
    being computed into a confident, meaningless number.
    """
    if not isinstance(spec, dict):
        raise QuestionRefused("The question could not be turned into a query.")

    operation = str(spec.get("operation") or "describe").lower()
    if operation not in OPERATIONS:
        raise QuestionRefused(f"'{operation}' is not something this engine can do.")

    known = {str(name): name for name in frame.columns}
    lowered = {str(name).lower(): name for name in frame.columns}

    def resolve(value, role):
        if value in (None, "", "none"):
            return None
        text = str(value).strip()
        if text in known:
            return known[text]
        if text.lower() in lowered:
            return lowered[text.lower()]
        raise QuestionRefused(
            f"There is no column called '{text}' in this file, so the {role} "
            "could not be worked out. The columns are: "
            + ", ".join(list(known)[:20]) + ("…" if len(known) > 20 else "")
        )

    metric = resolve(spec.get("metric"), "metric")
    group_by = resolve(spec.get("group_by"), "grouping")
    time_column = resolve(spec.get("time_column"), "time column")

    aggregation = str(spec.get("aggregation") or "").lower() or None
    if aggregation and aggregation not in AGGREGATIONS:
        raise QuestionRefused(f"'{aggregation}' is not an aggregation this engine knows.")

    # An average of a text column is not a number anyone should be shown.
    if (metric is not None and aggregation in ("sum", "mean", "median")
            and not _is_numeric(frame[metric])):
        raise QuestionRefused(
            f"'{metric}' holds text, not numbers, so a {AGGREGATIONS[aggregation][0]} "
            "of it would not mean anything. Ask for a count instead, or name a "
            "numeric column."
        )

    if time_column is not None and not _is_temporal(frame[time_column]):
        # Not fatal: a date column stored as text is extremely common.
        parsed = pd.to_datetime(frame[time_column], errors="coerce")
        if parsed.notna().mean() < 0.8:
            raise QuestionRefused(
                f"'{time_column}' does not read as dates, so a trend over it "
                "cannot be worked out."
            )

    filters = []
    for item in (spec.get("filters") or [])[:5]:
        if not isinstance(item, dict):
            continue
        column = resolve(item.get("column"), "filter")
        if column is None:
            continue
        operator = str(item.get("op") or "==").strip()
        if operator not in ("==", "!=", ">", ">=", "<", "<="):
            raise QuestionRefused(f"'{operator}' is not a comparison this engine allows.")
        filters.append({"column": column, "op": operator, "value": item.get("value")})

    if operation in ("aggregate", "rank") and metric is None and aggregation != "count":
        operation = "count" if group_by is not None else "describe"

    return {
        "operation": operation,
        "metric": metric,
        "aggregation": aggregation or ("count" if operation == "count" else "sum"),
        "group_by": group_by,
        "time_column": time_column,
        "granularity": str(spec.get("granularity") or "month").lower(),
        "filters": filters,
        "limit": max(1, min(int(spec.get("limit") or 10), MAX_ROWS_RETURNED)),
        "sort": "asc" if str(spec.get("sort") or "desc").lower() == "asc" else "desc",
    }


# ----------------------------------------------------------------------
# Reading the question without a model
# ----------------------------------------------------------------------
# Used when no model is configured, and as the starting point the model
# refines. It is deliberately literal: it would rather produce a spec it is
# sure of than a clever guess.

AGGREGATION_WORDS = [
    (("average", "avg", "mean", "typical"), "mean"),
    (("median",), "median"),
    (("total", "sum", "combined", "altogether"), "sum"),
    (("maximum", "highest", "largest", "biggest", "most", "top", "best"), "max"),
    (("minimum", "lowest", "smallest", "least", "worst", "bottom"), "min"),
    (("distinct", "unique", "different"), "nunique"),
    (("how many", "count", "number of"), "count"),
]


def _tokens(text):
    """Words, with underscores treated as spaces.

    A column named order_total has to match a question that says "order
    total". Keeping the underscore made the column a single token that no
    naturally written question could ever match, so every metric came back
    unidentified and questions quietly degraded into row counts.
    """
    return re.findall(r"[a-z0-9]+", str(text).lower())


def _match_column(phrase, frame, kinds=None):
    """Find the column a phrase names, preferring an exact word match."""
    words = set(_tokens(phrase))
    best, best_score = None, 0
    for name in frame.columns:
        if kinds:
            series = frame[name]
            kind = "number" if _is_numeric(series) else "date" if _is_temporal(series) else "text"
            if kind not in kinds:
                continue
        name_words = set(_tokens(name))
        if not name_words:
            continue
        overlap = len(words & name_words)
        if overlap:
            # Prefer a column whose name is more completely mentioned.
            score = overlap * 10 - len(name_words - words)
            if score > best_score:
                best, best_score = name, score
    return best


def plan_without_model(question, frame):
    """A literal reading of the question."""
    text = str(question or "").strip().lower()[:MAX_QUESTION_LENGTH]
    if not text:
        raise QuestionRefused("Ask a question about the file.")

    aggregation = None
    for words, name in AGGREGATION_WORDS:
        if any(word in text for word in words):
            aggregation = name
            break

    group_by = None
    consumed = ""
    # "by region", "per region", "for each region", "across regions"
    grouping = re.search(r"\b(?:by|per|for each|across|grouped by)\s+([a-z0-9_ ]{2,40})", text)
    if grouping:
        group_by = _match_column(grouping.group(1), frame, kinds=("text", "date"))
        if group_by is not None:
            consumed = grouping.group(0)
    if group_by is None:
        # "which region has the highest ...", "what region sells the most ..."
        asked = re.search(r"\b(?:which|what)\s+([a-z0-9_ ]{2,30}?)\s+"
                          r"(?:has|have|had|is|are|was|were|sells|sold|makes|made|gets|got)\b", text)
        if asked:
            group_by = _match_column(asked.group(1), frame, kinds=("text", "date"))
            if group_by is not None:
                consumed = asked.group(0)

    # The grouping words are removed before looking for the measure, so
    # "average order total by region" does not offer region as the metric.
    without_group = text.replace(consumed, " ") if consumed else text

    metric = _match_column(without_group, frame, kinds=("number",))
    if metric is None and aggregation in ("mean", "median", "sum"):
        # They asked for an arithmetic result over something. Work out whether
        # they named a column that cannot carry one, or none at all — a row
        # count is not an answer to either, and returning one silently is how
        # the wrong number ends up on screen.
        named = _match_column(without_group, frame)
        if named is not None:
            metric = named  # validate_spec refuses it, naming the column.
        else:
            numeric = [str(name) for name in frame.columns if _is_numeric(frame[name])]
            raise QuestionRefused(
                f"You asked for {AGGREGATIONS[aggregation][0]}, but I could not tell "
                "which column you meant. "
                + (f"The numeric columns are: {', '.join(numeric[:12])}."
                   if numeric else "This file has no numeric columns.")
            )

    time_column = None
    if any(word in text for word in ("over time", "trend", "by month", "monthly",
                                     "by year", "yearly", "per month", "growth")):
        time_column = _match_column(text, frame, kinds=("date",))
        if time_column is None:
            for name in frame.columns:
                if _is_temporal(frame[name]) or re.search(r"date|time|day|month|year",
                                                          str(name), re.I):
                    time_column = name
                    break

    if time_column is not None:
        operation = "trend"
    elif group_by is not None:
        operation = "rank" if aggregation in ("max", "min") or "top" in text else "aggregate"
    elif aggregation in ("count", None) and re.search(r"how many|count|number of|how much data", text):
        operation = "count"
    elif aggregation and metric is not None:
        operation = "aggregate"
    else:
        operation = "describe"

    if operation in ("aggregate", "rank") and metric is None and aggregation != "count":
        aggregation = "count"
    if metric is not None and aggregation is None:
        # They named a measure without saying how to combine it. Summing is
        # the reading most people intend by "<metric> by <group>".
        aggregation = "sum"

    return {
        "operation": operation,
        "metric": metric,
        "aggregation": aggregation,
        "group_by": group_by,
        "time_column": time_column,
        "limit": 10,
        "sort": "asc" if aggregation == "min" else "desc",
    }


PLANNER_PROMPT = """Translate a question about a dataset into a JSON query.

Columns available (use these names exactly, never invent one):
{columns}

{history}Question: {question}

Reply with only a JSON object:
{{"operation": "count|aggregate|rank|trend|describe|distribution",
 "metric": "numeric column to measure, or null",
 "aggregation": "sum|mean|median|min|max|count|nunique",
 "group_by": "column to break the result down by, or null",
 "time_column": "date column, only for a trend, else null",
 "sort": "desc|asc",
 "limit": 10}}

Rules:
- metric must be a column of kind "number".
- group_by is what the question compares across ("by region" -> region).
- Do not put the grouping column in metric.
- If the question refers to a previous one ("that", "those", "it"), reuse the
  previous query's metric and group_by unless the question changes them.
"""


def plan_with_model(question, frame, llm, history=None):
    """Ask the model for a spec, and fall back to the literal reading."""
    import json

    columns = "\n".join(
        f"- {item['name']} ({item['kind']}, {item['distinct']} distinct)"
        for item in describe_columns(frame)[:60]
    )
    previous = ""
    if history:
        recent = history[-3:]
        previous = "Earlier questions in this conversation:\n" + "\n".join(
            f"- {turn.get('question', '')}"
            + (f"  (query: {json.dumps(turn['spec'], default=str)})" if turn.get("spec") else "")
            for turn in recent
        ) + "\n\n"

    prompt = PLANNER_PROMPT.format(columns=columns, question=str(question)[:MAX_QUESTION_LENGTH],
                                   history=previous)
    try:
        raw = llm.generate(prompt, max_tokens=400)
        raw = raw.replace("```json", "").replace("```", "").strip()
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end < start:
            raise ValueError("no JSON object in reply")
        return json.loads(raw[start:end + 1]), "model"
    except QuestionRefused:
        raise
    except Exception:
        # A model that fails or answers with nonsense must not stop the
        # question being answered; the literal reading is still available.
        return plan_without_model(question, frame), "rules"


def carry_context(spec, history):
    """Let a follow-up lean on the question before it.

    "Is that difference meaningful?" names no column at all. Without this it
    would be answered against whatever the literal reading happened to pick,
    which is how the old pipeline came to answer a question about regions
    with a fact about statuses.
    """
    if not history:
        return spec
    previous = history[-1].get("spec") or {}
    carried = dict(spec)
    for field in ("metric", "group_by", "time_column"):
        if not carried.get(field) and previous.get(field):
            carried[field] = previous[field]
    if not carried.get("aggregation") and previous.get("aggregation"):
        carried["aggregation"] = previous["aggregation"]
    if carried.get("operation") == "describe" and previous.get("operation"):
        carried["operation"] = previous["operation"]
    return carried


SIGNIFICANCE = re.compile(
    r"\b(?:meaningful|significant|significance|statistically|real difference|"
    r"by chance|margin of error|confiden(?:ce|t)|p.value)\b", re.I)


def asks_about_significance(question):
    """Whether the question is asking if a difference is real.

    Worth detecting because the honest answer is that this engine describes
    data and does not run significance tests. Answering it with the same
    comparison again, worded confidently, would imply a verdict nobody
    computed.
    """
    return bool(SIGNIFICANCE.search(str(question or "")))


def refers_backwards(question):
    """Whether the question only makes sense alongside the previous one."""
    text = str(question or "").strip().lower()
    if not text:
        return False
    return bool(re.search(
        r"^(and|but|so|then|what about|how about|why|is that|are those|is it|"
        r"does that|do those|which one|compare|same)\b", text
    ) or re.search(r"\b(that|those|these|it|this|the difference|the same)\b", text))


# ----------------------------------------------------------------------
# Computing
# ----------------------------------------------------------------------
# The only place in this module that produces a number.

def _apply_filters(frame, filters):
    out = frame
    applied = []
    for item in filters:
        column, operator, value = item["column"], item["op"], item["value"]
        series = out[column]
        try:
            if _is_numeric(series):
                value = float(value)
            comparison = {
                "==": series == value, "!=": series != value,
                ">": series > value, ">=": series >= value,
                "<": series < value, "<=": series <= value,
            }[operator]
        except (TypeError, ValueError, KeyError):
            raise QuestionRefused(
                f"'{value}' cannot be compared against {column}."
            ) from None
        out = out[comparison]
        applied.append(f"{column} {operator} {value}")
    return out, applied


def _aggregate(series, how):
    if how == "count":
        return int(series.count())
    if how == "nunique":
        return int(series.nunique(dropna=True))
    if series.empty:
        return None
    value = getattr(series, how)()
    return None if pd.isna(value) else float(value)


def execute(spec, frame):
    """Run the spec. Returns the facts, and nothing written in prose."""
    working, filters_applied = _apply_filters(frame, spec["filters"])
    total_rows = int(len(frame))
    rows = int(len(working))

    result = {
        "operation": spec["operation"],
        "metric": spec["metric"],
        "aggregation": spec["aggregation"],
        "group_by": spec["group_by"],
        "time_column": spec["time_column"],
        "filters_applied": filters_applied,
        "rows_considered": rows,
        "rows_total": total_rows,
        "value": None,
        "table": [],
        "truncated": False,
        "missing_in_metric": 0,
    }

    if rows == 0:
        result["empty_reason"] = ("No rows are left after " + ", ".join(filters_applied)
                                  if filters_applied else "This file has no rows.")
        return result

    metric, group_by = spec["metric"], spec["group_by"]
    how = spec["aggregation"]

    if metric is not None:
        result["missing_in_metric"] = int(working[metric].isna().sum())

    if spec["operation"] == "trend" and spec["time_column"]:
        stamps = working[spec["time_column"]]
        if not _is_temporal(stamps):
            stamps = pd.to_datetime(stamps, errors="coerce")
        usable = working.assign(_period=stamps.dt.to_period(
            {"day": "D", "week": "W", "month": "M", "year": "Y"}.get(spec["granularity"], "M")))
        usable = usable[stamps.notna()]
        if usable.empty:
            result["empty_reason"] = f"No readable dates in {spec['time_column']}."
            return result
        grouped = usable.groupby("_period", observed=True)
        series = (grouped.size() if metric is None or how == "count"
                  else getattr(grouped[metric], how)())
        result["table"] = [{"key": str(key), "value": _clean(value)}
                           for key, value in series.items()]
        result["unreadable_dates"] = int(stamps.isna().sum())
        return result

    if group_by is not None:
        grouped = working.groupby(group_by, dropna=False, observed=True)
        series = (grouped.size() if metric is None or how == "count"
                  else getattr(grouped[metric], how)())
        series = series.sort_values(ascending=(spec["sort"] == "asc"))
        result["groups_total"] = int(series.shape[0])
        trimmed = series.head(spec["limit"])
        result["truncated"] = bool(series.shape[0] > trimmed.shape[0])
        result["table"] = [{"key": _label(key), "value": _clean(value)}
                           for key, value in trimmed.items()]
        return result

    if spec["operation"] == "count" or metric is None:
        result["value"] = rows
        result["aggregation"] = "count"
        return result

    result["value"] = _clean(_aggregate(working[metric], how))
    return result


def _clean(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if hasattr(value, "item"):
        value = value.item()
    return value


def _label(key):
    if key is None or (isinstance(key, float) and pd.isna(key)):
        return "(no value)"
    return str(key)


# ----------------------------------------------------------------------
# Saying it
# ----------------------------------------------------------------------
# Every number below comes out of `result`. None is recomputed, rounded into
# a different meaning, or written from the question.

def number(value):
    """Readable, and never rounded into a different number.

    A count of 1,240 is "1,240", not "1.04K". Shortened magnitudes are for
    axis labels, not for answers.
    """
    if value is None:
        return "no value"
    if isinstance(value, int) or (isinstance(value, float) and float(value).is_integer()):
        return f"{int(value):,}"
    return f"{value:,.2f}"


def narrate(result, question=""):
    """Build the answer from the computed facts."""
    if result.get("empty_reason"):
        return result["empty_reason"]

    metric = result["metric"]
    group_by = result["group_by"]
    how = result["aggregation"]
    label = AGGREGATIONS.get(how, ("value", "value"))[0]
    table = result["table"]

    scope = ""
    if result["filters_applied"]:
        scope = " where " + " and ".join(result["filters_applied"])

    if result["operation"] == "trend" and table:
        first, last = table[0], table[-1]
        what = f"{label} of {metric}" if metric and how != "count" else "number of rows"
        sentence = (f"Between {first['key']} and {last['key']}, the {what}{scope} went from "
                    f"{number(first['value'])} to {number(last['value'])}.")
        if first["value"] not in (None, 0) and last["value"] is not None:
            change = (last["value"] - first["value"]) / abs(first["value"]) * 100
            direction = "up" if change > 0 else "down" if change < 0 else "unchanged"
            if direction != "unchanged":
                sentence += f" That is {direction} {abs(change):,.1f}% across {len(table)} periods."
        return sentence

    if group_by is not None and table:
        what = f"{label} {metric}" if metric and how not in ("count", "nunique") else "row count"
        top = table[0]
        sentence = (f"{top['key']} has the highest {what}{scope}, at "
                    f"{number(top['value'])}.")
        if len(table) > 1:
            bottom = table[-1]
            sentence += f" The lowest of the {len(table)} shown is {bottom['key']}, at {number(bottom['value'])}."
        if result.get("truncated"):
            sentence += (f" {result['groups_total']:,} groups in total; the "
                         f"{len(table)} largest are shown.")
        return sentence

    if result["value"] is not None:
        if how == "count" and metric is None:
            return f"There are {number(result['value'])} rows{scope}."
        what = f"{label} of {metric}" if metric else "value"
        return f"The {what}{scope} is {number(result['value'])}."

    return "That question did not produce a result from this file."


def caveats(result, frame=None):
    """Things that would change how the number should be read."""
    notes = []
    if result.get("missing_in_metric"):
        notes.append(
            f"{result['missing_in_metric']:,} rows have no {result['metric']} and were "
            "left out of the calculation."
        )
    if result.get("unreadable_dates"):
        notes.append(
            f"{result['unreadable_dates']:,} rows have a date that could not be read "
            "and are not in the trend."
        )
    if result.get("truncated"):
        notes.append(f"Only the first {len(result['table'])} of "
                     f"{result.get('groups_total', 0):,} groups are shown.")
    if result["rows_considered"] != result["rows_total"]:
        notes.append(f"{result['rows_considered']:,} of {result['rows_total']:,} rows "
                     "matched the filters.")
    return notes


# ----------------------------------------------------------------------
# Charts
# ----------------------------------------------------------------------

def chart_for(result):
    """A chart, only where one earns its place.

    One number is not a picture. Thirty bars is not a comparison. A chart is
    returned when there is a shape to see: a handful of groups to compare, or
    a series over time.
    """
    table = result.get("table") or []
    if len(table) < 2:
        return None

    metric, how = result["metric"], result["aggregation"]
    measure = (f"{AGGREGATIONS.get(how, ('value',))[0]} {metric}"
               if metric and how not in ("count", "nunique") else "rows")

    if result["operation"] == "trend":
        return {
            "type": "line",
            "title": f"{measure.capitalize()} over time",
            "x_label": result["time_column"],
            "y_label": measure,
            "points": [{"x": row["key"], "y": row["value"]} for row in table],
        }

    if len(table) > MAX_GROUPS_CHARTED:
        return None

    return {
        "type": "bar",
        "title": f"{measure.capitalize()} by {result['group_by']}",
        "x_label": result["group_by"],
        "y_label": measure,
        "points": [{"x": row["key"], "y": row["value"]} for row in table],
    }


def suggest_next(result, frame):
    """Follow-ups that make sense for what was just answered.

    The old pipeline offered "Which region is contributing the most to
    region?" — the grouping column used as the measure. Suggestions here are
    only built from columns that can actually play the part.
    """
    suggestions = []
    metric, group_by = result["metric"], result["group_by"]

    text_columns = [str(name) for name in frame.columns
                    if not _is_numeric(frame[name]) and not _is_temporal(frame[name])
                    and 1 < frame[name].nunique(dropna=True) <= 50
                    and str(name) != str(group_by)]
    date_columns = [str(name) for name in frame.columns if _is_temporal(frame[name])]

    if metric and group_by and text_columns:
        suggestions.append(f"How does {metric} compare by {text_columns[0]}?")
    if metric and date_columns:
        suggestions.append(f"How has {metric} changed over time?")
    if metric and group_by:
        suggestions.append(f"Which {group_by} has the lowest {metric}?")
    if not metric:
        numeric = [str(name) for name in frame.columns if _is_numeric(frame[name])]
        if numeric and text_columns:
            suggestions.append(f"What is the average {numeric[0]} by {text_columns[0]}?")

    # Never offer the question that was just answered.
    if result["operation"] == "trend":
        suggestions = [item for item in suggestions if "changed over time" not in item]
    return suggestions[:3]


# ----------------------------------------------------------------------
# One question, start to finish
# ----------------------------------------------------------------------

def answer(question, frame, llm=None, history=None):
    """Answer one question. Raises QuestionRefused when it cannot."""
    history = history or []
    if not str(question or "").strip():
        raise QuestionRefused("Ask a question about the file.")
    if frame is None or frame.empty:
        raise QuestionRefused("That file has no rows to answer from.")

    backwards = refers_backwards(question)
    try:
        if llm is not None:
            draft, source = plan_with_model(question, frame, llm, history)
        else:
            draft, source = plan_without_model(question, frame), "rules"
    except QuestionRefused:
        # A follow-up often names nothing at all — "is that meaningful?" has
        # no column in it. Refusing it would be wrong when the question before
        # it said exactly what was being measured.
        if not (backwards and history and history[-1].get("spec")):
            raise
        draft, source = dict(history[-1]["spec"]), "previous"

    if backwards:
        draft = carry_context(draft, history)

    spec = validate_spec(draft, frame)
    result = execute(spec, frame)

    sentence = narrate(result, question)
    notes = caveats(result)
    if asks_about_significance(question):
        # Say what was and was not done. The comparison is real; the verdict
        # the question asks for is not something this engine computes.
        sentence = (
            f"{sentence} Whether that gap is more than ordinary variation is a "
            "statistical test, which this engine does not run — it describes "
            "what is in the file rather than drawing inferences from it."
        )

    return {
        "question": str(question)[:MAX_QUESTION_LENGTH],
        "answer": sentence,
        "caveats": notes,
        "chart": chart_for(result),
        "table": result["table"][:MAX_ROWS_RETURNED],
        "spec": spec,
        "planned_by": source,
        "follow_ups": suggest_next(result, frame),
        "rows_considered": result["rows_considered"],
        # The single figure, when the answer is one. The screen shows it large
        # instead of making someone find it inside the sentence.
        "value": result["value"],
        "value_label": _value_label(result),
        "groups_total": result.get("groups_total"),
    }


def _value_label(result):
    if result["value"] is None:
        return None
    if result["aggregation"] == "count" and result["metric"] is None:
        return "rows"
    label = AGGREGATIONS.get(result["aggregation"], ("value",))[0]
    return f"{label} {result['metric']}" if result["metric"] else label


# ----------------------------------------------------------------------
# Reading a file for analysis
# ----------------------------------------------------------------------

LEADING_ZERO = re.compile(r"^0\d+$")
DATE_LIKE_NAME = re.compile(r"date|time|day|month|year|_at$|_on$", re.I)


def prepare_frame(frame):
    """Give analysis the columns the file actually means.

    The loader pins anything it cannot prove canonical to text, which is the
    right call for cleaning: writing a changed value back is destructive, and
    "02127" must never become 2127. Analysis never writes anything back, so
    the same caution would simply refuse to average a column of "79.78"
    strings — a column everyone would call numeric.

    So this converts in memory, and only where conversion cannot change what
    a value means:

      - identifiers are left alone, by name and by shape. A leading zero is
        information, and a column of them is not a quantity
      - every non-null value must parse, or none are converted. A column that
        is 99% numeric is a text column with numbers in it, and averaging the
        part that parses would silently answer about a subset
      - date-like text is parsed only when nearly all of it parses, so a
        trend cannot be built from a handful of readable rows

    The file on disk is untouched; this is a copy.
    """
    from engineer_runtime.cleaning_policy import is_identifier

    prepared = frame.copy()
    converted = {"numeric": [], "datetime": []}

    for name in prepared.columns:
        series = prepared[name]
        # The loader hands back pandas' string extension dtypes as well as
        # plain object columns; checking only for object skipped every column
        # it had pinned to text, which is precisely the set this exists for.
        textual = (pd.api.types.is_object_dtype(series)
                   or pd.api.types.is_string_dtype(series))
        if not textual or _is_numeric(series) or _is_temporal(series):
            continue
        present = series.dropna()
        if present.empty:
            continue
        if is_identifier(name):
            continue

        text = present.astype(str).str.strip()
        if text.map(lambda value: bool(LEADING_ZERO.fullmatch(value))).any():
            continue  # A leading zero carries meaning; this is not a quantity.

        numbers = pd.to_numeric(text, errors="coerce")
        if numbers.notna().all():
            prepared[name] = pd.to_numeric(series.astype(str).str.strip(), errors="coerce")
            converted["numeric"].append(str(name))
            continue

        if DATE_LIKE_NAME.search(str(name)):
            stamps = pd.to_datetime(text, errors="coerce", format="mixed", dayfirst=False)
            if stamps.notna().mean() >= 0.95:
                prepared[name] = pd.to_datetime(series, errors="coerce",
                                                format="mixed", dayfirst=False)
                converted["datetime"].append(str(name))

    return prepared, converted
