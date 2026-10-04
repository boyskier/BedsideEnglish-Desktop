"""UI-21 — Onboarding: real Gemini key verification, paste-with-autoverify,
and the completion gate. Existing step-navigation/persistence logic is
covered by tests/test_onboarding_window_flow.py and is untouched here — this
file is scoped to the behavior UI-21 actually added.
"""
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from app.api.models_fetcher import ERROR, INVALID_KEY, VERIFIED, ProviderVerificationResult
from app.ui import onboarding_window as onboarding


@pytest.fixture
def tk_root():
    from app.i18n import reset_for_tests
    reset_for_tests("en")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


VALID_KEY = "AIza" + "A" * 32
OTHER_KEY = "AIza" + "B" * 32


def _bare_window():
    """A step-1-only stand-in: enough attributes to exercise the verify/paste
    helpers without building the whole wizard (matches the existing
    __new__-bypass pattern used throughout test_onboarding_window_flow.py)."""
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._key_vars = {"GEMINI_API_KEY": tk.StringVar(value="")}
    win._gemini_verify_status = onboarding.models_fetcher.NOT_SET
    win._gemini_verified_value = ""
    win._gemini_status = tk.Label()
    win._gemini_verify_label = tk.Label()
    win._gemini_verify_btn = tk.Button()
    return win


# ── Verification status → button state ───────────────────────────────────────

def test_verify_button_disabled_for_empty_or_malformed_key(tk_root):
    win = _bare_window()
    win._refresh_verify_ui()
    assert str(win._gemini_verify_btn.cget("state")) == "disabled"

    win._key_vars["GEMINI_API_KEY"].set("not-a-real-key")
    win._refresh_verify_ui()
    assert str(win._gemini_verify_btn.cget("state")) == "disabled"


def test_verify_button_enabled_once_format_looks_valid(tk_root):
    win = _bare_window()
    win._key_vars["GEMINI_API_KEY"].set(VALID_KEY)
    win._refresh_verify_ui()
    assert str(win._gemini_verify_btn.cget("state")) == "normal"
    assert win._gemini_verify_btn.cget("text") == "Verify"


def test_verifying_state_disables_button_with_spinner_text(tk_root):
    win = _bare_window()
    win._key_vars["GEMINI_API_KEY"].set(VALID_KEY)
    win._gemini_verify_status = onboarding.models_fetcher.VERIFYING
    win._refresh_verify_ui()
    assert str(win._gemini_verify_btn.cget("state")) == "disabled"
    assert "Verifying" in win._gemini_verify_btn.cget("text")


def test_verified_result_shows_success_and_disables_button(tk_root):
    win = _bare_window()
    win._key_vars["GEMINI_API_KEY"].set(VALID_KEY)
    win._on_gemini_key_verified(VALID_KEY, ProviderVerificationResult(status=VERIFIED))
    assert win._gemini_verify_status == VERIFIED
    assert str(win._gemini_verify_btn.cget("state")) == "disabled"
    assert "Verified" in win._gemini_verify_btn.cget("text")


def test_invalid_key_result_offers_retry(tk_root):
    win = _bare_window()
    win._key_vars["GEMINI_API_KEY"].set(VALID_KEY)
    win._on_gemini_key_verified(VALID_KEY, ProviderVerificationResult(status=INVALID_KEY))
    assert str(win._gemini_verify_btn.cget("state")) == "normal"
    assert win._gemini_verify_btn.cget("text") == "Retry"
    assert "rejected" in win._gemini_verify_label.cget("text")


def test_network_error_result_offers_retry_and_says_continue_is_ok(tk_root):
    win = _bare_window()
    win._key_vars["GEMINI_API_KEY"].set(VALID_KEY)
    win._on_gemini_key_verified(VALID_KEY, ProviderVerificationResult(status=ERROR))
    assert win._gemini_verify_btn.cget("text") == "Retry"
    assert "still continue" in win._gemini_verify_label.cget("text")


def test_stale_verification_result_for_a_since_edited_key_is_ignored(tk_root):
    """§spec race guard: a verify result only counts if the field still holds
    the exact key that was submitted for it."""
    win = _bare_window()
    win._key_vars["GEMINI_API_KEY"].set(VALID_KEY)
    win._key_vars["GEMINI_API_KEY"].set(OTHER_KEY)  # edited before the result arrived
    win._on_gemini_key_verified(VALID_KEY, ProviderVerificationResult(status=VERIFIED))
    assert win._gemini_verify_status == onboarding.models_fetcher.NOT_SET


def test_editing_a_verified_key_reverts_the_button_to_unverified(tk_root):
    win = _bare_window()
    win._key_vars["GEMINI_API_KEY"].set(VALID_KEY)
    win._on_gemini_key_verified(VALID_KEY, ProviderVerificationResult(status=VERIFIED))
    assert win._gemini_verify_btn.cget("text") == "✓ Verified"

    win._key_vars["GEMINI_API_KEY"].set(OTHER_KEY)
    win._refresh_verify_ui()
    assert win._gemini_verify_btn.cget("text") == "Verify"
    assert str(win._gemini_verify_btn.cget("state")) == "normal"


# ── Async verification kick-off ──────────────────────────────────────────────

def test_verify_async_calls_fetcher_with_current_key_on_a_background_thread(tk_root):
    # Tk's after() registered from a real background thread requires the main
    # thread to be inside mainloop() to fire reliably — not true of a test
    # that drives the loop with update(). Run the "thread" inline instead so
    # the callback lands on the same thread update() will flush, and assert
    # the production code still goes through threading.Thread to get there.
    win = _bare_window()
    win.win = tk_root
    win._key_vars["GEMINI_API_KEY"].set(VALID_KEY)

    class _InlineThread:
        def __init__(self, target=None, daemon=None):
            self._target = target

        def start(self):
            self._target()

    with patch.object(
        onboarding.models_fetcher, "verify_and_fetch_models",
        return_value=ProviderVerificationResult(status=VERIFIED),
    ) as verify, patch.object(onboarding.threading, "Thread", _InlineThread):
        win._verify_gemini_key_async()
        tk_root.update()

    verify.assert_called_once_with("gemini", VALID_KEY)
    assert win._gemini_verify_status == VERIFIED


def test_verify_async_is_a_noop_for_a_malformed_key(tk_root):
    win = _bare_window()
    win.win = tk_root
    win._key_vars["GEMINI_API_KEY"].set("too-short")

    with patch.object(onboarding.models_fetcher, "verify_and_fetch_models") as verify:
        win._verify_gemini_key_async()

    verify.assert_not_called()
    assert win._gemini_verify_status == onboarding.models_fetcher.NOT_SET


# ── Paste-with-autoverify ─────────────────────────────────────────────────────

def test_paste_normalizes_clipboard_and_fills_the_field(tk_root):
    win = _bare_window()
    win.win = tk_root
    tk_root.clipboard_clear()
    tk_root.clipboard_append(f'GEMINI_API_KEY="{VALID_KEY}"')
    tk_root.update()

    with patch.object(win, "_verify_gemini_key_async") as verify_async:
        win._paste_gemini_key()

    assert win._key_vars["GEMINI_API_KEY"].get() == VALID_KEY
    verify_async.assert_called_once_with()


def test_paste_of_malformed_text_fills_field_without_triggering_verify(tk_root):
    win = _bare_window()
    win.win = tk_root
    tk_root.clipboard_clear()
    tk_root.clipboard_append("not a key at all")
    tk_root.update()

    with patch.object(win, "_verify_gemini_key_async") as verify_async:
        win._paste_gemini_key()

    assert win._key_vars["GEMINI_API_KEY"].get() == "not a key at all"
    verify_async.assert_not_called()


def test_paste_with_empty_clipboard_does_not_touch_the_field(tk_root):
    win = _bare_window()
    win.win = tk_root
    win._key_vars["GEMINI_API_KEY"].set("already-here")
    tk_root.clipboard_clear()
    tk_root.clipboard_append("   ")
    tk_root.update()

    win._paste_gemini_key()

    assert win._key_vars["GEMINI_API_KEY"].get() == "already-here"


# ── Completion gate ───────────────────────────────────────────────────────────

class _Var:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value


class _Dialog:
    def __init__(self):
        self.destroyed = False
        self.released = False

    def destroy(self):
        self.destroyed = True

    def grab_release(self):
        self.released = True


class _Top:
    def destroy(self):
        pass


class _Parent:
    def winfo_toplevel(self):
        return _Top()


def _finish_ready_window():
    win = onboarding.OnboardingWindow.__new__(onboarding.OnboardingWindow)
    win._parent = _Parent()
    win._setup_mode = "demo"
    win._demo_from_empty_key = False
    win._pending_keys = {}
    win._persist_choices = Mock()
    win._lang_var = _Var("other")
    win._reached_steps = {0, 2}
    win.win = _Dialog()
    win._on_complete = Mock()
    return win


def test_second_finish_call_is_ignored_while_the_first_is_in_flight():
    win = _finish_ready_window()
    win._completing = True  # simulates the first call still being in progress

    with patch.object(onboarding, "set_setting") as set_setting:
        win._finish()

    set_setting.assert_not_called()
    win._persist_choices.assert_not_called()
    win._on_complete.assert_not_called()


def test_finish_claims_and_a_failure_releases_the_gate_for_retry():
    win = _finish_ready_window()
    win._on_complete = Mock(side_effect=RuntimeError("boom"))

    with patch.object(onboarding, "set_setting"), \
         patch.object(onboarding.telemetry, "track"), \
         patch.object(onboarding.telemetry, "track_error"), \
         patch.object(onboarding.messagebox, "showerror"):
        win._finish()

    assert win._completing is False  # released so a retry can proceed


def test_successful_finish_leaves_the_gate_claimed():
    win = _finish_ready_window()

    with patch.object(onboarding, "set_setting"), \
         patch.object(onboarding.telemetry, "track"), \
         patch.object(onboarding.api_keys, "track_keys_added"):
        win._finish()

    assert win._completing is True
    assert win.win.destroyed is True


def test_finish_defaults_to_not_completing_when_flag_was_never_set():
    """Existing __new__-bypass tests (test_onboarding_window_flow.py) never set
    _completing — the gate must default to open, not silently block them."""
    win = _finish_ready_window()
    assert not hasattr(win, "_completing")

    with patch.object(onboarding, "set_setting"), \
         patch.object(onboarding.telemetry, "track"), \
         patch.object(onboarding.api_keys, "track_keys_added"):
        win._finish()

    win._on_complete.assert_called_once_with()
