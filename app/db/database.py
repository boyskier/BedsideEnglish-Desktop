import sqlite3
import os
import shutil
import json
import logging
from datetime import datetime, timezone
from typing import Optional

import config

logger = logging.getLogger(__name__)

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA auto_vacuum=INCREMENTAL;

CREATE TABLE IF NOT EXISTS sessions (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at               TEXT NOT NULL,
    mode                     TEXT NOT NULL,
    analysis_domain          TEXT NOT NULL DEFAULT 'clinical',
    case_name                TEXT NOT NULL,
    case_id                  TEXT,
    eval_template            TEXT,
    voice_backend            TEXT NOT NULL,
    voice_model              TEXT,
    analysis_model           TEXT,
    duration_seconds         INTEGER,
    raw_transcript           TEXT NOT NULL,
    learner_turn_count       INTEGER NOT NULL DEFAULT 0,
    raw_claude_response      TEXT,
    raw_case_json            TEXT NOT NULL,
    raw_eval_json            TEXT,
    grammar_score            REAL,
    medical_accuracy_score   REAL,
    clinical_reasoning_score REAL,
    professionalism_score    REAL,
    fluency_score            REAL,
    self_grammar             REAL,
    self_medical_accuracy    REAL,
    self_clinical_reasoning  REAL,
    self_professionalism     REAL,
    self_fluency             REAL,
    self_scores_json         TEXT,
    checklist_results        TEXT,
    history_completeness     REAL,
    ice_elicited             INTEGER,
    empathy_markers_found    TEXT,
    student_soap_note        TEXT,
    soap_note                TEXT,
    reference_soap           TEXT,
    corrections              TEXT,
    anki_cards               TEXT,
    summary_feedback         TEXT,
    end_reason               TEXT NOT NULL DEFAULT 'in_progress',
    debrief_chat             TEXT,
    debrief_insights         TEXT,
    docx_path                TEXT,

    -- Token usage and cost tracking
    claude_input_tokens      INTEGER,
    claude_output_tokens     INTEGER,
    claude_cached_tokens     INTEGER,
    claude_cost_usd          REAL,
    voice_cost_usd           REAL,
    total_cost_usd           REAL,
    voice_input_text_tokens          INTEGER NOT NULL DEFAULT 0,
    voice_input_audio_tokens         INTEGER NOT NULL DEFAULT 0,
    voice_output_text_tokens         INTEGER NOT NULL DEFAULT 0,
    voice_output_audio_tokens        INTEGER NOT NULL DEFAULT 0,
    voice_cached_input_text_tokens   INTEGER NOT NULL DEFAULT 0,
    voice_cached_input_audio_tokens  INTEGER NOT NULL DEFAULT 0,
    voice_thinking_tokens            INTEGER NOT NULL DEFAULT 0,
    -- 0 unless the provider actually reported usage metadata; the cost screen
    -- must not present a reconstruction as a measurement.
    voice_usage_exact        INTEGER NOT NULL DEFAULT 0,
    cost_estimated           INTEGER NOT NULL DEFAULT 1,
    cost_report_path         TEXT,
    deleted_at               TEXT
);

-- Every billable call, not just the two the sessions table happens to know about
-- (session analysis and the Live socket). Mirrors Android's api_usage_events so
-- the cost ledger can answer "what did today actually cost" rather than "what did
-- the sessions I finished cost".
CREATE TABLE IF NOT EXISTS api_usage_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT NOT NULL,
    provider      TEXT NOT NULL,
    model         TEXT NOT NULL,
    operation     TEXT NOT NULL,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd      REAL NOT NULL,
    estimated     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS app_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   TEXT NOT NULL,
    level       TEXT NOT NULL,
    session_id  INTEGER,
    message     TEXT NOT NULL,
    traceback   TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS error_items (
    key               TEXT PRIMARY KEY,
    category          TEXT,
    original          TEXT,
    corrected         TEXT NOT NULL,
    explanation       TEXT,
    state             TEXT NOT NULL DEFAULT 'new',
    seen_count        INTEGER NOT NULL DEFAULT 0,
    correct_streak    INTEGER NOT NULL DEFAULT 0,
    interval_days     INTEGER NOT NULL DEFAULT 1,
    due_at            TEXT NOT NULL,
    first_seen        TEXT NOT NULL,
    last_seen         TEXT NOT NULL,
    last_session_id   INTEGER,
    absent_streak     INTEGER NOT NULL DEFAULT 0,
    lapses            INTEGER NOT NULL DEFAULT 0,
    domain            TEXT NOT NULL DEFAULT 'clinical',
    -- Stable reusable rule id; legacy rows keep '' and fall back to surface matching.
    pattern_id        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS debrief_commitments (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id              INTEGER,
    created_at              TEXT NOT NULL,
    text                    TEXT NOT NULL,
    focus_area              TEXT,
    status                  TEXT NOT NULL DEFAULT 'open',
    kept_count              INTEGER NOT NULL DEFAULT 0,
    checked_count           INTEGER NOT NULL DEFAULT 0,
    last_result             TEXT,
    last_checked_at         TEXT,
    last_checked_session_id INTEGER
);

CREATE TABLE IF NOT EXISTS listening_attempts (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at               TEXT NOT NULL,
    drill_id                 TEXT NOT NULL,
    category                 TEXT,
    difficulty               INTEGER NOT NULL,
    skill_tags               TEXT NOT NULL,
    accent                   TEXT,
    pace                     TEXT,
    noise_profile            TEXT,
    voice_name               TEXT,
    provider                 TEXT,
    audio_source             TEXT,
    audio_metadata_json      TEXT,
    answer_text              TEXT,
    answer_details_json      TEXT,
    answer_phase             TEXT NOT NULL DEFAULT 'legacy',
    assistance_before_commit INTEGER NOT NULL DEFAULT 0,
    details_correct          INTEGER NOT NULL,
    details_total            INTEGER NOT NULL,
    detail_results_json      TEXT NOT NULL,
    unaided_details_correct  INTEGER,
    unaided_details_total    INTEGER,
    unaided_accuracy         REAL,
    assisted_details_correct INTEGER,
    assisted_details_total   INTEGER,
    assisted_accuracy        REAL,
    first_pass_correct       INTEGER NOT NULL DEFAULT 0,
    replay_count             INTEGER NOT NULL DEFAULT 0,
    clean_replay_count       INTEGER NOT NULL DEFAULT 0,
    reveal_count             INTEGER NOT NULL DEFAULT 0,
    repair_count             INTEGER NOT NULL DEFAULT 0,
    repair_strategies        TEXT NOT NULL,
    response_latency_seconds REAL,
    interval_days            INTEGER NOT NULL DEFAULT 1,
    next_due_at              TEXT NOT NULL,
    authenticity_rating      INTEGER,
    accent_match_rating      INTEGER,
    naturalness_rating       INTEGER
);

CREATE INDEX IF NOT EXISTS idx_listening_attempts_due
ON listening_attempts(drill_id, next_due_at);

-- UI-13 / INF-06: the durable hand-off between a report dialog and the
-- background upload retry worker (app/reporting/worker.py). A row here is
-- what makes the dialog's "reported" confirmation true even if the network is
-- down or the app is closed before delivery — mirrors Android's
-- PendingReportQueue, as a table instead of one file per report since this
-- app already has a SQLite connection open for everything else.
CREATE TABLE IF NOT EXISTS pending_reports (
    report_id  TEXT PRIMARY KEY,
    endpoint   TEXT NOT NULL,
    payload    TEXT NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    "voice_backend": "gemini",
    "feedback_backend": "gemini",
    "docx_export_dir": "",
    "auto_save_docx": "false",
    "backup_dir": "",
    "window_geometry": "",
    "student_soap_note_typing": "false",
    "ai_speaking_pace": "normal",
    "playback_speed": "1.0",
    "listening_lab_accent": "random",
    "listening_lab_pace": "natural",
    "listening_lab_noise": "clean",
    "listening_lab_voice": "Kore",
    "listening_lab_max_difficulty": "adaptive",
    "font_scale": "1.0",
    "high_contrast": "false",
    "dark_mode": "false",
}


def get_connection() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(config.DB_PATH), exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_connection()
    try:
        conn.executescript(SCHEMA_SQL)
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN professionalism_score REAL")
        except sqlite3.OperationalError:
            pass
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN voice_model TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN analysis_model TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN self_professionalism REAL")
        except sqlite3.OperationalError:
            pass
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN self_scores_json TEXT")
        except sqlite3.OperationalError:
            pass
        _analysis_domain_added = False
        try:
            conn.execute(
                "ALTER TABLE sessions ADD COLUMN analysis_domain "
                "TEXT NOT NULL DEFAULT 'clinical'"
            )
            _analysis_domain_added = True
        except sqlite3.OperationalError:
            pass
        if _analysis_domain_added:
            # The mode name is not the domain: Custom can deliberately use an
            # everyday rubric. Recover that decision from the immutable case
            # snapshot once, then let indexed SQL use the persisted column.
            from app.analysis.score_domains import infer_analysis_domain

            _session_columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(sessions)")
            }
            _raw_case_expr = (
                "raw_case_json" if "raw_case_json" in _session_columns
                else "'{}' AS raw_case_json"
            )
            _eval_template_expr = (
                "eval_template" if "eval_template" in _session_columns
                else "NULL AS eval_template"
            )
            _raw_eval_expr = (
                "raw_eval_json" if "raw_eval_json" in _session_columns
                else "NULL AS raw_eval_json"
            )
            _domain_updates = []
            for _row in conn.execute(
                f"SELECT id, mode, {_raw_case_expr}, {_eval_template_expr}, "
                f"{_raw_eval_expr} FROM sessions"
            ):
                try:
                    _case = json.loads(_row["raw_case_json"] or "{}")
                except (TypeError, ValueError, json.JSONDecodeError):
                    _case = {}
                try:
                    _eval = json.loads(_row["raw_eval_json"] or "{}")
                except (TypeError, ValueError, json.JSONDecodeError):
                    _eval = {}
                _domain = infer_analysis_domain(
                    _case if isinstance(_case, dict) else {},
                    _eval if isinstance(_eval, dict) else {},
                    mode=_row["mode"],
                    eval_template=_row["eval_template"],
                )
                _domain_updates.append((_domain, _row["id"]))
            conn.executemany(
                "UPDATE sessions SET analysis_domain=? WHERE id=?",
                _domain_updates,
            )
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN student_soap_note TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN debrief_chat TEXT")
        except sqlite3.OperationalError:
            pass
        # Structured takeaways mined from the debrief chat (corrections,
        # commitments, insights) so the Socratic conversation feeds the same
        # learning loop as the encounter itself.
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN debrief_insights TEXT")
        except sqlite3.OperationalError:
            pass
        # error_items columns added after the table first shipped — back-fill on
        # existing DBs (CREATE TABLE IF NOT EXISTS won't alter an existing table).
        try:
            conn.execute("ALTER TABLE error_items ADD COLUMN absent_streak INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass
        try:
            conn.execute("ALTER TABLE error_items ADD COLUMN lapses INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass
        _error_domain_added = False
        try:
            conn.execute(
                "ALTER TABLE error_items ADD COLUMN domain "
                "TEXT NOT NULL DEFAULT 'clinical'"
            )
            _error_domain_added = True
        except sqlite3.OperationalError:
            pass
        if _error_domain_added:
            # Older builds mixed Survival/Lounge corrections into the clinical
            # SRS. Quarantine items whose latest source was an everyday row;
            # future everyday sessions never enter this table.
            conn.execute(
                """UPDATE error_items SET domain='everyday'
                   WHERE last_session_id IN (
                       SELECT id FROM sessions
                       WHERE analysis_domain='everyday'
                   )"""
            )
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN deleted_at TEXT")
        except sqlite3.OperationalError:
            pass
        # Compact practice-history evidence. Backfill exactly once when an old
        # database first receives the column; future random selection can then
        # avoid loading and parsing thousands of transcript blobs.
        _learner_turn_count_added = False
        try:
            conn.execute(
                "ALTER TABLE sessions ADD COLUMN learner_turn_count "
                "INTEGER NOT NULL DEFAULT 0"
            )
            _learner_turn_count_added = True
        except sqlite3.OperationalError:
            pass
        if _learner_turn_count_added:
            _updates = []
            for _row in conn.execute("SELECT id, raw_transcript FROM sessions"):
                try:
                    _turns = json.loads(_row["raw_transcript"] or "[]")
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                _count = sum(
                    1 for _turn in _turns
                    if isinstance(_turn, dict)
                    and _turn.get("role") == "user"
                    and str(_turn.get("text") or "").strip()
                ) if isinstance(_turns, list) else 0
                if _count:
                    _updates.append((_count, _row["id"]))
            conn.executemany(
                "UPDATE sessions SET learner_turn_count=? WHERE id=?",
                _updates,
            )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_survival_history "
            "ON sessions(mode, deleted_at, learner_turn_count, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_domain_history "
            "ON sessions(analysis_domain, deleted_at, created_at)"
        )
        # Listening evidence was originally stored as one undifferentiated
        # score. Keep the old columns for compatibility, while separating
        # mastery-bearing unaided recall from answers submitted after help.
        for _col, _type in (
            ("answer_details_json", "TEXT"),
            ("answer_phase", "TEXT NOT NULL DEFAULT 'legacy'"),
            ("assistance_before_commit", "INTEGER NOT NULL DEFAULT 0"),
            ("unaided_details_correct", "INTEGER"),
            ("unaided_details_total", "INTEGER"),
            ("unaided_accuracy", "REAL"),
            ("assisted_details_correct", "INTEGER"),
            ("assisted_details_total", "INTEGER"),
            ("assisted_accuracy", "REAL"),
        ):
            try:
                conn.execute(f"ALTER TABLE listening_attempts ADD COLUMN {_col} {_type}")
            except sqlite3.OperationalError:
                pass
        # In the legacy UI a reveal could happen before commit, so any old row
        # with recorded help is conservatively assisted. Clean rows can safely
        # seed the new unaided history.
        conn.execute(
            """UPDATE listening_attempts
               SET assistance_before_commit = CASE
                       WHEN replay_count > 0 OR clean_replay_count > 0
                         OR reveal_count > 0 OR repair_count > 0 THEN 1 ELSE 0 END,
                   answer_phase = CASE
                       WHEN replay_count > 0 OR clean_replay_count > 0
                         OR reveal_count > 0 OR repair_count > 0 THEN 'assisted'
                       ELSE 'unaided' END,
                   unaided_details_correct = CASE
                       WHEN replay_count = 0 AND clean_replay_count = 0
                         AND reveal_count = 0 AND repair_count = 0
                       THEN details_correct ELSE unaided_details_correct END,
                   unaided_details_total = CASE
                       WHEN replay_count = 0 AND clean_replay_count = 0
                         AND reveal_count = 0 AND repair_count = 0
                       THEN details_total ELSE unaided_details_total END,
                   unaided_accuracy = CASE
                       WHEN replay_count = 0 AND clean_replay_count = 0
                         AND reveal_count = 0 AND repair_count = 0
                       THEN CASE WHEN details_total > 0
                            THEN CAST(details_correct AS REAL) / details_total ELSE 0.0 END
                       ELSE unaided_accuracy END,
                   assisted_details_correct = CASE
                       WHEN replay_count > 0 OR clean_replay_count > 0
                         OR reveal_count > 0 OR repair_count > 0
                       THEN details_correct ELSE assisted_details_correct END,
                   assisted_details_total = CASE
                       WHEN replay_count > 0 OR clean_replay_count > 0
                         OR reveal_count > 0 OR repair_count > 0
                       THEN details_total ELSE assisted_details_total END,
                   assisted_accuracy = CASE
                       WHEN replay_count > 0 OR clean_replay_count > 0
                         OR reveal_count > 0 OR repair_count > 0
                       THEN CASE WHEN details_total > 0
                            THEN CAST(details_correct AS REAL) / details_total ELSE 0.0 END
                       ELSE assisted_accuracy END
               WHERE answer_phase = 'legacy'"""
        )
        # Fluency / confidence columns (Task B — Speaking-Confidence track)
        for _col, _type in (
            ("user_word_count", "INTEGER"),
            ("words_per_minute", "REAL"),
            ("filler_rate", "REAL"),
            ("talk_time_ratio", "REAL"),
            ("avg_response_gap_seconds", "REAL"),
        ):
            try:
                conn.execute(f"ALTER TABLE sessions ADD COLUMN {_col} {_type}")
            except sqlite3.OperationalError:
                pass
        # INF-01 — mirrors Android AppDatabase MIGRATION_3_4 / 4_5 / 6_7. Voice
        # token counts were previously collapsed into a single cost figure, so a
        # session could not say which half of the bill was audio.
        try:
            conn.execute(
                "ALTER TABLE error_items ADD COLUMN pattern_id TEXT NOT NULL DEFAULT ''"
            )
        except sqlite3.OperationalError:
            pass
        for _col in (
            "voice_input_text_tokens",
            "voice_input_audio_tokens",
            "voice_output_text_tokens",
            "voice_output_audio_tokens",
            "voice_cached_input_text_tokens",
            "voice_cached_input_audio_tokens",
            "voice_thinking_tokens",
            "voice_usage_exact",
        ):
            try:
                conn.execute(
                    f"ALTER TABLE sessions ADD COLUMN {_col} INTEGER NOT NULL DEFAULT 0"
                )
            except sqlite3.OperationalError:
                pass
        try:
            conn.execute(
                "ALTER TABLE sessions ADD COLUMN cost_estimated "
                "INTEGER NOT NULL DEFAULT 1"
            )
        except sqlite3.OperationalError:
            pass
        # Why a session stopped being live. Without it, four very different
        # situations (crash / analysis failure / "discard" / "skip analysis")
        # are indistinguishable, because all four leave the analysis columns
        # empty — so the recovery prompt cannot tell an accident from a decision
        # the learner already made.
        _end_reason_added = False
        try:
            conn.execute(
                "ALTER TABLE sessions ADD COLUMN end_reason "
                "TEXT NOT NULL DEFAULT 'in_progress'"
            )
            _end_reason_added = True
        except sqlite3.OperationalError:
            pass
        if _end_reason_added:
            # Anything already carrying feedback plainly finished. Rows without
            # it keep the default: their intent is genuinely unknown, and
            # guessing here would either hide a real loss or invent a decision
            # the learner never made. The freshness bar in session_recovery is
            # what stops those from piling up.
            #
            # Databases old enough to predate summary_feedback exist (the column
            # arrived after the table did), so the backfill is conditional —
            # otherwise upgrading one of those aborts init_db entirely.
            _has_summary_feedback = any(
                str(row["name"]) == "summary_feedback"
                for row in conn.execute("PRAGMA table_info(sessions)")
            )
            if _has_summary_feedback:
                conn.execute(
                    "UPDATE sessions SET end_reason='completed' "
                    "WHERE summary_feedback IS NOT NULL AND TRIM(summary_feedback) <> ''"
                )
        conn.commit()
        _insert_default_settings(conn)
        _migrate_score_scale(conn)
    finally:
        conn.close()


# Score columns that were written on the old 0-10 scale. Kept as a literal list
# rather than "every REAL column" so a future unrelated REAL column cannot be
# multiplied by ten because someone forgot this migration exists.
_SCORE_COLUMNS = (
    "grammar_score",
    "medical_accuracy_score",
    "clinical_reasoning_score",
    "professionalism_score",
    "fluency_score",
    "self_grammar",
    "self_medical_accuracy",
    "self_clinical_reasoning",
    "self_professionalism",
    "self_fluency",
)


def _migrate_score_scale(conn: sqlite3.Connection) -> None:
    """LOG-32 — move stored practice scores from 0-10 to Android's 0-100.

    Runs at most once, ever. It is deliberately gated on a settings flag rather
    than on inspecting the data: "all scores are <= 10" is also true of a learner
    who is genuinely struggling, and re-running would turn their 7 into a 700.
    """
    from app.analysis.score_scale import SCALE_MIGRATION_KEY

    row = conn.execute(
        "SELECT value FROM settings WHERE key=?", (SCALE_MIGRATION_KEY,)
    ).fetchone()
    if row is not None and str(row["value"]) == "done":
        return

    columns = {str(r["name"]) for r in conn.execute("PRAGMA table_info(sessions)")}
    # Databases predating any given score column exist, so both the SET list and
    # the WHERE clause are built only from columns actually present. Naming a
    # fixed column here aborts init_db() on those installs.
    present = [col for col in _SCORE_COLUMNS if col in columns]
    if present:
        # MIN() clamps rather than trusting the old data: a stray 0-100 value
        # already in a 0-10 column (an early hand-edited row, a restored backup)
        # would otherwise become 1000 and dominate every average forever.
        updates = ", ".join(f"{col} = MIN(100.0, {col} * 10)" for col in present)
        where = " OR ".join(f"{col} IS NOT NULL" for col in present)
        conn.execute(f"UPDATE sessions SET {updates} WHERE {where}")

    # self_scores_json holds the same numbers again, keyed by metric.
    if "self_scores_json" in columns:
        rescaled = []
        for record in conn.execute(
            "SELECT id, self_scores_json FROM sessions "
            "WHERE self_scores_json IS NOT NULL AND TRIM(self_scores_json) <> ''"
        ):
            try:
                scores = json.loads(record["self_scores_json"])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if not isinstance(scores, dict):
                continue
            scaled = {}
            for key, value in scores.items():
                try:
                    scaled[key] = min(100.0, float(value) * 10)
                except (TypeError, ValueError):
                    scaled[key] = value
            rescaled.append((json.dumps(scaled), record["id"]))
        conn.executemany(
            "UPDATE sessions SET self_scores_json=? WHERE id=?", rescaled
        )

    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?,?,?)",
        (SCALE_MIGRATION_KEY, "done", now),
    )
    conn.commit()


def _insert_default_settings(conn: sqlite3.Connection) -> None:
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    for key, value in DEFAULT_SETTINGS.items():
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            (key, value, now),
        )
    conn.commit()


def seed_data_if_needed() -> None:
    """Extract bundled seed data to external data/ dir if not present."""
    if os.path.exists(config.DATA_DIR) and os.listdir(config.DATA_DIR):
        return

    seed_src = None
    if getattr(__import__("sys"), "frozen", False):
        import sys
        seed_src = os.path.join(sys._MEIPASS, "data_seed")  # type: ignore[attr-defined]

    if seed_src and os.path.exists(seed_src):
        shutil.copytree(seed_src, config.DATA_DIR, dirs_exist_ok=True)
        log_event("INFO", "Seed data extracted to data/")


def backup_db(session_id: Optional[int] = None) -> None:
    os.makedirs(config.DB_BACKUP_DIR, exist_ok=True)
    timestamp = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y%m%d_%H%M%S")
    dest = os.path.join(config.DB_BACKUP_DIR, f"sessions_{timestamp}.db")
    try:
        shutil.copy2(config.DB_PATH, dest)
        _prune_backups()
        log_event("INFO", f"DB backup created: {dest}", session_id=session_id)
    except Exception as exc:
        log_event("ERROR", f"DB backup failed: {exc}", session_id=session_id)


def _prune_backups() -> None:
    backups = sorted(
        [f for f in os.listdir(config.DB_BACKUP_DIR) if f.endswith(".db")],
        reverse=True,
    )
    for old in backups[config.MAX_DB_BACKUPS:]:
        try:
            os.remove(os.path.join(config.DB_BACKUP_DIR, old))
        except OSError:
            pass


def log_event(
    level: str,
    message: str,
    session_id: Optional[int] = None,
    traceback_str: Optional[str] = None,
) -> None:
    try:
        conn = get_connection()
        conn.execute(
            "INSERT INTO app_logs (timestamp, level, session_id, message, traceback) VALUES (?,?,?,?,?)",
            (datetime.now(timezone.utc).replace(tzinfo=None).isoformat(), level, session_id, message, traceback_str),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass
