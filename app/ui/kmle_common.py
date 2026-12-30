"""Shared pieces of the Korean CPX screens (한국 의사국시 CPX).

The whole track is Korean-only by design — it prepares Korean students for the
Korean licensing exam — so its copy is written in Korean directly, as on
Android (`KmleCpxScreens.kt`), rather than routed through the i18n table.

Here: the status / score colours, a self-wrapping label, bordered cards and
pills, the exam-layout problem sheet (`KmleProblemSheet`), and the one helper
every screen uses to run blocking work off the Tk thread.
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from app.analysis import kmle_cpx
from app.ui import theme

# (ink, tint) pairs. Android paints the status as coloured text on a 15 % tint of
# the same colour; on a white desktop surface its amber (#F9A825) reads at under
# 2:1, so each role keeps Android's hue with an ink dark enough for AA.
DONE = ("#15803d", "#dcfce7")
PARTIAL = ("#92400e", "#fef3c7")
MISSED = ("#b91c1c", "#fee2e2")
NEUTRAL = ("#4b5563", "#f3f4f6")

# The problem sheet is drawn as paper, in the exam's own layout.
SHEET_BG = "#fffdf7"
SHEET_INK = "#1b1b1b"
SHEET_BORDER = "#d6d0c4"
SHEET_RULE = "#8a8475"
HINT_BG = "#fff3cd"
ANNOUNCE_BG = "#ffe082"
ANNOUNCE_INK = "#3e2723"


def status_colors(status: str) -> tuple[str, str]:
    return {
        kmle_cpx.STATUS_DONE: DONE,
        kmle_cpx.STATUS_PARTIAL: PARTIAL,
        kmle_cpx.STATUS_MISSED: MISSED,
    }.get(status, NEUTRAL)


def rating_colors(rating: str) -> tuple[str, str]:
    if rating == "good":
        return DONE
    if rating == "partial":
        return PARTIAL
    if rating in ("poor", "not_stated"):
        return MISSED
    return NEUTRAL


def score_colors(percent: Optional[int]) -> tuple[str, str]:
    if percent is None:
        return NEUTRAL
    if percent >= 80:
        return DONE
    if percent >= 60:
        return PARTIAL
    return MISSED


def score_text(score: Optional[int]) -> str:
    return f"{score}점" if score is not None else "미채점"


def short_date(created_at: str) -> str:
    """A stored UTC timestamp as local "YYYY-MM-DD HH:MM" (the raw text when unreadable)."""
    text = str(created_at or "")
    try:
        stamp = datetime.fromisoformat(text)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return text[:16].replace("T", " ")


def px(widget: tk.Misc, value: int) -> int:
    """`value` design pixels at this screen's scaling.

    Fonts scale with the display by themselves; pixel sizes (a Treeview column,
    a fixed-width pane) do not, so at 150 % a 90-pixel column no longer holds the
    heading it was sized for.
    """
    try:
        return max(1, round(value * widget.winfo_fpixels("1i") / 96.0))
    except tk.TclError:
        return value


def clear(frame: tk.Misc) -> None:
    for child in frame.winfo_children():
        child.destroy()


def packed(widget: tk.Misc) -> bool:
    """Whether `widget` is managed by a geometry manager.

    Not `winfo_ismapped()`: a tab that is not the selected notebook page (or a
    withdrawn root in a test) is never mapped however correctly it was packed.
    """
    try:
        return bool(widget.winfo_manager())
    except tk.TclError:
        return False


class WrapLabel(tk.Label):
    """A left-aligned label that re-wraps to the width it is given.

    A plain `tk.Label` wraps at a fixed pixel count, which on a resizable desktop
    pane either clips Korean sentences or leaves half the pane empty.
    """

    def __init__(self, parent: tk.Misc, **kwargs: Any) -> None:
        kwargs.setdefault("justify", tk.LEFT)
        kwargs.setdefault("anchor", "w")
        kwargs.setdefault("wraplength", 420)
        super().__init__(parent, **kwargs)
        self._last_wrap = 0
        self.bind("<Configure>", self._rewrap, add="+")

    def _rewrap(self, event: tk.Event) -> None:
        width = max(80, int(event.width) - 6)
        if abs(width - self._last_wrap) > 4:
            self._last_wrap = width
            self.configure(wraplength=width)


def text_label(parent: tk.Misc, text: str, *, size: int = 10, weight: str | None = None,
               fg: str | None = None, bg: str | None = None, **pack: Any) -> WrapLabel:
    """A packed, self-wrapping line of text on `parent`'s own background."""
    p = theme.PALETTE
    label = WrapLabel(
        parent, text=text, font=theme.font(size, weight),
        fg=fg or p["text"], bg=bg or str(parent.cget("bg")),
    )
    pack.setdefault("fill", tk.X)
    pack.setdefault("anchor", "w")
    label.pack(**pack)
    return label


def card(parent: tk.Misc, title: str | None = None, *, bg: str | None = None,
         border: str | None = None, pad: int = 14, **pack: Any) -> tk.Frame:
    """A bordered card packed into `parent`; returns its padded body frame."""
    p = theme.PALETTE
    fill = bg or p["surface"]
    outer = tk.Frame(parent, bg=fill, highlightthickness=1,
                     highlightbackground=border or p["border"])
    pack.setdefault("fill", tk.X)
    pack.setdefault("pady", (0, 10))
    outer.pack(**pack)
    body = tk.Frame(outer, bg=fill)
    body.pack(fill=tk.BOTH, expand=True, padx=pad, pady=pad)
    if title:
        text_label(body, title, size=11, weight="bold", pady=(0, 6))
    return body


def pill(parent: tk.Misc, text: str, colors: tuple[str, str], *, size: int = 9,
         width: int = 0) -> tk.Label:
    """A small coloured status chip (unpacked — the caller places it)."""
    ink, tint = colors
    return tk.Label(parent, text=text, font=theme.font(size, "bold"), fg=ink, bg=tint,
                    padx=8, pady=2, width=width)


def section_header(parent: tk.Misc, text: str, **pack: Any) -> tk.Label:
    p = theme.PALETTE
    label = tk.Label(parent, text=text, font=theme.font(10, "bold"), fg=p["primary"],
                     bg=str(parent.cget("bg")), anchor="w")
    pack.setdefault("fill", tk.X)
    pack.setdefault("pady", (8, 4))
    label.pack(**pack)
    return label


def problem_sheet(parent: tk.Misc, sheet: kmle_cpx.SituationCard, *,
                  complaint_hint: bool = False, **pack: Any) -> tk.Frame:
    """The problem sheet in the exam's layout (2026 format).

    Title with the time limit, one line with age, sex, name and place, the vital
    signs, any results in hand, and the boxed task list. Shared by the
    pre-station dialog, the in-station panel, peer mode and the result card.
    """
    outer = tk.Frame(parent, bg=SHEET_BG, highlightthickness=1, highlightbackground=SHEET_BORDER)
    pack.setdefault("fill", tk.X)
    outer.pack(**pack)
    body = tk.Frame(outer, bg=SHEET_BG)
    body.pack(fill=tk.BOTH, expand=True, padx=16, pady=14)

    text_label(body, sheet.title, size=12, weight="bold", fg=SHEET_INK, pady=(0, 8))
    text_label(body, sheet.intro, size=11, weight="bold", fg=SHEET_INK, pady=(0, 8))
    if complaint_hint and sheet.complaint_hint.strip():
        hint = tk.Frame(body, bg=HINT_BG)
        hint.pack(fill=tk.X, pady=(0, 8))
        text_label(hint, f"주호소 (연습용 힌트): {sheet.complaint_hint}", fg=SHEET_INK,
                   padx=10, pady=6)
    if sheet.vitals:
        text_label(body, "[활력징후]", weight="bold", fg=SHEET_INK)
        for line in sheet.vitals:
            text_label(body, f"• {line}", fg=SHEET_INK)
        tk.Frame(body, bg=SHEET_BG, height=8).pack(fill=tk.X)
    if sheet.results:
        text_label(body, "[검사 결과]", weight="bold", fg=SHEET_INK)
        for line in sheet.results:
            text_label(body, f"• {line}", fg=SHEET_INK)
        tk.Frame(body, bg=SHEET_BG, height=8).pack(fill=tk.X)
    box = tk.Frame(body, bg=SHEET_BG, highlightthickness=1, highlightbackground=SHEET_RULE)
    box.pack(fill=tk.X)
    inner = tk.Frame(box, bg=SHEET_BG)
    inner.pack(fill=tk.X, padx=12, pady=10)
    text_label(inner, sheet.task_intro, weight="bold", fg=SHEET_INK, pady=(0, 2))
    for line in sheet.tasks:
        text_label(inner, f"- {line}", fg=SHEET_INK)
    return outer


def alive(widget: tk.Misc) -> bool:
    try:
        return bool(widget.winfo_exists())
    except (tk.TclError, RuntimeError):
        return False


def run_in_background(widget: tk.Misc, work: Callable[[], Any],
                      on_done: Callable[[Any, Optional[BaseException]], None],
                      poll_ms: int = 40) -> None:
    """Run `work()` on a daemon thread and hand `(result, error)` to `on_done` on the Tk thread.

    The worker never touches Tk: it only fills a queue, and the Tk thread polls
    it with `after`. (Calling `widget.after` from a worker raises "main thread is
    not in main loop" whenever the loop is not spinning, and a result arriving
    after the window closed must simply be dropped.)
    """
    box: queue.Queue = queue.Queue(maxsize=1)

    def _thread() -> None:
        try:
            box.put((work(), None))
        except BaseException as exc:  # noqa: BLE001 - delivered to the caller
            box.put((None, exc))

    def _poll() -> None:
        if not alive(widget):
            return
        try:
            result, error = box.get_nowait()
        except queue.Empty:
            widget.after(poll_ms, _poll)
            return
        on_done(result, error)

    threading.Thread(target=_thread, name="kmle-worker", daemon=True).start()
    widget.after(poll_ms, _poll)


def choice_dialog(parent: tk.Misc, title: str, body: str,
                  choices: list[tuple[str, str, str]]) -> Optional[str]:
    """A small modal with Korean button labels; returns the chosen value, or None when closed.

    `choices` are `(label, value, variant)` rows, variant being a
    `dialogs.button` variant ("primary", "neutral", "ghost" …). The stock
    message boxes can only say Yes / No / Cancel in the system language.
    """
    from app.ui import dialogs

    p = theme.PALETTE
    result: list[Optional[str]] = [None]
    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=p["surface"])
    win.resizable(False, False)
    scale = dialogs.dpi_scale(win)
    frame = tk.Frame(win, bg=p["surface"])
    frame.pack(fill=tk.BOTH, expand=True, padx=int(22 * scale), pady=int(18 * scale))
    tk.Label(frame, text=title, font=theme.font(12, "bold"), bg=p["surface"], fg=p["text"],
             anchor="w").pack(fill=tk.X)
    tk.Label(frame, text=body, font=theme.font(10), bg=p["surface"], fg=p["text_muted"],
             justify=tk.LEFT, anchor="w", wraplength=int(420 * scale)).pack(
                 fill=tk.X, pady=(int(6 * scale), int(14 * scale)))

    def _pick(value: Optional[str]) -> None:
        result[0] = value
        win.destroy()

    for label, value, variant in choices:
        dialogs.button(frame, label, lambda v=value: _pick(v), variant=variant,
                       scale=scale).pack(fill=tk.X, pady=(0, int(6 * scale)))
    win.protocol("WM_DELETE_WINDOW", lambda: _pick(None))
    win.bind("<Escape>", lambda _e: _pick(None))
    dialogs.place_window(win, parent, scale=scale)
    try:
        win.grab_set()
    except tk.TclError:
        pass
    parent.winfo_toplevel().wait_window(win)
    return result[0]
