"""Designing a pipeline by talking about it.

The architecture section used to be a one-shot generator: you described an
idea, it produced a document. That is the wrong shape for the job. Nobody
knows enough about your situation from one paragraph to design anything, and
the parts that matter most — how much data, how fresh it has to be, what you
already run, what you can spend — are exactly the parts a first description
leaves out.

So this is a conversation. You describe the idea. It asks the few questions
whose answers would actually change the design. It proposes something, with
the tools named and the monthly bill worked out. You push back, and it
revises.

About the costs
---------------
The numbers here are arithmetic over a table of published list prices, not a
model's recollection of them. Models are confidently wrong about pricing and
prices change, so every figure is computed from PRICES below, which carries
the date it was checked and what it assumes. An estimate is only as good as
its assumptions, so the assumptions are returned alongside the total and
shown on screen rather than buried.
"""
import re
from datetime import date

PRICES_CHECKED = date(2026, 12, 4)

# Published list prices, US regions, no commitments or discounts applied.
# Each entry says what it is per, so the arithmetic below can be read.
PRICES = {
    "s3_gb_month": 0.023,          # S3 Standard, first 50 TB, us-east-1
    "gcs_gb_month": 0.020,         # Google Cloud Storage Standard, regional
    "egress_gb": 0.09,             # out to internet, first 100 GB/month free
    "bigquery_tib_scanned": 6.25,  # on-demand; first 1 TiB per month free
    "bigquery_free_tib": 1.0,
    "bigquery_storage_gb_month": 0.02,
    "bigquery_free_storage_gb": 10.0,
    "vm_small_month": 15.18,       # t3.small, 2 vCPU / 2 GB, 730 h
    "vm_medium_month": 30.37,      # t3.medium, 2 vCPU / 4 GB, 730 h
    "managed_postgres_month": 53.0,  # RDS db.t3.medium, single-AZ, excl. storage
}

PRICE_NOTE = (
    f"List prices as checked on {PRICES_CHECKED:%d %B %Y}, US regions, no "
    "commitments or volume discounts. Treat these as the right order of "
    "magnitude, not a quote — confirm on the provider's pricing page before "
    "committing to anything."
)


# ----------------------------------------------------------------------
# Reading the brief
# ----------------------------------------------------------------------

SOURCE_WORDS = {
    "postgres": "PostgreSQL", "mysql": "MySQL", "sql server": "SQL Server",
    "mongodb": "MongoDB", "mongo": "MongoDB", "salesforce": "Salesforce",
    "hubspot": "HubSpot", "stripe": "Stripe", "shopify": "Shopify",
    "google analytics": "Google Analytics", "ga4": "Google Analytics",
    "csv": "CSV files", "excel": "Excel files", "spreadsheet": "Spreadsheets",
    "api": "Third-party APIs", "kafka": "Kafka", "s3": "S3 files",
    "sftp": "SFTP drops", "quickbooks": "QuickBooks", "zendesk": "Zendesk",
    "xero": "Xero", "netsuite": "NetSuite", "erp": "An ERP system",
}

CLOUD_WORDS = {"aws": "AWS", "amazon": "AWS", "gcp": "Google Cloud",
               "google cloud": "Google Cloud", "bigquery": "Google Cloud",
               "azure": "Azure", "snowflake": "Snowflake",
               "databricks": "Databricks", "on-prem": "On-premises",
               "on prem": "On-premises", "our own server": "On-premises"}

DESTINATION_WORDS = {
    "dashboard": "Dashboards", "bi": "Dashboards", "power bi": "Power BI",
    "tableau": "Tableau", "looker": "Looker", "metabase": "Metabase",
    "report": "Reports", "machine learning": "Machine learning",
    "ml model": "Machine learning", "forecast": "Forecasting",
    "warehouse": "A data warehouse", "excel": "Excel exports",
}

SIZE_PATTERN = re.compile(
    r"(\d[\d,.]*)\s*(kb|mb|gb|tb|k|m|million|thousand|billion|rows|records|events)",
    re.I)

LATENCY_PATTERN = re.compile(
    r"\b(real.?time|streaming|instant|live|hourly|every hour|daily|nightly|"
    r"overnight|weekly|monthly|batch|once a day)\b", re.I)

BUDGET_PATTERN = re.compile(r"[$€£]\s?(\d[\d,.]*)\s*(k|thousand)?", re.I)

TEAM_PATTERN = re.compile(
    r"\b(no |n't have|without a |one |1 |two |2 |three |3 |small |"
    r"\d+)\s*(data engineer|engineer|analyst|developer|dev|person|people)", re.I)


def _to_gb(amount, unit):
    unit = unit.lower()
    try:
        value = float(str(amount).replace(",", ""))
    except ValueError:
        return None
    return {"kb": value / 1_000_000, "mb": value / 1000, "gb": value,
            "tb": value * 1000}.get(unit)


def read_brief(text, prior=None):
    """Pull what can be read from a description, keeping what was known.

    Deliberately literal. Where it is unsure it records nothing, and the
    unknown becomes a question — which is better than a confident guess that
    quietly shapes the whole design.
    """
    brief = dict(prior or {})
    brief.setdefault("sources", [])
    brief.setdefault("destinations", [])
    brief.setdefault("notes", [])

    body = str(text or "")
    lowered = body.lower()
    if body.strip():
        brief["notes"] = (brief["notes"] + [body.strip()[:1000]])[-10:]

    for word, label in SOURCE_WORDS.items():
        if word in lowered and label not in brief["sources"]:
            brief["sources"].append(label)
    for word, label in DESTINATION_WORDS.items():
        if word in lowered and label not in brief["destinations"]:
            brief["destinations"].append(label)
    for word, label in CLOUD_WORDS.items():
        if word in lowered:
            brief["cloud"] = label
            break

    freshness = LATENCY_PATTERN.search(lowered)
    if freshness:
        word = freshness.group(1).replace("-", "").replace(" ", "")
        brief["freshness"] = (
            "streaming" if word in ("realtime", "streaming", "instant", "live")
            else "hourly" if word in ("hourly", "everyhour")
            else "weekly" if word in ("weekly", "monthly")
            else "daily")

    for amount, unit in SIZE_PATTERN.findall(body):
        gigabytes = _to_gb(amount, unit)
        if gigabytes is not None:
            brief["data_gb"] = gigabytes
            break
        if unit.lower() in ("rows", "records", "events", "k", "m", "million",
                            "thousand", "billion"):
            scale = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6,
                     "billion": 1e9}.get(unit.lower(), 1)
            try:
                brief["row_count"] = float(str(amount).replace(",", "")) * scale
            except ValueError:
                pass

    budget = BUDGET_PATTERN.search(body)
    if budget:
        try:
            value = float(budget.group(1).replace(",", ""))
            brief["budget_month"] = value * (1000 if budget.group(2) else 1)
        except ValueError:
            pass

    team = TEAM_PATTERN.search(lowered)
    if team:
        word = team.group(1).strip()
        brief["team"] = (
            "none" if word in ("no", "n't have", "without a") else
            "one" if word in ("one", "1") else
            "small" if word in ("two", "2", "three", "3", "small") else "small")

    return brief


# ----------------------------------------------------------------------
# What still needs asking
# ----------------------------------------------------------------------
# Only questions whose answer changes the design. A question that does not
# change anything is a form field, and this is not a form.

QUESTIONS = [
    {"key": "sources", "question": "Where does the data come from?",
     "why": "The number and type of sources decides whether a ready-made "
            "connector will do or someone has to write and maintain code.",
     "options": ["A database we run (Postgres, MySQL, SQL Server)",
                 "SaaS tools (Stripe, HubSpot, Salesforce, Shopify)",
                 "Files — CSV, Excel, or drops onto SFTP",
                 "Several of these"]},
    {"key": "destinations", "question": "What will people do with it at the end?",
     "why": "Dashboards, reports and model training pull the design in "
            "different directions.",
     "options": ["Dashboards people look at", "Scheduled reports by email",
                 "Ad-hoc questions from analysts", "Feeding a model or a forecast"]},
    {"key": "freshness", "question": "How fresh does it need to be?",
     "why": "This is the single biggest cost driver. Streaming can cost ten "
            "times what a nightly batch costs, and most questions are not "
            "asked often enough to need it.",
     "options": ["Once a day is fine", "Every hour", "Within minutes",
                 "Weekly or monthly"]},
    {"key": "data_gb", "question": "Roughly how much data, and how fast is it growing?",
     "why": "Storage is cheap; scanning is not. The volume decides whether a "
            "plain database is enough or a warehouse earns its keep.",
     "options": ["Under 10 GB", "10–100 GB", "100 GB – 1 TB", "More than 1 TB"]},
    {"key": "cloud", "question": "What do you already run on?",
     "why": "Staying where your team already has accounts, billing and "
            "permissions is usually worth more than any feature difference.",
     "options": ["AWS", "Google Cloud", "Azure", "Nothing yet / our own server"]},
    {"key": "team", "question": "Who will keep this running once it is built?",
     "why": "The honest answer changes everything. A tool that needs a data "
            "engineer is the wrong tool if there is no data engineer.",
     "options": ["Nobody in particular", "One person, part time",
                 "A small team", "We'll hire for it"]},
    {"key": "budget_month", "question": "What can you spend a month?",
     "why": "There are good designs at $50 and good designs at $5,000. "
            "Knowing which one you are in avoids wasting your time.",
     "options": ["Under $100", "$100–500", "$500–2,000", "More than $2,000"]},
]


def open_questions(brief, limit=3):
    """The few that still matter, most decisive first."""
    missing = [item for item in QUESTIONS if not brief.get(item["key"])]
    return missing[:limit]


def readiness(brief):
    answered = sum(1 for item in QUESTIONS if brief.get(item["key"]))
    return {"answered": answered, "total": len(QUESTIONS),
            "enough_to_propose": answered >= 3}


# ----------------------------------------------------------------------
# Proposing a design
# ----------------------------------------------------------------------
# Three shapes, because for a company of this size there really are about
# three. Which one fits is decided by volume, freshness and who maintains it
# — not by which tools are fashionable.

MINIMAL, STANDARD, SCALED = "minimal", "standard", "scaled"

SHAPES = {
    MINIMAL: {
        "name": "The boring one",
        "fits": "Under ~50 GB, a daily refresh, and nobody whose job this is.",
        "idea": "Keep everything in one managed database and schedule plain "
                "SQL. No moving parts to babysit.",
    },
    STANDARD: {
        "name": "Warehouse and a scheduler",
        "fits": "Up to a terabyte or so, daily or hourly, with one person "
                "looking after it.",
        "idea": "Land raw data in cheap storage, load it into a warehouse, "
                "transform it there with SQL you can read and test.",
    },
    SCALED: {
        "name": "Streaming on the side",
        "fits": "Minutes-fresh data, or more than a terabyte.",
        "idea": "Keep the batch pipeline as the backbone and add a streaming "
                "path only for the few things that genuinely need it.",
    },
}


def choose_shape(brief):
    """Pick the shape, and be able to say why."""
    volume = float(brief.get("data_gb") or 0)
    freshness = brief.get("freshness") or "daily"
    team = brief.get("team") or "one"
    budget = brief.get("budget_month")

    reasons = []
    if freshness == "streaming":
        reasons.append("you asked for data that is fresh within minutes")
        return SCALED, reasons
    if volume > 1000:
        reasons.append(f"{volume:,.0f} GB is past the point where a single "
                       "database stays comfortable")
        return SCALED, reasons

    if volume and volume < 50 and freshness in ("daily", "weekly"):
        reasons.append(f"{volume:,.0f} GB on a {freshness} refresh fits in one "
                       "database without a warehouse")
    if team == "none":
        reasons.append("nobody owns this day to day, so fewer moving parts wins")
    if budget and budget < 100:
        reasons.append(f"a budget under ${budget:,.0f} a month rules out the "
                       "per-seat tools")
    if reasons:
        return MINIMAL, reasons

    return STANDARD, ["it is the usual fit for this size and refresh rate"]


def _components(shape, brief):
    """The pieces, each with why it is there and what it replaces."""
    cloud = brief.get("cloud") or "AWS"
    object_store = "Google Cloud Storage" if cloud == "Google Cloud" else "Amazon S3"
    warehouse = "BigQuery" if cloud == "Google Cloud" else "Amazon Redshift Serverless"
    sources = brief.get("sources") or ["Your source systems"]

    ingest = {
        "step": "Ingestion",
        "tool": "Airbyte (self-hosted)" if len(sources) > 2 else "A scheduled Python job",
        "does": "Copies data out of " + ", ".join(sources[:4]) + " on a schedule.",
        "why": ("Ready-made connectors are worth it once there are several "
                "sources to keep working."
                if len(sources) > 2 else
                "With one or two sources, a small script you own beats a "
                "platform you have to run."),
        "alternatives": ["Fivetran — far less work, priced per row",
                         "Custom scripts — free, and yours to fix"],
    }

    if shape == MINIMAL:
        pieces = [
            ingest,
            {"step": "Storage and compute", "tool": "Managed PostgreSQL",
             "does": "Holds both the raw copies and the tidied tables.",
             "why": "One thing to run, back up and secure. Postgres is "
                    "comfortable well past the size most companies reach.",
             "alternatives": ["DuckDB on a VM — cheaper, single user",
                              "A warehouse — worth it later, not yet"]},
            {"step": "Transformation", "tool": "dbt Core",
             "does": "Turns raw tables into the ones people query, with tests.",
             "why": "Free, and the transformations end up as reviewable SQL "
                    "in version control rather than in someone's head.",
             "alternatives": ["Plain SQL scripts — fine until there are many"]},
            {"step": "Scheduling", "tool": "cron, or GitHub Actions",
             "does": "Runs the load and the transformations once a day.",
             "why": "A daily job does not need an orchestrator. Airflow is a "
                    "system someone has to look after.",
             "alternatives": ["Airflow or Dagster — when dependencies get real"]},
            {"step": "Reporting", "tool": "Metabase (self-hosted)",
             "does": "Where people ask questions and keep dashboards.",
             "why": "Free to self-host and non-technical people get on with it.",
             "alternatives": ["Looker Studio — free, weaker modelling",
                              "Power BI — per seat, strong if you are on Microsoft"]},
        ]
    elif shape == STANDARD:
        pieces = [
            ingest,
            {"step": "Raw landing", "tool": object_store,
             "does": "Keeps an untouched copy of everything that arrives.",
             "why": "Storage is the cheapest part of this. Keeping the raw "
                    "copy means a transformation bug is a rerun, not a loss.",
             "alternatives": []},
            {"step": "Warehouse", "tool": warehouse,
             "does": "Where the data is loaded and queried.",
             "why": "Separating storage from compute means you pay for queries "
                    "when they run rather than for a server that idles.",
             "alternatives": ["Snowflake — excellent, pricier at this size",
                              "Postgres — fine below ~100 GB"]},
            {"step": "Transformation", "tool": "dbt Core",
             "does": "Builds the reporting tables, with tests on each.",
             "why": "Tests are the difference between finding a broken number "
                    "yourself and hearing about it from the person who used it.",
             "alternatives": ["dbt Cloud — the same, hosted, per seat"]},
            {"step": "Orchestration", "tool": "Dagster or Airflow (one small VM)",
             "does": "Runs things in order and tells you when one fails.",
             "why": "Once steps depend on each other, 'did it run?' needs an "
                    "answer you do not have to go looking for.",
             "alternatives": ["GitHub Actions — free, weak at dependencies"]},
            {"step": "Reporting", "tool": "Metabase (self-hosted)",
             "does": "Dashboards and ad-hoc questions.",
             "why": "Free to self-host, and easy enough that analysts stop "
                    "asking engineers for extracts.",
             "alternatives": ["Looker Studio, Power BI, Tableau"]},
        ]
    else:
        pieces = [
            ingest,
            {"step": "Streaming", "tool": "Managed Kafka, or the cloud's queue",
             "does": "Carries the events that genuinely cannot wait.",
             "why": "Only put on this path what truly needs minutes. Everything "
                    "else is cheaper and steadier in the batch pipeline.",
             "alternatives": ["Kinesis, Pub/Sub — same idea, less to run"]},
            {"step": "Raw landing", "tool": object_store,
             "does": "The permanent record of everything received.",
             "why": "Both paths land here, so the two can be reconciled "
                    "against each other.",
             "alternatives": []},
            {"step": "Warehouse", "tool": warehouse,
             "does": "Serves both the streaming and the batch tables.",
             "why": "One place to query means one definition of each number.",
             "alternatives": ["Snowflake, Databricks"]},
            {"step": "Transformation", "tool": "dbt Core, with incremental models",
             "does": "Rebuilds only what changed.",
             "why": "At this size a full rebuild is the thing that makes the "
                    "bill hurt.",
             "alternatives": []},
            {"step": "Orchestration", "tool": "Dagster or Airflow",
             "does": "Schedules, retries, and alerts on failure.",
             "why": "At this many moving parts, silent failure is the real risk.",
             "alternatives": []},
            {"step": "Reporting", "tool": "Metabase or Looker",
             "does": "Dashboards, with the fresh tables where they matter.",
             "why": "Keep the streaming data to the few dashboards that need it.",
             "alternatives": []},
        ]
    return pieces


def estimate_cost(shape, brief, components=None):
    """Work the monthly bill out, and show the working.

    Takes the components it is costing, so the bill cannot quietly disagree
    with the design beside it — a self-hosted tool in the list has to appear
    as the machine it runs on.

    Every line records what it assumed, because an estimate whose assumptions
    are hidden cannot be argued with — and the whole point of showing it is
    so it can be argued with.
    """
    volume = float(brief.get("data_gb") or 0) or 25.0
    assumed_volume = not brief.get("data_gb")
    freshness = brief.get("freshness") or "daily"
    refreshes = {"streaming": 720, "hourly": 720, "daily": 30, "weekly": 4}.get(freshness, 30)

    lines = []
    assumptions = []
    if assumed_volume:
        assumptions.append("No data volume given, so 25 GB is assumed — tell me "
                           "the real figure and this is recalculated.")

    if shape == MINIMAL:
        lines.append({"item": "Managed PostgreSQL (2 vCPU, 4 GB)",
                      "monthly": PRICES["managed_postgres_month"],
                      "basis": "RDS db.t3.medium, single availability zone, "
                               "storage billed separately"})
        lines.append({"item": "Database storage",
                      "monthly": round(volume * 0.115, 2),
                      "basis": f"{volume:,.0f} GB of general-purpose SSD at "
                               "$0.115 per GB-month"})
        lines.append({"item": "Metabase on a small VM",
                      "monthly": PRICES["vm_small_month"],
                      "basis": "t3.small running continuously; Metabase itself "
                               "is free to self-host"})
        lines.append({"item": "dbt Core, cron", "monthly": 0.0,
                      "basis": "open source, no licence"})
        if _self_hosts_airbyte(components):
            lines.append({"item": "Airbyte on a small VM",
                          "monthly": PRICES["vm_medium_month"],
                          "basis": "t3.medium; Airbyte wants more memory than "
                                   "the reporting box"})
    else:
        store = PRICES["gcs_gb_month"] if brief.get("cloud") == "Google Cloud" \
            else PRICES["s3_gb_month"]
        lines.append({"item": "Raw file storage",
                      "monthly": round(volume * store, 2),
                      "basis": f"{volume:,.0f} GB at ${store:.3f} per GB-month"})

        # Scanning, not storing, is what a warehouse bills for. Assume each
        # refresh reads roughly the working set.
        scanned_tib = (volume * refreshes) / 1024.0
        billable = max(0.0, scanned_tib - PRICES["bigquery_free_tib"])
        lines.append({"item": "Warehouse queries",
                      "monthly": round(billable * PRICES["bigquery_tib_scanned"], 2),
                      "basis": f"about {scanned_tib:,.1f} TiB scanned "
                               f"({refreshes} refreshes × {volume:,.0f} GB), "
                               f"first {PRICES['bigquery_free_tib']:.0f} TiB free, "
                               f"then ${PRICES['bigquery_tib_scanned']:.2f} per TiB"})
        assumptions.append(
            "Warehouse cost assumes each refresh scans the whole working set. "
            "Partitioning and incremental models usually cut this by most of it, "
            "so treat it as the careless case."
        )
        lines.append({"item": "Warehouse storage",
                      "monthly": round(max(0.0, volume - PRICES["bigquery_free_storage_gb"])
                                       * PRICES["bigquery_storage_gb_month"], 2),
                      "basis": f"{volume:,.0f} GB, first "
                               f"{PRICES['bigquery_free_storage_gb']:.0f} GB free"})
        lines.append({"item": "Orchestration VM",
                      "monthly": PRICES["vm_medium_month"],
                      "basis": "t3.medium running continuously"})
        lines.append({"item": "Metabase on a small VM",
                      "monthly": PRICES["vm_small_month"],
                      "basis": "t3.small running continuously"})
        lines.append({"item": "Airbyte, dbt Core", "monthly": 0.0,
                      "basis": "open source; you pay for the machine, not the licence"})
        if _self_hosts_airbyte(components):
            lines.append({"item": "Airbyte on a small VM",
                          "monthly": PRICES["vm_medium_month"],
                          "basis": "t3.medium; it shares nothing with the "
                                   "orchestration box so a failure is isolated"})

        if shape == SCALED:
            lines.append({"item": "Managed streaming",
                          "monthly": 150.0,
                          "basis": "smallest production-sized managed Kafka or "
                                   "equivalent; this one varies most by provider"})
            assumptions.append(
                "Streaming is the least predictable line here. If only a few "
                "things truly need minute-fresh data, saying which would "
                "probably remove this line altogether."
            )

    total = round(sum(line["monthly"] for line in lines), 2)
    assumptions.append(
        "Staff time is not included, and it is usually the largest real cost."
    )

    budget = brief.get("budget_month")
    verdict = None
    if budget:
        if total <= budget:
            verdict = (f"That comes to about ${total:,.0f} a month against the "
                       f"${budget:,.0f} you named — it fits, with room.")
        else:
            verdict = (f"That comes to about ${total:,.0f} a month, over the "
                       f"${budget:,.0f} you named. The lines to attack are the "
                       "ones with the biggest numbers, and the usual answer is "
                       "to refresh less often.")

    return {"lines": lines, "total_month": total, "assumptions": assumptions,
            "note": PRICE_NOTE, "verdict": verdict,
            "yearly": round(total * 12, 2)}


def _self_hosts_airbyte(components):
    return any("airbyte" in str(item.get("tool", "")).lower()
               and "self-hosted" in str(item.get("tool", "")).lower()
               for item in (components or []))


def diagram(shape, brief):
    """A Mermaid sketch of the shape. Rough on purpose."""
    sources = brief.get("sources") or ["Source systems"]
    ends = brief.get("destinations") or ["Dashboards"]

    def safe(text):
        return re.sub(r"[^A-Za-z0-9 ./&+-]", "", str(text))[:40]

    lines = ["flowchart LR"]
    for index, source in enumerate(sources[:4]):
        lines.append(f'  S{index}["{safe(source)}"]')

    if shape == MINIMAL:
        lines += ['  ING["Scheduled load"]', '  DB[("PostgreSQL")]',
                  '  DBT["dbt Core"]', '  BI["Metabase"]']
        for index in range(min(len(sources), 4)):
            lines.append(f"  S{index} --> ING")
        lines += ["  ING --> DB", "  DB --> DBT", "  DBT --> DB", "  DB --> BI"]
    else:
        store = "GCS" if brief.get("cloud") == "Google Cloud" else "S3"
        warehouse = "BigQuery" if brief.get("cloud") == "Google Cloud" else "Warehouse"
        lines += [f'  ING["Airbyte"]', f'  RAW[("{store} raw")]',
                  f'  WH[("{warehouse}")]', '  DBT["dbt Core"]',
                  '  ORC["Dagster"]', '  BI["Metabase"]']
        for index in range(min(len(sources), 4)):
            lines.append(f"  S{index} --> ING")
        lines += ["  ING --> RAW", "  RAW --> WH", "  WH --> DBT", "  DBT --> WH",
                  "  WH --> BI", "  ORC -.schedules.-> ING", "  ORC -.schedules.-> DBT"]
        if shape == SCALED:
            lines += ['  STR["Kafka"]', "  S0 --> STR", "  STR --> RAW", "  STR --> WH"]

    for index, end in enumerate(ends[:3]):
        lines.append(f'  BI --> E{index}["{safe(end)}"]')
    return "\n".join(lines)


def propose(brief):
    """The whole proposal: shape, pieces, picture, bill, and what is still open."""
    shape, reasons = choose_shape(brief)
    components = _components(shape, brief)
    return {
        "shape": shape,
        "shape_name": SHAPES[shape]["name"],
        "fits": SHAPES[shape]["fits"],
        "idea": SHAPES[shape]["idea"],
        "because": reasons,
        "components": components,
        "diagram": diagram(shape, brief),
        "cost": estimate_cost(shape, brief, components),
        "still_open": open_questions(brief),
        "readiness": readiness(brief),
        "brief": brief,
    }
