import os
import json
import uuid
import shutil
import secrets
import logging
from engineer_runtime.resource_limits import limits as cleaner_limits

logger = logging.getLogger(__name__)
from datetime import datetime
from typing import Optional, Dict, Any

from fastapi import FastAPI, UploadFile, File, Form, Request
from engineer_runtime.cleaning_contract import build_cleaning_run_status, build_failed_cleaning_run
from engineer_runtime.review_approvals import (
    register_review, review_page_data, approve_trim, rollback_review, list_run_events, POLICY_VERSION,
)
from fastapi.responses import JSONResponse, RedirectResponse, PlainTextResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from analyst_runtime import question_engine
from architect_runtime import design_dialogue
from engineer_runtime import (
    account_deletion, auth_routes, retention_sweep, workspace_routes,
)
from engineer_runtime import throttle
from engineer_runtime.security_headers import SecurityHeadersMiddleware
from engineer_runtime.cleaning_requests import (
    contract_from_answers, parse_answers, plan_payload, resolve_from_review,
)
from engineer_runtime.studio_access import (
    StudioAccessMiddleware, accounts, access_summary, approval_permitted, actor,
    permitted,
)

from analyst_runtime.agentic_analysis_runtime import run_agentic_analysis_pipeline
from llm import optional_client, provider_name
from engineer_runtime.cleaning_pipeline import run_cleaning_pipeline
from architect_runtime.architect_pipeline import run_architect_pipeline
from orchestrator import run_full_pipeline

# ======================================================
# APP SETUP
# ======================================================

app = FastAPI()
if os.getenv("ENVIRONMENT", "").lower() == "production" and not os.getenv("SESSION_SECRET_KEY"):
    raise RuntimeError("SESSION_SECRET_KEY must be configured for production")
app.add_middleware(StudioAccessMiddleware)
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SESSION_SECRET_KEY") or secrets.token_urlsafe(48),
    same_site="lax",
    https_only=os.getenv("ENVIRONMENT", "").lower() == "production",
    max_age=int(os.getenv("SESSION_MAX_AGE_SECONDS", str(14 * 24 * 3600))),
)
# Added last, which in Starlette makes it the outermost layer. That matters:
# the access middleware answers some requests itself (a 401 on the API, a
# redirect to the login page), and those responses need the headers too.
app.add_middleware(SecurityHeadersMiddleware)

templates = Jinja2Templates(directory="templates")
templates.env.globals["studio_access"] = access_summary

auth_routes.attach_templates(templates)


def _delete_account(request: Request, user_id: str):
    """Hand the deletion routine this account's saved state.

    Reading and writing session state lives in this module, so the auth
    routes ask for it here rather than growing their own copy of it.
    """
    session_id = ensure_session_id(request)
    state = load_session_state(request)
    return account_deletion.delete_account(user_id, session_id, state,
                                           session_state_dir=session_state_dir())


app.state.delete_account = _delete_account
app.include_router(auth_routes.router)

workspace_routes.attach_templates(templates)
app.include_router(workspace_routes.router)

# Sweeps only when RETENTION_DAYS is set; a daemon thread that logs its own
# failures rather than being able to take the application down.
retention_sweep.start_background_sweeper()

os.makedirs("outputs", exist_ok=True)
os.makedirs("datasets", exist_ok=True)
os.makedirs(os.getenv("PRIVATE_SESSION_DIR", "private/session_state"), exist_ok=True)

class RestrictedOutputsStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        # Expose only visualizations, never raw datasets, Markdown reports or state.
        resource = str(path).replace(chr(92), "/").lstrip("/")
        chart = resource.startswith(("analyst/charts/", "architect/charts/"))
        diagram = resource == "architect/architecture_diagram.png"
        visual_extension = os.path.splitext(resource)[1].lower() in {
            ".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".html"
        }
        if not ((chart and visual_extension) or diagram):
            return PlainTextResponse("Not found", status_code=404)
        return await super().get_response(path, scope)


app.mount("/outputs", RestrictedOutputsStaticFiles(directory="outputs"), name="outputs")
app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/studio/assets", StaticFiles(directory="frontend/dist/assets", check_dir=False), name="react-studio-assets")

# ======================================================
# CONSTANTS
# ======================================================

def session_state_dir() -> str:
    """Where saved state lives, read when it is needed.

    Read at import, this could not be reconfigured afterwards: a deployment
    that set PRIVATE_SESSION_DIR later, and every test that points it at a
    temporary directory, silently kept writing to the path captured at import.
    Every other private directory in this project is read per call; this now
    matches them.
    """
    return os.getenv("PRIVATE_SESSION_DIR", "private/session_state")

EMPTY_SHARED_DATASET = {
    "path": None,
    "name": None,
    "source": None,
    "size_kb": None,
    "format": None,
}

EMPTY_SESSION_STATE = {
    "shared_dataset": EMPTY_SHARED_DATASET.copy(),
    "latest_analysis_report": None,
    "latest_architecture_report": None,
    "latest_cleaning_run": None,
    "review_run_id": None,
    "review_token": None,
    "created_at": None,
    "updated_at": None,
}

# ======================================================
# SESSION / STATE HELPERS
# ======================================================

def ensure_session_id(request: Request) -> str:
    """The key under which this requester's saved state lives.

    For a signed-in account the key is the account, not the browser, so a
    person who signs in on a second device finds their own datasets and runs
    rather than an empty studio. Anonymous local use keeps a per-cookie id.

    The prefix keeps the two namespaces apart: no random cookie id can be
    made to collide with an account's key.
    """
    current = actor()
    if current and current.get("workspace_key"):
        # Data belongs to the workspace, so everyone in it sees the same
        # files and runs. A personal workspace keeps the key the account
        # already used, so nothing that exists today has to move.
        return str(current["workspace_key"])
    if current and current.get("user_id"):
        return "u-" + str(current["user_id"])

    session_id = request.session.get("session_id")
    if not session_id:
        session_id = str(uuid.uuid4())
        request.session["session_id"] = session_id
    return session_id


def session_state_path(session_id: str) -> str:
    return os.path.join(session_state_dir(), f"{session_id}.json")


def load_session_state(request: Request) -> Dict[str, Any]:
    session_id = ensure_session_id(request)
    path = session_state_path(session_id)

    if not os.path.exists(path):
        state = EMPTY_SESSION_STATE.copy()
        state["shared_dataset"] = EMPTY_SHARED_DATASET.copy()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        state["created_at"] = now
        state["updated_at"] = now
        save_session_state(request, state)
        return state

    try:
        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)
    except Exception:
        state = EMPTY_SESSION_STATE.copy()
        state["shared_dataset"] = EMPTY_SHARED_DATASET.copy()

    if "shared_dataset" not in state or not isinstance(state["shared_dataset"], dict):
        state["shared_dataset"] = EMPTY_SHARED_DATASET.copy()

    if "latest_analysis_report" not in state:
        state["latest_analysis_report"] = None

    if "latest_architecture_report" not in state:
        state["latest_architecture_report"] = None

    if "latest_cleaning_run" not in state:
        state["latest_cleaning_run"] = None

    state.setdefault("review_run_id", None)
    state.setdefault("review_token", None)

    if "created_at" not in state:
        state["created_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if "updated_at" not in state:
        state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return state


def save_session_state(request: Request, state: Dict[str, Any]) -> None:
    session_id = ensure_session_id(request)
    path = session_state_path(session_id)
    # The directory is resolved per call now, so it may not be the one created
    # at import — and a save that fails because the folder is missing would
    # lose the run silently.
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    pending = path + "." + uuid.uuid4().hex + ".tmp"
    try:
        with open(pending, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(pending, path)
    finally:
        if os.path.exists(pending):
            os.remove(pending)


def get_current_shared_dataset(request: Request) -> Optional[Dict[str, Any]]:
    state = load_session_state(request)
    dataset = state.get("shared_dataset") or {}
    if dataset.get("path"):
        return dataset
    return None


def set_current_shared_dataset(request: Request, path: str, source: str) -> Dict[str, Any]:
    state = load_session_state(request)
    state["shared_dataset"] = build_dataset_meta(path, source=source)
    if source != "cleaner_output":
        state["latest_cleaning_run"] = None
        state["review_run_id"] = None
        state["review_token"] = None
    save_session_state(request, state)
    return state["shared_dataset"]


def clear_current_shared_dataset(request: Request) -> None:
    state = load_session_state(request)
    state["shared_dataset"] = EMPTY_SHARED_DATASET.copy()
    state["latest_cleaning_run"] = None
    state["review_run_id"] = None
    state["review_token"] = None
    save_session_state(request, state)


def get_latest_analysis_report(request: Request) -> Optional[Dict[str, Any]]:
    state = load_session_state(request)
    return state.get("latest_analysis_report")


def set_latest_analysis_report(request: Request, report: Dict[str, Any]) -> Dict[str, Any]:
    state = load_session_state(request)
    payload = build_analysis_report_payload(report)
    state["latest_analysis_report"] = payload
    save_session_state(request, state)
    return payload


def get_latest_architecture_report(request: Request) -> Optional[Dict[str, Any]]:
    state = load_session_state(request)
    return state.get("latest_architecture_report")


def set_latest_architecture_report(request: Request, result: Dict[str, Any]) -> Dict[str, Any]:
    state = load_session_state(request)
    payload = build_architecture_report_payload(result)
    state["latest_architecture_report"] = payload
    save_session_state(request, state)
    return payload


# ======================================================
# FILE / DATASET HELPERS
# ======================================================

def save_upload_file(upload_file: UploadFile, folder: str = "datasets", byte_limit: int | None = None) -> str:
    os.makedirs(folder, exist_ok=True)

    filename = os.path.basename((upload_file.filename or "uploaded_file").replace("\\", "/"))
    # A unique prefix prevents users with identically named uploads from overwriting each other.
    dataset_path = os.path.join(folder, f"{uuid.uuid4().hex}_{filename}")

    max_bytes = int(os.getenv("MAX_UPLOAD_BYTES", str(100 * 1024 * 1024)))
    if byte_limit is not None:
        max_bytes = min(max_bytes, byte_limit)
    total = 0
    try:
        with open(dataset_path, "wb") as buffer:
            while chunk := upload_file.file.read(1024 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"Upload exceeds maximum size of {max_bytes} bytes")
                buffer.write(chunk)
    except Exception:
        if os.path.exists(dataset_path):
            os.remove(dataset_path)
        raise

    return dataset_path.replace("\\", "/")


def infer_format_from_path(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    mapping = {
        ".csv": "csv",
        ".tsv": "tsv",
        ".xlsx": "excel",
        ".xls": "excel",
        ".json": "json",
        ".jsonl": "jsonl",
        ".ndjson": "ndjson",
        ".parquet": "parquet",
    }
    return mapping.get(ext, ext.replace(".", "") if ext else "unknown")


def build_dataset_meta(path: str, source: str = "manual_upload") -> Dict[str, Any]:
    filename = os.path.basename(path)
    try:
        size_kb = round(os.path.getsize(path) / 1024, 1)
    except Exception:
        size_kb = None

    return {
        "path": path.replace("\\", "/"),
        "name": filename,
        "source": source,
        "size_kb": size_kb,
        "format": infer_format_from_path(path),
    }


def resolve_dataset_for_analysis(
    request: Request,
    uploaded_file: Optional[UploadFile],
    existing_dataset_path: str
) -> Optional[str]:
    dataset_path = None

    if uploaded_file and uploaded_file.filename:
        dataset_path = save_upload_file(upload_file=uploaded_file)
        set_current_shared_dataset(request, dataset_path, source="manual_upload")
        return dataset_path

    if existing_dataset_path:
        normalized = existing_dataset_path.replace("\\", "/")
        current = get_current_shared_dataset(request)
        if current and current.get("path") == normalized and os.path.isfile(normalized):
            return normalized

    current = get_current_shared_dataset(request)
    if current and current.get("path") and os.path.exists(current["path"]):
        return current["path"]

    return None


# ======================================================
# REPORT HELPERS
# ======================================================

def safe_str(value, default="N/A"):
    if value is None or value == "":
        return default
    return str(value)


def build_analysis_report_payload(report: Dict[str, Any]) -> Dict[str, Any]:
    dataset = report.get("active_dataset") or report.get("shared_dataset") or {}
    narrative = report.get("narrative") or {}
    story = report.get("story") or {}
    kpis = report.get("kpis") or {}
    quality = report.get("data_quality_summary") or {}
    dataset_summary = report.get("dataset_summary") or {}

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "question": report.get("question", ""),
        "intent": report.get("intent", ""),
        "target": report.get("target", ""),
        "dataset_name": dataset.get("name", "Unknown dataset"),
        "dataset_source": dataset.get("source", "Unknown"),
        "dataset_size_kb": dataset.get("size_kb"),
        "direct_answer": report.get("direct_answer", ""),
        "executive_summary": report.get("executive_summary", ""),
        "question_goal": report.get("question_goal", ""),
        "top_insights": report.get("top_insights", []),
        "business_impact": report.get("business_impact", []),
        "recommended_actions": report.get("recommended_actions", []),
        "risks_or_limitations": report.get("risks_or_limitations", []),
        "follow_up_questions": report.get("follow_up_questions", []),
        "drivers": report.get("drivers", []),
        "aggregation": report.get("aggregation", ""),
        "time_column": report.get("time_column", ""),
        "kpis": kpis,
        "quality": quality,
        "dataset_summary": dataset_summary,
        "narrative_title": narrative.get("title", ""),
        "narrative_summary": narrative.get("summary", ""),
        "narrative_paragraphs": narrative.get("paragraphs", []),
        "story_title": story.get("title", ""),
        "story_headline": story.get("headline", ""),
        "story_points": story.get("key_points", []),
        "story_business_view": story.get("business_view", []),
        "raw_report": report,
    }


def build_architecture_report_payload(result: Dict[str, Any]) -> Dict[str, Any]:
    dataset = result.get("shared_dataset") or {}

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dataset_name": dataset.get("name", "No shared dataset"),
        "dataset_source": dataset.get("source", "Unknown"),
        "dataset_size_kb": dataset.get("size_kb"),
        "data_contract": result.get("data_contract", ""),
        "pipeline_architecture": result.get("pipeline_architecture", ""),
        "storage": result.get("storage", ""),
        "orchestration": result.get("orchestration", ""),
        "security": result.get("security", ""),
        "cost": result.get("cost", ""),
        "diagram": result.get("diagram", ""),
        "raw_result": result,
    }


def build_analysis_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# Analysis Report",
        "",
        f"**Generated at:** {safe_str(report.get('generated_at'))}",
        f"**Dataset:** {safe_str(report.get('dataset_name'))}",
        f"**Dataset source:** {safe_str(report.get('dataset_source'))}",
        f"**Question:** {safe_str(report.get('question'))}",
        f"**Intent:** {safe_str(report.get('intent'))}",
        f"**Target:** {safe_str(report.get('target'))}",
        "",
        "## Direct Answer",
        safe_str(report.get("direct_answer"), ""),
        "",
        "## Executive Summary",
        safe_str(report.get("executive_summary"), ""),
        "",
        "## Business Goal",
        safe_str(report.get("question_goal"), ""),
        "",
        "## Top Insights",
    ]

    insights = report.get("top_insights") or []
    if insights:
        for item in insights:
            title = safe_str(item.get("title"), "Insight")
            value = safe_str(item.get("value"), "")
            detail = safe_str(item.get("detail"), "")
            lines.append(f"- **{title}:** {value} — {detail}")
    else:
        lines.append("- No insights available.")

    lines.extend(["", "## KPI Summary"])
    kpis = report.get("kpis") or {}
    if kpis:
        for key, value in kpis.items():
            lines.append(f"- **{key}:** {value}")
    else:
        lines.append("- No KPI data available.")

    lines.extend(["", "## Business Impact"])
    impacts = report.get("business_impact") or []
    if impacts:
        for item in impacts:
            lines.append(f"- {item}")
    else:
        lines.append("- No business impact notes available.")

    lines.extend(["", "## Recommended Actions"])
    actions = report.get("recommended_actions") or []
    if actions:
        for item in actions:
            lines.append(f"- {item}")
    else:
        lines.append("- No recommended actions available.")

    lines.extend(["", "## Risks and Limitations"])
    risks = report.get("risks_or_limitations") or []
    if risks:
        for item in risks:
            lines.append(f"- {item}")
    else:
        lines.append("- No risks or limitations available.")

    lines.extend(["", "## Narrative"])
    lines.append(safe_str(report.get("narrative_summary"), ""))

    for paragraph in report.get("narrative_paragraphs") or []:
        lines.extend(["", paragraph])

    lines.extend(["", "## Story"])
    if report.get("story_headline"):
        lines.append(report["story_headline"])

    for point in report.get("story_points") or []:
        lines.append(f"- {point}")

    for paragraph in report.get("story_business_view") or []:
        lines.extend(["", paragraph])

    lines.extend(["", "## Follow-up Questions"])
    followups = report.get("follow_up_questions") or []
    if followups:
        for item in followups:
            lines.append(f"- {item}")
    else:
        lines.append("- No follow-up questions available.")

    return "\n".join(lines)


def build_architecture_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# Architecture Report",
        "",
        f"**Generated at:** {safe_str(report.get('generated_at'))}",
        f"**Dataset:** {safe_str(report.get('dataset_name'))}",
        f"**Dataset source:** {safe_str(report.get('dataset_source'))}",
        "",
        "## Data Contract",
        safe_str(report.get("data_contract"), ""),
        "",
        "## Ingestion Strategy",
        safe_str(report.get("pipeline_architecture"), ""),
        "",
        "## Storage Layout",
        safe_str(report.get("storage"), ""),
        "",
        "## Orchestration",
        safe_str(report.get("orchestration"), ""),
        "",
        "## Security and Governance",
        safe_str(report.get("security"), ""),
        "",
        "## Cost Estimation",
        safe_str(report.get("cost"), ""),
        "",
        "## Diagram",
        "```mermaid",
        safe_str(report.get("diagram"), ""),
        "```",
    ]
    return "\n".join(lines)


# ======================================================
# PAGE ROUTES
# ======================================================

@app.get("/")
async def home(request: Request):
    ensure_session_id(request)
    if os.path.isfile("frontend/dist/index.html"):
        return RedirectResponse("/studio/", status_code=307)
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "request": request,
            "shared_dataset": get_current_shared_dataset(request),
        }
    )


@app.get("/home")
async def home_alt(request: Request):
    ensure_session_id(request)
    if os.path.isfile("frontend/dist/index.html"):
        return RedirectResponse("/studio/", status_code=307)
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "request": request,
            "shared_dataset": get_current_shared_dataset(request),
        }
    )


@app.get("/analyst")
async def analyst_page(request: Request):
    ensure_session_id(request)
    shared_dataset = get_current_shared_dataset(request)
    return templates.TemplateResponse(
        request,
        "analyst.html",
        {
            "request": request,
            "preloaded_dataset": shared_dataset,
            "shared_dataset": shared_dataset,
        }
    )


@app.get("/engineer")
async def engineer_page(request: Request):
    ensure_session_id(request)
    return templates.TemplateResponse(
        request,
        "engineer.html",
        {
            "request": request,
            "result": None,
            "session_cleaning_summary": load_session_state(request).get("latest_cleaning_run"),
            "shared_dataset": get_current_shared_dataset(request),
        }
    )


@app.get("/clean")
async def clean_page(request: Request):
    ensure_session_id(request)
    return templates.TemplateResponse(
        request,
        "engineer.html",
        {
            "request": request,
            "result": None,
            "session_cleaning_summary": load_session_state(request).get("latest_cleaning_run"),
            "business_requirements": "",
            "shared_dataset": get_current_shared_dataset(request),
        }
    )


@app.get("/architect")
async def architect_page(request: Request):
    ensure_session_id(request)
    return templates.TemplateResponse(
        request,
        "architect.html",
        {
            "request": request,
            "result": None,
            "shared_dataset": get_current_shared_dataset(request),
        }
    )


@app.get("/analysis-report")
async def analysis_report_page(request: Request):
    ensure_session_id(request)
    report = get_latest_analysis_report(request)
    return templates.TemplateResponse(
        request,
        "analysis_report.html",
        {
            "request": request,
            "report": report,
            "shared_dataset": get_current_shared_dataset(request),
        }
    )


@app.get("/architecture-report")
async def architecture_report_page(request: Request):
    ensure_session_id(request)
    report = get_latest_architecture_report(request)
    return templates.TemplateResponse(
        request,
        "architecture_report.html",
        {
            "request": request,
            "report": report,
            "shared_dataset": get_current_shared_dataset(request),
        }
    )


# ======================================================
# SHARED DATASET ENDPOINTS
# ======================================================

@app.get("/shared-dataset")
async def shared_dataset_status(request: Request):
    ensure_session_id(request)
    dataset = get_current_shared_dataset(request)
    return JSONResponse({"shared_dataset": dataset})


@app.post("/set-shared-dataset")
async def set_shared_dataset_endpoint(
    request: Request,
    dataset_path: str = Form(...),
    dataset_source: str = Form("manual_set")
):
    ensure_session_id(request)
    normalized = dataset_path.replace("\\", "/")

    current = get_current_shared_dataset(request)
    if not current or current.get("path") != normalized or not os.path.isfile(normalized):
        return JSONResponse(
            {"error": "Dataset is unavailable in this session."},
            status_code=400
        )

    shared = set_current_shared_dataset(request, normalized, source=dataset_source)
    return JSONResponse(
        {
            "status": "ok",
            "shared_dataset": shared
        }
    )


@app.post("/clear-shared-dataset")
async def clear_shared_dataset_endpoint(request: Request):
    ensure_session_id(request)
    clear_current_shared_dataset(request)
    return JSONResponse({"status": "cleared"})


@app.post("/use-shared-dataset-for-analysis")
async def use_shared_dataset_for_analysis(request: Request):
    ensure_session_id(request)
    current = get_current_shared_dataset(request)
    if not current or not current.get("path") or not os.path.exists(current["path"]):
        return JSONResponse(
            {"error": "No shared dataset is currently available."},
            status_code=400
        )
    return RedirectResponse(url="/analyst", status_code=303)


@app.post("/use-shared-dataset-for-architecture")
async def use_shared_dataset_for_architecture(request: Request):
    ensure_session_id(request)
    current = get_current_shared_dataset(request)
    if not current or not current.get("path") or not os.path.exists(current["path"]):
        return JSONResponse(
            {"error": "No shared dataset is currently available."},
            status_code=400
        )
    return RedirectResponse(url="/architect", status_code=303)


# ======================================================
# REPORT DOWNLOAD ENDPOINTS
# ======================================================

@app.get("/download-cleaned-dataset")
async def download_cleaned_dataset(request: Request):
    shared = get_current_shared_dataset(request) or {}
    path = shared.get("path")
    root = os.path.realpath("outputs/cleaner/cleaned_files")
    if (shared.get("source") != "cleaner_output" or not path
            or not os.path.realpath(path).startswith(root + os.sep)
            or not os.path.isfile(path)):
        return PlainTextResponse("No cleaned dataset available in this session.", status_code=404)
    return FileResponse(path, filename=os.path.basename(path), media_type="application/octet-stream")


@app.get("/download-analysis-report")
async def download_analysis_report(request: Request):
    ensure_session_id(request)
    report = get_latest_analysis_report(request)
    if not report:
        return PlainTextResponse("No analysis report available yet.", status_code=404)

    markdown = build_analysis_markdown(report)
    headers = {
        "Content-Disposition": "attachment; filename=analysis_report.md"
    }
    return PlainTextResponse(markdown, headers=headers)


@app.get("/download-architecture-report")
async def download_architecture_report(request: Request):
    ensure_session_id(request)
    report = get_latest_architecture_report(request)
    if not report:
        return PlainTextResponse("No architecture report available yet.", status_code=404)

    markdown = build_architecture_markdown(report)
    headers = {
        "Content-Disposition": "attachment; filename=architecture_report.md"
    }
    return PlainTextResponse(markdown, headers=headers)


# ======================================================
# ANALYSIS ENDPOINTS
# ======================================================

@app.post("/analyze")
async def analyze_dataset(
    request: Request,
    file: Optional[UploadFile] = File(None),
    question: str = Form(...),
    question_history: str = Form("[]"),
    existing_dataset_path: str = Form("")
):
    ensure_session_id(request)

    try:
        dataset_path = resolve_dataset_for_analysis(
            request=request,
            uploaded_file=file,
            existing_dataset_path=existing_dataset_path
        )

        if not dataset_path:
            return JSONResponse(
                {"error": "No dataset available. Please upload a dataset first."},
                status_code=400
            )

        try:
            parsed_history = json.loads(question_history)
            if not isinstance(parsed_history, list):
                parsed_history = []
        except Exception:
            parsed_history = []

        parsed_history = [
            str(item).strip()
            for item in parsed_history
            if str(item).strip()
        ]

        report = run_agentic_analysis_pipeline(
            dataset_path=dataset_path,
            question=question,
            question_history=parsed_history
        )

        current_meta = get_current_shared_dataset(request) or build_dataset_meta(
            dataset_path,
            source="manual_upload"
        )

        report["active_dataset"] = current_meta
        report["shared_dataset"] = current_meta

        set_latest_analysis_report(request, report)

        return JSONResponse(report)

    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/use-cleaned-for-analysis")
async def use_cleaned_for_analysis(
    request: Request,
    cleaned_file_path: str = Form(...)
):
    ensure_session_id(request)
    normalized = cleaned_file_path.replace("\\", "/")

    current = get_current_shared_dataset(request)
    if not current or current.get("path") != normalized or not os.path.isfile(normalized):
        return JSONResponse(
            {"error": "Cleaned dataset is unavailable in this session."},
            status_code=400
        )

    set_current_shared_dataset(request, normalized, source="cleaner_output")
    return RedirectResponse(url="/analyst", status_code=303)


# ======================================================
# CLEANING REVIEW / EXPLICIT APPROVAL (WHITESPACE ONLY)
# ======================================================

@app.get("/clean/review")
async def show_cleaning_review(request: Request):
    if not approval_permitted():
        return PlainTextResponse("Approvals disabled for this account.", status_code=403)
    state = load_session_state(request)
    run_id = state.get("review_run_id")
    token = state.get("review_token")
    summary = state.get("latest_cleaning_run") or {}
    current = state.get("shared_dataset") or {}
    if not run_id or summary.get("run_id") != run_id or not current.get("path"):
        return PlainTextResponse("No active cleaning review in this session.", status_code=404)
    try:
        review = review_page_data(run_id, ensure_session_id(request), token)
    except (ValueError, OSError, KeyError) as error:
        return templates.TemplateResponse(
            request, "cleaner_review.html",
            {"request": request, "review": None, "error": str(error),
             "shared_dataset": get_current_shared_dataset(request)},
            status_code=409,
        )
    review["token"] = token
    review["events"] = list_run_events(run_id, ensure_session_id(request))
    return templates.TemplateResponse(
        request, "cleaner_review.html",
        {"request": request, "review": review, "error": None,
         "shared_dataset": get_current_shared_dataset(request)},
        headers={"Cache-Control": "no-store"},
    )


class ReviewBlocked(Exception):
    """A review approval or rollback was rejected; carries the HTTP status to report."""
    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


def perform_review_apply(request: Request, run_id: str, rule_fingerprint: str,
                         review_token: str, confirm: str) -> None:
    if not approval_permitted():
        raise ReviewBlocked("Approvals disabled for this account.", 403)
    state = load_session_state(request)
    current = get_current_shared_dataset(request) or {}
    summary = state.get("latest_cleaning_run") or {}
    if (confirm != "yes" or run_id != state.get("review_run_id")
            or run_id != summary.get("run_id")
            or review_token != state.get("review_token")
            or not current.get("path") or current.get("source") != "cleaner_output"):
        raise ReviewBlocked("Review approval is missing or stale.")
    try:
        result = approve_trim(
            run_id=run_id, session_id=ensure_session_id(request),
            token=review_token, fingerprint=rule_fingerprint,
            current_dataset_path=current["path"],
        )
    except (ValueError, OSError, KeyError, TypeError) as error:
        raise ReviewBlocked("Approval blocked: " + str(error))
    # The output changed and passed round-trip validation. Update the session
    # dataset so download/analysis and React point to the reviewed version.
    state["shared_dataset"] = build_dataset_meta(result["output_path"], source="cleaner_output")
    summary = dict(summary)
    summary["can_rollback"] = True
    summary["approved_steps"] = result["approved_steps"]
    summary["approved_cells"] = result["approved_cells"]
    summary["output_format"] = result["output_format"]
    summary["reviewable_steps"] = result["pending_reviewable"]
    summary["can_approve"] = bool(result["pending_reviewable"])
    summary["applied_steps"] = int(summary["applied_steps"]) + 1
    summary["review_required_steps"] = max(0, int(summary["review_required_steps"]) - 1)
    summary["changes_applied"] = True
    summary["status"] = "validated_pending_review" if summary["review_required_steps"] else "validated"
    summary["headline"] = "Validated output — reviewed correction applied"
    summary["description"] = (
        f"{result['changed_cells']} cells changed by an explicitly approved rule. "
        "Declared checks describe the original source; other deferred recommendations remain unchanged."
    )
    state["latest_cleaning_run"] = summary
    state["review_token"] = result["token"]
    save_session_state(request, state)


@app.post("/clean/review/apply")
async def approve_cleaning_review(
    request: Request,
    run_id: str = Form(...),
    rule_fingerprint: str = Form(...),
    review_token: str = Form(...),
    confirm: str = Form(""),
):
    try:
        perform_review_apply(request, run_id, rule_fingerprint, review_token, confirm)
    except ReviewBlocked as error:
        return PlainTextResponse(str(error), status_code=error.status_code)
    return RedirectResponse("/clean/review?applied=1", status_code=303)


# ======================================================
# CLEANING ENDPOINTS
# ======================================================

@app.get("/clean/large")
async def streaming_cleaner_page(request: Request):
    from engineer_runtime.streaming_validation import streaming_limits
    state = load_session_state(request)
    return templates.TemplateResponse(request, "cleaner_large.html", {
        "request": request, "limits": streaming_limits(), "scan": state.get("latest_stream_scan"),
        "error": None, "shared_dataset": get_current_shared_dataset(request),
    }, headers={"Cache-Control": "no-store"})


@app.post("/clean/large")
async def streaming_cleaner_scan(
    request: Request, dataset: UploadFile = File(...),
    separator: str = Form(","), text_encoding: str = Form("utf-8-sig"),
    business_keys: str = Form(""), range_column: str = Form(""),
    range_min: str = Form(""), range_max: str = Form(""),
):
    from engineer_runtime.streaming_validation import scan_delimited, streaming_limits
    import tempfile
    from starlette.concurrency import run_in_threadpool
    # A private, session-scoped metadata report; never set it as shared data.
    session = ensure_session_id(request)
    root = os.path.join(session_state_dir(), "stream_reports")
    os.makedirs(root, exist_ok=True)
    report = os.path.join(root, f"{session}_{uuid.uuid4().hex}.csv")
    state = load_session_state(request)
    try:
        if os.path.splitext(dataset.filename or "")[1].lower() not in {".csv", ".tsv"}:
            raise ValueError("Streaming validation supports CSV and TSV only")
        with tempfile.TemporaryDirectory() as tmp:
            path = save_upload_file(dataset, folder=tmp, byte_limit=streaming_limits()["file_bytes"])
            scan = await run_in_threadpool(scan_delimited, path, report,
                separator="\t" if separator == "tab" else separator, encoding=text_encoding,
                keys_json=business_keys, range_column=range_column, minimum=range_min, maximum=range_max)
        # Reload state so unrelated completed actions are not overwritten.
        state = load_session_state(request)
        previous = state.get("stream_report_path")
        state["latest_stream_scan"] = scan
        state["stream_report_path"] = report
        save_session_state(request, state)
        if previous and previous != report and os.path.realpath(previous).startswith(os.path.realpath(root) + os.sep):
            try:
                os.remove(previous)
            except OSError:
                pass
        return RedirectResponse("/clean/large", status_code=303)
    except Exception as error:
        if os.path.isfile(report):
            os.remove(report)
        logger.warning("Streaming scan rejected: %s", type(error).__name__)
        return templates.TemplateResponse(request, "cleaner_large.html", {
            "request": request, "limits": streaming_limits(), "scan": state.get("latest_stream_scan"),
            "error": str(error) if isinstance(error, ValueError) else "Streaming scan failed",
            "shared_dataset": get_current_shared_dataset(request),
        }, status_code=422, headers={"Cache-Control": "no-store"})
    finally:
        await dataset.close()


def cleaner_job_owner(request):
    from engineer_runtime.cleaner_jobs import owner_id
    return owner_id(ensure_session_id(request), request.session.get("account_owner", ""))


@app.get("/clean/jobs")
async def cleaner_jobs_page(request: Request):
    from engineer_runtime.cleaner_jobs import recent
    owner = cleaner_job_owner(request)
    if not request.session.get("job_review_token"):
        request.session["job_review_token"] = secrets.token_urlsafe(32)
    return templates.TemplateResponse(request, "cleaner_jobs.html", {
        "request": request, "jobs": recent(owner),
        "review_token": request.session["job_review_token"],
        "shared_dataset": get_current_shared_dataset(request),
    }, headers={"Cache-Control": "no-store"})


@app.post("/clean/jobs")
async def enqueue_cleaner_scan(
    request: Request, dataset: UploadFile = File(...),
    separator: str = Form(","), text_encoding: str = Form("utf-8-sig"),
    business_keys: str = Form(""), range_column: str = Form(""),
    range_min: str = Form(""), range_max: str = Form(""),
):
    from engineer_runtime.cleaner_jobs import enqueue, root
    from engineer_runtime.streaming_validation import streaming_limits
    path = None
    try:
        if os.path.splitext(dataset.filename or "")[1].lower() not in {".csv", ".tsv"}:
            raise ValueError("Queued validation supports CSV and TSV only")
        path = save_upload_file(dataset, folder=str(root()), byte_limit=streaming_limits()["file_bytes"])
        ident = enqueue(cleaner_job_owner(request), path, {
            "separator": "\t" if separator == "tab" else separator,
            "encoding": text_encoding, "keys_json": business_keys,
            "range_column": range_column, "minimum": range_min, "maximum": range_max,
        })
    except Exception as error:
        if path and os.path.isfile(path):
            os.remove(path)
        logger.warning("Cleaner job submission rejected: %s", type(error).__name__)
        return PlainTextResponse("Job submission rejected; check file type, size and queue capacity.", status_code=422)
    finally:
        await dataset.close()
    return RedirectResponse("/clean/jobs", status_code=303)


@app.post("/clean/jobs/correction")
async def enqueue_cleaner_correction(
    request: Request, dataset: UploadFile = File(...),
    separator: str = Form(","), text_encoding: str = Form("utf-8-sig"),
    business_keys: str = Form(""), remove_duplicates: bool = Form(False),
    fill_column: str = Form(""), fill_value: str = Form(""),
    confirm: str = Form(""),
):
    from engineer_runtime.cleaner_jobs import enqueue, root
    from engineer_runtime.streaming_validation import streaming_limits
    if not approval_permitted() or confirm != "yes":
        await dataset.close()
        return PlainTextResponse("Approver permission and explicit rule confirmation required.", status_code=403)
    path = None
    try:
        if os.path.splitext(dataset.filename or "")[1].lower() not in {".csv", ".tsv"}:
            raise ValueError("Only CSV and TSV supported")
        path = save_upload_file(dataset, folder=str(root()), byte_limit=streaming_limits()["file_bytes"])
        enqueue(cleaner_job_owner(request), path, {
            "kind": "correction_preview", "separator": "\t" if separator == "tab" else separator,
            "encoding": text_encoding, "keys_json": business_keys,
            "remove_duplicates": remove_duplicates, "fill_column": fill_column, "fill_value": fill_value,
        })
    except Exception as error:
        if path and os.path.isfile(path):
            os.remove(path)
        logger.warning("Cleaner correction submission rejected: %s", type(error).__name__)
        return PlainTextResponse("Correction preview submission rejected.", status_code=422)
    finally:
        await dataset.close()
    return RedirectResponse("/clean/jobs", status_code=303)


@app.post("/clean/jobs/{job_id}/approve")
async def approve_cleaner_job(request: Request, job_id: str, output_hash: str = Form(""),
                              review_token: str = Form(""), confirm: str = Form("")):
    from engineer_runtime.cleaner_jobs import approve_correction
    expected = request.session.get("job_review_token", "")
    if not approval_permitted():
        return PlainTextResponse("Approver role required.", status_code=403)
    if confirm != "yes" or not expected or not secrets.compare_digest(expected, review_token):
        return PlainTextResponse("Explicit review confirmation required.", status_code=409)
    try:
        approve_correction(cleaner_job_owner(request), job_id, output_hash)
    except (ValueError, OSError, KeyError):
        return PlainTextResponse("Approval rejected: missing, stale or changed preview.", status_code=409)
    return RedirectResponse("/clean/jobs", status_code=303)


@app.get("/clean/jobs/{job_id}/output")
async def download_cleaner_job_output(request: Request, job_id: str):
    from engineer_runtime.cleaner_jobs import correction_path
    path = correction_path(cleaner_job_owner(request), job_id)
    if not path:
        return PlainTextResponse("Approved output not found.", status_code=404)
    return FileResponse(path, filename="reviewed_dataset.parquet", media_type="application/octet-stream",
                        headers={"Cache-Control": "no-store"})


@app.get("/api/clean/jobs")
async def cleaner_jobs_status(request: Request):
    from engineer_runtime.cleaner_jobs import recent
    return JSONResponse({"jobs": recent(cleaner_job_owner(request))}, headers={"Cache-Control": "no-store"})


@app.post("/clean/jobs/{job_id}/cancel")
async def cleaner_job_cancel(request: Request, job_id: str, confirm: str = Form("")):
    from engineer_runtime.cleaner_jobs import cancel
    if confirm != "yes":
        return PlainTextResponse("Cancellation requires confirmation.", status_code=409)
    if cancel(cleaner_job_owner(request), job_id) is None:
        return PlainTextResponse("Job not found.", status_code=404)
    return RedirectResponse("/clean/jobs", status_code=303)


@app.get("/clean/jobs/{job_id}/report")
async def cleaner_job_report(request: Request, job_id: str):
    from engineer_runtime.cleaner_jobs import report_path
    path = report_path(cleaner_job_owner(request), job_id)
    if not path:
        return PlainTextResponse("Report unavailable: it may be missing, expired, changed, or outside this session.", status_code=404)
    return FileResponse(path, filename="quarantine_index.csv", media_type="text/csv",
                        headers={"Cache-Control": "no-store"})


@app.get("/clean/large/report")
async def download_stream_report(request: Request):
    state = load_session_state(request)
    path = state.get("stream_report_path")
    root = os.path.realpath(os.path.join(session_state_dir(), "stream_reports"))
    if not path or not os.path.realpath(path).startswith(root + os.sep) or not os.path.isfile(path):
        return PlainTextResponse("No streaming report in this session.", status_code=404)
    return FileResponse(path, filename="quarantine_index.csv", media_type="text/csv",
                        headers={"Cache-Control": "no-store"})


def perform_review_rollback(request: Request, run_id: str, review_token: str, confirm: str) -> None:
    if not approval_permitted():
        raise ReviewBlocked("Approvals disabled for this account.", 403)
    state = load_session_state(request)
    current = state.get("shared_dataset") or {}
    summary = dict(state.get("latest_cleaning_run") or {})
    if (confirm != "yes" or run_id != state.get("review_run_id")
            or run_id != summary.get("run_id") or review_token != state.get("review_token")
            or current.get("source") != "cleaner_output" or not current.get("path")):
        raise ReviewBlocked("Rollback confirmation is missing or stale.")
    try:
        result = rollback_review(run_id, ensure_session_id(request), review_token, current["path"])
    except (ValueError, OSError, KeyError, TypeError) as error:
        raise ReviewBlocked("Rollback blocked: " + str(error))
    # Publish the restored file and its matching session summary together.
    state["shared_dataset"] = build_dataset_meta(result["output_path"], source="cleaner_output")
    summary["applied_steps"] = max(0, int(summary["applied_steps"]) - result["reverted_steps"])
    summary["review_required_steps"] = int(summary["review_required_steps"]) + result["reverted_steps"]
    summary["approved_steps"] = summary["approved_cells"] = summary["reviewable_steps"] = 0
    summary["can_approve"] = summary["can_rollback"] = False
    summary["rolled_back"] = True
    summary["changes_applied"] = bool(summary["applied_steps"])
    summary["output_format"] = result["output_format"]
    summary["status"] = "validated_pending_review" if summary["review_required_steps"] else "validated"
    summary["headline"] = "Reviewed corrections rolled back"
    summary["description"] = "Original validated export restored. Earlier automatic casts remain. This review is closed; rerun cleaning to request new corrections."
    state["latest_cleaning_run"] = summary
    state["review_token"] = result["token"]
    save_session_state(request, state)


@app.post("/clean/review/rollback")
async def restore_cleaning_review(
    request: Request,
    run_id: str = Form(...),
    review_token: str = Form(...),
    confirm: str = Form(""),
):
    try:
        perform_review_rollback(request, run_id, review_token, confirm)
    except ReviewBlocked as error:
        return PlainTextResponse(str(error), status_code=error.status_code)
    return RedirectResponse("/clean/review?rolled_back=1", status_code=303)


CONTRACT_FIELDS = ("decimal_column", "decimal_precision", "decimal_scale", "category_column",
                   "category_allowed", "category_mappings", "missing_column", "missing_placeholders",
                   "missing_required", "business_keys", "range_column", "range_min", "range_max",
                   "allow_ai_planner", "enable_reviewed_corrections")


def perform_clean(request: Request, dataset: UploadFile, business_requirements: str,
                  text_encoding: str, date_column: str, date_format: str,
                  contract_config: Dict[str, Any]) -> Dict[str, Any]:
    """Shared by the Jinja page and the JSON API. Raises on any rejected input."""
    dataset_path = None
    cleaned_path = None
    try:
        dataset_path = save_upload_file(dataset, byte_limit=cleaner_limits()['max_file_bytes'])

        result = run_cleaning_pipeline(
            dataset_path=dataset_path,
            business_requirements=business_requirements,
            text_encoding=text_encoding,
            date_column=date_column,
            date_format=date_format,
            business_contracts=contract_config,
            allow_ai_planner=bool(contract_config.get("allow_ai_planner")),
        )

        cleaned_path = result.get("cleaned_file_path")
        if not cleaned_path or not os.path.isfile(cleaned_path):
            raise ValueError("Validated output is missing; review was not registered")
        review = register_review(
            run_id=result["cleaning_audit"]["run_id"],
            session_id=ensure_session_id(request),
            source_path=result["original_dataset_path"],
            output_path=cleaned_path,
            steps=result["reviewable_suggestions"],
            source_hash=result["source_sha256"],
        )
        result["cleaning_summary"]["review_executable"] = review["reviewable_steps"] > 0
        result["cleaning_summary"]["reviewable_steps"] = review["reviewable_steps"]
        set_current_shared_dataset(request, cleaned_path, source="cleaner_output")
        result["cleaning_ui"] = build_cleaning_run_status(result)
        state = load_session_state(request)
        state["latest_cleaning_run"] = result["cleaning_ui"]
        state["review_run_id"] = result["cleaning_audit"]["run_id"]
        state["review_token"] = review["token"]
        save_session_state(request, state)
        return result
    except Exception as e:
        # A rejected input must not become the session's active dataset.
        # Do not retain the failed upload on disk.
        if dataset_path and os.path.isfile(dataset_path):
            try:
                os.remove(dataset_path)
            except OSError:
                pass
        state = load_session_state(request)
        state["latest_cleaning_run"] = build_failed_cleaning_run()
        state["review_run_id"] = None
        state["review_token"] = None
        save_session_state(request, state)
        logger.warning("Cleaner attempt rejected: %s", type(e).__name__)
        active = get_current_shared_dataset(request) or {}
        if cleaned_path and cleaned_path != active.get("path") and os.path.isfile(cleaned_path):
            try:
                os.remove(cleaned_path)
            except OSError:
                logger.warning("Unpublished Cleaner output cleanup failed")
        raise


@app.post("/clean")
async def clean_dataset(
    request: Request,
    dataset: UploadFile = File(...),
    business_requirements: str = Form(""),
    text_encoding: str = Form("utf-8-sig"),
    date_column: str = Form(""),
    date_format: str = Form(""),
    decimal_column: str = Form(""),
    decimal_precision: str = Form(""),
    decimal_scale: str = Form(""),
    category_column: str = Form(""),
    category_allowed: str = Form(""),
    category_mappings: str = Form(""),
    missing_column: str = Form(""),
    missing_placeholders: str = Form(""),
    missing_required: bool = Form(False),
    business_keys: str = Form(""),
    range_column: str = Form(""),
    range_min: str = Form(""),
    range_max: str = Form(""),
    allow_ai_planner: bool = Form(False),
    enable_reviewed_corrections: bool = Form(False),
):
    ensure_session_id(request)
    contract_config = {
        "decimal_column": decimal_column,
        "decimal_precision": decimal_precision,
        "decimal_scale": decimal_scale,
        "category_column": category_column,
        "category_allowed": category_allowed,
        "category_mappings": category_mappings,
        "missing_column": missing_column,
        "missing_placeholders": missing_placeholders,
        "missing_required": missing_required,
        "business_keys": business_keys,
        "range_column": range_column,
        "range_min": range_min,
        "range_max": range_max,
        "allow_ai_planner": allow_ai_planner,
        "enable_reviewed_corrections": enable_reviewed_corrections,
    }
    page_context = {
        "business_requirements": business_requirements,
        "text_encoding": text_encoding,
        "date_column": date_column,
        "date_format": date_format,
        "contract_config": contract_config,
    }
    try:
        result = perform_clean(request, dataset, business_requirements, text_encoding,
                               date_column, date_format, contract_config)
        return templates.TemplateResponse(
            request,
            "engineer.html",
            {
                "request": request,
                "result": result,
                **page_context,
                "shared_dataset": get_current_shared_dataset(request),
            }
        )
    except Exception as e:
        return templates.TemplateResponse(
            request,
            "engineer.html",
            {
                "request": request,
                "result": {"status": "error", "report": {"error": str(e)}},
                **page_context,
                "shared_dataset": get_current_shared_dataset(request),
            },
            status_code=422,
        )


# ======================================================
# ARCHITECTURE ENDPOINTS
# ======================================================

def perform_design(request: Request, requirements: str, dataset: Optional[UploadFile],
                   existing_dataset_path: str) -> Dict[str, Any]:
    """Shared by the Jinja page and the JSON API. Raises on pipeline failure."""
    dataset_profile = {}
    shared_meta = get_current_shared_dataset(request)

    dataset_path = None

    if dataset and dataset.filename:
        dataset_path = save_upload_file(dataset)
        set_current_shared_dataset(request, dataset_path, source="manual_upload_architecture")
    elif existing_dataset_path:
        normalized = existing_dataset_path.replace("\\", "/")
        if shared_meta and shared_meta.get("path") == normalized and os.path.isfile(normalized):
            dataset_path = normalized
    elif shared_meta and shared_meta.get("path") and os.path.exists(shared_meta["path"]):
        dataset_path = shared_meta["path"]

    if dataset_path:
        try:
            from agents.engineer_agents.dataset_profiler import DatasetProfilerAgent
            profiler = DatasetProfilerAgent(dataset_path)
            profile_result = profiler.run()
            dataset_profile = profile_result.get("profile", {})
        except Exception as profile_err:
            print(f"Dataset profiling skipped: {profile_err}")

    result = run_architect_pipeline(
        business_requirements=requirements,
        dataset_profile=dataset_profile,
        enable_web_search=True
    )

    result["pipeline_architecture"] = result.get("ingestion_strategy", "")
    result["security"] = result.get("security_governance", "")
    result["cost"] = result.get("cost_estimation", "")
    result["diagram"] = result.get("mermaid_diagram", "")
    result["data_contract"] = result.get("data_contract", "")
    result["storage"] = result.get("storage_layout", "")
    result["orchestration"] = result.get("orchestration", "")
    result["shared_dataset"] = get_current_shared_dataset(request)

    set_latest_architecture_report(request, result)
    return result


@app.post("/design")
async def design_architecture(
    request: Request,
    requirements: str = Form(""),
    schemas: str = Form(""),
    dataset: Optional[UploadFile] = File(None),
    existing_dataset_path: str = Form("")
):
    ensure_session_id(request)

    try:
        result = perform_design(request, requirements, dataset, existing_dataset_path)
        return templates.TemplateResponse(
            request,
            "architect.html",
            {
                "request": request,
                "result": result,
                "shared_dataset": get_current_shared_dataset(request),
            }
        )

    except Exception as e:
        error_result = {
            "status": "error",
            "pipeline_architecture": f"Error: {str(e)}",
            "security": "",
            "cost": "",
            "diagram": "",
            "data_contract": "",
            "storage": "",
            "orchestration": "",
            "shared_dataset": get_current_shared_dataset(request),
        }

        return templates.TemplateResponse(
            request,
            "architect.html",
            {
                "request": request,
                "result": error_result,
                "shared_dataset": get_current_shared_dataset(request),
            }
        )


# ======================================================
# FULL SYSTEM ENDPOINT
# ======================================================

@app.post("/run-full-system")
async def run_full_system(
    request: Request,
    file: UploadFile = File(...),
    requirements: str = Form(""),
    schemas: str = Form(""),
    enable_web_search: bool = Form(True)
):
    ensure_session_id(request)

    try:
        dataset_path = save_upload_file(file)
        set_current_shared_dataset(request, dataset_path, source="full_system_upload")

        result = run_full_pipeline(
            dataset_path=dataset_path,
            requirements_text=requirements,
            schemas_text=schemas,
            enable_web_search=enable_web_search
        )

        result["shared_dataset"] = get_current_shared_dataset(request)
        return JSONResponse(result)

    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


# ======================================================
# OPTIONAL DEBUG ENDPOINT
# ======================================================

@app.get("/session-debug")
async def session_debug(request: Request):
    if os.getenv("ENVIRONMENT", "").lower() != "development":
        return PlainTextResponse("Not found", status_code=404)
    state = load_session_state(request)
    return JSONResponse({
        "session_id": ensure_session_id(request),
        "state": state,
    })

# ======================================================
# REACT DATA STUDIO (READ-ONLY OVERVIEW)
# ======================================================


@app.post("/api/studio/clear-dataset")
async def studio_clear_dataset(request: Request):
    """Clear only the current session's shared-dataset selection."""
    ensure_session_id(request)
    clear_current_shared_dataset(request)
    return JSONResponse({"status": "cleared"}, headers={"Cache-Control": "no-store"})


@app.get("/api/studio/overview")
async def studio_overview(request: Request):
    """Return session-scoped facts, never invented KPIs or raw dataset rows."""
    state = load_session_state(request)
    current = state.get("shared_dataset") or {}
    dataset = None
    diagnostics = []
    message = None
    path = current.get("path")
    if path and os.path.isfile(path):
        dataset = {
            "name": current.get("name") or os.path.basename(path),
            "format": current.get("format"),
            "size_kb": current.get("size_kb"),
            "rows": None,
            "columns": None,
            "duplicate_rows": None,
            "missing_pct": None,
        }
        try:
            if os.path.getsize(path) > 25 * 1024 * 1024:
                message = "Profiling is skipped above 25 MB to keep the dashboard responsive."
            else:
                import pandas as pd
                from data_access.loaders import load_dataset
                frame = load_dataset(path).dataframe
                dataset["rows"] = int(len(frame))
                dataset["columns"] = int(len(frame.columns))
                dataset["duplicate_rows"] = int(frame.duplicated().sum())
                total_cells = len(frame) * len(frame.columns)
                dataset["missing_pct"] = round(float(frame.isna().sum().sum() / total_cells * 100), 2) if total_cells else 0.0
                diagnostics = [
                    {"name": str(column), "missing": int(frame[column].isna().sum())}
                    for column in frame.columns
                ]
                diagnostics.sort(key=lambda item: item["missing"], reverse=True)
                diagnostics = diagnostics[:100]
        except Exception:
            message = "Dataset profiling is unavailable for this file."
    from engineer_runtime.cleaner_jobs import recent
    jobs = recent(cleaner_job_owner(request))
    payload = {
        "latest_cleaner_job": jobs[0] if jobs else None,
        "dataset": dataset,
        "missing_by_column": diagnostics,
        "latest_analysis_available": bool(state.get("latest_analysis_report")),
        "latest_architecture_available": bool(state.get("latest_architecture_report")),
        "latest_cleaning_run": state.get("latest_cleaning_run"),
        "latest_stream_scan": state.get("latest_stream_scan"),
        "studio_access": access_summary(),
        "updated_at": state.get("updated_at"),
        "message": message,
    }
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


# ======================================================
# REACT STUDIO JSON API (additive; the Jinja routes above are unchanged)
# ======================================================

def json_safe(value: Any) -> Any:
    """Make pipeline output strictly JSON-serializable (no NaN/Inf, numpy or pandas scalars)."""
    import math
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v) for v in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if hasattr(value, "item"):
        try:
            return json_safe(value.item())
        except Exception:
            pass
    return str(value)


def studio_json(payload: Any, status_code: int = 200,
                headers: Optional[Dict[str, str]] = None) -> JSONResponse:
    return JSONResponse(json_safe(payload), status_code=status_code,
                        headers={"Cache-Control": "no-store", **(headers or {})})


def api_error(message: str, status_code: int = 400,
              headers: Optional[Dict[str, str]] = None, **extra: Any) -> JSONResponse:
    """`extra` goes in the body; `headers` goes in the headers.

    A 429 has to carry Retry-After as a header, not as a field nobody reads.
    """
    return studio_json({"error": message, **extra}, status_code, headers)


def public_dataset(meta: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Dataset metadata without the server-side file path."""
    if not meta or not meta.get("path"):
        return None
    return {key: meta.get(key) for key in ("name", "source", "size_kb", "format")}


@app.post("/api/studio/dataset")
async def studio_upload_dataset(request: Request, file: UploadFile = File(...)):
    """Upload a dataset into the session without running any workspace."""
    ensure_session_id(request)
    path = None
    try:
        path = save_upload_file(file, byte_limit=cleaner_limits()['max_file_bytes'])
        from data_access.loaders import load_dataset
        load_dataset(path)  # fail closed: reject anything the shared loader cannot read
        set_current_shared_dataset(request, path, source="manual_upload")
        return studio_json({"dataset": public_dataset(get_current_shared_dataset(request))})
    except Exception as error:
        if path and os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass
        logger.warning("Studio dataset upload rejected: %s", type(error).__name__)
        return api_error(str(error), 422)


@app.post("/api/studio/clean")
async def studio_clean(
    request: Request,
    dataset: UploadFile = File(...),
    business_requirements: str = Form(""),
    text_encoding: str = Form("utf-8-sig"),
    date_column: str = Form(""),
    date_format: str = Form(""),
    decimal_column: str = Form(""),
    decimal_precision: str = Form(""),
    decimal_scale: str = Form(""),
    category_column: str = Form(""),
    category_allowed: str = Form(""),
    category_mappings: str = Form(""),
    missing_column: str = Form(""),
    missing_placeholders: str = Form(""),
    missing_required: bool = Form(False),
    business_keys: str = Form(""),
    range_column: str = Form(""),
    range_min: str = Form(""),
    range_max: str = Form(""),
    allow_ai_planner: bool = Form(False),
    enable_reviewed_corrections: bool = Form(False),
):
    ensure_session_id(request)
    local = locals()
    contract_config = {field: local[field] for field in CONTRACT_FIELDS}
    refused = throttled(request, "upload") or forbidden("upload", "upload a file")
    if refused:
        return refused

    try:
        result = perform_clean(request, dataset, business_requirements, text_encoding,
                               date_column, date_format, contract_config)
    except Exception as error:
        return api_error(str(error), 422,
                         run=load_session_state(request).get("latest_cleaning_run"))
    public = {key: value for key, value in result.items()
              if key not in {"original_dataset_path", "cleaned_file_path", "reviewable_suggestions"}}
    public["download_url"] = "/download-cleaned-dataset"
    public["dataset"] = public_dataset(get_current_shared_dataset(request))
    return studio_json(public)


@app.get("/api/studio/clean/review")
async def studio_review(request: Request):
    if not approval_permitted():
        return api_error("Approvals disabled for this account.", 403)
    state = load_session_state(request)
    run_id = state.get("review_run_id")
    token = state.get("review_token")
    summary = state.get("latest_cleaning_run") or {}
    current = state.get("shared_dataset") or {}
    if not run_id or summary.get("run_id") != run_id or not current.get("path"):
        return api_error("No active cleaning review in this session.", 404)
    session_id = ensure_session_id(request)
    try:
        review = review_page_data(run_id, session_id, token)
        review["events"] = list_run_events(run_id, session_id)
    except (ValueError, OSError, KeyError) as error:
        return api_error(str(error), 409)
    review["token"] = token
    review["can_rollback"] = bool(summary.get("can_rollback"))
    review["rolled_back"] = bool(summary.get("rolled_back"))
    return studio_json(review)


@app.post("/api/studio/clean/review/apply")
async def studio_review_apply(
    request: Request,
    run_id: str = Form(...),
    rule_fingerprint: str = Form(...),
    review_token: str = Form(...),
    confirm: str = Form(""),
):
    try:
        perform_review_apply(request, run_id, rule_fingerprint, review_token, confirm)
    except ReviewBlocked as error:
        return api_error(str(error), error.status_code)
    return studio_json({"run": load_session_state(request).get("latest_cleaning_run")})


@app.post("/api/studio/clean/review/rollback")
async def studio_review_rollback(
    request: Request,
    run_id: str = Form(...),
    review_token: str = Form(...),
    confirm: str = Form(""),
):
    try:
        perform_review_rollback(request, run_id, review_token, confirm)
    except ReviewBlocked as error:
        return api_error(str(error), error.status_code)
    return studio_json({"run": load_session_state(request).get("latest_cleaning_run")})



def forbidden(permission: str, doing: str):
    """Refuse an action this role may not take, saying what the role is."""
    if permitted(permission):
        return None
    current = actor()
    role = (current or {}).get("role") or "viewer"
    return api_error(
        f"A {role} cannot {doing} in this workspace. Ask an owner to change "
        "your role.", 403)


def throttled(request: Request, group: str):
    """Refuse a request from an account that is going too fast.

    Returns an error response to return, or None to carry on. Identity is the
    saved-state key, which is the account for a signed-in person and the
    browser session for anonymous local use — so one account cannot spend
    another's allowance.
    """
    wait = throttle.check(group, ensure_session_id(request))
    if not wait:
        return None
    return api_error(throttle.message(group, wait), 429,
                     headers={"Retry-After": str(wait)})

# ======================================================
# PLAIN-ENGLISH CLEANING FLOW
# ======================================================
# Upload, say what you want, look at what it proposes, tick, submit once.
# The engine underneath is the same one the review endpoints above drive:
# same policy gate, same approval binding, same audit trail, same rollback.


def _current_review(request):
    """The live review for this session, or None with a reason."""
    state = load_session_state(request)
    run_id = state.get("review_run_id")
    token = state.get("review_token")
    if not run_id or not token:
        return None, None, None, "Upload a file first — there is no plan to act on yet."
    try:
        review = review_page_data(run_id, ensure_session_id(request), token)
    except (ValueError, OSError, KeyError) as error:
        return None, run_id, token, str(error)
    return review, run_id, token, None


@app.post("/api/studio/plan")
async def studio_plan(
    request: Request,
    dataset: UploadFile = File(...),
    request_text: str = Form(""),
    answers: str = Form(""),
    text_encoding: str = Form("utf-8-sig"),
):
    """Read the file, read the request, and say what would be done.

    Nothing is changed here. Re-posting with more answers filled in rebuilds
    the plan with those declarations in place, which is how a question asked
    on a decision turns into a rule that can be approved.
    """
    refused = throttled(request, "upload") or forbidden("upload", "upload a file")
    if refused:
        return refused

    answered = parse_answers(answers)
    contract, date_column, date_format, deferred = contract_from_answers(answered)
    try:
        result = perform_clean(request, dataset, request_text, text_encoding,
                               date_column, date_format, contract)
    except Exception as error:
        logger.warning("Plan attempt rejected: %s", type(error).__name__)
        return api_error(str(error) or "That file could not be read.", 400)

    review, _, token, problem = _current_review(request)
    if review is None:
        return api_error(problem or "The plan could not be prepared.", 409)

    payload = plan_payload(result, review, request_text, answered, deferred)
    return studio_json({
        "plan": json_safe(payload),
        "dataset": public_dataset(result),
        "run": load_session_state(request).get("latest_cleaning_run"),
        "review_token": token,
    })


@app.get("/api/studio/plan")
async def studio_plan_state(request: Request):
    """Where the current plan stands, without re-uploading anything."""
    review, run_id, token, problem = _current_review(request)
    if review is None:
        return api_error(problem, 404 if not run_id else 409)
    return studio_json({
        "run_id": run_id, "review_token": token,
        "choices": review.get("choices", []),
        "expired": review.get("expired"),
        "approved_steps": review.get("approved_steps"),
        "approved_cells": review.get("approved_cells"),
        "can_rollback": review.get("can_rollback"),
        "rolled_back": review.get("rolled_back"),
        "run": load_session_state(request).get("latest_cleaning_run"),
    })


@app.post("/api/studio/plan/approve")
async def studio_plan_approve(
    request: Request,
    decisions: str = Form(""),
    confirm: str = Form(""),
):
    """Apply everything that was ticked, in one submission.

    Each rule still goes through the same single-rule approval the review
    endpoint uses, one after another, so a failure part-way leaves the
    earlier rules applied and says exactly where it stopped. Nothing is
    silently skipped.
    """
    refused = throttled(request, "approve")
    if refused:
        return refused
    if not approval_permitted():
        return api_error("This account may validate but not approve changes.", 403)
    if confirm != "yes":
        return api_error("Approval needs an explicit confirmation.", 400)

    try:
        wanted = json.loads(decisions) if decisions else []
    except ValueError:
        return api_error("The list of approved decisions could not be read.", 400)
    if not isinstance(wanted, list) or not wanted:
        return api_error("Tick at least one change before submitting.", 400)
    if len(wanted) > 50:
        return api_error("Approve at most 50 changes in one submission.", 400)

    review, run_id, token, problem = _current_review(request)
    if review is None:
        return api_error(problem, 409)
    if review.get("expired"):
        return api_error("This plan has expired. Upload the file again.", 409)

    approved, refused = resolve_from_review(review, wanted)
    if not approved:
        return api_error(
            "None of those can be approved. " + (refused[0]["reason"] if refused else ""),
            409)

    applied, failed = [], []
    for item in approved:
        try:
            # The approval token is single-use and rotates on every applied
            # rule, so each step of a batch has to read the current one. Using
            # the token the batch started with would apply the first rule and
            # then report the rest as stale.
            current_token = load_session_state(request).get("review_token")
            perform_review_apply(request, run_id, item["fingerprint"], current_token, "yes")
            applied.append(item)
        except ReviewBlocked as error:
            failed.append({**item, "reason": str(error)})
            break  # The output path has moved on; later rules need a fresh plan.
        except (ValueError, OSError, KeyError) as error:
            failed.append({**item, "reason": str(error)})
            break

    state = load_session_state(request)
    return studio_json({
        "applied": applied,
        "failed": failed,
        "refused": refused,
        "stopped_early": bool(failed) and len(applied) < len(approved),
        "run": state.get("latest_cleaning_run"),
        "message": _approval_message(applied, failed, refused),
    })


def _describe_applied(applied):
    """Say what actually happened, in the units it happened in.

    Rows removed and values rewritten are different quantities. Adding them
    together, or calling a removed row an updated value, produces a sentence
    that is wrong about the thing the person most wants to know.
    """
    columns = sorted({str(item["column"]) for item in applied if item.get("column")})
    row_rules = [item for item in applied if not item.get("column")]

    parts = []
    cells = sum(int(item.get("cells") or 0) for item in applied if item.get("column"))
    if columns:
        parts.append(f"{cells:,} value{'' if cells == 1 else 's'} updated "
                     f"across {', '.join(columns)}")
    rows = sum(int(item.get("cells") or 0) for item in row_rules)
    if row_rules:
        parts.append(f"{rows:,} duplicate row{'' if rows == 1 else 's'} removed")
    return " and ".join(parts) if parts else "nothing changed"


def _approval_message(applied, failed, refused):
    if applied and not failed:
        return (f"Applied {len(applied)} change{'' if len(applied) == 1 else 's'}: "
                f"{_describe_applied(applied)}. You can undo this.")
    if applied and failed:
        where = failed[0].get("column") or "the duplicate-row rule"
        return (f"Applied {len(applied)}, then stopped at {where}: "
                f"{failed[0]['reason']} Nothing after that was attempted.")
    if failed:
        return f"Nothing was applied. {failed[0]['reason']}"
    return "Nothing was applied."


@app.post("/api/studio/plan/undo")
async def studio_plan_undo(request: Request, confirm: str = Form("")):
    """Put the file back the way it was before any of this run was applied."""
    if confirm != "yes":
        return api_error("Undo needs an explicit confirmation.", 400)
    state = load_session_state(request)
    run_id = state.get("review_run_id")
    token = state.get("review_token")
    if not run_id or not token:
        return api_error("There is nothing to undo in this session.", 404)
    try:
        perform_review_rollback(request, run_id, token, "yes")
    except ReviewBlocked as error:
        return api_error(str(error), error.status_code)
    return studio_json({
        "run": load_session_state(request).get("latest_cleaning_run"),
        "message": "Put back the way it was before this run's changes.",
    })


# ======================================================
# ANALYSIS AS A CONVERSATION
# ======================================================
# One thread per account, so a question can build on the one before it and
# the thread survives a reload or a move to another device.

MAX_THREAD_TURNS = 40


def _analysis_thread(state):
    thread = state.get("analysis_thread")
    return thread if isinstance(thread, list) else []


def _load_active_frame(request):
    """The dataset this account is working on, ready to query."""
    current = get_current_shared_dataset(request) or {}
    path = current.get("path")
    if not path or not os.path.isfile(path):
        raise FileNotFoundError(
            "Upload a dataset first, or clean one — analysis works on the file "
            "you have active."
        )
    from data_access.loaders import load_dataset
    bundle = load_dataset(path)
    # The loader keeps anything it cannot prove canonical as text, which is
    # right when a value might be written back. Analysis only reads, so it
    # reads a column of "79.78" as the numbers everyone means by it — while
    # leaving identifiers and anything with a leading zero alone.
    frame, converted = question_engine.prepare_frame(bundle.dataframe)
    return frame, current, converted


@app.get("/api/studio/analysis")
async def studio_analysis_thread(request: Request):
    state = load_session_state(request)
    current = get_current_shared_dataset(request) or {}
    return studio_json({
        "turns": _analysis_thread(state),
        "dataset": {"name": current.get("name"), "format": current.get("format"),
                    "size_kb": current.get("size_kb")} if current.get("path") else None,
        "model": provider_name(),
    })


@app.post("/api/studio/analysis")
async def studio_analysis_ask(request: Request, question: str = Form(...)):
    """Answer one question against the active dataset."""
    refused = throttled(request, "analysis")
    if refused:
        return refused

    try:
        frame, current, converted = _load_active_frame(request)
    except (FileNotFoundError, ValueError) as error:
        return api_error(str(error), 400)
    except Exception:
        logger.warning("Analysis could not read the active dataset")
        return api_error("That dataset could not be read for analysis.", 400)

    state = load_session_state(request)
    thread = _analysis_thread(state)

    try:
        turn = question_engine.answer(
            question, frame,
            llm=optional_client(),           # sharper with a model, works without
            history=[{"question": item.get("question"), "spec": item.get("spec")}
                     for item in thread[-5:]],
        )
    except question_engine.QuestionRefused as refusal:
        # A refusal is an answer, so it joins the thread. Dropping it would
        # leave the person looking at a question with nothing under it.
        return api_error(str(refusal), 422)
    except Exception:
        logger.warning("Analysis failed on a question")
        return api_error("That question could not be answered from this file.", 500)

    turn["asked_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    turn["dataset_name"] = current.get("name")
    # Say which columns were read as numbers or dates rather than as the text
    # they are stored as. It changes how an answer should be read, and the
    # person cannot see it from the file.
    reinterpreted = []
    if converted.get("numeric"):
        reinterpreted.append("read as numbers: " + ", ".join(converted["numeric"]))
    if converted.get("datetime"):
        reinterpreted.append("read as dates: " + ", ".join(converted["datetime"]))
    if reinterpreted and turn["spec"].get("metric") in (
            converted.get("numeric", []) + converted.get("datetime", [])):
        turn["caveats"] = list(turn["caveats"]) + [
            "Stored as text in the file; " + "; ".join(reinterpreted) + "."]
    thread = (thread + [turn])[-MAX_THREAD_TURNS:]
    state["analysis_thread"] = thread
    save_session_state(request, state)

    return studio_json({"turn": json_safe(turn), "turns": json_safe(thread)})


@app.post("/api/studio/analysis/reset")
async def studio_analysis_reset(request: Request):
    state = load_session_state(request)
    state["analysis_thread"] = []
    save_session_state(request, state)
    return studio_json({"turns": []})


# ======================================================
# ARCHITECTURE AS A DIALOGUE
# ======================================================
# Describe the idea, it asks what would actually change the design, proposes
# something with the bill worked out, and revises when you push back.


@app.get("/api/studio/design")
async def studio_design_state(request: Request):
    state = load_session_state(request)
    brief = state.get("design_brief") or {}
    return studio_json(json_safe({
        "brief": brief,
        "questions": design_dialogue.open_questions(brief),
        "readiness": design_dialogue.readiness(brief),
        "proposal": design_dialogue.propose(brief)
        if design_dialogue.readiness(brief)["enough_to_propose"] else None,
        "turns": state.get("design_turns") or [],
    }))


@app.post("/api/studio/design/describe")
async def studio_design_describe(request: Request, text: str = Form("")):
    """Add what the person just said, and answer with the design so far."""
    refused = throttled(request, "design")
    if refused:
        return refused

    said = str(text or "").strip()
    if not said:
        return api_error("Say something about what you are trying to build.", 400)
    if len(said) > 4000:
        return api_error("That is longer than this can take in one go.", 400)

    state = load_session_state(request)
    brief = design_dialogue.read_brief(said, state.get("design_brief") or {})
    turns = (state.get("design_turns") or []) + [
        {"said": said, "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}]

    state["design_brief"] = brief
    state["design_turns"] = turns[-30:]
    save_session_state(request, state)

    ready = design_dialogue.readiness(brief)
    return studio_json(json_safe({
        "brief": brief,
        "questions": design_dialogue.open_questions(brief),
        "readiness": ready,
        "proposal": design_dialogue.propose(brief) if ready["enough_to_propose"] else None,
        "turns": state["design_turns"],
    }))


@app.post("/api/studio/design/answer")
async def studio_design_answer(request: Request,
                               key: str = Form(...), value: str = Form(...)):
    """Answer one of the questions it asked, by picking an option."""
    known = {item["key"] for item in design_dialogue.QUESTIONS}
    if key not in known:
        return api_error("That is not one of the questions.", 400)

    state = load_session_state(request)
    # The answer is read the same way free text is, so a picked option and a
    # typed sentence end up as the same kind of fact.
    brief = design_dialogue.read_brief(str(value)[:500], state.get("design_brief") or {})
    if not brief.get(key):
        # The option did not contain anything the reader recognizes — record
        # it literally rather than asking the same question forever.
        brief[key] = str(value)[:200]
    state["design_brief"] = brief
    save_session_state(request, state)

    ready = design_dialogue.readiness(brief)
    return studio_json(json_safe({
        "brief": brief,
        "questions": design_dialogue.open_questions(brief),
        "readiness": ready,
        "proposal": design_dialogue.propose(brief) if ready["enough_to_propose"] else None,
        "turns": state.get("design_turns") or [],
    }))


@app.post("/api/studio/design/reset")
async def studio_design_reset(request: Request):
    state = load_session_state(request)
    state["design_brief"] = {}
    state["design_turns"] = []
    save_session_state(request, state)
    return studio_json({"brief": {}, "questions": design_dialogue.open_questions({}),
                        "readiness": design_dialogue.readiness({}),
                        "proposal": None, "turns": []})


@app.get("/api/studio/jobs")
async def studio_jobs(request: Request):
    """Queued large-file validation jobs for this owner, with the queue's limits."""
    from engineer_runtime.cleaner_jobs import recent
    from engineer_runtime.streaming_validation import streaming_limits
    if not request.session.get("job_review_token"):
        request.session["job_review_token"] = secrets.token_urlsafe(32)
    return studio_json({
        "jobs": recent(cleaner_job_owner(request)),
        "review_token": request.session["job_review_token"],
        "limits": streaming_limits(),
        "can_review": approval_permitted(),
    })


@app.post("/api/studio/jobs")
async def studio_enqueue_job(
    request: Request, dataset: UploadFile = File(...),
    separator: str = Form(","), text_encoding: str = Form("utf-8-sig"),
    business_keys: str = Form(""), range_column: str = Form(""),
    range_min: str = Form(""), range_max: str = Form(""),
):
    """Queue a read-only streaming scan. Never replaces the active dataset."""
    refused = throttled(request, "upload") or forbidden("upload", "queue a job")
    if refused:
        return refused

    from engineer_runtime.cleaner_jobs import enqueue, root
    from engineer_runtime.streaming_validation import streaming_limits
    path = None
    try:
        if os.path.splitext(dataset.filename or "")[1].lower() not in {".csv", ".tsv"}:
            raise ValueError("Queued validation supports CSV and TSV only")
        path = save_upload_file(dataset, folder=str(root()), byte_limit=streaming_limits()["file_bytes"])
        ident = enqueue(cleaner_job_owner(request), path, {
            "separator": "\t" if separator == "tab" else separator,
            "encoding": text_encoding, "keys_json": business_keys,
            "range_column": range_column, "minimum": range_min, "maximum": range_max,
        })
    except Exception as error:
        if path and os.path.isfile(path):
            os.remove(path)
        logger.warning("Studio job submission rejected: %s", type(error).__name__)
        return api_error("Job submission rejected; check file type, size and queue capacity.", 422)
    finally:
        await dataset.close()
    return studio_json({"job_id": ident})


@app.post("/api/studio/jobs/{job_id}/cancel")
async def studio_cancel_job(request: Request, job_id: str, confirm: str = Form("")):
    from engineer_runtime.cleaner_jobs import cancel
    if confirm != "yes":
        return api_error("Cancellation requires confirmation.", 409)
    if cancel(cleaner_job_owner(request), job_id) is None:
        return api_error("Job not found.", 404)
    return studio_json({"status": "cancel_requested"})


@app.post("/api/studio/jobs/{job_id}/approve")
async def studio_approve_job(request: Request, job_id: str, output_hash: str = Form(""),
                             review_token: str = Form(""), confirm: str = Form("")):
    from engineer_runtime.cleaner_jobs import approve_correction
    expected = request.session.get("job_review_token", "")
    if not approval_permitted():
        return api_error("Approver role required.", 403)
    if confirm != "yes" or not expected or not secrets.compare_digest(expected, review_token):
        return api_error("Explicit review confirmation required.", 409)
    try:
        approve_correction(cleaner_job_owner(request), job_id, output_hash)
    except (ValueError, OSError, KeyError):
        return api_error("Approval rejected: missing, stale or changed preview.", 409)
    return studio_json({"status": "approved"})


@app.post("/api/studio/design")
async def studio_design(
    request: Request,
    requirements: str = Form(""),
    dataset: Optional[UploadFile] = File(None),
    existing_dataset_path: str = Form(""),
):
    ensure_session_id(request)
    try:
        result = perform_design(request, requirements, dataset, existing_dataset_path)
    except Exception as error:
        logger.warning("Studio design failed: %s", type(error).__name__)
        return api_error(str(error), 500)
    public = {key: result.get(key, "") for key in (
        "domain", "data_contract", "pipeline_architecture", "storage",
        "orchestration", "security", "cost", "diagram")}
    public["dataset"] = public_dataset(result.get("shared_dataset"))
    public["generated_at"] = (get_latest_architecture_report(request) or {}).get("generated_at")
    return studio_json(public)


@app.get("/api/studio/reports")
async def studio_reports(request: Request):
    """Latest stored analysis and architecture report payloads for this session."""
    state = load_session_state(request)
    stored_analysis = state.get("latest_analysis_report")
    architecture = state.get("latest_architecture_report")
    analysis = None
    if stored_analysis:
        analysis = {key: value for key, value in stored_analysis.items()
                    if key not in {"raw_report", "active_dataset", "shared_dataset"}}
        analysis["charts"] = ((stored_analysis.get("raw_report") or {}).get("charts")) or []
        analysis["dataset"] = public_dataset(stored_analysis.get("active_dataset"))
    if architecture:
        architecture = {key: value for key, value in architecture.items()
                        if key not in {"raw_result", "shared_dataset"}}
    return studio_json({"analysis": analysis, "architecture": architecture})


@app.get("/studio")
async def studio_redirect():
    return RedirectResponse("/studio/", status_code=307)


@app.get("/studio/")
async def studio_page():
    bundle = "frontend/dist/index.html"
    if not os.path.isfile(bundle):
        return PlainTextResponse(
            "React studio is not built. Run npm install and npm run build inside frontend/, then reload.",
            status_code=503,
        )
    return FileResponse(bundle, media_type="text/html", headers={"Cache-Control": "no-cache"})



@app.get("/studio/{spa_path:path}")
async def studio_spa_fallback(spa_path: str):
    """Serve the React shell for client-side routes such as /studio/cleaner."""
    if spa_path.startswith("assets/"):
        return PlainTextResponse("Not found", status_code=404)
    return await studio_page()
