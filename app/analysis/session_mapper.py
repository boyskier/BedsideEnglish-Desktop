"""The boundary between stored session rows and the analysis engines.

Port of Android's `analysis/SessionMapper.kt` — ledger LOG-27.

Two jobs, both about *shape* rather than judgement:

1. :func:`to_analysis_map` normalizes a stored session row to the canonical
   snake_case key set with the same defaults on both platforms. The desktop
   reads sqlite rows that already look like this, so the value here is the
   guarantee: every key present, every type settled, no ``None`` reaching an
   engine that expected a number because an older row predates a column.

2. The role remaps. Analysis functions read transcripts in the ``user``/``model``
   convention. Live session plumbing may label turns for the screen instead
   (``doctor``/``patient``), so the two conventions are reconciled here rather
   than in each engine.

Note the two remaps are deliberately *not* the same function.
:func:`transcript_with_python_roles` rewrites two names and passes every other
role through untouched; :func:`python_role` classifies into two buckets, with
``system`` and the scene-change narrator held out. Android keeps the same split.
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Mapping

from app.analysis.score_domains import is_everyday_session

# Scene-change stage directions are nobody's speech. Android reads this from
# voice/SceneTransition.kt, and so does the desktop now that ledger LOG-13 has
# landed; re-exported here because callers already import it from this module.
from app.voice.scene_transition import NARRATOR_ROLE  # noqa: E402,F401


def python_role(role: str) -> str:
    """Classify a live-session role into the convention analysis functions read.

    ``narrator`` is preserved rather than folded into ``model``: a "[SCENE
    CHANGE]" stage direction is nobody's speech, and counting it as the
    partner's words made a learner's talk-time ratio shrink *because* they
    changed scene. It is preserved rather than dropped because callers index
    the result against transcript positions.
    """
    if role in ("doctor", "user"):
        return "user"
    if role == "system":
        return "system"
    if role == NARRATOR_ROLE:
        return role
    return "model"


def _turn_pair(turn: Any) -> tuple[str, str]:
    """Accept either a ``{"role": ..., "text": ...}`` mapping or a (role, text) pair."""
    if isinstance(turn, Mapping):
        return str(turn.get("role") or ""), str(turn.get("text") or "")
    role, text = turn
    return str(role or ""), str(text or "")


def to_python_role_transcript_maps(turns: Iterable[Any] | None) -> list[dict[str, str]]:
    """Remap the live in-memory turn list before it is ever serialized."""
    return [
        {"role": python_role(role), "text": text}
        for role, text in (_turn_pair(turn) for turn in (turns or []))
    ]


def to_python_role_transcript_json(turns: Iterable[Any] | None) -> str:
    """Same remap as :func:`to_python_role_transcript_maps`, as a storage blob."""
    return json.dumps(to_python_role_transcript_maps(turns), ensure_ascii=False)


def transcript_with_python_roles(raw_transcript: Any) -> str:
    """Rewrite a stored transcript's display roles into the analysis convention.

    Accepts the transcript blob itself or the session row holding it.

    Only ``doctor`` and ``patient`` are rewritten — every other role, including
    ``narrator`` and ``system``, passes through unchanged, which keeps this
    agreeing with :func:`python_role`. An unparseable transcript is returned as
    it was: History showing the raw text beats History showing nothing.
    """
    raw = raw_transcript
    if not isinstance(raw, str):
        raw = _get(raw, "raw_transcript")
    raw = "" if raw is None else str(raw)
    try:
        turns = json.loads(raw)
        if not isinstance(turns, list):
            raise ValueError("transcript is not an array")
        remapped = []
        for turn in turns:
            if not isinstance(turn, Mapping):
                raise ValueError("transcript turn is not an object")
            turn = dict(turn)
            role = turn.get("role")
            role = "" if role is None else str(role)
            # optString semantics: an absent role becomes "" and is written back.
            turn["role"] = "user" if role == "doctor" else "model" if role == "patient" else role
            remapped.append(turn)
        return json.dumps(remapped, ensure_ascii=False)
    except (ValueError, TypeError):
        return raw


def clinical_transcripts_with_python_roles(sessions: Iterable[Any] | None) -> list[str]:
    """Transcripts of the clinical sessions only, for the vocabulary tracker.

    Classifying and mapping in one pass keeps the selection tied to a single
    snapshot instead of indexing a second, possibly shorter, list.
    """
    return [
        transcript_with_python_roles(row)
        for row in (sessions or [])
        if row is not None and not is_everyday_session(row)
    ]


def _get(session: Any, key: str) -> Any:
    """Read one column from a dict, a sqlite3.Row, or an object with attributes."""
    if isinstance(session, Mapping):
        return session.get(key)
    try:
        return session[key]
    except (TypeError, KeyError, IndexError):
        return getattr(session, key, None)


def _text(session: Any, key: str, default: str | None = None) -> str | None:
    value = _get(session, key)
    if value is None:
        return default
    return str(value)


def _int(session: Any, key: str, default: int = 0) -> int:
    value = _get(session, key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return int(value)


def _float(session: Any, key: str, default: float = 0.0) -> float:
    value = _get(session, key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def _bool(session: Any, key: str, default: bool) -> bool:
    value = _get(session, key)
    return value if isinstance(value, bool) else default


def to_analysis_map(session: Any) -> dict[str, Any]:
    """Normalize a stored session row to the canonical analysis dict.

    Key order and defaults mirror Android's ``SessionEntity.toAnalysisMap()``, so
    a row that predates a column reads as that column's default rather than as
    ``None``.
    """
    return {
        "id": _int(session, "id"),
        "created_at": _text(session, "created_at", "2026-01-01T00:00:00"),
        "mode": _text(session, "mode", "encounter"),
        "analysis_domain": _text(session, "analysis_domain", "clinical"),
        "case_name": _text(session, "case_name", ""),
        "case_id": _text(session, "case_id"),
        "eval_template": _text(session, "eval_template"),
        "voice_backend": _text(session, "voice_backend", "gemini"),
        "voice_model": _text(session, "voice_model"),
        "analysis_model": _text(session, "analysis_model"),
        "duration_seconds": _int(session, "duration_seconds"),
        "learner_turn_count": _int(session, "learner_turn_count"),
        "raw_case_json": _text(session, "raw_case_json", "{}"),
        "raw_claude_response": _text(session, "raw_claude_response"),
        "raw_eval_json": _text(session, "raw_eval_json"),
        "raw_transcript": _text(session, "raw_transcript", "[]"),
        "corrections": _text(session, "corrections"),
        "anki_cards": _text(session, "anki_cards"),
        "checklist_results": _text(session, "checklist_results"),
        "empathy_markers_found": _text(session, "empathy_markers_found"),
        "grammar_score": _float(session, "grammar_score"),
        "medical_accuracy_score": _float(session, "medical_accuracy_score"),
        "clinical_reasoning_score": _float(session, "clinical_reasoning_score"),
        "professionalism_score": _float(session, "professionalism_score"),
        "fluency_score": _float(session, "fluency_score"),
        "self_grammar": _float(session, "self_grammar"),
        "self_medical_accuracy": _float(session, "self_medical_accuracy"),
        "self_clinical_reasoning": _float(session, "self_clinical_reasoning"),
        "self_professionalism": _float(session, "self_professionalism"),
        "self_fluency": _float(session, "self_fluency"),
        "self_scores_json": _text(session, "self_scores_json"),
        "history_completeness": _float(session, "history_completeness"),
        "ice_elicited": _int(session, "ice_elicited"),
        "student_soap_note": _text(session, "student_soap_note"),
        "soap_note": _text(session, "soap_note"),
        "reference_soap": _text(session, "reference_soap"),
        "summary_feedback": _text(session, "summary_feedback"),
        "debrief_chat": _text(session, "debrief_chat"),
        "debrief_insights": _text(session, "debrief_insights"),
        "docx_path": _text(session, "docx_path"),
        "claude_input_tokens": _int(session, "claude_input_tokens"),
        "claude_output_tokens": _int(session, "claude_output_tokens"),
        "claude_cached_tokens": _int(session, "claude_cached_tokens"),
        "claude_cost_usd": _float(session, "claude_cost_usd"),
        "voice_cost_usd": _float(session, "voice_cost_usd"),
        "total_cost_usd": _float(session, "total_cost_usd"),
        "voice_input_text_tokens": _int(session, "voice_input_text_tokens"),
        "voice_input_audio_tokens": _int(session, "voice_input_audio_tokens"),
        "voice_output_text_tokens": _int(session, "voice_output_text_tokens"),
        "voice_output_audio_tokens": _int(session, "voice_output_audio_tokens"),
        "voice_cached_input_text_tokens": _int(session, "voice_cached_input_text_tokens"),
        "voice_cached_input_audio_tokens": _int(session, "voice_cached_input_audio_tokens"),
        "voice_thinking_tokens": _int(session, "voice_thinking_tokens"),
        "voice_usage_exact": _bool(session, "voice_usage_exact", False),
        "cost_estimated": _bool(session, "cost_estimated", True),
        "cost_report_path": _text(session, "cost_report_path"),
        "deleted_at": _text(session, "deleted_at"),
        "user_word_count": _int(session, "user_word_count"),
        "words_per_minute": _float(session, "words_per_minute"),
        "filler_rate": _float(session, "filler_rate"),
        "talk_time_ratio": _float(session, "talk_time_ratio"),
    }


def to_analysis_maps(sessions: Iterable[Any] | None) -> list[dict[str, Any]]:
    return [to_analysis_map(row) for row in (sessions or [])]
