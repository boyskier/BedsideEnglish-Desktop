"""Beginner guided path for clinical survival English."""
from __future__ import annotations

import json
from typing import Any


GUIDED_STEPS: list[dict[str, Any]] = [
    {
        "key": "demo",
        "title": "Try a no-API demo",
        "target": "See the full loop: scripted patient, feedback, mistake tracking.",
        "route": {"tab": "exam", "kind": "diagnostic", "scenario_id": "diagnostic_english_baseline"},
        "case_ids": {"diagnostic_english_baseline"},
    },
    {
        "key": "opening",
        "title": "Open and build rapport",
        "target": "Introduce yourself, acknowledge worry, ask permission.",
        "route": {"tab": "encounter", "system": "foundations", "case_id": "found_001"},
        "case_ids": {"found_001", "found_002"},
    },
    {
        "key": "pain_history",
        "title": "Take a focused symptom history",
        "target": "Ask onset, severity, radiation, associated symptoms, ICE.",
        "route": {"tab": "encounter", "system": "cardio", "case_id": "cardio_001"},
        "case_ids": {"cardio_001", "cardio_002"},
    },
    {
        "key": "plain_language",
        "title": "Explain without jargon",
        "target": "Turn medical terms into patient-friendly English.",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_plain_language"},
        "case_ids": {"drill_plain_language"},
    },
    {
        "key": "mediation",
        "title": "Translate between patient and team",
        "target": "Patient words to chart/team English, then back to patient English.",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_mediation_patient_team"},
        "case_ids": {"drill_mediation_patient_team", "drill_register_switching"},
    },
    {
        "key": "survival",
        "title": "Clarify unsafe or unclear instructions",
        "target": "Ask for repetition, read back numbers, and speak up safely.",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_clarify_orders"},
        "case_ids": {"drill_clarify_orders", "drill_speak_up", "drill_rapid_readback"},
    },
    {
        "key": "sbar",
        "title": "Give a 45-second SBAR",
        "target": "Sound organized when calling a senior or signing out.",
        "route": {"tab": "encounter", "system": "drills", "case_id": "handover_night_shift"},
        "case_ids": {"handover_night_shift"},
    },
]


def _case_id(row: dict) -> str:
    if row.get("case_id"):
        return str(row["case_id"])
    raw = row.get("raw_case_json")
    try:
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except (TypeError, ValueError):
        data = {}
    return str(data.get("id") or "")


def build_guided_path(sessions: list[dict], max_items: int = 7) -> dict[str, Any]:
    practiced = {_case_id(row) for row in sessions or []}
    practiced.discard("")

    steps = []
    first_unfinished = None
    completed_count = 0
    for step in GUIDED_STEPS:
        done = bool(step["case_ids"].intersection(practiced))
        if done:
            completed_count += 1
        elif first_unfinished is None:
            first_unfinished = step["key"]
        item = dict(step)
        item["completed"] = done
        item["status"] = "Done" if done else ("Next" if item["key"] == first_unfinished else "Locked")
        item.pop("case_ids", None)
        steps.append(item)

    return {
        "completed": completed_count,
        "total": len(GUIDED_STEPS),
        "percentage": round(completed_count / len(GUIDED_STEPS) * 100, 1),
        "steps": steps[:max_items],
        "next_step": next((s for s in steps if not s["completed"]), steps[-1] if steps else None),
    }
