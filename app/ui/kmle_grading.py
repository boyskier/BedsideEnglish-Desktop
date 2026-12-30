"""Grade and store Korean CPX sessions — the blocking half of the CPX screens.

Port of the storing halves of Android's `MainViewModel.completeKmleCpxSession`,
`gradeKmlePeerRecording` and the CPX branch of `retrySessionAnalysis`. The pure
decisions (what to grade, when a failure may be swallowed, what the summary
says) stay in `app.analysis.kmle_session`; this module adds the two things that
are not pure — the provider call and the database row.

Nothing here touches tkinter. Every function blocks on the network and is meant
to be called from a worker thread (`kmle_common.run_in_background`).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

from app.analysis import kmle_cpx, kmle_cpx_scorecard, kmle_dev_grader, kmle_peer, kmle_session
from app.analysis import org_json as oj
from app.db import kmle_queries

_KEY_ENV = {"gemini": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}

Turns = Sequence[tuple[str, str]]


def stored_turns(turns: Turns) -> list[tuple[str, str]]:
    """Live turns in the roles a CPX row stores: the learner is "doctor", as on Android."""
    return [
        ("doctor" if role in ("doctor", "user") else "patient", text)
        for role, text in turns if text and str(text).strip()
    ]


@dataclass
class Grader:
    """One grading call's provider, and the usage it reported once it ran."""

    # None when no analysis key is available: the station is stored locked.
    evaluate: Optional[Callable[[str, str], str]]
    backend: str = ""
    usage: dict = field(default_factory=dict)


def _has_key(backend: str) -> bool:
    return bool((os.environ.get(_KEY_ENV.get(backend, ""), "") or "").strip())


def make_grader(session: kmle_cpx.SessionCase, turns: Turns, *, dev_mode: bool = False,
                fallback_backend: str | None = None) -> Grader:
    """The grader this install can run right now.

    `--dev` gets the scripted grader (no API call). Otherwise the learner's
    feedback provider, falling back to Gemini when that provider has no key —
    the same "one free key runs everything" rule the English analysis follows.
    `fallback_backend` forces a provider when the chosen one cannot run (peer
    mode already holds a Gemini key by the time it grades).
    """
    if dev_mode:
        return Grader(lambda _system, _user: kmle_dev_grader.reply(session, turns), backend="mock")

    from app.analysis.feedback_engine import _resolve_feedback_backend

    backend = _resolve_feedback_backend()
    if backend == "demo" or not _has_key(backend):
        if fallback_backend and _has_key(fallback_backend):
            backend = fallback_backend
        elif _has_key("gemini"):
            backend = "gemini"
        else:
            return Grader(None)

    grader = Grader(None, backend=backend)

    def evaluate(system_prompt: str, user_prompt: str) -> str:
        from app.analysis import analysis_providers

        raw, usage = analysis_providers.evaluate_prompts_with_usage(backend, system_prompt, user_prompt)
        grader.usage.update(usage or {})
        return raw

    grader.evaluate = evaluate
    return grader


def _store_cost(session_id: int, grader: Grader, voice_usage: Any = None) -> None:
    try:
        if voice_usage is not None:
            from app.db import queries

            queries.save_voice_usage(session_id, voice_usage)
    except Exception:
        pass
    try:
        kmle_queries.save_session_cost(session_id, grader.backend, grader.usage)
    except Exception:
        # Cost tracking must never cost the learner their grade.
        pass


@dataclass(frozen=True)
class StationStored:
    """What `finish_station` left in the database."""

    session_id: int
    # None when grading failed and the row was marked analysis-failed.
    outcome: Optional[kmle_session.GradeOutcome]
    error: str = ""
    result: Optional[kmle_session.KmleCpxResult] = None


def finish_station(
    session_id: int,
    case_json: str,
    turns: Turns,
    duration_seconds: int,
    *,
    in_mock: bool = False,
    dev_mode: bool = False,
    voice_usage: Any = None,
) -> StationStored:
    """Grade a finished station and store its row.

    A grading failure outside a mock exam marks the row analysis-failed (the
    transcript is kept and 기록 can grade it again) and comes back as `error`. A
    mock-exam station never fails here: `kmle_session.grade` stores it ungraded
    so the circuit moves on.
    """
    session = kmle_cpx.session_case(case_json)
    if session is None:
        raise ValueError("이 스테이션의 채점표를 읽지 못했어요. 스테이션을 다시 골라 주세요.")
    turns = stored_turns(turns)
    transcript = kmle_session.transcript_json(turns)
    learner_turns = kmle_session.learner_turn_count(turns)
    grader = make_grader(session, turns, dev_mode=dev_mode)
    try:
        outcome = kmle_session.grade(session, turns, grader.evaluate, in_mock=in_mock)
    except Exception as exc:  # noqa: BLE001 - every failure becomes a retryable row
        kmle_queries.mark_analysis_failed(
            session_id, duration_seconds=duration_seconds, raw_case_json=case_json,
            raw_transcript=transcript, learner_turn_count=learner_turns,
        )
        _log_failure(session_id, exc)
        _store_cost(session_id, grader, voice_usage)
        return StationStored(session_id, None, str(exc) or type(exc).__name__)

    kmle_queries.finalize_station(
        session_id,
        duration_seconds=duration_seconds,
        raw_case_json=case_json,
        raw_transcript=transcript,
        learner_turn_count=learner_turns,
        raw_eval_json=outcome.raw_eval,
        summary_feedback=kmle_session.summary_feedback(outcome.scorecard),
        analysis_model=str(grader.usage.get("model_used") or "") or None,
    )
    _store_cost(session_id, grader, voice_usage)
    return StationStored(session_id, outcome)


def regrade(row: Any, *, dev_mode: bool = False) -> kmle_session.GradeOutcome:
    """Grade a stored row that has no grade yet (기록 → 채점하기). Raises when it cannot.

    A row that failed, a row stored without a key, and a mock-exam station whose
    grading failed are all the same case here: a transcript with no verdicts.
    """
    case_json = kmle_session._value(row, "raw_case_json")
    session = kmle_cpx.session_case(case_json)
    if session is None:
        raise ValueError("이 기록의 채점표를 읽지 못했어요.")
    turns = kmle_session.parse_transcript_turns(kmle_session._value(row, "raw_transcript"))
    grader = make_grader(session, turns, dev_mode=dev_mode)
    if grader.evaluate is None:
        raise ValueError("채점하려면 분석용 API 키가 필요해요. 설정에서 무료 Gemini 키를 넣어 주세요.")
    outcome = kmle_session.grade(session, turns, grader.evaluate, in_mock=False)
    session_id = int(kmle_session._value(row, "id"))
    kmle_queries.store_grade(
        session_id,
        raw_eval_json=outcome.raw_eval,
        summary_feedback=kmle_session.summary_feedback(
            outcome.scorecard, peer=kmle_peer.is_peer(case_json),
        ),
        analysis_model=str(grader.usage.get("model_used") or "") or None,
    )
    _store_cost(session_id, grader)
    return outcome


def _log_failure(session_id: int, exc: BaseException) -> None:
    try:
        import traceback

        from app.db.database import log_event

        log_event(
            "ERROR", f"CPX grading failed: {type(exc).__name__}", session_id,
            "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
        )
    except Exception:
        pass


# ── 친구와 역할극 ───────────────────────────────────────────────────────────────

def _gemini_model() -> str:
    from app.analysis import analysis_providers
    from app.db.queries import get_setting

    return (get_setting("analysis_model_gemini", "") or "").strip() or analysis_providers.ANALYSIS_MODELS["gemini"]


def transcribe_recording(session: kmle_cpx.SessionCase, audio: bytes, mime_type: str) -> str:
    """The recorded role-play as the transcription model's JSON text (Gemini, long form)."""
    from app import api_keys
    from app.api import gemini_service

    key = api_keys.active_key("gemini")
    if not key:
        raise ValueError(
            "녹음을 받아 적으려면 Gemini API 키가 필요해요. 설정에서 무료 Gemini 키를 넣어 주세요."
        )
    return gemini_service.transcribe_long_recording(
        api_key=key,
        model=_gemini_model(),
        audio=audio,
        mime_type=mime_type,
        prompt=kmle_peer.transcription_prompt(session),
        response_schema=kmle_peer.transcription_schema(),
    )


def dev_transcript() -> str:
    """`--dev` only: a scripted role-play in the transcription model's JSON shape."""
    turns: list[dict] = []
    for doctor, patient in zip(kmle_session.MOCK_LEARNER_LINES, kmle_session.MOCK_PATIENT_LINES):
        turns.append({"speaker": "doctor", "text": doctor})
        turns.append({"speaker": "patient", "text": patient})
    return oj.to_json({"turns": turns})


def grade_peer_recording(
    launch: kmle_session.KmleCpxLaunch,
    audio: bytes,
    mime_type: str,
    duration_seconds: int,
    *,
    dev_mode: bool = False,
    on_stage: Callable[[str], None] | None = None,
    transcribe: Callable[[kmle_cpx.SessionCase, bytes, str], str] | None = None,
) -> int:
    """Transcribe a recorded role-play, grade it, store it. Returns the new session id.

    `on_stage` is called with "transcribing" then "grading" — from the calling
    (worker) thread, so it must only set plain state. Nothing is stored unless
    both steps succeed, so a failure can be retried from the same recording.
    """
    session = kmle_cpx.session_case(launch.case_json)
    if session is None:
        raise ValueError("이 스테이션의 채점표를 읽지 못했어요. 스테이션을 다시 골라 주세요.")
    if on_stage:
        on_stage("transcribing")
    if dev_mode and transcribe is None:
        raw_transcript = dev_transcript()
    else:
        raw_transcript = (transcribe or transcribe_recording)(session, audio, mime_type)
    turns = kmle_peer.parse_transcript(raw_transcript)
    if not any(role == "doctor" for role, _ in turns):
        raise ValueError(
            "녹음에서 학생의사의 말을 찾지 못했어요. 마이크를 두 사람 사이에 두고 다시 녹음해 주세요."
        )

    if on_stage:
        on_stage("grading")
    grader = make_grader(session, turns, dev_mode=dev_mode, fallback_backend="gemini")
    if grader.evaluate is None:
        raise ValueError("채점하려면 분석용 API 키가 필요해요. 설정에서 무료 Gemini 키를 넣어 주세요.")
    system, user = kmle_cpx.build_grading_prompts(session, turns)
    root = kmle_cpx_scorecard.parse_model_json(grader.evaluate(system, user))
    if root is None:
        raise ValueError("채점 결과를 읽지 못했어요. 다시 채점해 주세요.")
    card = kmle_cpx_scorecard.build_for_session(session, root)
    session_id = kmle_queries.insert_peer_session(
        case_name=launch.title,
        case_id=launch.case_id,
        raw_case_json=launch.case_json,
        raw_transcript=kmle_session.transcript_json(turns),
        learner_turn_count=sum(1 for role, _ in turns if role == "doctor"),
        duration_seconds=duration_seconds,
        raw_eval_json=oj.to_json(root),
        summary_feedback=kmle_session.summary_feedback(card, peer=True),
        analysis_model=str(grader.usage.get("model_used") or "") or None,
    )
    _store_cost(session_id, grader)
    return session_id


# ── Stored cards ───────────────────────────────────────────────────────────────

def stored_result(session_id: int) -> Optional[kmle_session.KmleCpxResult]:
    """A stored CPX row as the card on screen, or None when it is not one."""
    row = kmle_queries.get(session_id)
    return kmle_session.open_result(row) if row is not None else None


def apply_override(session_id: int, key: str, status: str) -> Optional[kmle_session.KmleCpxResult]:
    """The learner disputes one checklist verdict (`MainViewModel.overrideKmleItem`).

    Stores the correction beside the grader's reply and returns the rebuilt card,
    or None when the row cannot be corrected (unreadable or never graded). Not
    blocking: a database write, no network.
    """
    row = kmle_queries.get(session_id)
    if row is None:
        return None
    updated = kmle_session.override_item(row["raw_case_json"], row["raw_eval_json"], key, status)
    if updated is None:
        return None
    kmle_queries.update_raw_eval(session_id, updated[0])
    return stored_result(session_id)
