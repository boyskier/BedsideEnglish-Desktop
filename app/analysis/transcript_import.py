"""UI-08 · Import a pasted conversation (docs/parity/specs/UI-08.md).

Runs a transcript pasted from another app (ChatGPT/Gemini voice mode, notes,
a share-sheet dump) through the exact same analysis/checklist/SRS pipeline as
a live session. Deliberately independent of SessionBase/VoiceClient — there
is no live session here, just a static transcript — mirroring Android's own
architectural choice (MainViewModel.importTranscript's doc comment): this
cannot interfere with, or be interfered with by, a real in-progress session.

Persisted with voice_backend="imported" so voice-minute cost displays and
live-only fluency/latency signals never mistake this for a real-time
session; it otherwise counts as an ordinary session of the domain's mode for
History, the Dashboard, and the SRS mistake loop.
"""
from __future__ import annotations

import json
import os

import config
from app.analysis import transcript_import_parser as parser
from app.db import queries

CLINICAL = "clinical"
SURVIVAL = "survival"
INTERVIEW = "interview"

DOMAINS = (CLINICAL, SURVIVAL, INTERVIEW)

_DOMAIN_SPECS = {
    CLINICAL: {
        "mode": "encounter",
        "case_id": "imported_clinical",
        "case_name": "Imported Conversation (Patient Encounter)",
        "eval_template": "diagnostic_clinical_english",
        "case_json": {
            "learning_objectives": [
                "Establish rapport and elicit CC",
                "Screen for red flags",
                "Address ICE (Ideas, Concerns, Expectations)",
            ],
        },
    },
    SURVIVAL: {
        "mode": "survival",
        "case_id": "imported_survival",
        "case_name": "Imported Conversation (Survival English)",
        "eval_template": "survival",
        "case_json": {},
    },
    INTERVIEW: {
        "mode": "interview",
        "case_id": "imported_interview",
        "case_name": "Imported Conversation (Residency Interview)",
        # Declared explicitly, matching Android's own comment: the generic
        # clinical rubric would be the wrong fit for an interview transcript.
        "eval_template": "residency_interview",
        "case_json": {"eval_template": "residency_interview"},
    },
}

#: Shown when the paste has no two-party shape at all (empty, or one block) —
#: has_learner_turn() covers unlabelled text too, so reaching this means the
#: paste genuinely has nothing to attribute to a learner.
NO_CONVERSATION_ERROR = (
    "Couldn't find a two-way conversation in that text. Paste at least a "
    "couple of alternating messages — speaker labels like \"You:\" / \"AI:\" "
    "are optional."
)


def _load_eval(template_name: str) -> dict | None:
    path = os.path.join(config.EVAL_DIR, f"{template_name}.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def import_transcript(domain: str, raw_text: str,
                      speaker_order: str = parser.LEARNER_FIRST) -> dict:
    """Parses, persists, and analyzes a pasted transcript.

    Returns ``{"session_id": int, "analysis": dict}`` on success, or
    ``{"error": str}`` if the paste has no learner turn to score — the same
    two outcomes :func:`app.ui.session_base.SessionBase._do_analysis`'s
    caller distinguishes, just without a live session to fall back into.
    Any exception from ``feedback_engine.run_analysis`` (missing API key,
    provider failure) propagates uncaught, same as a live session's analysis.
    """
    turns = parser.parse(raw_text, speaker_order)
    if not parser.has_learner_turn(turns):
        return {"error": NO_CONVERSATION_ERROR}

    spec = _DOMAIN_SPECS[domain]
    case_data = dict(spec["case_json"])
    eval_data = _load_eval(spec["eval_template"]) or {}

    session_id = queries.create_session(
        mode=spec["mode"], case_name=spec["case_name"], case_id=spec["case_id"],
        eval_template=spec["eval_template"], voice_backend="imported",
        raw_case_json=case_data, raw_eval_json=eval_data,
    )
    for turn in turns:
        queries.append_turn(session_id, turn)

    from app.analysis.feedback_engine import run_analysis
    result = run_analysis(turns, case_data, eval_data, session_id=session_id)

    from app.analysis.fluency_metrics import compute_fluency_metrics
    # Real speech timing (pace, response latency) doesn't exist for a pasted
    # transcript, so words-per-minute is left unset rather than guessed from
    # an invented duration (matches Android's identical reasoning).
    result["fluency_metrics"] = compute_fluency_metrics(turns)

    from app.analysis.intelligibility import compute_intelligibility_metrics
    from app.analysis.score_domains import is_everyday_case
    result["intelligibility"] = compute_intelligibility_metrics(
        turns, mode="everyday" if is_everyday_case(case_data) else "clinical",
    )

    from app.analysis.scoring_calibration import build_score_reliability
    result["score_reliability"] = build_score_reliability(
        result, turns, eval_data, case_data,
    )

    queries.finalize_session(session_id, 0, result)
    fm = result.get("fluency_metrics") or {}
    if fm:
        try:
            queries.save_fluency_metrics(session_id, fm)
        except Exception:
            pass

    return {"session_id": session_id, "analysis": result}
