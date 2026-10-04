"""Focused, display-free tests for first-run onboarding decisions."""
from unittest.mock import Mock, call, patch

import config
from app.ui import onboarding_window as onboarding


class _Var:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


def _key_step_window(gemini_value: str):
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._key_vars = {
        "GEMINI_API_KEY": _Var(gemini_value),
        "ANTHROPIC_API_KEY": _Var(""),
        "OPENAI_API_KEY": _Var(""),
    }
    win._gemini_entry = Mock()
    win._validate_gemini = Mock()
    win._show_language_step = Mock()
    win._demo_from_empty_key = False
    win._pending_keys = {}
    win._initial_key_values = {}
    return win


def test_fresh_defaults_do_not_assume_korean_or_telemetry_consent():
    assert config.DEFAULT_NATIVE_LANGUAGE == "other"
    assert config.TELEMETRY_DEFAULT_CONSENT == "denied"


def test_existing_environment_keys_are_preloaded():
    values = {
        "gemini": "AIza" + "A" * 32,
        "anthropic": "sk-ant-existing",
        "openai": "",
    }
    with patch.object(
        onboarding.api_keys, "active_key", side_effect=lambda provider: values[provider]
    ), patch.object(onboarding.api_keys, "managed_key_values", return_value={}):
        loaded = onboarding._active_key_values()

    assert loaded["GEMINI_API_KEY"].startswith("AIza")
    assert loaded["ANTHROPIC_API_KEY"] == "sk-ant-existing"


def test_app_managed_key_is_recognized_even_when_not_loaded_into_environment():
    managed = {"GEMINI_API_KEY": "AIza" + "M" * 32}
    with patch.object(onboarding.api_keys, "active_key", return_value=""), \
         patch.object(onboarding.api_keys, "managed_key_values", return_value=managed):
        loaded = onboarding._active_key_values()

    assert loaded["GEMINI_API_KEY"] == managed["GEMINI_API_KEY"]


def test_initial_native_language_preserves_saved_choice():
    assert onboarding._initial_native_language("es", "ko") == ("es", True)


def test_fresh_native_language_tracks_matching_ui_language():
    assert onboarding._initial_native_language("", "en") == ("other", False)
    assert onboarding._initial_native_language("", "ko") == ("ko", False)
    assert onboarding._native_language_for_ui("pt") == "pt"


def test_ui_language_changes_stop_remapping_after_explicit_l1_choice():
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._ui_lang_var = _Var("en")
    win._lang_var = _Var("other")
    win._native_language_explicit = False
    win._rebuild = Mock()

    with patch.object(onboarding.i18n, "get_language", return_value="en"), \
         patch.object(onboarding.i18n, "set_language"):
        win._on_ui_lang_change("ko")
    assert win._lang_var.get() == "ko"

    win._mark_native_language_explicit()
    with patch.object(onboarding.i18n, "get_language", return_value="ko"), \
         patch.object(onboarding.i18n, "set_language"):
        win._on_ui_lang_change("es")
    assert win._lang_var.get() == "ko"


def test_demo_cta_routes_to_language_privacy_without_persisting():
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._demo_from_empty_key = True
    win._pending_keys = {"GEMINI_API_KEY": "pending"}
    win._show_language_step = Mock()

    with patch.object(onboarding, "set_setting") as set_setting:
        win._start_demo_mode()

    set_setting.assert_not_called()
    assert win._demo_from_empty_key is False
    assert win._pending_keys == {}
    win._show_language_step.assert_called_once_with("demo")


def test_final_step_navigation_matches_the_path_taken():
    # UI-15: the practice-experience choice is now the wizard's terminal step,
    # so Language & Privacy is a middle step (totals include the trailing one).
    assert onboarding._language_step_chrome("demo", False) == (1, 2, 0)
    assert onboarding._language_step_chrome("demo", True) == (2, 3, 1)
    assert onboarding._language_step_chrome("live", False) == (2, 3, 1)


def test_experience_step_is_always_terminal_and_follows_language():
    assert onboarding._experience_step_chrome("demo", False) == (2, 2, 2)
    assert onboarding._experience_step_chrome("demo", True) == (3, 3, 2)
    assert onboarding._experience_step_chrome("live", False) == (3, 3, 2)


def test_invalid_nonempty_gemini_key_cannot_persist_or_proceed():
    win = _key_step_window("AIza-too-short")

    with patch.object(onboarding.api_keys, "apply_and_persist") as persist:
        win._save_keys_and_next()

    persist.assert_not_called()
    win._show_language_step.assert_not_called()
    win._validate_gemini.assert_called_once()
    win._gemini_entry.focus_set.assert_called_once()


def test_empty_gemini_key_explicitly_selects_typed_demo():
    win = _key_step_window("   ")

    with patch.object(onboarding.api_keys, "apply_and_persist") as persist:
        win._save_keys_and_next()

    persist.assert_not_called()
    assert win._demo_from_empty_key is True
    assert win._pending_keys == {}
    win._show_language_step.assert_called_once_with("demo")


def test_valid_gemini_key_selects_live_setup():
    win = _key_step_window("AIza" + "A" * 32)

    with patch.object(onboarding.api_keys, "apply_and_persist") as persist:
        win._save_keys_and_next()

    persist.assert_not_called()
    assert win._demo_from_empty_key is False
    assert win._pending_keys["GEMINI_API_KEY"].startswith("AIza")
    win._show_language_step.assert_called_once_with("live")


def test_unchanged_os_environment_key_is_not_queued_for_app_env_persistence():
    existing = "AIza" + "O" * 32
    win = _key_step_window(existing)
    win._initial_key_values = {"GEMINI_API_KEY": existing}

    win._save_keys_and_next()

    assert win._pending_keys == {}
    win._show_language_step.assert_called_once_with("live")


def test_user_changed_environment_key_is_queued_for_persistence():
    existing = "AIza" + "O" * 32
    replacement = "AIza" + "N" * 32
    win = _key_step_window(replacement)
    win._initial_key_values = {"GEMINI_API_KEY": existing}

    win._save_keys_and_next()

    assert win._pending_keys == {"GEMINI_API_KEY": replacement}


class _Top:
    def __init__(self):
        self.destroyed = False

    def destroy(self):
        self.destroyed = True


class _Parent:
    def __init__(self, top):
        self.top = top

    def winfo_toplevel(self):
        return self.top


class _Dialog(_Top):
    def __init__(self):
        super().__init__()
        self.released = False

    def grab_release(self):
        self.released = True


def test_live_keys_persist_only_when_final_step_is_confirmed():
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._setup_mode = "live"
    win._demo_from_empty_key = False
    win._pending_keys = {"GEMINI_API_KEY": "AIza" + "A" * 32}
    win._persist_choices = Mock()
    win._lang_var = _Var("other")
    win._telemetry_var = _Var(False)
    win._reached_steps = {0, 1, 2}
    win.win = _Dialog()
    win._on_complete = Mock()

    with patch.object(onboarding.api_keys, "apply_and_persist", return_value=True) as persist, \
         patch.object(onboarding.api_keys, "voice_key_missing", return_value=False), \
         patch.object(onboarding, "set_setting") as set_setting, \
         patch.object(onboarding.telemetry, "track"):
        win._finish()

    persist.assert_called_once_with(
        win._pending_keys, source="onboarding", track_event=False)
    assert set_setting.call_args_list == [
        call("voice_backend", "gemini"),
        call("feedback_backend", "gemini"),
        call("onboarding_complete", "true"),
    ]
    win._persist_choices.assert_called_once_with()
    win._on_complete.assert_called_once_with()


def test_completion_flag_and_complete_event_happen_after_main_ui_build():
    events = []
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._setup_mode = "demo"
    win._demo_from_empty_key = False
    win._pending_keys = {}
    win._persist_choices = lambda: events.append("choices")
    win._show_preparing = lambda _is_demo: events.append("preparing")
    win._lang_var = _Var("other")
    win._reached_steps = {0, 2}
    win.win = _Dialog()
    win._on_complete = lambda: events.append("main_ui")

    def record_setting(name, value):
        events.append(("setting", name, value))

    def record_telemetry(name, **_payload):
        events.append(("telemetry", name))

    with patch.object(onboarding, "set_setting", side_effect=record_setting), \
         patch.object(onboarding.telemetry, "track", side_effect=record_telemetry), \
         patch.object(onboarding.api_keys, "track_keys_added"):
        win._finish()

    assert events.index("main_ui") < events.index(
        ("setting", "onboarding_complete", "true")
    ) < events.index(("telemetry", "onboarding_complete"))


def test_main_ui_build_failure_does_not_complete_and_terminates_hidden_root():
    top = _Top()
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._parent = _Parent(top)
    win._setup_mode = "demo"
    win._demo_from_empty_key = False
    win._pending_keys = {}
    win._persist_choices = Mock()
    win._show_preparing = Mock()
    win._lang_var = _Var("other")
    win._reached_steps = {0, 2}
    win.win = _Dialog()
    win._on_complete = Mock(side_effect=RuntimeError("main build failed"))

    with patch.object(onboarding, "set_setting") as set_setting, \
         patch.object(onboarding.telemetry, "track") as track, \
         patch.object(onboarding.telemetry, "track_error") as track_error, \
         patch.object(onboarding.messagebox, "showerror") as showerror:
        win._finish()

    assert call("onboarding_complete", "true") not in set_setting.call_args_list
    assert not any(
        c.args and c.args[0] == "onboarding_complete" for c in track.call_args_list
    )
    track_error.assert_called_once()
    showerror.assert_called_once()
    assert win.win.destroyed is True
    assert top.destroyed is True


def test_live_finish_stays_open_when_key_file_cannot_be_written():
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._setup_mode = "live"
    win._demo_from_empty_key = False
    win._pending_keys = {"GEMINI_API_KEY": "AIza" + "A" * 32}
    win._persist_choices = Mock()
    win._lang_var = _Var("other")
    win._telemetry_var = _Var(False)
    win._reached_steps = {0, 1, 2}
    win.win = _Dialog()
    win._on_complete = Mock()

    with patch.object(onboarding.api_keys, "apply_and_persist", return_value=False), \
         patch.object(onboarding.messagebox, "showerror") as showerror, \
         patch.object(onboarding, "set_setting") as set_setting:
        win._finish()

    showerror.assert_called_once()
    set_setting.assert_not_called()
    win._persist_choices.assert_not_called()
    win._on_complete.assert_not_called()
    assert win.win.destroyed is False


def test_optional_key_is_saved_when_empty_gemini_selects_demo():
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._setup_mode = "demo"
    win._demo_from_empty_key = True
    win._pending_keys = {
        "GEMINI_API_KEY": "",
        "ANTHROPIC_API_KEY": "sk-ant-" + "A" * 30,
    }
    win._persist_choices = Mock()
    win._lang_var = _Var("other")
    win._telemetry_var = _Var(False)
    win._reached_steps = {0, 1, 2}
    win.win = _Dialog()
    win._on_complete = Mock()

    with patch.object(onboarding.api_keys, "apply_and_persist", return_value=True) as persist, \
         patch.object(onboarding, "set_setting"), \
         patch.object(onboarding.telemetry, "track"):
        win._finish()

    persist.assert_called_once_with(
        win._pending_keys, source="onboarding", track_event=False)
    win._persist_choices.assert_called_once_with()


def test_cancel_after_valid_key_entry_never_persists_pending_key():
    win = _key_step_window("AIza" + "A" * 32)
    top = _Top()
    win._parent = _Parent(top)
    win.win = _Dialog()
    win._on_cancel = Mock()

    with patch.object(onboarding.api_keys, "apply_and_persist") as persist:
        win._save_keys_and_next()
        win._cancel()

    assert win._pending_keys["GEMINI_API_KEY"].startswith("AIza")
    persist.assert_not_called()
    win._on_cancel.assert_called_once_with()


def test_cancel_callback_closes_wizard_without_closing_parent():
    top = _Top()
    callback = Mock()
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._parent = _Parent(top)
    win.win = _Dialog()
    win._on_cancel = callback

    win._cancel()

    assert win.win.destroyed is True
    assert win.win.released is True
    assert top.destroyed is False
    callback.assert_called_once_with()


def test_cancel_without_callback_exits_parent_app():
    top = _Top()
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._parent = _Parent(top)
    win.win = _Dialog()
    win._on_cancel = None

    win._cancel()

    assert win.win.destroyed is True
    assert top.destroyed is True
