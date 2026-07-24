"""Tests for the confidence micro check-in (Task F).

Logic-level only — no tkinter instantiation.
Covers:
  - every-Nth gate fires correctly
  - ratings persist as integers only
  - telemetry payload must contain ONLY {rating: int}, never free text or PII
"""
import json
import pytest


# ── Fixture ────────────────────────────────────────────────────────────────────

@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "test.db"))
    from app.db.database import init_db
    init_db()
    yield tmp_path


# ── Helpers ────────────────────────────────────────────────────────────────────

def _set_total_sessions(db_path, count: int):
    """Insert N minimal session rows so get_total_sessions_analyzed() == count."""
    import sqlite3
    conn = sqlite3.connect(str(db_path / "test.db"))
    for i in range(count):
        conn.execute(
            """INSERT INTO sessions
               (created_at, mode, case_name, raw_transcript, raw_case_json,
                duration_seconds, raw_claude_response, voice_backend)
               VALUES (datetime('now'), 'encounter', 'test', '[]', '{}', 60,
                       '{"overall_scores":{}}', 'mock')"""
        )
    conn.commit()
    conn.close()


# ── Gate logic (no tkinter) ────────────────────────────────────────────────────

def test_gate_does_not_fire_below_threshold(tmp_db, monkeypatch):
    """With < 5 sessions, maybe_show_checkin must never call _show_dialog."""
    _set_total_sessions(tmp_db, 3)

    shown = []
    monkeypatch.setattr("app.ui.checkin_prompt._show_dialog",
                        lambda parent, dev_mode: shown.append(True))

    from app.ui.checkin_prompt import maybe_show_checkin
    maybe_show_checkin(None, dev_mode=False)  # type: ignore[arg-type]
    assert shown == []


def test_gate_fires_at_interval(tmp_db, monkeypatch):
    """With exactly 5 sessions and last_checkin=0, _show_dialog must be called once."""
    _set_total_sessions(tmp_db, 5)

    shown = []
    monkeypatch.setattr("app.ui.checkin_prompt._show_dialog",
                        lambda parent, dev_mode: shown.append(True))

    from app.ui.checkin_prompt import maybe_show_checkin
    maybe_show_checkin(None, dev_mode=False)  # type: ignore[arg-type]
    assert len(shown) == 1


def test_gate_does_not_fire_twice_in_same_batch(tmp_db, monkeypatch):
    """After firing once at 5, calling again with still-5 sessions must not re-show."""
    _set_total_sessions(tmp_db, 5)

    shown = []
    monkeypatch.setattr("app.ui.checkin_prompt._show_dialog",
                        lambda parent, dev_mode: shown.append(True))

    from app.ui.checkin_prompt import maybe_show_checkin
    maybe_show_checkin(None, dev_mode=False)  # type: ignore[arg-type]
    maybe_show_checkin(None, dev_mode=False)  # type: ignore[arg-type]
    assert len(shown) == 1


def test_gate_fires_again_at_next_interval(tmp_db, monkeypatch):
    """After firing at 5, it should fire again at 10."""
    _set_total_sessions(tmp_db, 5)
    shown = []
    monkeypatch.setattr("app.ui.checkin_prompt._show_dialog",
                        lambda parent, dev_mode: shown.append(True))

    from app.ui.checkin_prompt import maybe_show_checkin
    maybe_show_checkin(None, dev_mode=False)  # type: ignore[arg-type]
    assert len(shown) == 1

    # Add 5 more sessions
    _set_total_sessions(tmp_db, 5)

    from importlib import reload
    import app.ui.checkin_prompt as _mod
    monkeypatch.setattr(_mod, "_show_dialog", lambda parent, dev_mode: shown.append(True))
    _mod.maybe_show_checkin(None, dev_mode=False)  # type: ignore[arg-type]
    assert len(shown) == 2


# ── Rating persistence ─────────────────────────────────────────────────────────

def test_save_rating_persists_integer(tmp_db):
    from app.ui.checkin_prompt import _save_rating
    _save_rating(3)

    from app.db.queries import get_setting
    history = json.loads(get_setting("checkin_history", "[]"))
    assert len(history) == 1
    entry = history[0]
    assert entry["rating"] == 3
    assert isinstance(entry["rating"], int)
    assert "date" in entry


def test_save_rating_accumulates(tmp_db):
    from app.ui.checkin_prompt import _save_rating
    _save_rating(1)
    _save_rating(2)
    _save_rating(3)

    from app.db.queries import get_setting
    history = json.loads(get_setting("checkin_history", "[]"))
    assert len(history) == 3
    assert [e["rating"] for e in history] == [1, 2, 3]


def test_save_rating_no_free_text(tmp_db):
    """Saved rating entry must have no text/transcript/PII keys."""
    from app.ui.checkin_prompt import _save_rating
    _save_rating(2)

    from app.db.queries import get_setting
    history = json.loads(get_setting("checkin_history", "[]"))
    entry = history[0]
    for forbidden_key in ("text", "transcript", "name", "email", "user", "note"):
        assert forbidden_key not in entry, f"PII key '{forbidden_key}' found in checkin entry"


# ── Telemetry allowlist ────────────────────────────────────────────────────────

def test_track_sends_only_rating_integer(tmp_db, monkeypatch):
    """_track must call telemetry.track with rating=int and NOTHING else."""
    calls = []

    import app.telemetry as _tel
    monkeypatch.setattr(_tel, "track", lambda event, **kwargs: calls.append((event, kwargs)))

    from app.ui.checkin_prompt import _track
    _track(3, dev_mode=False)

    assert len(calls) == 1
    event, kwargs = calls[0]
    assert event == "confidence_checkin"
    assert kwargs == {"rating": 3}, f"Unexpected telemetry payload: {kwargs}"


def test_track_never_sends_strings(tmp_db, monkeypatch):
    """No string value may be sent in the telemetry payload for confidence_checkin."""
    calls = []

    import app.telemetry as _tel
    monkeypatch.setattr(_tel, "track", lambda event, **kwargs: calls.append((event, kwargs)))

    from app.ui.checkin_prompt import _track
    for rating in (1, 2, 3):
        _track(rating, dev_mode=False)

    for _event, kwargs in calls:
        for k, v in kwargs.items():
            assert isinstance(v, int), (
                f"telemetry.track received non-int value for key '{k}': {v!r}"
            )


# ── Testimonial local-only storage ─────────────────────────────────────────────

def test_testimonial_stored_locally(tmp_db):
    from app.ui.checkin_prompt import _save_testimonial, get_testimonials
    _save_testimonial("I feel much more confident now!")
    items = get_testimonials()
    assert len(items) == 1
    assert "I feel much more confident" in items[0]["text"]
    assert "date" in items[0]


def test_testimonial_not_in_telemetry(tmp_db, monkeypatch):
    """_save_testimonial must never call telemetry.track."""
    calls = []

    import app.telemetry as _tel
    monkeypatch.setattr(_tel, "track", lambda event, **kwargs: calls.append((event, kwargs)))

    from app.ui.checkin_prompt import _save_testimonial
    _save_testimonial("Great tool for IMGs!")

    assert calls == [], f"telemetry.track was called unexpectedly: {calls}"
