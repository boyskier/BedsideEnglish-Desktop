"""Confidence micro check-in shown every N sessions (Task F).

Privacy contract
----------------
* Rating is a 1/2/3 integer stored locally only.
* Telemetry emits ONLY {rating: int} — never transcript, text, or PII.
* Testimonials are stored locally; NOT auto-transmitted. The maintainer
  collects them manually via Help → Share feedback.
"""
from __future__ import annotations

import json
import tkinter as tk
from tkinter import ttk
from typing import Optional

_CHECKIN_INTERVAL = 5  # show after every 5th completed session


def should_show_checkin(voice_backend: str, total_sessions_analyzed: int,
                        last_checkin_session: int) -> bool:
    """Whether the confidence check-in is due.

    "How confident did you feel?" about a scripted patient isn't meaningful
    data, and asking during the demo can steal the modal grab from the
    post-tour decision screen when tour completion and the check-in interval
    coincide — so the demo backend is skipped entirely.

    Split out of :func:`maybe_show_checkin` so the interval arithmetic is
    testable without a dialog and a database; pinned against the Android port by
    tests/golden/vectors/checkin_prompt.golden.json (ledger LOG-28).
    """
    if voice_backend == "demo":
        return False
    if total_sessions_analyzed < _CHECKIN_INTERVAL:
        return False
    return total_sessions_analyzed - last_checkin_session >= _CHECKIN_INTERVAL


def should_ask_testimonial(rating: int) -> bool:
    """Only invite a testimonial from a learner who reported feeling good."""
    return rating >= 2


def parse_checkin_history(json_text: str) -> list[dict]:
    """Parse the stored rating history, tolerating absent or corrupt values.

    A malformed setting must never break session end, so anything unparseable
    reads as an empty history rather than raising.
    """
    try:
        raw = json.loads(json_text or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    records = []
    for item in raw:
        if not isinstance(item, dict):
            return []
        rating = item.get("rating", 0)
        records.append({
            "rating": rating if isinstance(rating, int) and not isinstance(rating, bool) else 0,
            "date": str(item.get("date", "") or ""),
        })
    return records


def maybe_show_checkin(parent: tk.Widget, dev_mode: bool = False) -> None:
    """Show the check-in dialog if the session counter has crossed a multiple of N.
    Call this from the main thread after a session is fully saved."""
    try:
        from app.db.queries import get_setting, set_setting, get_total_sessions_analyzed
        total = get_total_sessions_analyzed()
        last = int(get_setting("checkin_last_session", "0") or "0")
        if not should_show_checkin(get_setting("voice_backend", "gemini"), total, last):
            return
        set_setting("checkin_last_session", str(total))
        _show_dialog(parent, dev_mode)
    except Exception:
        pass


def _show_dialog(parent: tk.Widget, dev_mode: bool) -> None:
    from app.i18n import t
    from app.ui import theme
    p = theme.PALETTE

    dlg = tk.Toplevel(parent)
    dlg.title(t("checkin.title", "Quick check-in"))
    from app.ui import dialogs
    dlg.resizable(False, False)
    dialogs.place_window(dlg, parent, 440, 280)
    dlg.grab_set()

    tk.Frame(dlg, bg=p["primary"], height=5).pack(fill=tk.X)
    body = tk.Frame(dlg, bg=p["surface"], padx=24, pady=16)
    body.pack(fill=tk.BOTH, expand=True)

    tk.Label(body,
             text=t("checkin.question",
                     "Do you feel more confident speaking English than when you started?"),
             font=("Segoe UI", 11, "bold"), bg=p["surface"], fg=p["text"],
             wraplength=380, justify=tk.LEFT).pack(anchor="w")
    tk.Label(body,
             text=t("checkin.subhead", "One tap — stored only on your device."),
             font=("Segoe UI", 8), bg=p["surface"], fg=p["text_muted"]).pack(
        anchor="w", pady=(4, 14))

    btn_row = tk.Frame(body, bg=p["surface"])
    btn_row.pack(anchor="w")

    _RATINGS = [
        (1, "😟", t("checkin.rating_no", "Not yet")),
        (2, "😐", t("checkin.rating_neutral", "A little")),
        (3, "🙂", t("checkin.rating_yes", "Yes, definitely!")),
    ]

    def _submit(rating: int) -> None:
        _save_rating(rating)
        _track(rating, dev_mode)
        dlg.destroy()
        if should_ask_testimonial(rating):
            _maybe_ask_testimonial(parent)

    for rating, emoji, label in _RATINGS:
        btn = tk.Button(
            btn_row,
            text=f"{emoji} {label}",
            font=("Segoe UI", 10, "bold"),
            bg=p["success"] if rating == 3 else (p["accent"] if rating == 2 else "#e5e7eb"),
            # White on amber is 2.15:1 and fails outright; the amber button takes
            # dark ink instead. The design spec states this rule explicitly
            # ("never white on amber") and the desktop was breaking it here.
            fg=("#ffffff" if rating == 3 else
                (p["on_accent"] if rating == 2 else p["text"])),
            activebackground=p["success_hover"] if rating == 3 else p["accent_hover"],
            relief=tk.FLAT, cursor="hand2",
            padx=12, pady=8,
            command=lambda r=rating: _submit(r),
        )
        btn.pack(side=tk.LEFT, padx=(0, 8))

    tk.Button(body, text=t("checkin.dismiss", "Dismiss"),
              font=("Segoe UI", 8), bg=p["bg"], fg=p["text_muted"],
              relief=tk.FLAT, cursor="hand2",
              command=dlg.destroy).pack(anchor="e", pady=(12, 0))


def _save_rating(rating: int) -> None:
    try:
        from app.db.queries import get_setting, set_setting
        import datetime as _dt
        history = parse_checkin_history(get_setting("checkin_history", "[]"))
        history.append({"rating": rating, "date": _dt.date.today().isoformat()})
        history = history[-50:]  # keep last 50
        set_setting("checkin_history", json.dumps(history))
    except Exception:
        pass


def _track(rating: int, dev_mode: bool) -> None:
    """Emit ONLY {rating: int} — never free text, never PII."""
    try:
        from app import telemetry
        telemetry.track("confidence_checkin", rating=rating)
    except Exception:
        pass


def _maybe_ask_testimonial(parent: tk.Widget) -> None:
    from app.i18n import t
    from app.ui import theme
    p = theme.PALETTE

    dlg = tk.Toplevel(parent)
    dlg.title(t("testimonial.title", "Share your experience (optional)"))
    from app.ui import dialogs
    dlg.resizable(False, False)
    dialogs.place_window(dlg, parent, 460, 300)
    dlg.grab_set()

    body = tk.Frame(dlg, bg=p["surface"], padx=24, pady=16)
    body.pack(fill=tk.BOTH, expand=True)

    tk.Label(body,
             text=t("testimonial.question",
                     "Want to share a sentence about your experience? (optional)"),
             font=("Segoe UI", 11, "bold"), bg=p["surface"], fg=p["text"],
             wraplength=400, justify=tk.LEFT).pack(anchor="w")
    tk.Label(body,
             text=t("testimonial.note",
                     "Stored only on your device. You choose if and when to share it.\n"
                     "Do NOT include patient names, clinical details, or personal info."),
             font=("Segoe UI", 8), bg=p["surface"], fg=p["text_muted"],
             wraplength=400, justify=tk.LEFT).pack(anchor="w", pady=(4, 10))

    entry = tk.Text(body, height=3, font=("Segoe UI", 10), wrap=tk.WORD)
    entry.pack(fill=tk.X)

    btn_row = tk.Frame(body, bg=p["surface"])
    btn_row.pack(fill=tk.X, pady=(10, 0))

    def _save():
        text = entry.get("1.0", tk.END).strip()
        if text:
            _save_testimonial(text)
        dlg.destroy()

    tk.Button(btn_row,
              text=t("testimonial.save", "Save locally"),
              font=("Segoe UI", 10, "bold"),
              bg=p["primary"], fg="#ffffff",
              activebackground=p["primary_dark"],
              relief=tk.FLAT, cursor="hand2",
              padx=10, pady=5,
              command=_save).pack(side=tk.LEFT)
    tk.Button(btn_row,
              text=t("testimonial.skip", "Skip"),
              font=("Segoe UI", 9),
              bg=p["bg"], fg=p["text_muted"],
              relief=tk.FLAT, cursor="hand2",
              padx=8, pady=5,
              command=dlg.destroy).pack(side=tk.LEFT, padx=(8, 0))


def _save_testimonial(text: str) -> None:
    """Store testimonial locally only — never transmitted automatically."""
    try:
        from app.db.queries import get_setting, set_setting
        import datetime as _dt
        raw = get_setting("testimonials", "[]")
        items = json.loads(raw)
        items.append({"text": text, "date": _dt.date.today().isoformat()})
        items = items[-20:]
        set_setting("testimonials", json.dumps(items))
    except Exception:
        pass


def get_testimonials() -> list[dict]:
    """Read locally stored testimonials (for the maintainer's manual export)."""
    try:
        from app.db.queries import get_setting
        return json.loads(get_setting("testimonials", "[]"))
    except Exception:
        return []
