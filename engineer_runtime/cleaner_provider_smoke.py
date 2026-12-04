"""Explicit live provider smoke test; only synthetic, nonsensitive metadata.

Run with --live and your configured free/local provider. No dataset is read.
"""
import argparse
import json
import os
from agents.engineer_agents.cleaning_planner_agent import CleaningPlannerAgent
from llm import CHAT_PROVIDERS


def smoke(cases=1):
    if os.getenv("MODEL_PROVIDER", "").strip().lower() not in CHAT_PROVIDERS:
        raise ValueError("Set MODEL_PROVIDER to one of " + ", ".join(CHAT_PROVIDERS))
    if not 1 <= cases <= 3:
        raise ValueError("Use one to three synthetic cases")
    profiles = [
        {"row_count": 10, "duplicate_rows": 0, "columns": [
            {"name": "synthetic_quantity", "dtype": "string", "semantic_type": "metric",
             "null_count": 0, "unique_count": 5, "placeholder_candidate_count": 0}]},
        {"row_count": 12, "duplicate_rows": 2, "columns": [
            {"name": "synthetic_region", "dtype": "string", "semantic_type": "categorical",
             "null_count": 3, "unique_count": 4, "placeholder_candidate_count": 1}]},
        {"row_count": 10, "duplicate_rows": 0, "columns": [
            {"name": "synthetic_id", "dtype": "string", "semantic_type": "id", "protected": True},
            {"name": "synthetic_date", "dtype": "string", "semantic_type": "datetime_candidate",
             "null_count": 0, "unique_count": 8}]},
    ]
    results = []
    for profile in profiles[:cases]:
        plan = CleaningPlannerAgent(allow_ai=True).run(profile)
        status = plan["planner_status"]
        results.append({"passed": status["mode"] == "ai", "provider": status["provider"],
                        "mode": status["mode"], "reason": status["reason"],
                        "diagnostic": status["diagnostic"], "elapsed_ms": status["elapsed_ms"],
                        "validated_steps": len(plan["cleaning_steps"])})
        if not results[-1]["passed"]:
            break  # Do not repeatedly hit a failing provider.
    return {**results[0], "passed": len(results) == cases and all(r["passed"] for r in results),
            "cases_requested": cases, "cases_run": len(results), "results": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--cases", type=int, default=1, choices=[1, 2, 3])
    args = parser.parse_args()
    if not args.live:
        parser.error("Explicit --live is required for an external model request")
    result = smoke(args.cases)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
