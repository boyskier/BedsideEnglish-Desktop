"""UI-24 completion gate (docs/parity/specs/UI-24.md) — the generic friendly
error dialog's one real gap: API-key-issue detection. The other 7 dialogs in
this ledger item (HowItWorksDialog, AudioPreflightDialog, DemoIntroDialog,
DemoNextDialog, MilestoneDialog, TomorrowToastBar, InfoBanner) were already
built and are covered by their own existing test files — see the spec card's
"착수 전 재확인" note."""
import tkinter as tk

import pytest

from app.ui import error_dialog


@pytest.fixture()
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
    error_dialog.reset_for_tests()


def _find_toplevel(root):
    for child in root.winfo_children():
        if isinstance(child, tk.Toplevel):
            return child
    raise AssertionError("no Toplevel found")


def _all_text(widget) -> str:
    out = []
    try:
        out.append(str(widget["text"]))
    except (tk.TclError, KeyError):
        pass
    for child in widget.winfo_children():
        out.append(_all_text(child))
    return " ".join(out)


# ── §API 키 문제 판정 규칙 — detection helper, ported verbatim from Android ──

class TestLooksLikeApiKeyIssue:
    @pytest.mark.parametrize("text", [
        "Error 401: unauthorized",
        "403 Forbidden",
        "Invalid API key provided",
        "APIKEY missing",
        "UNAUTHENTICATED: request had invalid credentials",
        "unauthorized access",
        "PERMISSION_DENIED: caller lacks permission",
        "INVALID_API_KEY",
        "api_key_invalid",
    ])
    def test_recognizes_every_android_marker(self, text):
        assert error_dialog._looks_like_api_key_issue(text) is True

    def test_case_insensitive(self):
        assert error_dialog._looks_like_api_key_issue("Api Key is wrong") is True

    def test_ordinary_error_not_flagged(self):
        assert error_dialog._looks_like_api_key_issue(
            "ConnectionError: could not reach host") is False

    def test_empty_text_not_flagged(self):
        assert error_dialog._looks_like_api_key_issue("") is False


class TestGuessProvider:
    def test_gemini_env_name(self):
        assert error_dialog._guess_provider("GEMINI_API_KEY not set.") == "gemini"

    def test_openai_env_name(self):
        assert error_dialog._guess_provider("OPENAI_API_KEY not set.") == "openai"

    def test_claude_env_name(self):
        assert error_dialog._guess_provider("ANTHROPIC_API_KEY not set.") == "claude"

    def test_no_recognizable_provider(self):
        assert error_dialog._guess_provider("401 Unauthorized") is None


# ── §핵심 판단 — the dialog itself swaps framing for a key issue ────────────

class TestErrorDialogKeyIssueFraming:
    def test_generic_error_shows_generic_continue_button(self, tk_root):
        error_dialog._show_dialog(tk_root, "RuntimeError: something broke")
        dlg = _find_toplevel(tk_root)
        text = _all_text(dlg)
        assert "Something went wrong" in text
        assert "Continue" in text
        assert "Open Preferences" not in text

    def test_key_issue_with_known_provider_shows_provider_title_and_button(self, tk_root):
        # A realistic *provider* rejection (not the app's own "no key
        # configured" message, which never reaches an API call at all) —
        # this is the shape Gemini actually returns for a bad key.
        error_dialog._show_dialog(
            tk_root,
            "google.genai.errors.ClientError: 403 PERMISSION_DENIED - "
            "API_KEY_INVALID: The provided Gemini API key is invalid. (GEMINI_API_KEY)",
        )
        dlg = _find_toplevel(tk_root)
        text = _all_text(dlg)
        assert "Gemini" in text
        assert "Open Preferences" in text
        assert "Continue" not in text

    def test_key_issue_without_recognizable_provider_falls_back_to_generic_key_copy(self, tk_root):
        error_dialog._show_dialog(tk_root, "Error 401: unauthorized")
        dlg = _find_toplevel(tk_root)
        text = _all_text(dlg)
        assert "Check your API key" in text
        assert "Open Preferences" in text

    def test_open_preferences_button_closes_dialog_and_opens_preferences(self, tk_root, monkeypatch):
        opened = []
        monkeypatch.setattr(
            "app.ui.preferences_window.PreferencesWindow",
            lambda parent, *a, **k: opened.append(parent),
        )
        error_dialog._show_dialog(
            tk_root,
            "openai.AuthenticationError: Error code: 401 - {'error': {'message': "
            "'Incorrect API key provided', 'code': 'invalid_api_key'}} (OPENAI_API_KEY)",
        )
        dlg = _find_toplevel(tk_root)

        def find_buttons(w):
            found = [w] if isinstance(w, tk.Button) else []
            for c in w.winfo_children():
                found += find_buttons(c)
            return found

        btn = next(b for b in find_buttons(dlg) if "Open Preferences" in str(b["text"]))
        btn.invoke()
        tk_root.update_idletasks()
        assert opened == [tk_root]

    def test_detail_text_and_copy_still_present_for_key_issue(self, tk_root):
        """The key-issue framing must not drop the underlying dev-facing
        detail or the copy/report actions — it only swaps headline/body/CTA."""
        error_dialog._show_dialog(
            tk_root,
            "anthropic.AuthenticationError: 401 - invalid x-api-key (ANTHROPIC_API_KEY)\n"
            "Traceback: ...",
        )
        dlg = _find_toplevel(tk_root)
        text = _all_text(dlg)
        assert "Copy details" in text


# ── end-to-end via handle_ui_exception (dedup + telemetry + dialog) ─────────

class TestHandleUiException:
    def test_api_key_exception_shows_key_issue_dialog(self, tk_root):
        try:
            raise ValueError(
                "403 PERMISSION_DENIED - API_KEY_INVALID: the provided Gemini "
                "API key is invalid. (GEMINI_API_KEY)"
            )
        except ValueError as exc:
            error_dialog.handle_ui_exception(tk_root, type(exc), exc, exc.__traceback__)
        dlg = _find_toplevel(tk_root)
        assert "Gemini" in _all_text(dlg)

    def test_duplicate_error_only_shows_dialog_once(self, tk_root):
        def _raise_and_handle():
            try:
                raise ValueError("boom")
            except ValueError as exc:
                error_dialog.handle_ui_exception(tk_root, type(exc), exc, exc.__traceback__)

        _raise_and_handle()
        _raise_and_handle()
        dialogs = [w for w in tk_root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert len(dialogs) == 1
