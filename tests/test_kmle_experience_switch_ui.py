"""The third practice experience (한국 의사국시 CPX): choosing it, entering it, leaving it.

Android: `PracticeExperienceScreen.kt`, `PreferencesScreen.kt`, `KmleOnboardingScreen.kt`
and the `koreanCpx` branches of `MainActivity.kt`'s shell.
"""
from __future__ import annotations

import os
import tkinter as tk
from types import SimpleNamespace

import pytest

from app.analysis import kmle_session
from app.db import kmle_queries, queries
from tests.kmle_ui_support import cpx, new_tk, pump  # noqa: F401


@pytest.fixture
def shell(tmp_path, monkeypatch):
    """A real `MainWindow` in `--dev`, past onboarding, on a throw-away database."""
    import config
    from app.db.database import init_db
    from app.i18n import reset_for_tests

    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "shell.db"))
    monkeypatch.setattr(config, "DB_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setattr(config, "ENV_PATH", str(tmp_path / ".env"))
    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    init_db()
    reset_for_tests("en")
    queries.set_setting("onboarding_complete", "true")

    from app.ui import first_run_tutorial, kmle_chime, main_window, tk_gc

    first_run_tutorial.mark_home_tour_seen()
    # The app freezes the heap and takes over garbage collection for its lifetime;
    # a test process must not be left that way.
    monkeypatch.setattr(tk_gc, "install", lambda *_a, **_k: None)
    monkeypatch.setattr(kmle_chime, "play", lambda double: None)
    # No modal may be reachable from a test: a message box would block forever.
    from tkinter import messagebox
    from app.ui import kmle_common

    for name in ("showinfo", "showwarning", "showerror"):
        monkeypatch.setattr(messagebox, name, lambda *_a, **_k: None)
    monkeypatch.setattr(messagebox, "askyesno", lambda *_a, **_k: False)
    monkeypatch.setattr(kmle_common, "choice_dialog", lambda *_a, **_k: None)
    monkeypatch.setattr(tk.Tk, "deiconify", lambda self: None)  # keep it off the screen
    monkeypatch.setattr(main_window.MainWindow, "_auto_update_check", lambda self: None)

    made = SimpleNamespace(window=None)

    def build(experience: str | None):
        from app.practice_experience import set_experience

        if experience is not None:
            set_experience(experience)
        made.window = new_tk(lambda: main_window.MainWindow(dev_mode=True))
        made.window.root.update()
        return made.window

    yield build

    if made.window is not None:
        station = made.window.kmle_home_tab.station
        if station._running:
            station._on_stop(discard=True)
        try:
            made.window.root.destroy()
        except tk.TclError:
            pass


def _nav_frames(win) -> list[str]:
    return list(win._nav_items)


def _footer_text(win) -> str:
    out = []

    def walk(widget):
        for child in widget.winfo_children():
            if child.winfo_class() == "Label":
                out.append(str(child.cget("text")))
            walk(child)

    walk(win._nav_footer)
    return "\n".join(out)


def _stored_rows() -> list[int]:
    from app.db.database import get_connection

    conn = get_connection()
    try:
        return [row["id"] for row in conn.execute("SELECT id FROM sessions ORDER BY id")]
    finally:
        conn.close()


def test_switching_to_cpx_shows_only_its_two_tabs_and_switching_back_restores_everything(shell):
    from app.practice_experience import ALL_FEATURES, KOREAN_CPX, set_experience
    from app.ui import kmle_onboarding

    win = shell(ALL_FEATURES)
    home, history = win.kmle_home_tab.frame, win.kmle_history_tab.frame
    english_tabs = list(win.notebook.tabs())
    assert str(home) not in english_tabs and str(history) not in english_tabs
    assert str(win.dashboard_tab.frame) in english_tabs and str(win.history_tab.frame) in english_tabs
    assert win._my_mistakes_nav_item is not None
    assert "My Mistakes" in _footer_text(win)

    # One English session and one CPX session exist before any switching.
    english_id = queries.create_session(
        mode="encounter", case_name="Chest pain", case_id="cardio_001", eval_template="encounter",
        voice_backend="mock", raw_case_json={"id": "cardio_001"}, raw_eval_json=None,
    )
    queries.finalize_session(english_id, 60, {"summary_feedback": "ok"})
    launch = kmle_session.prepare_session("dysuria")
    assert win.kmle_home_tab.start_station(launch)
    station = win.kmle_home_tab.station
    station._handle_event({"type": "transcript", "role": "user", "text": "어떻게 오셨어요?"})
    station._on_stop()
    assert pump(win.root, lambda: win.kmle_home_tab.page == "result" and not station.grading)
    win.kmle_home_tab.show("home")
    rows_before = _stored_rows()
    assert len(rows_before) == 2

    # → Korean CPX
    set_experience(KOREAN_CPX)
    win._apply_experience_choice()
    assert list(win.notebook.tabs()) == [str(home), str(history)]
    assert _nav_frames(win) == [str(home), str(history)]
    assert [win._nav_items[str(f)][1]["text"] for f in (home, history)] == ["⚕  스테이션", "▤  기록"]
    assert win.notebook.select() == str(home)
    assert win._brand_tagline["text"] == "한국 의사국시 CPX 연습"
    footer = _footer_text(win)
    assert "My Mistakes" not in footer and "Pronunciation Lab" not in footer and "Say It" not in footer
    assert "연습 종류 바꾸기" in footer and "설정" in footer
    assert win._my_mistakes_nav_item is None
    assert win.kmle_home_tab.stat_values["연습한 스테이션"] == "1회"
    win.notebook.select(history)
    win.root.update()
    assert [row["id"] for row in win.kmle_history_tab.rows] == [rows_before[1]]

    # First entry into the track shows its Korean first run, once.
    dialog = win._kmle_onboarding_dialog
    assert dialog.win.winfo_exists() and kmle_onboarding.should_show()
    dialog.start_without_key()
    assert not kmle_onboarding.should_show() and not dialog.win.winfo_exists()
    assert queries.get_setting("voice_backend") == "demo"

    # → back to the full app: every tab returns, in its place, and nothing was deleted.
    set_experience(ALL_FEATURES)
    win._apply_experience_choice()
    assert list(win.notebook.tabs()) == english_tabs
    assert win.notebook.select() == str(win.dashboard_tab.frame)
    assert win._brand_tagline["text"] == "Medical English practice"
    assert "My Mistakes" in _footer_text(win) and win._my_mistakes_nav_item is not None
    assert _stored_rows() == rows_before
    assert [row["id"] for row in queries.list_sessions()] == [english_id]
    assert [row["id"] for row in kmle_queries.list_sessions()] == [rows_before[1]]

    # → and into the track again: no second first run.
    set_experience(KOREAN_CPX)
    win._apply_experience_choice()
    assert list(win.notebook.tabs()) == [str(home), str(history)]
    assert not win._kmle_onboarding_dialog.win.winfo_exists()


def test_app_started_on_the_cpx_track_opens_on_the_station_home(shell):
    from app.practice_experience import KOREAN_CPX

    win = shell(KOREAN_CPX)
    home, history = win.kmle_home_tab.frame, win.kmle_history_tab.frame
    assert list(win.notebook.tabs()) == [str(home), str(history)]
    assert win.notebook.select() == str(home)
    assert win._brand_tagline["text"] == "한국 의사국시 CPX 연습"
    # An advanced-mode unlock elsewhere must not leak English tabs into the track.
    win._manual_unlock_modes()
    assert list(win.notebook.tabs()) == [str(home), str(history)]
    # The home's own way back to the English app is wired to the same dialog as the sidebar's.
    assert win.kmle_home_tab._on_change_experience == win._open_change_experience_dialog


def test_everyday_home_swap_still_works_around_the_cpx_track(shell):
    from app.practice_experience import EVERYDAY_ENGLISH, KOREAN_CPX, set_experience

    win = shell(EVERYDAY_ENGLISH)
    everyday = str(win.everyday_dashboard_tab.frame)
    assert win.notebook.tabs()[0] == everyday
    queries.set_setting("kmle_onboarding_seen", "true")

    set_experience(KOREAN_CPX)
    win._apply_experience_choice()
    assert everyday not in win.notebook.tabs()

    set_experience(EVERYDAY_ENGLISH)
    win._apply_experience_choice()
    tabs = list(win.notebook.tabs())
    assert tabs[0] == everyday and win.notebook.select() == everyday
    assert str(win.dashboard_tab.frame) not in tabs
    assert str(win.kmle_home_tab.frame) not in tabs


# ── choosing the track ────────────────────────────────────────────────────────

def test_third_experience_card_selects_the_korean_track(cpx, monkeypatch):
    from app.practice_experience import ALL_FEATURES, EVERYDAY_ENGLISH, KOREAN_CPX
    from app.ui import practice_experience_widgets
    from app.ui.practice_experience_widgets import build_experience_cards

    # A withdrawn root delivers no synthetic clicks, so keep each card's click handler.
    handlers = []
    monkeypatch.setattr(practice_experience_widgets, "_bind_recursive",
                        lambda _widget, handler: handlers.append(handler))
    chosen = []
    wrap = build_experience_cards(cpx.root, chosen.append)
    cards = wrap.winfo_children()
    assert len(cards) == 3

    def titles(card):
        out = []
        for child in card.winfo_children():
            if child.winfo_class() == "Label":
                out.append(str(child.cget("text")))
            out.extend(titles(child))
        return out

    assert "한국 의사국시 CPX (한국어)" in titles(cards[2])
    assert any("영어 연습 기능은 숨겨집니다" in line for line in titles(cards[2]))
    assert len(handlers) == 3
    for handler in handlers:
        handler()
    assert chosen == [ALL_FEATURES, EVERYDAY_ENGLISH, KOREAN_CPX]


def test_preferences_radio_saves_the_track_and_tells_the_main_window(cpx, monkeypatch):
    import config
    from app.practice_experience import KOREAN_CPX, get_experience
    from app.ui import preferences_window

    monkeypatch.setattr(config, "ENV_PATH", os.path.join(os.path.dirname(config.DB_PATH), ".env"))
    monkeypatch.setattr(preferences_window.messagebox, "showinfo", lambda *_a, **_k: None)
    changed = []
    win = preferences_window.PreferencesWindow(cpx.root, on_experience_changed=lambda: changed.append(True))
    win._experience_var.set(KOREAN_CPX)
    win._save()
    assert get_experience() == KOREAN_CPX and changed == [True]

    # Saving again without changing the track does not re-trigger the swap.
    win = preferences_window.PreferencesWindow(cpx.root, on_experience_changed=lambda: changed.append(True))
    assert win._experience_var.get() == KOREAN_CPX
    win._save()
    assert changed == [True]


# ── the track's own first run ─────────────────────────────────────────────────

@pytest.fixture
def no_keys(cpx, monkeypatch):
    import config

    monkeypatch.setattr(config, "ENV_PATH", os.path.join(os.path.dirname(config.DB_PATH), ".env"))
    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return cpx


def test_onboarding_verifies_a_key_before_saving_it(no_keys):
    import config
    from app.api import models_fetcher
    from app.ui import kmle_onboarding

    cpx = no_keys
    key = "AIza" + "a" * 35
    seen = []

    def verify(provider, value):
        seen.append((provider, value))
        return models_fetcher.ProviderVerificationResult(models_fetcher.VERIFIED)

    done = []
    dialog = kmle_onboarding.KmleOnboardingDialog(cpx.root, on_done=lambda: done.append(True), verify=verify)
    assert kmle_onboarding.should_show() and not dialog.has_key
    assert str(dialog._verify_button["state"]) == "disabled"

    dialog.key_var.set("too short")
    dialog.verify_and_start()
    assert dialog.error == kmle_onboarding.FORMAT_ERROR and seen == []
    assert dialog._status["text"] == kmle_onboarding.FORMAT_ERROR

    dialog.key_var.set(f'GEMINI_API_KEY="{key}"')  # pasted straight out of setup notes
    assert dialog.error == ""
    dialog.verify_and_start()
    assert dialog.verifying and dialog._status["text"] == "키를 확인하는 중…"
    assert pump(cpx.root, lambda: done == [True])
    assert seen == [("gemini", key)]
    assert os.environ["GEMINI_API_KEY"] == key
    assert key in open(config.ENV_PATH, encoding="utf-8").read()
    assert queries.get_setting("voice_backend") == "gemini"
    assert queries.get_setting("feedback_backend") == "gemini"
    assert not kmle_onboarding.should_show() and not dialog.win.winfo_exists()


def test_onboarding_keeps_a_rejected_key_out(no_keys):
    from app.api import models_fetcher
    from app.ui import kmle_onboarding

    cpx = no_keys
    done = []
    dialog = kmle_onboarding.KmleOnboardingDialog(
        cpx.root, on_done=lambda: done.append(True),
        verify=lambda _p, _k: models_fetcher.ProviderVerificationResult(
            models_fetcher.INVALID_KEY, "API key not valid."),
    )
    dialog.key_var.set("AIza" + "b" * 35)
    dialog.verify_and_start()
    assert pump(cpx.root, lambda: not dialog.verifying)
    assert dialog.error == "API key not valid." and done == []
    assert "GEMINI_API_KEY" not in os.environ
    assert kmle_onboarding.should_show() and dialog.win.winfo_exists()

    # Starting without a key: the offline demo patient, and the screen does not return.
    dialog.start_without_key()
    assert done == [True] and not kmle_onboarding.should_show()
    assert queries.get_setting("voice_backend") == "demo"


def test_onboarding_with_a_key_already_connected_only_introduces_the_track(cpx, monkeypatch):
    from app.ui import kmle_onboarding

    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "c" * 35)
    queries.set_setting("voice_backend", "gemini")
    dialog = kmle_onboarding.KmleOnboardingDialog(cpx.root)
    assert dialog.has_key and not hasattr(dialog, "key_var")
    dialog.start_without_key()  # closing the window
    assert queries.get_setting("voice_backend") == "gemini"  # an existing setup is left alone
    assert not kmle_onboarding.should_show()


def test_track_swap_waits_for_a_live_station_to_end(shell):
    from app.practice_experience import ALL_FEATURES, KOREAN_CPX, set_experience

    queries.set_setting("kmle_onboarding_seen", "true")
    win = shell(KOREAN_CPX)
    cpx_tabs = list(win.notebook.tabs())
    station = win.kmle_home_tab.station
    assert win.kmle_home_tab.start_station(kmle_session.prepare_session("dysuria"))

    set_experience(ALL_FEATURES)
    win._apply_experience_choice()
    # The station (and its microphone) is still on screen, not hidden behind English tabs.
    assert list(win.notebook.tabs()) == cpx_tabs and station._running

    station._on_stop(discard=True)
    assert pump(win.root, lambda: list(win.notebook.tabs()) != cpx_tabs, timeout=6)
    assert str(win.dashboard_tab.frame) in win.notebook.tabs()
    assert str(win.kmle_home_tab.frame) not in win.notebook.tabs()
