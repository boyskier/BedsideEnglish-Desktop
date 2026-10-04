"""Friendly handler for unexpected UI errors.

Before this module, an exception inside a Tk callback printed a traceback to a
console the user usually can't see (frozen builds have none) and the click just
silently did nothing — the exact "silent funnel leak" LAUNCH_PLAN.md warns
about. Now every uncaught callback error is (1) logged to stderr for
developers, (2) counted anonymously via ``telemetry.track_error`` (exception
class + location only, never message text), and (3) surfaced once per unique
error as a calm, copyable dialog so the user can keep working and report it.
"""
from __future__ import annotations

import sys
import traceback
import tkinter as tk
import types
from typing import Optional

import config

# Unique (exception class, location) pairs already shown this run — a repeating
# error in a polling loop must not stack an infinite pile of dialogs.
_shown: set = set()

#: §API 키 문제 판정 규칙 — the exact shapes Gemini/OpenAI/Claude actually
#: return for a bad/expired key, ported verbatim from Android's
#: ``looksLikeApiKeyIssue`` (ErrorDialogUi.kt). Never trim this list on a
#: hunch — a shorter list just means some real key failures fall through to
#: the generic "something went wrong" framing.
_API_KEY_ISSUE_MARKERS = (
    "401", "403", "api key", "apikey", "unauthenticated", "unauthorized",
    "permission_denied", "invalid_api_key", "api_key_invalid",
)

_PROVIDER_ENV_NAMES = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "claude": "ANTHROPIC_API_KEY",
}

_PROVIDER_DISPLAY_NAMES = {"gemini": "Gemini", "openai": "OpenAI", "claude": "Claude"}


def _looks_like_api_key_issue(text: str) -> bool:
    haystack = (text or "").lower()
    return any(marker in haystack for marker in _API_KEY_ISSUE_MARKERS)


def _guess_provider(text: str) -> str | None:
    """Best-effort provider name from the error text.

    Android threads an explicit ``provider`` field through ``ErrorDialog.Content``;
    desktop's exception handler only ever sees the raw traceback, so this mines
    the same env-var names this app's own error messages already embed
    (e.g. ``call_analysis``'s "GEMINI_API_KEY not set...")."""
    haystack = (text or "").lower()
    for provider, env_name in _PROVIDER_ENV_NAMES.items():
        if env_name.lower() in haystack or provider in haystack:
            return provider
    return None


def install(root: tk.Misc) -> None:
    """Route Tk callback exceptions on ``root`` through the friendly handler."""
    def _hook(exc_type, exc, tb):
        handle_ui_exception(root, exc_type, exc, tb)
    root.report_callback_exception = _hook


def handle_ui_exception(root: tk.Misc, exc_type, exc, tb) -> None:
    """Log + count + (once per unique error) show the friendly dialog."""
    try:
        traceback.print_exception(exc_type, exc, tb, file=sys.stderr)
    except Exception:
        pass
    try:
        if getattr(exc, "__traceback__", None) is None and isinstance(tb, types.TracebackType):
            exc = exc.with_traceback(tb)
    except Exception:
        pass
    try:
        from app import telemetry
        telemetry.track_error("ui", exc)
        key = (getattr(exc_type, "__name__", str(exc_type)),
               telemetry._app_frame_location(exc))
    except Exception:
        key = (getattr(exc_type, "__name__", str(exc_type)), "")
    if key in _shown:
        return
    _shown.add(key)
    try:
        detail = "".join(traceback.format_exception(exc_type, exc, tb))
    except Exception:
        detail = f"{exc_type}: {exc}"
    try:
        _show_dialog(root, detail)
    except Exception:
        pass  # never let the error handler itself crash the app


def _show_dialog(root: tk.Misc, detail: str) -> None:
    from app.i18n import t
    from app.ui import theme
    p = theme.PALETTE

    # §API 키 문제 판정 규칙 — swap the generic "something went wrong" framing
    # for an actionable one when the failure looks like an auth/key problem,
    # never mid-session key entry, just a one-tap route to Preferences.
    key_issue = _looks_like_api_key_issue(detail)
    provider = _guess_provider(detail) if key_issue else None
    provider_name = _PROVIDER_DISPLAY_NAMES.get(provider)

    dlg = tk.Toplevel(root)
    dlg.title(
        t("errdlg.key_issue_title", "Check your {provider} API key", provider=provider_name)
        if key_issue and provider_name
        else t("errdlg.key_issue_title_generic", "Check your API key") if key_issue
        else t("errdlg.title", "Something went wrong")
    )
    dlg.resizable(False, False)
    try:
        dlg.attributes("-topmost", True)
    except Exception:
        pass

    tk.Frame(dlg, bg=p["danger"], height=5).pack(fill=tk.X)
    body = tk.Frame(dlg, bg=p["surface"], padx=24, pady=16)
    body.pack(fill=tk.BOTH, expand=True)

    if key_issue:
        headline = (
            t("errdlg.key_issue_title", "Check your {provider} API key", provider=provider_name)
            if provider_name else t("errdlg.key_issue_title_generic", "Check your API key")
        )
        body_text = (
            t("errdlg.key_issue_body",
              "This looks like an invalid or expired {provider} API key rather than a bug — "
              "your session content is already saved. Open Preferences to check the key.",
              provider=provider_name)
            if provider_name else
            t("errdlg.key_issue_body_generic",
              "This looks like an invalid or expired API key rather than a bug — your "
              "session content is already saved. Open Preferences to check the key.")
        )
    else:
        headline = t("errdlg.headline", "Something went wrong — your work is safe")
        body_text = t("errdlg.body",
                       "MedVoiceTrainer hit an unexpected error. Session transcripts are "
                       "saved as they arrive, so nothing is lost and you can keep using "
                       "the app.\n\nIf this keeps happening, please copy the details "
                       "below and report it — that's how it gets fixed.")

    tk.Label(body, text=headline, font=("Segoe UI", 12, "bold"), bg=p["surface"], fg=p["text"],
             wraplength=440, justify=tk.LEFT).pack(anchor="w")
    tk.Label(body, text=body_text, font=("Segoe UI", 9), bg=p["surface"], fg=p["text_muted"],
             wraplength=440, justify=tk.LEFT).pack(anchor="w", pady=(6, 10))

    txt = tk.Text(body, height=6, width=64, font=("Consolas", 8),
                  bg=p["bg"], fg=p["text_muted"], relief=tk.FLAT, wrap=tk.NONE)
    txt.insert("1.0", detail.strip())
    txt.config(state=tk.DISABLED)
    txt.pack(fill=tk.X)

    btn_row = tk.Frame(body, bg=p["surface"])
    btn_row.pack(fill=tk.X, pady=(12, 0))

    copied_lbl = tk.Label(btn_row, text="", font=("Segoe UI", 8),
                          bg=p["surface"], fg=p["success"])

    def _copy():
        try:
            dlg.clipboard_clear()
            dlg.clipboard_append(detail)
            copied_lbl.config(text=t("errdlg.copied", "Copied!"))
        except Exception:
            pass

    tk.Button(btn_row, text=t("errdlg.copy_btn", "Copy details"),
              font=("Segoe UI", 9, "bold"),
              bg=p["primary"], fg="#ffffff", activebackground=p["primary_dark"],
              relief=tk.FLAT, cursor="hand2", padx=10, pady=4,
              command=_copy).pack(side=tk.LEFT)
    copied_lbl.pack(side=tk.LEFT, padx=(8, 0))

    if config.GITHUB_REPO:
        def _report():
            import webbrowser
            try:
                webbrowser.open(f"https://github.com/{config.GITHUB_REPO}/issues/new")
            except Exception:
                pass
        tk.Button(btn_row, text=t("errdlg.report_btn", "Report on GitHub"),
                  font=("Segoe UI", 9),
                  bg=p["bg"], fg=p["text"],
                  relief=tk.FLAT, cursor="hand2", padx=10, pady=4,
                  command=_report).pack(side=tk.LEFT, padx=(8, 0))

    def _open_preferences():
        dlg.destroy()
        from app.ui.preferences_window import PreferencesWindow
        PreferencesWindow(root)

    tk.Button(
        btn_row,
        text=(t("errdlg.open_preferences_btn", "Open Preferences") if key_issue
              else t("errdlg.continue_btn", "Continue")),
        font=("Segoe UI", 9, "bold"),
        bg=p["success"], fg="#ffffff", activebackground=p["success_hover"],
        relief=tk.FLAT, cursor="hand2", padx=12, pady=4,
        command=_open_preferences if key_issue else dlg.destroy,
    ).pack(side=tk.RIGHT)

    dlg.bind("<Escape>", lambda _e: dlg.destroy())

    from app.ui import dialogs
    dialogs.place_window(dlg, root)


def reset_for_tests() -> None:
    _shown.clear()
