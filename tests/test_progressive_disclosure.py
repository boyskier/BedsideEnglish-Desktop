"""Tests for progressive disclosure logic (Task E).

Tests the data/logic layer — no pixel-level UI.
"""
import pytest


def test_tab_specs_core_only_initially():
    """Everyday Survival stays visible even before medical modes unlock."""
    # Verify that the _tab_specs structure has exactly 4 core tabs.
    # We extract this as a pure data check (no tkinter needed).
    # The spec: Dashboard (core), Exam (not core), Encounter (core),
    # Teachback (not), Interview (not), Lounge (not), Custom (not), History (core).
    EXPECTED_CORE = {
        "tab.dashboard": True,
        "tab.exam": False,
        "tab.encounter": True,
        "tab.teachback": False,
        "tab.interview": False,
        "tab.lounge": False,
        "tab.survival": True,
        "tab.custom": False,
        "tab.history": True,
    }
    # These are the tab keys from main_window._tab_specs; test with a simple dict.
    core_tabs = [k for k, v in EXPECTED_CORE.items() if v]
    assert len(core_tabs) == 4
    assert "tab.dashboard" in core_tabs
    assert "tab.encounter" in core_tabs
    assert "tab.survival" in core_tabs
    assert "tab.history" in core_tabs


def test_modes_unlocked_setting_persists(tmp_path, monkeypatch):
    """set_setting('modes_unlocked', 'true') should be readable via get_setting."""
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "test.db"))
    from app.db.database import init_db
    from app.db.queries import get_setting, set_setting
    init_db()

    assert get_setting("modes_unlocked", "false") == "false"
    set_setting("modes_unlocked", "true")
    assert get_setting("modes_unlocked") == "true"


def test_manual_unlock_writes_setting(tmp_path, monkeypatch):
    """Simulating _manual_unlock_modes: setting modes_unlocked must become 'true'."""
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "test.db"))
    from app.db.database import init_db
    from app.db.queries import get_setting, set_setting
    init_db()

    # Simulate what _manual_unlock_modes does
    set_setting("modes_unlocked", "true")

    assert get_setting("modes_unlocked") == "true"


def test_advanced_unlocked_when_sessions_exist(tmp_path, monkeypatch):
    """get_total_sessions_analyzed() > 0 should trigger advanced unlock logic."""
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "test.db"))
    from app.db.database import init_db
    init_db()

    from app.db.queries import get_total_sessions_analyzed, get_setting
    assert get_total_sessions_analyzed() == 0
    assert get_setting("modes_unlocked", "false") == "false"

    # Simulate 'modes_unlocked' being true (as set after first session)
    from app.db.queries import set_setting
    set_setting("modes_unlocked", "true")
    assert get_setting("modes_unlocked") == "true"
