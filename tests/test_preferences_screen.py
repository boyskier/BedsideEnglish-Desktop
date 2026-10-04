"""UI-20 — Preferences: accordion sections, staged-vs-immediate settings,
provider key verification, and the dirty-changes badge.

Widget construction and layout are exercised with a real (but withdrawn) Tk
root, following the pattern used by test_api_cost_analytics.py and
test_encounter_case_browser.py.
"""
import tkinter as tk

import pytest


@pytest.fixture
def tk_root():
    from app.i18n import reset_for_tests
    reset_for_tests("en")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    yield root
    root.destroy()


@pytest.fixture
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "prefs_test.db"))
    monkeypatch.setattr(_config, "BASE_DIR", str(tmp_path))
    from app.db.database import init_db
    init_db()


def _open(tk_root, **kwargs):
    from app.ui.preferences_window import PreferencesWindow
    win = PreferencesWindow(tk_root, **kwargs)
    tk_root.update()
    return win


# ── Accordion structure ──────────────────────────────────────────────────────

def test_builds_all_eight_sections(tk_root, tmp_db):
    win = _open(tk_root)
    titles = [s._title for s in win._accordion._sections]
    assert len(titles) == 8
    assert titles[0] == "Providers & API keys"
    assert "Practice experience" in titles
    assert "Practice & feedback" in titles
    assert "Data & privacy" in titles
    assert "Backup & restore" in titles
    assert "Advanced" in titles
    assert "Appearance" in titles
    assert "About" in titles


def test_only_providers_section_starts_expanded(tk_root, tmp_db):
    win = _open(tk_root)
    expanded = [s._title for s in win._accordion._sections if s.expanded]
    assert expanded == ["Providers & API keys"]


def test_expanding_one_section_collapses_the_others(tk_root, tmp_db):
    win = _open(tk_root)
    sections = {s._title: s for s in win._accordion._sections}
    sections["Advanced"].set_expanded(True)
    assert sections["Advanced"].expanded is True
    assert sections["Providers & API keys"].expanded is False


# ── Staged vs. immediate settings (spec's core judgment call) ───────────────

def test_open_book_toggle_writes_immediately_not_gated_by_save(tk_root, tmp_db):
    from app.db.queries import get_setting
    win = _open(tk_root)
    assert get_setting("open_book_enabled", "false") == "false"
    win._open_book_default_var.set(True)
    win._on_open_book_default_toggle()
    assert get_setting("open_book_enabled", "false") == "true"


def test_guided_and_phrasebook_toggles_write_immediately(tk_root, tmp_db):
    from app.db.queries import get_setting
    win = _open(tk_root)
    win._guided_default_var.set(True)
    win._set_immediate("guided_mode_enabled", win._guided_default_var)
    assert get_setting("guided_mode_enabled", "false") == "true"
    win._phrasebook_default_var.set(True)
    win._set_immediate("phrasebook_enabled", win._phrasebook_default_var)
    assert get_setting("phrasebook_enabled", "false") == "true"


def test_mic_policy_frame_hidden_until_open_book_enabled(tk_root, tmp_db):
    win = _open(tk_root)
    for s in win._accordion._sections:
        if s._title == "Practice & feedback":
            s.set_expanded(True)
    tk_root.update()
    assert win._mic_policy_frame.winfo_ismapped() == 0
    win._open_book_default_var.set(True)
    win._on_open_book_default_toggle()
    tk_root.update()
    assert win._mic_policy_frame.winfo_ismapped() == 1
    win._open_book_default_var.set(False)
    win._on_open_book_default_toggle()
    tk_root.update()
    assert win._mic_policy_frame.winfo_ismapped() == 0


def test_azure_key_is_staged_not_written_until_save(tk_root, tmp_db, monkeypatch):
    from app.db.queries import get_setting
    from app.ui import preferences_window
    monkeypatch.setattr(preferences_window.messagebox, "showinfo", lambda *a, **k: None)
    win = _open(tk_root)
    win._azure_key_var.set("secret-key")
    assert get_setting("azure_speech_key", "") == ""
    win._save()
    assert get_setting("azure_speech_key", "") == "secret-key"


def test_save_gated_settings_persist_on_save(tk_root, tmp_db, monkeypatch):
    from app.db.queries import get_setting
    from app.ui import preferences_window
    monkeypatch.setattr(preferences_window.messagebox, "showinfo", lambda *a, **k: None)
    win = _open(tk_root)
    win._strict_listener_var.set(True)
    win._native_explanations_var.set(True)
    win._auto_save_corrections_var.set(False)
    win._learner_audio_var.set(False)
    win._default_speed_var.set(1.75)
    win._save()
    assert get_setting("strict_listener_enabled", "") == "true"
    assert get_setting("native_explanations_enabled", "") == "true"
    assert get_setting("correction_auto_save_enabled", "") == "false"
    assert get_setting("learner_audio_saving_enabled", "") == "false"
    assert get_setting("playback_speed", "") == "1.75"


def test_load_settings_restores_save_gated_values(tk_root, tmp_db):
    from app.db.queries import set_setting
    set_setting("strict_listener_enabled", "true")
    set_setting("native_explanations_enabled", "true")
    set_setting("azure_speech_region", "eastus")
    win = _open(tk_root)
    assert win._strict_listener_var.get() is True
    assert win._native_explanations_var.get() is True
    assert win._azure_region_var.get() == "eastus"


# ── Provider key verification ────────────────────────────────────────────────

def test_provider_status_starts_not_set(tk_root, tmp_db, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    win = _open(tk_root)
    assert win._provider_status_labels["gemini"].cget("text") == "Not set"


def test_typing_a_key_shows_unverified_state(tk_root, tmp_db):
    win = _open(tk_root)
    win._key_vars["GEMINI_API_KEY"].set("some-typed-key")
    tk_root.update()
    assert "Unverified" in win._provider_status_labels["gemini"].cget("text")


def test_successful_verification_updates_status_and_model_lists(tk_root, tmp_db):
    from app.api.models_fetcher import VERIFIED, ProviderVerificationResult
    win = _open(tk_root)
    result = ProviderVerificationResult(status=VERIFIED, available_models=["gemini-3.5-flash"])
    models = {"analysis": ["gemini-3.5-flash"], "voice": ["gemini-3.1-flash-live-preview"]}
    win._on_key_verified("gemini", result, models)
    assert win._provider_status_labels["gemini"].cget("text") == "✓ Verified"
    assert win._analysis_model_cbs["gemini"]["values"] == ("gemini-3.5-flash",)
    assert win._voice_model_cbs["gemini"]["values"] == ("gemini-3.1-flash-live-preview",)


def test_editing_key_after_verification_clears_cached_status(tk_root, tmp_db):
    from app.api.models_fetcher import VERIFIED, ProviderVerificationResult
    win = _open(tk_root)
    win._on_key_verified("gemini", ProviderVerificationResult(status=VERIFIED, available_models=[]), {})
    win._key_vars["GEMINI_API_KEY"].set("a-different-key")
    tk_root.update()
    assert "Unverified" in win._provider_status_labels["gemini"].cget("text")


def test_analysis_model_combobox_falls_back_to_presets_without_verification(tk_root, tmp_db):
    win = _open(tk_root)
    assert len(win._analysis_model_cbs["gemini"]["values"]) > 0
    assert len(win._voice_model_cbs["openai"]["values"]) > 0


# ── Dirty-changes badge ──────────────────────────────────────────────────────

def test_dirty_badge_hidden_with_no_changes(tk_root, tmp_db):
    win = _open(tk_root)
    win._refresh_dirty_badge()
    tk_root.update()
    assert win._dirty_badge.winfo_ismapped() == 0


def test_dirty_badge_appears_after_a_staged_edit(tk_root, tmp_db):
    win = _open(tk_root)
    win._azure_key_var.set("newly-typed")
    win._refresh_dirty_badge()
    tk_root.update()
    assert win._dirty_badge.winfo_ismapped() == 1


def test_dirty_badge_clears_after_save(tk_root, tmp_db, monkeypatch):
    from app.ui import preferences_window
    monkeypatch.setattr(preferences_window.messagebox, "showinfo", lambda *a, **k: None)
    win = _open(tk_root)
    win._azure_key_var.set("newly-typed")
    assert win._has_unsaved_changes() is True
    win._save()
    assert win._initial_values == win._current_values()


def test_immediate_toggle_alone_does_not_count_as_unsaved(tk_root, tmp_db):
    win = _open(tk_root)
    win._open_book_default_var.set(True)
    win._on_open_book_default_toggle()
    assert win._has_unsaved_changes() is False


# ── Backup & restore import shortcut ─────────────────────────────────────────

def test_open_import_calls_callback_and_closes_window(tk_root, tmp_db):
    called = []
    win = _open(tk_root, on_open_import=lambda: called.append(True))
    win._open_import_transcript()
    assert called == [True]
    assert not win.win.winfo_exists()


def test_open_import_without_callback_is_a_safe_noop(tk_root, tmp_db):
    win = _open(tk_root)
    win._open_import_transcript()  # no _on_open_import passed — must not raise
    assert win.win.winfo_exists()
