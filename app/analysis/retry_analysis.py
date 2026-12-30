"""UI-19 "Retry analysis" — re-score a session that was saved without one
(skipped via UI-18's AnalyzingScreen, discarded and later needed after all,
or failed the first time and nobody was watching to hit the live retry).

Works from a bare ``session_id`` — no live SessionBase instance is required,
since the learner may retry a session from days ago in a tab that no longer
has it loaded. Deliberately narrower than a live analysis: pronunciation/
shadowing extras read from the turn-audio spool, which only exists for the
session that originally captured it (cleaned up once that session's live
`_do_analysis` pass finished), so this covers the model-graded feedback and
fluency metrics only — the same self_scores/student_soap already saved on
the row (if any) are carried through unchanged, matching what a live retry
after a self-assessment dialog would have sent.
"""
from __future__ import annotations

import json
from typing import Any

from app.db import queries


def is_unanalyzed(session: dict) -> bool:
    """UI-19 §핵심 판단: a session with a transcript but no scored result yet."""
    return not (session.get("raw_claude_response") or "").strip()


#: Roles a stored transcript uses for the learner's own turns (live sessions
#: write "user"; imports and older rows use the others).
_LEARNER_ROLES = frozenset({"user", "doctor", "learner", "student", "candidate", "nurse"})


def has_learner_speech(session: dict) -> bool:
    """Whether the session holds anything the learner said — i.e. anything to score.

    Android commit 8d2af47a: a row without learner speech offers no "Retry
    analysis" (re-finishing it could only fail). ``learner_turn_count`` is
    trusted when it is positive; otherwise the stored transcript is read, since
    rows written before that column existed carry 0 there.
    """
    try:
        if int(session.get("learner_turn_count") or 0) > 0:
            return True
    except (TypeError, ValueError):
        pass
    raw = session.get("raw_transcript")
    turns = raw
    if not isinstance(turns, list):
        try:
            turns = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return False
    if not isinstance(turns, list):
        return False
    return any(
        isinstance(turn, dict)
        and str(turn.get("role") or "").strip().lower() in _LEARNER_ROLES
        and str(turn.get("text") or "").strip()
        for turn in turns
    )


def retry_session_analysis(session_id: int) -> dict[str, Any]:
    """Synchronous — call from a worker thread. Persists the result exactly
    like a live session's first analysis and returns it for the caller to
    hand to a Feedback window."""
    row = queries.get_session(session_id)
    if not row:
        raise ValueError(f"No session {session_id}")

    def _load(key: str, default):
        raw = row.get(key)
        if not raw:
            return default
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return default

    transcript = _load("raw_transcript", [])
    case = _load("raw_case_json", {})
    eval_data = _load("raw_eval_json", {})
    self_scores = _load("self_scores_json", None)
    student_soap = _load("student_soap_note", None)
    duration = row.get("duration_seconds") or 0

    demo_analysis = queries.get_setting("feedback_backend", "gemini") == "demo"
    if demo_analysis:
        from app.analysis.feedback_engine import MockAnalysisEngine
        result = MockAnalysisEngine.run(
            transcript, case, eval_data, self_scores, session_id, student_soap,
            duration_seconds=duration, locked_demo=True,
        )
    else:
        from app.analysis.feedback_engine import run_analysis
        result = run_analysis(
            transcript, case, eval_data, self_scores, session_id, student_soap,
            duration_seconds=duration,
        )

    from app.analysis.fluency_metrics import add_wpm, compute_fluency_metrics
    fm = compute_fluency_metrics(transcript)
    add_wpm(fm, duration)
    result["fluency_metrics"] = fm

    from app.analysis.scoring_calibration import build_score_reliability
    result["score_reliability"] = build_score_reliability(result, transcript, eval_data, case)

    queries.finalize_session(session_id, duration, result)
    if fm:
        try:
            queries.save_fluency_metrics(session_id, fm)
        except Exception:
            pass
    return result
