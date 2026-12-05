"""Versioned, privacy-minimal presentation contract for Cleaner interfaces.

This module deliberately separates validation, execution and business quality.
It is the source-of-truth adapter for Jinja results, session state and React.
Never serialize the full dataset, preview values or planner prompt into session.
"""
from datetime import datetime, timezone

CONTRACT_VERSION = 2

def build_cleaning_run_status(result):
    """Create a stable public view of the latest successful cleaning attempt."""
    validation = result.get("cleaning_validation") or {}
    summary = result.get("cleaning_summary") or {}
    audit = result.get("cleaning_audit") or {}
    applied = int(summary.get("applied_steps", validation.get("applied_steps", 0)))
    pending = int(summary.get("review_required_steps", validation.get("review_required_steps", 0)))
    failed = int(summary.get("failed_steps", validation.get("failed_steps", 0)))
    changes = bool(summary.get("changes_applied", False))
    integrity = bool(validation.get("passed", False))
    if not integrity or failed:
        status, headline, detail = (
            "failed", "Cleaning validation failed",
            "Output was not validated; no result should be trusted."
        )
    elif changes and pending:
        status, headline, detail = (
            "validated_pending_review", "Verified changes applied; review remains",
            "Only approved-by-policy conversions ran; other suggestions were deferred."
        )
    elif pending:
        status, headline, detail = (
            "validated_pending_review", "Validated output — no changes applied",
            "Proposed changes remain deferred. Eligible corrections can be approved separately where offered."
        )
    elif changes:
        status, headline, detail = (
            "validated", "Validated output — verified changes applied",
            "Only verified automatic conversions were executed."
        )
    else:
        status, headline, detail = (
            "validated", "Validated output — no changes applied",
            "No data values were modified. The output retains the loaded dataset."
        )
    diagnostics = result.get("quality_diagnostics") or {}
    observed = sum(
        len(column.get("issues") or [])
        for column in diagnostics.get("columns") or []
        if isinstance(column, dict)
    )
    plan = result.get("cleaning_plan") or {}
    return {
        "schema_version": CONTRACT_VERSION,
        "status": status,
        "headline": headline,
        "description": detail,
        "run_id": str(audit.get("run_id") or ""),
        "applied_steps": applied,
        "converted_cells": int(summary.get("converted_cells", 0)),
        "execution_engine": str(summary.get("execution_engine") or "safe-cast-v1"),
        "output_format": str(result.get("output_format") or "unknown"),
        "resource_usage": result.get("resource_usage"),
        "date_contract": result.get("date_contract"),
        "business_contracts": result.get("business_contracts") or [],
        "spreadsheet_risk_detected": bool(result.get("spreadsheet_risk_detected", False)),
        "source_warnings": [str(warning) for warning in (result.get("source_warnings") or [])][:8],
        "review_required_steps": pending,
        "reviewable_steps": int(summary.get("reviewable_steps", 0)),
        "declined_corrections": [
            {"action": str(item.get("action") or ""), "column": str(item.get("column") or ""),
             "reason": str(item.get("reason") or "")[:300],
             "candidate_cells": item.get("candidate_cells")}
            for item in (result.get("declined_corrections") or [])[:20]
        ],
        "approved_steps": 0,
        "approved_cells": 0,
        "policy_version": "review-rules-v2",
        "failed_steps": failed,
        "changes_applied": changes,
        "source_issue_count": observed,
        "planner_issue_count": len(plan.get("issues") or []),
        "planner_status": plan.get("planner_status"),
        "quality_assessed": False,
        "business_quality": "not_assessed",
        "can_rollback": False,
        "rolled_back": False,
        "can_approve": bool(summary.get("review_executable", False)),
        "validation_passed": integrity,
        "completed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def build_failed_cleaning_run():
    """Show a failed attempt without placing file names or data in session state."""
    return {
        "schema_version": CONTRACT_VERSION,
        "status": "failed",
        "headline": "Latest cleaning attempt failed",
        "description": "The upload or validation failed. The previously active dataset, if any, is unchanged.",
        "run_id": None,
        "applied_steps": 0,
        "converted_cells": 0,
        "execution_engine": "safe-cast-v1",
        "output_format": None,
        "resource_usage": None,
        "date_contract": None,
        "business_contracts": [],
        "spreadsheet_risk_detected": False,
        "source_warnings": [],
        "review_required_steps": 0,
        "failed_steps": 1,
        "changes_applied": False,
        "source_issue_count": 0,
        "planner_issue_count": 0,
        "planner_status": None,
        "quality_assessed": False,
        "business_quality": "not_assessed",
        "can_rollback": False,
        "rolled_back": False,
        "can_approve": False,
        "reviewable_steps": 0,
        "approved_steps": 0,
        "approved_cells": 0,
        "policy_version": "review-rules-v2",
        "validation_passed": False,
        "completed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
