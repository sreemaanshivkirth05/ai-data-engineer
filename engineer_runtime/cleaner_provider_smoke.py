"""Explicit live provider smoke test; only synthetic, nonsensitive metadata.

Run with --live and your configured free/local provider. No dataset is read.
"""
import argparse
import json
import os
from agents.engineer_agents.cleaning_planner_agent import CleaningPlannerAgent


def smoke():
    if os.getenv("MODEL_PROVIDER", "").strip().lower() not in {"ollama", "huggingface"}:
        raise ValueError("Set MODEL_PROVIDER to ollama or huggingface")
    profile = {"row_count": 10, "duplicate_rows": 0, "columns": [
        {"name": "synthetic_quantity", "dtype": "string", "semantic_type": "metric",
         "null_count": 0, "unique_count": 5, "placeholder_candidate_count": 0},
    ]}
    plan = CleaningPlannerAgent(allow_ai=True).run(profile)
    status = plan["planner_status"]
    return {"passed": status["mode"] == "ai", "provider": status["provider"],
            "mode": status["mode"], "reason": status["reason"],
            "validated_steps": len(plan["cleaning_steps"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if not args.live:
        parser.error("Explicit --live is required for an external model request")
    result = smoke()
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
