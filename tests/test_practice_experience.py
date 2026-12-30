"""UI-15 — practice-experience selection: model, onboarding wiring, prompt
gating, and the Preferences radio (entry points ①②③ from the spec card)."""
import tkinter as tk
from unittest.mock import Mock, patch

import pytest


# ── Model (app/practice_experience.py) ─────────────────────────────────────

def _init_db(tmp_path, monkeypatch):
    import config
    from app.db.database import init_db
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    init_db()


def test_unset_experience_is_none_but_effective_falls_back_to_all_features(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    from app.practice_experience import get_experience, effective_experience, ALL_FEATURES, is_everyday_only

    assert get_experience() is None
    assert effective_experience() == ALL_FEATURES
    assert is_everyday_only() is False


def test_set_and_get_experience_round_trips(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    from app.practice_experience import set_experience, get_experience, effective_experience, EVERYDAY_ENGLISH, is_everyday_only

    set_experience(EVERYDAY_ENGLISH)
    assert get_experience() == EVERYDAY_ENGLISH
    assert effective_experience() == EVERYDAY_ENGLISH
    assert is_everyday_only() is True


def test_set_experience_rejects_unknown_values(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    from app.practice_experience import set_experience

    with pytest.raises(ValueError):
        set_experience("clinical_only")


def test_korean_cpx_is_a_third_experience(tmp_path, monkeypatch):
    """Android's ``PracticeExperience.KOREAN_CPX`` (stored as ``korean_cpx``)."""
    _init_db(tmp_path, monkeypatch)
    from app import practice_experience as pe

    assert pe.KOREAN_CPX == "korean_cpx"
    assert pe.EXPERIENCES == (pe.ALL_FEATURES, pe.EVERYDAY_ENGLISH, pe.KOREAN_CPX)
    assert pe.is_korean_cpx() is False
    pe.set_experience(pe.KOREAN_CPX)
    assert pe.get_experience() == pe.KOREAN_CPX
    assert pe.effective_experience() == pe.KOREAN_CPX
    assert pe.is_korean_cpx() is True
    # The Korean track is not the Everyday-only filter, and vice versa.
    assert pe.is_everyday_only() is False
    pe.set_experience(pe.EVERYDAY_ENGLISH)
    assert pe.is_korean_cpx() is False


def test_from_storage_forgives_case_and_whitespace_only():
    """Mirrors ``PracticeExperience.fromStorage`` (golden: current_track_routing)."""
    from app.practice_experience import from_storage

    assert from_storage(None) is None
    assert from_storage("all_features") == "all_features"
    assert from_storage("everyday_english") == "everyday_english"
    assert from_storage("korean_cpx") == "korean_cpx"
    assert from_storage(" KOREAN_CPX ") == "korean_cpx"
    assert from_storage("invalid") is None
    assert from_storage("") is None
    assert from_storage(1) is None


# ── Entry ① — forced onboarding step wiring ─────────────────────────────────

def test_language_step_is_no_longer_terminal_and_experience_step_follows():
    from app.ui import onboarding_window as onboarding

    assert onboarding._language_step_chrome("demo", False) == (1, 2, 0)
    assert onboarding._language_step_chrome("demo", True) == (2, 3, 1)
    assert onboarding._language_step_chrome("live", False) == (2, 3, 1)
    assert onboarding._experience_step_chrome("demo", False) == (2, 2, 2)
    assert onboarding._experience_step_chrome("demo", True) == (3, 3, 2)
    assert onboarding._experience_step_chrome("live", False) == (3, 3, 2)


def test_selecting_a_card_persists_and_finishes_the_wizard(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    from app.ui import onboarding_window as onboarding
    from app.practice_experience import EVERYDAY_ENGLISH, get_experience

    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._finish = Mock()

    win._select_practice_experience(EVERYDAY_ENGLISH)

    assert get_experience() == EVERYDAY_ENGLISH
    win._finish.assert_called_once_with()


def test_return_key_on_language_step_advances_to_experience_not_finish():
    from app.ui import onboarding_window as onboarding

    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._step = 2
    win._show_experience_step = Mock()
    win._finish = Mock()
    win.win = Mock()
    win.win.focus_get.return_value = None

    win._on_return_key()

    win._show_experience_step.assert_called_once_with()
    win._finish.assert_not_called()


def test_return_key_on_experience_step_has_no_default_action():
    """The forced choice must be an explicit click, per the spec card."""
    from app.ui import onboarding_window as onboarding

    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._step = 3
    win._finish = Mock()
    win.win = Mock()
    win.win.focus_get.return_value = None

    win._on_return_key()

    win._finish.assert_not_called()


# ── Entry ② — non-forced post-onboarding prompt (main_window) ──────────────

def _bare_main_window():
    from app.ui import main_window
    win = main_window.MainWindow.__new__(main_window.MainWindow)
    win._experience_prompt_dismissed = False
    return win


def test_prompt_hidden_before_onboarding_is_complete(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    win = _bare_main_window()
    assert win._should_show_experience_prompt() is False


def test_prompt_shown_for_legacy_user_with_no_experience_choice(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    from app.db.queries import set_setting
    set_setting("onboarding_complete", "true")

    win = _bare_main_window()
    assert win._should_show_experience_prompt() is True


def test_prompt_hidden_once_experience_is_already_chosen(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    from app.db.queries import set_setting
    from app.practice_experience import set_experience, ALL_FEATURES
    set_setting("onboarding_complete", "true")
    set_experience(ALL_FEATURES)

    win = _bare_main_window()
    assert win._should_show_experience_prompt() is False


def test_prompt_hidden_after_being_dismissed_this_run(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    from app.db.queries import set_setting
    set_setting("onboarding_complete", "true")

    win = _bare_main_window()
    win._on_experience_prompt_closed()
    assert win._should_show_experience_prompt() is False


def test_maybe_show_prompt_skips_dialog_construction_when_guard_is_false(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    win = _bare_main_window()
    with patch("app.ui.practice_experience_widgets.PracticeExperiencePromptDialog") as dlg:
        win._maybe_show_practice_experience_prompt()
    dlg.assert_not_called()


# ── Widget smoke test (real Tk, network-free) ───────────────────────────────

def test_experience_cards_render_and_selecting_one_invokes_callback(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    # A withdrawn toplevel does not deliver synthetic events to its children
    # (confirmed: Tk queues but never dispatches Button-1 to an unmapped
    # window), so this test needs the window actually mapped.
    try:
        _init_db(tmp_path, monkeypatch)
        from app.i18n import reset_for_tests
        from app.ui.practice_experience_widgets import build_experience_cards
        from app.practice_experience import ALL_FEATURES, EVERYDAY_ENGLISH, KOREAN_CPX
        reset_for_tests("en")

        chosen = []
        wrap = build_experience_cards(root, chosen.append)
        root.update()
        cards = wrap.winfo_children()
        # The third card is the Korean CPX track (한국 의사국시 CPX).
        assert len(cards) == 3

        cards[0].event_generate("<Button-1>")
        cards[1].event_generate("<Button-1>")
        cards[2].event_generate("<Button-1>")
        assert chosen == [ALL_FEATURES, EVERYDAY_ENGLISH, KOREAN_CPX]
    finally:
        root.destroy()


def test_prompt_dialog_not_now_closes_without_persisting_a_choice(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    try:
        _init_db(tmp_path, monkeypatch)
        from app.i18n import reset_for_tests
        from app.ui.practice_experience_widgets import PracticeExperiencePromptDialog
        from app.practice_experience import get_experience
        reset_for_tests("en")

        closed = []
        dlg = PracticeExperiencePromptDialog(root, on_close=lambda: closed.append(True))
        dlg._not_now()

        assert closed == [True]
        assert get_experience() is None
    finally:
        root.destroy()


# ── Entry ③ — Preferences radio (full window, real Tk) ─────────────────────

def test_preferences_practice_tab_defaults_to_all_features_and_saves_choice(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    try:
        _init_db(tmp_path, monkeypatch)
        from app.i18n import reset_for_tests
        from app.ui.preferences_window import PreferencesWindow
        from app.practice_experience import ALL_FEATURES, EVERYDAY_ENGLISH, get_experience
        reset_for_tests("en")

        win = PreferencesWindow(root)
        assert win._experience_var.get() == ALL_FEATURES

        win._experience_var.set(EVERYDAY_ENGLISH)
        with patch("app.ui.preferences_window.messagebox.showinfo"):
            win._save()

        assert get_experience() == EVERYDAY_ENGLISH
    finally:
        try:
            root.destroy()
        except Exception:
            pass
