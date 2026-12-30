"""Storage for Korean CPX sessions (`mode = kmle_cpx`, `analysis_domain = kmle`).

The desktop counterpart of the `SessionEntity` rows Android's
`MainViewModel.completeKmleCpxSession` / `gradeKmlePeerRecording` write. A CPX
row uses the same `sessions` table as every other session, but none of the
English analysis columns: what is stored is

* `raw_case_json`   — the composed session case, exactly as launched
* `raw_transcript`  — `[{"role", "text"}]`, the learner as "doctor"
* `raw_eval_json`   — the grader's reply (or the locked placeholder)
* `summary_feedback`, `learner_turn_count`, `duration_seconds`, `end_reason`

and the scorecard is rebuilt from the first three every time it is shown
(`kmle_session.open_result`). `raw_claude_response` stays NULL, which is also
what keeps a CPX row out of every "analyzed English session" count.

Reading goes through `queries.list_kmle_sessions`; the English lists in
`queries` exclude these rows.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from app.analysis import kmle_cpx, kmle_peer
from app.db import queries
from app.db.database import backup_db, get_connection

END_COMPLETED = "completed"
END_ANALYSIS_FAILED = "analysis_failed"
END_DISCARDED = "discarded"


def list_sessions(limit: int = 1000) -> list[dict]:
    """Every stored CPX row, newest first."""
    return queries.list_kmle_sessions(limit)


def get(session_id: int) -> Optional[dict]:
    return queries.get_session(session_id)


def stamp_station_row(session_id: int, *, case_name: str, case_id: str, raw_case_json: str) -> None:
    """Make a freshly created draft row a CPX row, before the first turn arrives.

    `SessionBase` creates the draft from its own per-session case snapshot, which
    carries desktop playback fields the CPX logic never reads. The row must hold
    the launch's case text itself: the scorecard, the mock-exam tag and the scope
    are all read back from it, and an interrupted station is re-graded from it.
    """
    conn = get_connection()
    conn.execute(
        """UPDATE sessions SET
               mode=?, analysis_domain=?, eval_template=?,
               case_name=?, case_id=?, raw_case_json=?, raw_eval_json=NULL
           WHERE id=?""",
        (kmle_cpx.SESSION_MODE, kmle_cpx.ANALYSIS_DOMAIN, kmle_cpx.SESSION_MODE,
         case_name, case_id, raw_case_json, session_id),
    )
    conn.commit()
    conn.close()


def finalize_station(
    session_id: int,
    *,
    duration_seconds: int,
    raw_case_json: str,
    raw_transcript: str,
    learner_turn_count: int,
    raw_eval_json: str,
    summary_feedback: str,
    analysis_model: str | None = None,
) -> None:
    """Store a finished station: graded, or locked when no grader could run."""
    conn = get_connection()
    conn.execute(
        """UPDATE sessions SET
               mode=?, analysis_domain=?, eval_template=?,
               duration_seconds=?, raw_case_json=?, raw_transcript=?,
               learner_turn_count=?, raw_eval_json=?, summary_feedback=?,
               analysis_model=COALESCE(?, analysis_model), end_reason=?
           WHERE id=?""",
        (kmle_cpx.SESSION_MODE, kmle_cpx.ANALYSIS_DOMAIN, kmle_cpx.SESSION_MODE,
         int(duration_seconds), raw_case_json, raw_transcript,
         int(learner_turn_count), raw_eval_json, summary_feedback,
         analysis_model, END_COMPLETED, session_id),
    )
    conn.commit()
    conn.close()
    backup_db(session_id)


def mark_analysis_failed(
    session_id: int,
    *,
    duration_seconds: int,
    raw_case_json: str,
    raw_transcript: str,
    learner_turn_count: int,
) -> None:
    """The grading call failed: keep the transcript, leave the card ungraded, allow a retry.

    `raw_eval_json` stays NULL and `summary_feedback` blank, so the row reads as
    "not graded yet" in 기록 and its 채점하기 button grades it again.
    """
    conn = get_connection()
    conn.execute(
        """UPDATE sessions SET
               duration_seconds=?, raw_case_json=?, raw_transcript=?,
               learner_turn_count=?, raw_eval_json=NULL, end_reason=?
           WHERE id=?""",
        (int(duration_seconds), raw_case_json, raw_transcript,
         int(learner_turn_count), END_ANALYSIS_FAILED, session_id),
    )
    conn.commit()
    conn.close()
    backup_db(session_id)


def mark_discarded(session_id: int, duration_seconds: int) -> None:
    """The learner left without grading (or said nothing): not a practice record."""
    conn = get_connection()
    conn.execute(
        "UPDATE sessions SET duration_seconds=?, end_reason=? WHERE id=?",
        (int(duration_seconds), END_DISCARDED, session_id),
    )
    conn.commit()
    conn.close()


def store_grade(session_id: int, *, raw_eval_json: str, summary_feedback: str,
                analysis_model: str | None = None) -> None:
    """Write a grade onto an existing row (a retry from 기록)."""
    conn = get_connection()
    conn.execute(
        """UPDATE sessions SET raw_eval_json=?, summary_feedback=?,
               analysis_model=COALESCE(?, analysis_model), end_reason=?
           WHERE id=?""",
        (raw_eval_json, summary_feedback, analysis_model, END_COMPLETED, session_id),
    )
    conn.commit()
    conn.close()
    backup_db(session_id)


def update_raw_eval(session_id: int, raw_eval_json: str) -> None:
    """Store a corrected grader reply (the learner disputed a verdict)."""
    conn = get_connection()
    conn.execute("UPDATE sessions SET raw_eval_json=? WHERE id=?", (raw_eval_json, session_id))
    conn.commit()
    conn.close()


def insert_peer_session(
    *,
    case_name: str,
    case_id: str,
    raw_case_json: str,
    raw_transcript: str,
    learner_turn_count: int,
    duration_seconds: int,
    raw_eval_json: str,
    summary_feedback: str,
    analysis_model: str | None = None,
) -> int:
    """Store a graded friend role-play. Returns the new row id.

    Unlike a live station there is no draft row: the recording is transcribed and
    graded first, and only a session that produced both is stored.
    """
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO sessions
           (created_at, mode, analysis_domain, case_name, case_id, eval_template,
            voice_backend, analysis_model, duration_seconds, raw_transcript,
            learner_turn_count, raw_case_json, raw_eval_json, summary_feedback, end_reason)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            kmle_cpx.SESSION_MODE, kmle_cpx.ANALYSIS_DOMAIN, case_name, case_id,
            kmle_cpx.SESSION_MODE, kmle_peer.VOICE_BACKEND, analysis_model,
            int(duration_seconds), raw_transcript, int(learner_turn_count),
            raw_case_json, raw_eval_json, summary_feedback, END_COMPLETED,
        ),
    )
    conn.commit()
    session_id = cur.lastrowid
    conn.close()
    backup_db(session_id)
    return session_id


def save_session_cost(session_id: int, backend: str, usage: dict[str, Any] | None) -> None:
    """The session's tokens and cost, in the same columns every other session uses.

    Computed the way the English analysis path computes them
    (`cost_tracker.build_report_from_session`): the grading call from the usage
    the provider reported, the live voice from its exact counts when the socket
    reported any, otherwise from the estimate over the stored turns. A peer
    session (`voice_backend = "peer"`) and the offline patient have no voice cost.

    Unlike that path this writes no cost-report text file — the report renders an
    English session and is of no use for a CPX row. Call after the row is
    finalized, so the duration, transcript and voice counts are already stored.
    """
    from app.analysis import cost_tracker

    row = queries.get_session(session_id)
    if row is None:
        return
    usage = dict(usage or {})
    model = str(usage.get("model_used") or "").strip()
    if model:
        queries.update_session_models(session_id, analysis_model=model)
        row["analysis_model"] = model
    elif not usage:
        # No grading call was made: there is no analysis model to price.
        row["analysis_model"] = ""
    report = cost_tracker.build_report_from_session(
        row,
        analysis_provider=backend if backend in ("claude", "gemini", "openai") else "gemini",
        analysis_usage={
            "input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
            "cached_tokens": int(usage.get("cached_tokens") or 0),
        },
    )
    queries.save_cost_data(
        session_id,
        report.claude_input_tokens, report.claude_output_tokens, report.claude_cached_input_tokens,
        report.claude_cost_usd, report.voice_cost_usd, report.total_cost_usd,
        row.get("cost_report_path"),
    )
    # A cost is an estimate only when a live voice session reported no usage of its own.
    estimated = (
        str(row.get("voice_backend") or "").lower() in ("gemini", "openai")
        and not row.get("voice_usage_exact")
    )
    conn = get_connection()
    conn.execute("UPDATE sessions SET cost_estimated=? WHERE id=?", (1 if estimated else 0, session_id))
    conn.commit()
    conn.close()
