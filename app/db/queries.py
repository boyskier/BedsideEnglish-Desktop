import json
from datetime import datetime, timezone, timedelta
from typing import Optional, Any

from app.db.database import get_connection, backup_db
from app.analysis.score_domains import (
    clinical_sessions,
    infer_analysis_domain,
    is_everyday_session,
    normalize_survival_scores,
)
from app.analysis.score_scale import to_ten


# Korean CPX rows (`mode = kmle_cpx`, `analysis_domain = kmle`) are graded in
# Korean on medical content. Android drops them from `MainViewModel.sessions`
# before any English screen reads it; this is the same single filtering point for
# the desktop: every English list and aggregate below carries this clause, and
# only `list_kmle_sessions` reads the other side.
_ENGLISH_ROWS = "(mode <> 'kmle_cpx' AND analysis_domain <> 'kmle')"
_KMLE_ROWS = "(mode = 'kmle_cpx' OR analysis_domain = 'kmle')"


def _session_local_date(stored_timestamp: str):
    """Convert the app's UTC session timestamp to the machine's local date.

    Historical rows use a naive ISO value even though they were written from
    ``datetime.now(timezone.utc)``. Treat naive values as UTC for compatibility;
    timezone-aware rows are handled directly.
    """
    dt = datetime.fromisoformat(stored_timestamp)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().date()


def get_setting(key: str, default: str = "") -> str:
    conn = get_connection()
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?,?,?)",
        (key, value, datetime.now(timezone.utc).replace(tzinfo=None).isoformat()),
    )
    conn.commit()
    conn.close()


def create_session(
    mode: str,
    case_name: str,
    case_id: Optional[str],
    eval_template: Optional[str],
    voice_backend: str,
    raw_case_json: dict,
    raw_eval_json: Optional[dict],
) -> int:
    analysis_domain = infer_analysis_domain(
        raw_case_json,
        raw_eval_json,
        mode=mode,
        eval_template=eval_template,
    )
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO sessions
        (created_at, mode, analysis_domain, case_name, case_id, eval_template, voice_backend,
         raw_transcript, raw_case_json, raw_eval_json)
        VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            mode,
            analysis_domain,
            case_name,
            case_id,
            eval_template,
            voice_backend,
            json.dumps([]),
            json.dumps(raw_case_json),
            json.dumps(raw_eval_json) if raw_eval_json else None,
        ),
    )
    conn.commit()
    session_id = cur.lastrowid
    conn.close()
    return session_id


def append_turn(session_id: int, turn: dict) -> None:
    """Persist a single transcript turn immediately (never lose data)."""
    conn = get_connection()
    row = conn.execute(
        "SELECT raw_transcript FROM sessions WHERE id=?", (session_id,)
    ).fetchone()
    if row:
        turns = json.loads(row["raw_transcript"])
        turns.append(turn)
        conn.execute(
            "UPDATE sessions SET raw_transcript=? WHERE id=?",
            (json.dumps(turns), session_id),
        )
        if (turn.get("role") == "user"
                and str(turn.get("text") or "").strip()):
            conn.execute(
                """UPDATE sessions
                   SET learner_turn_count = COALESCE(learner_turn_count, 0) + 1
                   WHERE id=?""",
                (session_id,),
            )
        conn.commit()
    conn.close()


def _pick(d: dict, *keys):
    """Return the first key whose value is present (not None), preserving 0.0."""
    for k in keys:
        v = d.get(k)
        if v is not None:
            return v
    return None


def finalize_session(session_id: int, duration_seconds: int, analysis: dict) -> None:
    if analysis is None:
        scores = {}
        soap = None
        raw_response = None
        checklist = None
        history_completeness = None
        ice_elicited = None
        empathy_markers = None
        corrections = None
        anki_cards = None
        summary_feedback = None
    else:
        scores = analysis.get("overall_scores") or {}
        soap = analysis.get("soap_note")
        raw_response = json.dumps(analysis)
        checklist = json.dumps(analysis.get("checklist_results")) if analysis.get("checklist_results") is not None else None
        history_completeness = analysis.get("history_completeness")
        ice_elicited = (1 if analysis["ice_elicited"] else 0) if "ice_elicited" in analysis else None
        empathy_markers = json.dumps(analysis.get("empathy_markers_found")) if analysis.get("empathy_markers_found") is not None else None
        corrections = json.dumps(analysis.get("corrections")) if analysis.get("corrections") is not None else None
        anki_cards = json.dumps(analysis.get("anki_cards")) if analysis.get("anki_cards") is not None else None
        summary_feedback = analysis.get("summary_feedback")

    conn = get_connection()
    session_row = conn.execute(
        "SELECT mode, analysis_domain, raw_case_json FROM sessions WHERE id=?", (session_id,)
    ).fetchone()
    everyday = is_everyday_session(session_row) if session_row else False
    # The legacy table has no everyday-score columns. Preserve only the two
    # genuinely shared language signals and keep Survival values out of columns
    # whose names/consumers are explicitly clinical.
    grammar_score = _pick(scores, "naturalness", "grammar") if everyday else scores.get("grammar")
    fluency_score = _pick(scores, "fluency", "communication_fluency") if everyday else _pick(
        scores, "communication_fluency", "fluency"
    )
    conn.execute(
        """UPDATE sessions SET
            duration_seconds=?,
            raw_claude_response=?,
            grammar_score=?,
            medical_accuracy_score=?,
            clinical_reasoning_score=?,
            professionalism_score=?,
            fluency_score=?,
            checklist_results=?,
            history_completeness=?,
            ice_elicited=?,
            empathy_markers_found=?,
            soap_note=?,
            corrections=?,
            anki_cards=?,
            summary_feedback=?
        WHERE id=?""",
        (
            duration_seconds,
            raw_response,
            grammar_score,
            None if everyday else scores.get("medical_accuracy"),
            None if everyday else scores.get("clinical_reasoning"),
            None if everyday else scores.get("professionalism"),
            fluency_score,
            checklist,
            history_completeness,
            ice_elicited,
            empathy_markers,
            json.dumps(soap) if soap else None,
            corrections,
            anki_cards,
            summary_feedback,
            session_id,
        ),
    )
    conn.commit()
    conn.close()
    backup_db(session_id)


def update_session_models(session_id: int, voice_model: Optional[str] = None, analysis_model: Optional[str] = None) -> None:
    conn = get_connection()
    if voice_model is not None:
        conn.execute("UPDATE sessions SET voice_model=? WHERE id=?", (voice_model, session_id))
    if analysis_model is not None:
        conn.execute("UPDATE sessions SET analysis_model=? WHERE id=?", (analysis_model, session_id))
    conn.commit()
    conn.close()


def save_voice_usage(session_id: int, usage) -> None:
    """Persist a session's exact, provider-reported voice token counts.

    The columns have existed since INF-01 and `cost_tracker._stored_voice_usage`
    has read them since LOG-22; nothing wrote them until the live socket
    started reporting (LOG-29d). `voice_usage_exact` is the flag that tells the
    pricing path to use these instead of reconstructing context from audio
    duration.
    """
    conn = get_connection()
    conn.execute(
        """UPDATE sessions SET
               voice_input_text_tokens=?, voice_input_audio_tokens=?,
               voice_output_text_tokens=?, voice_output_audio_tokens=?,
               voice_cached_input_text_tokens=?, voice_cached_input_audio_tokens=?,
               voice_thinking_tokens=?, voice_usage_exact=1
           WHERE id=?""",
        (
            int(usage.input_text_tokens), int(usage.input_audio_tokens),
            int(usage.output_text_tokens), int(usage.output_audio_tokens),
            int(usage.cached_input_text_tokens), int(usage.cached_input_audio_tokens),
            int(usage.thinking_tokens), session_id,
        ),
    )
    conn.commit()
    conn.close()


def save_cost_data(
    session_id: int,
    claude_input: int,
    claude_output: int,
    claude_cached: int,
    claude_cost: float,
    voice_cost: float,
    total_cost: float,
    report_path: Optional[str] = None,
) -> None:
    conn = get_connection()
    conn.execute(
        """UPDATE sessions SET
            claude_input_tokens=?, claude_output_tokens=?, claude_cached_tokens=?,
            claude_cost_usd=?, voice_cost_usd=?, total_cost_usd=?, cost_report_path=?
        WHERE id=?""",
        (claude_input, claude_output, claude_cached,
         claude_cost, voice_cost, total_cost, report_path,
         session_id),
    )
    conn.commit()
    conn.close()


def save_self_scores(session_id: int, self_scores: dict) -> None:
    conn = get_connection()
    session_row = conn.execute(
        "SELECT mode, analysis_domain, raw_case_json FROM sessions WHERE id=?", (session_id,)
    ).fetchone()
    everyday = is_everyday_session(session_row) if session_row else False
    conn.execute(
        """UPDATE sessions SET
            self_grammar=?, self_medical_accuracy=?,
            self_clinical_reasoning=?, self_professionalism=?, self_fluency=?,
            self_scores_json=?
        WHERE id=?""",
        (
            _pick(self_scores, "naturalness", "grammar") if everyday else self_scores.get("grammar"),
            None if everyday else self_scores.get("medical_accuracy"),
            None if everyday else self_scores.get("clinical_reasoning"),
            None if everyday else self_scores.get("professionalism"),
            _pick(self_scores, "fluency", "communication_fluency") if everyday else _pick(
                self_scores, "communication_fluency", "fluency"
            ),
            json.dumps(self_scores),
            session_id,
        ),
    )
    conn.commit()
    conn.close()


def save_student_soap(session_id: int, soap_text: str) -> None:
    conn = get_connection()
    conn.execute("UPDATE sessions SET student_soap_note=? WHERE id=?", (soap_text, session_id))
    conn.commit()
    conn.close()


def update_session_corrections(session_id: int, corrections_json: str) -> None:
    """UI-27 — persist triage decisions (Android `persistCorrectionDecisions`).

    Rewrites the whole `corrections` column, same as `finalize_session` does
    at analysis time; a later reopen of this session sees each correction's
    `decision`/`learner_prediction` fields already stamped in.
    """
    conn = get_connection()
    conn.execute("UPDATE sessions SET corrections=? WHERE id=?", (corrections_json, session_id))
    conn.commit()
    conn.close()


def save_debrief_chat(session_id: int, chat_json: str) -> None:
    conn = get_connection()
    conn.execute("UPDATE sessions SET debrief_chat=? WHERE id=?", (chat_json, session_id))
    conn.commit()
    conn.close()


def save_debrief_insights(session_id: int, insights_json: str) -> None:
    conn = get_connection()
    conn.execute("UPDATE sessions SET debrief_insights=? WHERE id=?", (insights_json, session_id))
    conn.commit()
    conn.close()


# ── Debrief commitments ───────────────────────────────────────────────────────
#
# During the Socratic debrief the student states concrete intentions ("I'll ask
# about the patient's own concerns before jumping to the plan"). These are the
# highest-signal learning data the debrief produces — a self-authored practice
# target — so they get their own lifecycle: mined at debrief close, injected
# into the NEXT session's analysis for a kept/missed verdict, and graduated
# after being kept twice.

_COMMITMENT_KEPT_TO_GRADUATE = 2
_COMMITMENT_MAX_OPEN = 10


def add_debrief_commitment(
    session_id: Optional[int],
    text: str,
    focus_area: str = "",
) -> Optional[int]:
    """Store a commitment mined from a debrief; returns its row id.

    Deduplicated fuzzily against currently open commitments (the tutor and the
    student rephrase the same intention across debriefs). A restated open
    commitment refreshes its timestamp instead of creating a sibling row.
    """
    text = (text or "").strip()
    if not text:
        return None
    from app.analysis.error_identity import similarity, MATCH_THRESHOLD
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    conn = get_connection()
    open_rows = conn.execute(
        "SELECT id, text FROM debrief_commitments WHERE status='open'"
    ).fetchall()
    for row in open_rows:
        if similarity(text, row["text"]) >= MATCH_THRESHOLD:
            conn.execute(
                "UPDATE debrief_commitments SET created_at=?, session_id=? WHERE id=?",
                (now, session_id, row["id"]),
            )
            conn.commit()
            conn.close()
            return row["id"]
    cur = conn.execute(
        """INSERT INTO debrief_commitments
           (session_id, created_at, text, focus_area, status)
           VALUES (?,?,?,?, 'open')""",
        (session_id, now, text, (focus_area or "").strip()),
    )
    # Keep the open set small: the analysis prompt should carry a few sharp
    # promises, not an ever-growing guilt list. Oldest overflow is dropped.
    if len(open_rows) + 1 > _COMMITMENT_MAX_OPEN:
        conn.execute(
            """UPDATE debrief_commitments SET status='dropped'
               WHERE id IN (
                   SELECT id FROM debrief_commitments WHERE status='open'
                   ORDER BY created_at ASC
                   LIMIT ?
               )""",
            (len(open_rows) + 1 - _COMMITMENT_MAX_OPEN,),
        )
    conn.commit()
    commitment_id = cur.lastrowid
    conn.close()
    return commitment_id


def get_open_commitments(limit: int = 3) -> list[dict]:
    """Open commitments, most recent first (what the next session checks)."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM debrief_commitments
           WHERE status='open' ORDER BY created_at DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def record_commitment_check(
    commitment_id: int,
    result: str,
    session_id: Optional[int] = None,
) -> None:
    """Record a kept/missed/not_applicable verdict from a session analysis.

    ``not_applicable`` (the scenario gave no opportunity) leaves progress
    untouched. Kept twice → the habit graduated; a miss resets the kept
    streak so graduation always means two consecutive keeps.
    """
    result = (result or "").strip().lower()
    if result not in ("kept", "missed", "not_applicable"):
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    conn = get_connection()
    row = conn.execute(
        "SELECT kept_count, status FROM debrief_commitments WHERE id=?",
        (commitment_id,),
    ).fetchone()
    if not row or row["status"] != "open":
        conn.close()
        return
    kept_count = row["kept_count"] or 0
    if result == "kept":
        kept_count += 1
    elif result == "missed":
        kept_count = 0
    status = "kept" if kept_count >= _COMMITMENT_KEPT_TO_GRADUATE else "open"
    conn.execute(
        """UPDATE debrief_commitments SET
               kept_count=?, checked_count=checked_count+1, status=?,
               last_result=?, last_checked_at=?, last_checked_session_id=?
           WHERE id=?""",
        (kept_count, status, result, now, session_id, commitment_id),
    )
    conn.commit()
    conn.close()


def get_commitment_stats() -> dict:
    """Counts by status for progress surfaces."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT status, COUNT(*) AS cnt FROM debrief_commitments GROUP BY status"
    ).fetchall()
    conn.close()
    stats = {"open": 0, "kept": 0, "dropped": 0}
    for r in rows:
        stats[r["status"]] = r["cnt"]
    return stats


def save_docx_path(session_id: int, path: str) -> None:
    conn = get_connection()
    conn.execute("UPDATE sessions SET docx_path=? WHERE id=?", (path, session_id))
    conn.commit()
    conn.close()


def get_session(session_id: int) -> Optional[dict]:
    conn = get_connection()
    row = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_session_case_snapshot(session_id: int, case_data: dict) -> None:
    """Persist the authoritative, analysis-facing case snapshot.

    Session setup is frozen at start, but learning-assistance events can occur
    during the live conversation.  Updating the same snapshot keeps retries
    and post-session analysis reproducible without changing picker state.
    """
    conn = get_connection()
    conn.execute(
        "UPDATE sessions SET raw_case_json=? WHERE id=?",
        (json.dumps(case_data), session_id),
    )
    conn.commit()
    conn.close()


def list_sessions(limit: int = 200, include_kmle: bool = False) -> list[dict]:
    """Sessions newest first. Korean CPX rows are left out unless asked for.

    The English screens (History, dashboard, review builder, feedback trends)
    all read this, so the default is what keeps CPX scores out of them. Pass
    ``include_kmle=True`` only where the question is not about English practice
    (the API cost report counts money, whatever it was spent on).
    """
    where = "deleted_at IS NULL" if include_kmle else f"deleted_at IS NULL AND {_ENGLISH_ROWS}"
    conn = get_connection()
    rows = conn.execute(
        f"SELECT * FROM sessions WHERE {where} ORDER BY created_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def list_kmle_sessions(limit: int = 1000) -> list[dict]:
    """Only the Korean CPX rows, newest first (Android's ``MainViewModel.kmleSessions``)."""
    conn = get_connection()
    rows = conn.execute(
        f"SELECT * FROM sessions WHERE deleted_at IS NULL AND {_KMLE_ROWS} "
        "ORDER BY created_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_demo_tour_stats(case_ids: list[str]) -> dict:
    """Aggregate words spoken/minutes across analyzed keyless-demo sessions
    whose ``case_id`` is one of the tour's real-case pairings."""
    if not case_ids:
        return {"sessions": 0, "words": 0, "minutes": 0}
    conn = get_connection()
    placeholders = ",".join("?" for _ in case_ids)
    row = conn.execute(
        f"""SELECT COUNT(*) AS n,
                   COALESCE(SUM(user_word_count), 0) AS words,
                   COALESCE(SUM(duration_seconds), 0) AS seconds
            FROM sessions
            WHERE deleted_at IS NULL AND voice_backend='demo'
              AND {_ENGLISH_ROWS}
              AND case_id IN ({placeholders})""",
        tuple(case_ids),
    ).fetchone()
    conn.close()
    return {
        "sessions": row["n"] or 0,
        "words": row["words"] or 0,
        "minutes": round((row["seconds"] or 0) / 60),
    }


def list_sessions_by_mode(mode: str, limit: int = 200) -> list[dict]:
    """DB-side History filter so dense practice in one mode cannot hide another."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM sessions
           WHERE deleted_at IS NULL AND LOWER(mode)=LOWER(?)
             AND """ + _ENGLISH_ROWS + """
           ORDER BY created_at DESC LIMIT ?""",
        (str(mode or ""), limit),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def list_clinical_sessions(limit: int = 200) -> list[dict]:
    """Return clinical rows without letting everyday practice crowd them out."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM sessions
           WHERE deleted_at IS NULL AND analysis_domain='clinical'
           ORDER BY created_at DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def list_survival_practice_cases(limit: int = 5000) -> list[dict]:
    """Return compact case snapshots for Survival sessions the learner used.

    A row created by pressing Start is not yet practice.  Require at least one
    non-empty learner turn so abandoned/failed starts cannot inflate novelty
    counts.  The maintained learner-turn counter lets this fetch only compact
    case JSON instead of thousands of full session/transcript/report rows.
    """
    conn = get_connection()
    rows = conn.execute(
        """SELECT raw_case_json
           FROM sessions
           WHERE mode='survival'
             AND deleted_at IS NULL
             AND learner_turn_count > 0
           ORDER BY created_at DESC
           LIMIT ?""",
        (limit,),
    ).fetchall()
    conn.close()

    cases: list[dict] = []
    for row in rows:
        try:
            case = json.loads(row["raw_case_json"] or "{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(case, dict):
            cases.append(case)
    return cases


def list_trash_sessions(limit: int = 200) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        f"SELECT * FROM sessions WHERE deleted_at IS NOT NULL AND {_ENGLISH_ROWS} "
        "ORDER BY deleted_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def soft_delete_session(session_id: int) -> None:
    conn = get_connection()
    conn.execute(
        "UPDATE sessions SET deleted_at=? WHERE id=?",
        (datetime.now(timezone.utc).replace(tzinfo=None).isoformat(), session_id),
    )
    conn.commit()
    conn.close()


def restore_session(session_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE sessions SET deleted_at=NULL WHERE id=?", (session_id,))
    conn.commit()
    conn.close()


def purge_old_trash(days: int = 7) -> int:
    """Permanently delete sessions that have been in Trash for more than `days` days.
    Returns the count of rows removed."""
    from app.voice import learner_audio_store

    cutoff = (
        datetime.now(timezone.utc).replace(tzinfo=None) -
        timedelta(days=days)
    ).isoformat()
    conn = get_connection()
    # Read the transcripts before the rows go: once deleted, nothing on disk
    # names these clips any more and they become orphaned recordings of the
    # learner's own voice. Mirrors Android's Repository.purgeOldTrash().
    doomed = conn.execute(
        """SELECT id, raw_transcript FROM sessions
           WHERE deleted_at IS NOT NULL AND deleted_at < ?""",
        (cutoff,),
    ).fetchall()
    cur = conn.execute(
        "DELETE FROM sessions WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,)
    )
    conn.commit()
    count = cur.rowcount
    conn.close()
    for row in doomed:
        learner_audio_store.delete_audio_referenced_by(row["raw_transcript"] or "")
        learner_audio_store.delete_session_audio(row["id"])
    return count


def get_all_transcripts() -> list[str]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT raw_transcript FROM sessions WHERE raw_transcript IS NOT NULL "
        f"AND deleted_at IS NULL AND {_ENGLISH_ROWS}"
    ).fetchall()
    conn.close()
    return [r["raw_transcript"] for r in rows if r["raw_transcript"]]


def get_all_clinical_transcripts() -> list[str]:
    """Transcript corpus used for clinical/OET vocabulary coverage only."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT raw_transcript FROM sessions
           WHERE raw_transcript IS NOT NULL AND deleted_at IS NULL
             AND analysis_domain='clinical'"""
    ).fetchall()
    conn.close()
    return [row["raw_transcript"] for row in rows if row["raw_transcript"]]


def get_sessions_for_case(case_id: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        # A CPX station plays the same English case file, so it shares the id.
        f"SELECT * FROM sessions WHERE case_id=? AND {_ENGLISH_ROWS} ORDER BY created_at DESC",
        (case_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_session(session_id: int) -> None:
    from app.voice import learner_audio_store

    conn = get_connection()
    row = conn.execute(
        "SELECT raw_transcript FROM sessions WHERE id=?", (session_id,)
    ).fetchone()
    conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
    conn.commit()
    conn.close()
    # Same reason as purge_old_trash. The directory sweep also covers a session
    # that died before its transcript was ever written — Android has no such
    # case, because a Room row is written before the first clip.
    if row is not None:
        learner_audio_store.delete_audio_referenced_by(row["raw_transcript"] or "")
    learner_audio_store.delete_session_audio(session_id)

def finalize_empty_session(session_id: int, duration_seconds: int) -> None:
    conn = get_connection()
    conn.execute(
        "UPDATE sessions SET duration_seconds=? WHERE id=?",
        (duration_seconds, session_id),
    )
    conn.commit()
    conn.close()


# ── SRS / error_items ─────────────────────────────────────────────────────────

try:
    import config as _config
    _SRS_INTERVALS = list(getattr(_config, "SRS_INTERVALS", [1, 3, 7, 14, 30]))
    _MASTERY_STREAK = int(getattr(_config, "SRS_MASTERY_STREAK", 3))
    _ABSENCE_PROMOTE = int(getattr(_config, "SRS_ABSENCE_PROMOTE_SESSIONS", 3))
    _LEECH_LAPSES = int(getattr(_config, "SRS_LEECH_LAPSES", 4))
except Exception:  # pragma: no cover
    _SRS_INTERVALS = [1, 3, 7, 14, 30]
    _MASTERY_STREAK = 3
    _ABSENCE_PROMOTE = 3
    _LEECH_LAPSES = 4


#: `PronunciationEvidencePolicy.OBSERVED_STATE`. Imported by value rather than by
#: module so this query layer keeps no dependency on the analysis package.
_OBSERVED_STATE = "observed"


def _schedule_for_streak(now_dt, streak: int):
    """(interval_days, state, due_iso) for a given correct streak."""
    from datetime import timedelta
    interval = _SRS_INTERVALS[min(streak, len(_SRS_INTERVALS) - 1)]
    state = "mastered" if streak >= _MASTERY_STREAK else "learning"
    return interval, state, (now_dt + timedelta(days=interval)).isoformat()


def upsert_error_item(
    key: str,
    category: str,
    original: str,
    corrected: str,
    explanation: str,
    session_id: Optional[int],
) -> str:
    """Insert or update an error item; return the resolved DB key.

    Identity is fuzzy (see error_identity.best_match) so the same mistake
    phrased differently across sessions collapses onto one row. A re-occurrence
    resets the streak, makes the item immediately due, reverts mastered→learning
    and clears the absence counter (the student just made the mistake again).
    """
    from datetime import timedelta
    from app.analysis.error_identity import best_match
    now_dt = datetime.now(timezone.utc).replace(tzinfo=None)
    now = now_dt.isoformat()
    due_tomorrow = (now_dt + timedelta(days=1)).isoformat()
    conn = get_connection()
    candidates = [
        dict(r) for r in conn.execute(
            "SELECT key, corrected, original, category FROM error_items "
            "WHERE domain='clinical'"
        ).fetchall()
    ]
    matched = best_match(corrected, original, category, candidates)
    resolved = matched or key
    if not matched:
        existing = conn.execute(
            "SELECT domain FROM error_items WHERE key=?", (resolved,)
        ).fetchone()
        if existing and existing["domain"] != "clinical":
            resolved = f"{resolved}:clinical"
    if matched:
        conn.execute(
            """UPDATE error_items SET
                category=?, original=?, corrected=?, explanation=?,
                seen_count=seen_count+1, correct_streak=0, interval_days=1,
                absent_streak=0, due_at=?, last_seen=?, last_session_id=?,
                state=CASE WHEN state='mastered' THEN 'learning' ELSE state END
            WHERE key=?""",
            (category, original, corrected, explanation, now, now, session_id, resolved),
        )
    else:
        conn.execute(
            """INSERT INTO error_items
                (key, category, original, corrected, explanation,
                 state, seen_count, correct_streak, interval_days,
                 due_at, first_seen, last_seen, last_session_id,
                 absent_streak, lapses, domain)
               VALUES (?,?,?,?,?, 'new', 1, 0, 1, ?,?,?,?, 0, 0, 'clinical')""",
            (resolved, category, original, corrected, explanation,
             due_tomorrow, now, now, session_id),
        )
    conn.commit()
    conn.close()
    return resolved


def remove_correction_from_srs(correction: dict, session_id: Optional[int]) -> None:
    """UI-27 — undo `upsert_error_item`'s effect of the *most recent* accept.

    Port of Android `removeCorrectionFromSRS`. Guarded to only act when this
    session was the one that last touched the matched item — an earlier
    session's contribution to `seen_count` must survive an unrelated later
    reset. A first-time occurrence (`seen_count <= 1`) is deleted outright;
    otherwise the item survives with its count decremented and, if it had
    just graduated, un-mastered.
    """
    from app.analysis.error_identity import best_match
    category = correction.get("category") or ""
    corrected = correction.get("corrected") or ""
    original = correction.get("original") or ""
    conn = get_connection()
    candidates = [
        dict(r) for r in conn.execute(
            "SELECT key, corrected, original, category, seen_count, correct_streak, "
            "last_session_id, state FROM error_items WHERE domain='clinical'"
        ).fetchall()
    ]
    key = best_match(corrected, original, category, candidates)
    if not key:
        conn.close()
        return
    item = next((c for c in candidates if c["key"] == key), None)
    if item is None or item["last_session_id"] != session_id:
        conn.close()
        return
    if (item["seen_count"] or 0) <= 1:
        conn.execute("DELETE FROM error_items WHERE key=?", (key,))
    else:
        new_state = "learning" if item["state"] == "mastered" else item["state"]
        conn.execute(
            """UPDATE error_items SET
                seen_count=seen_count-1, last_session_id=NULL, correct_streak=0, state=?
               WHERE key=?""",
            (new_state, key),
        )
    conn.commit()
    conn.close()


def register_session_presence(present_keys, session_id: Optional[int] = None) -> None:
    """Credit implicit progress for active errors that did NOT recur this session.

    Each active (non-mastered) item missing from ``present_keys`` has its
    absence counter bumped; once it reaches SRS_ABSENCE_PROMOTE_SESSIONS the
    item earns one implicit correct review (streak +1, rescheduled, possibly
    mastered) and the counter resets. This closes the positive-signal gap:
    errors the student quietly stopped making in normal practice graduate
    instead of lingering as 'active' forever.
    """
    present = set(present_keys or ())
    now_dt = datetime.now(timezone.utc).replace(tzinfo=None)
    now = now_dt.isoformat()
    conn = get_connection()
    rows = conn.execute(
        "SELECT key, correct_streak, absent_streak FROM error_items "
        "WHERE state != 'mastered' AND domain='clinical'"
    ).fetchall()
    for r in rows:
        if r["key"] in present:
            continue
        absent = (r["absent_streak"] or 0) + 1
        if absent >= _ABSENCE_PROMOTE:
            new_streak = (r["correct_streak"] or 0) + 1
            interval, state, due = _schedule_for_streak(now_dt, new_streak)
            conn.execute(
                """UPDATE error_items SET
                   correct_streak=?, interval_days=?, state=?, due_at=?, last_seen=?,
                   absent_streak=0 WHERE key=?""",
                (new_streak, interval, state, due, now, r["key"]),
            )
        else:
            conn.execute(
                "UPDATE error_items SET absent_streak=? WHERE key=?",
                (absent, r["key"]),
            )
    conn.commit()
    conn.close()


def get_due_error_items(max_items: int = 6) -> list[dict]:
    """Return non-mastered items whose review is due, oldest first."""
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM error_items
           WHERE state != 'mastered' AND due_at <= ? AND domain='clinical'
           ORDER BY due_at ASC, seen_count DESC
           LIMIT ?""",
        (now, max_items),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_all_active_error_items(max_items: int = 6) -> list[dict]:
    """Return active (non-mastered) items regardless of due date."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM error_items
           WHERE state != 'mastered' AND domain='clinical'
           ORDER BY seen_count DESC, due_at ASC
           LIMIT ?""",
        (max_items,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_error_item_review(
    key: str, correct: bool, counts_toward_mastery: bool = True
) -> None:
    """Update streak and schedule after a My Mistakes review.

    Desktop counterpart of Android `MainViewModel.submitSrsAnswer`, and the four
    branches are its four branches.

    A failed review also increments ``lapses`` so stubborn 'leech' items can be
    surfaced. Callers must only pass an explicit True/False — a missing/unmatched
    checklist result must NOT be coerced to False (that would penalise progress
    the model simply failed to echo back). See srs_engine.update_after_review.

    ``counts_toward_mastery=False`` is the spoken-redo path (LOG-06): saying the
    corrected form seconds after reading it is encoding practice, not spaced
    retrieval. Crediting it toward the streak would let a learner reach
    "mastered" without ever recalling the phrase cold.
    """
    from datetime import timedelta
    now_dt = datetime.now(timezone.utc).replace(tzinfo=None)
    now = now_dt.isoformat()
    conn = get_connection()
    row = conn.execute(
        "SELECT correct_streak, state FROM error_items "
        "WHERE key=? AND domain='clinical'", (key,)
    ).fetchone()
    if not row:
        conn.close()
        return
    if correct and row["state"] == _OBSERVED_STATE:
        # A finding that has only ever been *observed* once, re-said correctly on
        # the spot, is most likely transient. Keep the evidence, but do not
        # schedule homework until a later session sees it again.
        due = (now_dt + timedelta(days=7)).isoformat()
        conn.execute(
            """UPDATE error_items SET
               correct_streak=1, interval_days=7, state=?, due_at=?, last_seen=?,
               seen_count=seen_count+1
            WHERE key=? AND domain='clinical'""",
            (_OBSERVED_STATE, due, now, key),
        )
    elif correct and not counts_toward_mastery:
        due = (now_dt + timedelta(days=1)).isoformat()
        conn.execute(
            """UPDATE error_items SET
               due_at=?, last_seen=?, seen_count=seen_count+1, absent_streak=0,
               state='learning'
            WHERE key=? AND domain='clinical'""",
            (due, now, key),
        )
    elif correct:
        new_streak = row["correct_streak"] + 1
        interval, state, due = _schedule_for_streak(now_dt, new_streak)
        conn.execute(
            """UPDATE error_items SET
               correct_streak=?, interval_days=?, state=?, due_at=?, last_seen=?,
               seen_count=seen_count+1, absent_streak=0
            WHERE key=? AND domain='clinical'""",
            (new_streak, interval, state, due, now, key),
        )
    else:
        due = (now_dt + timedelta(days=1)).isoformat()
        conn.execute(
            """UPDATE error_items SET
               correct_streak=0, interval_days=1, state='learning', due_at=?,
               last_seen=?, seen_count=seen_count+1, absent_streak=0, lapses=lapses+1
            WHERE key=? AND domain='clinical'""",
            (due, now, key),
        )
    conn.commit()
    conn.close()


def get_error_item_stats() -> dict:
    """Counts by state plus active/total/leech rollups for the History tab.

    The rollup itself lives in ``analysis.stats_engine`` so it can be tested and
    compared against Android; this only decides which rows it sees.

    ``domain='clinical'`` is the scope, matching ``get_due_error_items`` /
    ``get_all_active_error_items`` / ``get_all_error_items`` / ``get_due_count``:
    the clinical SRS is a clinical-only ladder, and
    ``TestErrorDomainIsolation`` holds all five to that. Android splits the same
    way but one layer out — its ``ErrorTrackerStats`` is domain-agnostic and
    ``SrsScreen`` hands it pre-scoped rows. Same rule, different seam, so the
    engine stays agnostic here too. Pronunciation findings get their own scope
    decision when LOG-04 lands and starts producing them.
    """
    from app.analysis import stats_engine

    conn = get_connection()
    rows = conn.execute(
        "SELECT state, domain, category, lapses FROM error_items WHERE domain='clinical'"
    ).fetchall()
    conn.close()
    return stats_engine.error_item_stats([dict(r) for r in rows])


def get_all_error_items(order_recent: bool = True) -> list[dict]:
    """Every tracked error, for the error-tracker window. Active items first,
    then by most-recently-seen."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM error_items WHERE domain='clinical'
           ORDER BY (state='mastered') ASC, last_seen DESC"""
    ).fetchall()
    conn.close()
    items = [dict(r) for r in rows]
    if not order_recent:
        items.sort(key=lambda d: d.get("seen_count") or 0, reverse=True)
    return items


def is_leech(item: dict) -> bool:
    """A still-active item the student keeps failing."""
    from app.analysis import stats_engine

    return stats_engine.is_leech(item)


def get_streak() -> int:
    """Consecutive calendar days (local time) with at least one completed session.

    ``deleted_at IS NULL`` matters: without it a session the learner trashed still
    held its day in the streak, so deleting a bad attempt left a day the app was
    counting and the learner had disowned (ledger LOG-23).
    """
    from app.analysis import stats_engine

    conn = get_connection()
    rows = conn.execute(
        "SELECT created_at, raw_claude_response, deleted_at FROM sessions "
        "WHERE raw_claude_response IS NOT NULL AND deleted_at IS NULL "
        f"AND {_ENGLISH_ROWS} "
        "ORDER BY created_at DESC"
    ).fetchall()
    conn.close()
    # Stored timestamps are naive UTC; the streak is a *local* calendar question,
    # so convert here and hand the engine plain local dates. An unparseable row is
    # dropped rather than defaulting to today, which would invent a streak day.
    local: list[dict] = []
    for r in rows:
        try:
            stamp = _session_local_date(r["created_at"]).isoformat()
        except Exception:
            continue
        local.append({**dict(r), "created_at": stamp})
    return stats_engine.compute_streak(local)


def has_session_today() -> bool:
    """True if at least one analyzed session was completed today (local time).

    Used by the dashboard's streak display: a streak that counts through
    yesterday but not today is *at risk*, and saying so is the retention nudge.
    """
    from datetime import date
    conn = get_connection()
    rows = conn.execute(
        "SELECT created_at FROM sessions WHERE raw_claude_response IS NOT NULL "
        f"AND {_ENGLISH_ROWS} "
        "ORDER BY created_at DESC LIMIT 50"
    ).fetchall()
    conn.close()
    today = date.today()
    for r in rows:
        try:
            if _session_local_date(r["created_at"]) == today:
                return True
        except Exception:
            continue
    return False


def get_due_count() -> int:
    """Number of error items currently due for SRS review."""
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    conn = get_connection()
    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM error_items "
        "WHERE state != 'mastered' AND due_at <= ? AND domain='clinical'",
        (now,),
    ).fetchone()
    conn.close()
    return row["cnt"] if row else 0


def get_due_count_by(deadline_iso: str) -> int:
    """Number of error items that will be due for SRS review by ``deadline_iso``.

    Used by the session-end "tomorrow's mission" preview: knowing that N
    corrections come due tomorrow makes the reason to return concrete.
    """
    conn = get_connection()
    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM error_items "
        "WHERE state != 'mastered' AND due_at <= ? AND domain='clinical'",
        (deadline_iso,),
    ).fetchone()
    conn.close()
    return row["cnt"] if row else 0


def get_days_since_last_session() -> Optional[int]:
    """Whole calendar days (local time) since the last analyzed session.

    Returns ``None`` when no analyzed session exists (brand-new user — the
    first-run flow owns that state, not the win-back flow). ``0`` = practiced
    today.
    """
    from datetime import date
    conn = get_connection()
    row = conn.execute(
        "SELECT created_at FROM sessions WHERE raw_claude_response IS NOT NULL "
        f"AND {_ENGLISH_ROWS} "
        "ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    conn.close()
    if not row:
        return None
    try:
        last = _session_local_date(row["created_at"])
    except Exception:
        return None
    return max(0, (date.today() - last).days)


def get_tomorrow_mission_preview() -> dict:
    """Tomorrow's daily mission, computed today (session-end retention hook).

    Same selector as :func:`get_daily_mission`, but evaluated as-of tomorrow:
    the SRS due count includes items that come due by end of tomorrow, and the
    rotation index advances one day, so the preview matches what the dashboard
    will actually recommend when the user returns.
    """
    from datetime import timedelta
    recent = list_clinical_sessions(limit=30)
    tomorrow = (datetime.now() + timedelta(days=1)).date()
    eod_tomorrow_utc = (
        datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=2)
    ).isoformat()
    from app.analysis.daily_mission import build_daily_mission
    return build_daily_mission(
        recent, due_count=get_due_count_by(eod_tomorrow_utc), today=tomorrow,
        open_commitments=get_open_commitments(limit=1),
    )


def get_total_sessions_analyzed() -> int:
    """Sessions that completed full analysis (for the home stats)."""
    conn = get_connection()
    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM sessions WHERE raw_claude_response IS NOT NULL "
        f"AND {_ENGLISH_ROWS}"
    ).fetchone()
    conn.close()
    return row["cnt"] if row else 0


def get_everyday_sessions_analyzed() -> int:
    """Analyzed Survival/Lounge/Listening sessions — UI-03's dashboard stat tile."""
    conn = get_connection()
    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM sessions "
        "WHERE raw_claude_response IS NOT NULL AND deleted_at IS NULL "
        "AND analysis_domain='everyday'"
    ).fetchone()
    conn.close()
    return row["cnt"] if row else 0


def get_lifetime_stats() -> dict:
    """All-time practice totals (milestones + progress surfaces).

    Counts analyzed, non-deleted sessions only, so trashed experiments don't
    inflate the numbers a user might share.
    """
    conn = get_connection()
    row = conn.execute(
        """SELECT COUNT(*) AS sessions,
                  COALESCE(SUM(duration_seconds), 0) AS seconds
           FROM sessions
           WHERE raw_claude_response IS NOT NULL AND deleted_at IS NULL
             AND """ + _ENGLISH_ROWS
    ).fetchone()
    conn.close()
    return {
        "sessions": row["sessions"] if row else 0,
        "minutes": round((row["seconds"] or 0) / 60) if row else 0,
        "streak": get_streak(),
        "mastered": get_error_item_stats().get("mastered", 0),
    }


def get_weekly_cost() -> float:
    """Total USD cost of sessions in the last 7 days."""
    cutoff = (
        datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=7)
    ).isoformat()
    conn = get_connection()
    row = conn.execute(
        "SELECT SUM(total_cost_usd) AS total FROM sessions WHERE created_at >= ? AND deleted_at IS NULL",
        (cutoff,),
    ).fetchone()
    conn.close()
    return float(row["total"] or 0.0)


def get_session_cost(session_id: int) -> Optional[float]:
    """Total USD cost for a single session (None if not tracked)."""
    conn = get_connection()
    row = conn.execute(
        "SELECT total_cost_usd FROM sessions WHERE id=?", (session_id,)
    ).fetchone()
    conn.close()
    val = row["total_cost_usd"] if row else None
    return float(val) if val is not None else None


def get_us_english_roadmap(max_items: int = 4) -> list[dict]:
    """Return prioritized practice cards for US-facing clinical English."""
    conn = get_connection()
    recent = conn.execute(
        """SELECT id, mode, case_id, raw_case_json,
                  grammar_score, medical_accuracy_score, clinical_reasoning_score,
                  professionalism_score, fluency_score
           FROM sessions
           WHERE raw_claude_response IS NOT NULL AND deleted_at IS NULL
             AND analysis_domain='clinical'
           ORDER BY created_at DESC LIMIT 30""",
    ).fetchall()
    now_iso = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    due_count = conn.execute(
        "SELECT COUNT(*) AS cnt FROM error_items "
        "WHERE state != 'mastered' AND due_at <= ? AND domain='clinical'",
        (now_iso,),
    ).fetchone()["cnt"]
    conn.close()

    from app.analysis.learning_roadmap import build_us_clinical_english_roadmap
    return build_us_clinical_english_roadmap(
        clinical_sessions([dict(r) for r in recent]),
        due_count=due_count,
        error_stats=get_error_item_stats(),
        max_items=max_items,
    )


def get_daily_mission() -> dict:
    """Return today's single high-leverage 5-minute mission."""
    recent = list_clinical_sessions(limit=30)
    from app.analysis.daily_mission import build_daily_mission
    return build_daily_mission(
        recent, due_count=get_due_count(),
        open_commitments=get_open_commitments(limit=1),
    )


def get_diagnostic_profile() -> dict:
    """Return the learner's current diagnostic profile."""
    recent = list_clinical_sessions(limit=50)
    from app.analysis.diagnostic import build_diagnostic_profile
    return build_diagnostic_profile(recent)


def get_mistake_genome() -> dict:
    """Return a learner-friendly summary of tracked error patterns."""
    from app.analysis.mistake_genome import build_mistake_genome
    return build_mistake_genome(get_all_error_items(order_recent=False))


def get_mistake_genome_trend(days: int = 7) -> dict:
    """Is the dominant mistake category recurring more or less lately (UI-16)."""
    from app.analysis.mistake_genome import genome_trend
    return genome_trend(get_all_error_items(order_recent=False), days=days)


def get_l1_interference_clusters(max_categories: int = 5) -> list[dict]:
    """Top tagged-correction categories across recent clinical sessions.

    Thin wrapper around ``l1_stats.aggregate_categories`` for UI-16's "weak
    spots" group — the same aggregation already drives the Trends chart
    (``_draw_categories``), just capped and shaped for a compact card.
    """
    from app.analysis.l1_stats import CATEGORY_LABELS, aggregate_categories
    counts = aggregate_categories(list_clinical_sessions(limit=200))
    return [
        {"category": key, "label": CATEGORY_LABELS.get(key, key), "count": count}
        for key, count in list(counts.items())[:max_categories]
    ]


def get_beginner_guided_path() -> dict:
    """Return the step-by-step beginner clinical survival English path."""
    from app.analysis.guided_path import build_guided_path
    return build_guided_path(list_clinical_sessions(limit=200))


def get_progress_report() -> dict:
    """Return evidence that the learner's clinical English is changing."""
    from app.analysis.progress_report import build_progress_report
    return build_progress_report(
        list_clinical_sessions(limit=200),
        get_error_item_stats(),
    )


def get_latest_presentable_session() -> Optional[dict]:
    """Most recent encounter that can feed the Presentation nudge (UI-16).

    ``list_clinical_sessions`` is already newest-first, so the first match is
    the latest — no separate sort needed.
    """
    from app.analysis.presentation_builder import is_presentable
    for session in list_clinical_sessions(limit=30):
        if is_presentable(session):
            return session
    return None


def get_session_recommendation() -> dict:
    """Analyze recent sessions and return a recommendation for today's practice.

    Returns a dict with keys: priority, reason, cta, focus_system (optional),
    weakest_metric (optional), due_count, avg_scores.
    """
    conn = get_connection()
    recent = conn.execute(
        """SELECT mode, raw_case_json,
               grammar_score, medical_accuracy_score, clinical_reasoning_score,
               professionalism_score, fluency_score
           FROM sessions
           WHERE raw_claude_response IS NOT NULL AND deleted_at IS NULL
             AND analysis_domain='clinical'
           ORDER BY created_at DESC LIMIT 20""",
    ).fetchall()
    now_iso = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    due_count = conn.execute(
        "SELECT COUNT(*) AS cnt FROM error_items "
        "WHERE state != 'mastered' AND due_at <= ? AND domain='clinical'",
        (now_iso,),
    ).fetchone()["cnt"]
    conn.close()

    recent = clinical_sessions([dict(row) for row in recent])
    system_counts: dict[str, int] = {}
    metric_buckets: dict[str, list[float]] = {
        "grammar": [], "medical_accuracy": [], "clinical_reasoning": [],
        "professionalism": [], "fluency": [],
    }
    score_cols = {
        "grammar": "grammar_score",
        "medical_accuracy": "medical_accuracy_score",
        "clinical_reasoning": "clinical_reasoning_score",
        "professionalism": "professionalism_score",
        "fluency": "fluency_score",
    }
    for row in recent:
        try:
            case = json.loads(row["raw_case_json"] or "{}")
            sys_key = case.get("system") or case.get("category") or "other"
            system_counts[sys_key] = system_counts.get(sys_key, 0) + 1
        except Exception:
            pass
        for metric, col in score_cols.items():
            val = row[col]
            if val is not None:
                metric_buckets[metric].append(float(val))

    avg_scores = {k: sum(v) / len(v) for k, v in metric_buckets.items() if v}
    weakest_metric: Optional[str] = None
    weakest_score: Optional[float] = None
    if avg_scores:
        weakest_metric = min(avg_scores, key=lambda k: avg_scores[k])
        weakest_score = avg_scores[weakest_metric]

    clinical_systems = ["cardio", "gi", "pulm", "neuro", "renal", "endo"]
    least_practiced = min(
        clinical_systems,
        key=lambda s: system_counts.get(s, 0),
        default=None,
    )

    _METRIC_LABELS = {
        "grammar": "Grammar", "medical_accuracy": "Medical Accuracy",
        "clinical_reasoning": "Clinical Reasoning", "professionalism": "Professionalism",
        "fluency": "Fluency",
    }
    _SYSTEM_LABELS = {
        "cardio": "Cardiology", "gi": "GI", "pulm": "Pulmonology",
        "neuro": "Neurology", "renal": "Renal", "endo": "Endocrine",
    }

    rec: dict = {
        "due_count": due_count,
        "total_sessions": len(recent),
        "system_counts": system_counts,
        "avg_scores": avg_scores,
        "weakest_metric": weakest_metric,
        "weakest_score": weakest_score,
        "least_practiced_system": least_practiced,
    }

    if due_count >= 2:
        rec["priority"] = "srs_review"
        rec["reason"] = (
            f"{due_count} corrections are due for review — "
            "drill them now before they fade."
        )
        rec["cta"] = f"Review {due_count} due errors"
    elif weakest_metric and weakest_score is not None and to_ten(weakest_score) < 7.5:
        # Stored scores are 0-100 (LOG-32); the threshold and the "/10" copy
        # are on the 0-10 readout, so compare and print the converted value.
        weakest_score = to_ten(weakest_score)
        rec["weakest_score"] = weakest_score
        label = _METRIC_LABELS.get(weakest_metric, weakest_metric)
        sys_label = _SYSTEM_LABELS.get(least_practiced or "", least_practiced or "a case")
        rec["priority"] = "weak_metric"
        rec["focus_system"] = least_practiced
        rec["reason"] = (
            f"Your recent {label} average is {weakest_score:.1f}/10 — "
            f"a {sys_label} case will help you focus on it."
        )
        rec["cta"] = f"Practice {label}"
    elif least_practiced:
        sys_label = _SYSTEM_LABELS.get(least_practiced, least_practiced.title())
        rec["priority"] = "new_system"
        rec["focus_system"] = least_practiced
        rec["reason"] = (
            f"You haven't done many {sys_label} cases yet — "
            "broaden your coverage today."
        )
        rec["cta"] = f"Practice a {sys_label} case"
    else:
        rec["priority"] = "freestyle"
        rec["reason"] = "You're on a good roll. Ready for another session today?"
        rec["cta"] = "Start a session"

    return rec


def get_survival_progress_summary(limit: int = 200) -> dict[str, Any]:
    """Return a separate everyday-score summary, including legacy rows.

    This deliberately reads raw analysis JSON rather than the clinical columns.
    It is safe for future Survival UI/reporting and prevents relabeling old
    Everyday Vocabulary scores as Medical Accuracy.
    """
    conn = get_connection()
    rows = [dict(row) for row in conn.execute(
        """SELECT raw_claude_response
           FROM sessions
           WHERE deleted_at IS NULL AND mode='survival'
             AND raw_claude_response IS NOT NULL
           ORDER BY created_at DESC LIMIT ?""",
        (limit,),
    ).fetchall()]
    conn.close()
    buckets: dict[str, list[float]] = {
        "naturalness": [],
        "interaction": [],
        "comprehension_repair": [],
        "fluency": [],
    }
    analyzed = 0
    for row in rows:
        try:
            analysis = json.loads(row.get("raw_claude_response") or "{}")
        except (TypeError, ValueError):
            continue
        scores = normalize_survival_scores(analysis.get("overall_scores") or {})
        if not scores:
            continue
        analyzed += 1
        for key, value in scores.items():
            try:
                buckets[key].append(float(value))
            except (TypeError, ValueError, KeyError):
                pass
    return {
        "sessions": analyzed,
        "avg_scores": {
            key: sum(values) / len(values)
            for key, values in buckets.items()
            if values
        },
    }


# ── Fluency / confidence metrics (Task B — Speaking-Confidence track) ─────────

def save_fluency_metrics(session_id: int, fm: dict) -> None:
    """Persist the five fluency scalar columns for a completed session."""
    conn = get_connection()
    conn.execute(
        """UPDATE sessions SET
            user_word_count=?,
            words_per_minute=?,
            filler_rate=?,
            talk_time_ratio=?,
            avg_response_gap_seconds=?
        WHERE id=?""",
        (
            fm.get("user_word_count"),
            fm.get("words_per_minute"),
            fm.get("filler_rate"),
            fm.get("talk_time_ratio"),
            fm.get("avg_response_gap_seconds"),
            session_id,
        ),
    )
    conn.commit()
    conn.close()


def get_confidence_trend(days: int = 7) -> dict:
    """Return fluency averages + session counts for the last `days` days,
    compared with the `days`-day window before that (prior period)."""
    cutoff_now = datetime.now(timezone.utc).replace(tzinfo=None)
    cutoff_week = (cutoff_now - timedelta(days=days)).isoformat()
    cutoff_prior = (cutoff_now - timedelta(days=days * 2)).isoformat()
    cutoff_now_iso = cutoff_now.isoformat()

    conn = get_connection()

    def _period(from_iso: str, to_iso: str) -> dict:
        rows = conn.execute(
            """SELECT user_word_count, words_per_minute, filler_rate,
                      talk_time_ratio, avg_response_gap_seconds, duration_seconds
               FROM sessions
               WHERE deleted_at IS NULL
                 AND created_at >= ? AND created_at < ?
                 AND user_word_count IS NOT NULL
                 AND """ + _ENGLISH_ROWS,
            (from_iso, to_iso),
        ).fetchall()
        if not rows:
            return {}
        n = len(rows)

        def avg(col):
            vals = [r[col] for r in rows if r[col] is not None]
            return round(sum(vals) / len(vals), 2) if vals else None

        total_minutes = sum(
            (r["duration_seconds"] or 0) / 60 for r in rows
        )
        return {
            "session_count": n,
            "total_speaking_minutes": round(total_minutes, 1),
            "avg_word_count": avg("user_word_count"),
            "avg_wpm": avg("words_per_minute"),
            "avg_filler_rate": avg("filler_rate"),
            "avg_talk_time_ratio": avg("talk_time_ratio"),
            "avg_response_gap": avg("avg_response_gap_seconds"),
        }

    this_week = _period(cutoff_week, cutoff_now_iso)
    prior_week = _period(cutoff_prior, cutoff_week)
    conn.close()
    return {"this_week": this_week, "prior_week": prior_week}


def get_mastered_this_week(days: int = 7) -> int:
    """Count error_items that transitioned to mastered in the last `days` days."""
    cutoff = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)).isoformat()
    conn = get_connection()
    row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM error_items "
        "WHERE state='mastered' AND last_seen >= ? AND domain='clinical'",
        (cutoff,),
    ).fetchone()
    conn.close()
    return row["cnt"] if row else 0


# ── LOG-22 · API cost ledger ─────────────────────────────────────────────────

def insert_api_usage_event(
    created_at: str,
    provider: str,
    model: str,
    operation: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
    estimated: bool = False,
) -> None:
    """Append one billed call to `api_usage_events`.

    Deliberately not tied to a session: the calls this table exists for — a
    pronunciation check, a spoken-redo judgement, a TTS render, a model-list
    fetch — happen outside any finished session row, which is why the session
    cost report could never see them.
    """
    conn = get_connection()
    conn.execute(
        """INSERT INTO api_usage_events
           (created_at, provider, model, operation, input_tokens, output_tokens,
            cost_usd, estimated)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (created_at, provider, model, operation,
         max(0, int(input_tokens)), max(0, int(output_tokens)),
         max(0.0, float(cost_usd)), 1 if estimated else 0),
    )
    conn.commit()
    conn.close()


def get_api_usage_events(since: str = "", limit: int = 5000) -> list[dict]:
    """Ledger rows at or after `since` (ISO string), newest first."""
    conn = get_connection()
    if since:
        rows = conn.execute(
            "SELECT * FROM api_usage_events WHERE created_at >= ? "
            "ORDER BY created_at DESC LIMIT ?",
            (since, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM api_usage_events ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def purge_api_usage_events(before: str) -> int:
    """Drop ledger rows older than `before`. Returns how many were removed.

    The ledger is append-only and every provider call adds a row, so without a
    sweep it is the one table that grows without bound.
    """
    conn = get_connection()
    cursor = conn.execute("DELETE FROM api_usage_events WHERE created_at < ?", (before,))
    removed = cursor.rowcount or 0
    conn.commit()
    conn.close()
    return removed
