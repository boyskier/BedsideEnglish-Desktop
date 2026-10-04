"""UI-05 — Pronunciation Lab: the always-on store of every pronunciation
finding the app has caught, drillable any time (not just right after a
session).

Port of Android `ui/screens/PronunciationLabScreen.kt`. The engines
(`LOG-04`) and the shared attempt/perception widgets (already built for
`UI-01`'s flashcard drill, `app/ui/pronunciation_drill_panel.py` +
`app/ui/speaking_attempt_panel.py`) are reused here rather than
reimplemented — the spec's own warning is that a second implementation of
the attempt panel is how four screens' judging UI quietly drifts apart.
"""
from __future__ import annotations

import tkinter as tk
from datetime import datetime, timezone
from tkinter import ttk
from typing import Optional

from app.db import queries

_STATE_ORDER = {"due": 0, "learning": 1, "observed": 2, "mastered": 3}
_STATE_COLOR = {"due": "#dc2626", "learning": "#d97706", "observed": "#6b7280", "mastered": "#15803d"}


def _bucket_of(item: dict) -> str:
    """DUE/LEARNING/OBSERVED/DONE — Android's `PronunciationLab` mastery bucket."""
    state = item.get("state")
    if state == "mastered":
        return "mastered"
    if state == "observed":
        return "observed"
    due_at = item.get("due_at") or ""
    try:
        due_dt = datetime.fromisoformat(due_at)
        if due_dt.tzinfo is None:
            due_dt = due_dt.replace(tzinfo=timezone.utc)
        if due_dt <= datetime.now(timezone.utc):
            return "due"
    except ValueError:
        pass
    return "learning"


def _pronunciation_items() -> list[dict]:
    from app.analysis import pronunciation_evidence_policy as pep
    items = [i for i in queries.get_all_error_items() if pep.is_pronunciation(i.get("category") or "")]
    items.sort(key=lambda i: (_STATE_ORDER.get(_bucket_of(i), 9), -(_ts(i.get("last_seen")))))
    return items


def _ts(value: Optional[str]) -> float:
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return 0.0


class PronunciationLabWindow:
    def __init__(self, parent: tk.Misc):
        from app.i18n import t
        from app.ui import dialogs, theme
        self.top = tk.Toplevel(parent)
        self.top.title(t("pron_lab.window_title", "Pronunciation Lab"))
        dialogs.place_window(self.top, parent, 720, 620, min_size=(560, 460))
        self.top.configure(bg=theme.PALETTE["bg"])
        self._active_pattern: Optional[str] = None
        self._body = tk.Frame(self.top, bg=theme.PALETTE["bg"])
        self._body.pack(fill=tk.BOTH, expand=True)
        self._show_hub()

    def _show_hub(self) -> None:
        for child in self._body.winfo_children():
            child.destroy()
        self._build_hub(self._body)

    def _show_detail(self, item: dict) -> None:
        for child in self._body.winfo_children():
            child.destroy()
        self._build_detail(self._body, item)

    # ── A. Hub ───────────────────────────────────────────────────────────────

    def _build_hub(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE

        header = tk.Frame(parent, bg=p["surface"])
        header.pack(fill=tk.X)
        tk.Label(header, text=t("pron_lab.title", "Pronunciation Lab"),
                 font=("Segoe UI", 13, "bold"), bg=p["surface"], fg=p["text"]).pack(
            anchor="w", padx=12, pady=10)

        items = _pronunciation_items()
        if not items:
            self._build_empty_state(parent)
            return

        total = len(items)
        due_n = sum(1 for i in items if _bucket_of(i) == "due")
        mastered_n = sum(1 for i in items if _bucket_of(i) == "mastered")
        observed_n = sum(1 for i in items if _bucket_of(i) == "observed")

        tiles = tk.Frame(parent, bg=p["bg"])
        tiles.pack(fill=tk.X, padx=12, pady=(8, 4))
        for label, value, color in [
            (t("pron_lab.tile_total", "Total"), total, p["text"]),
            (t("pron_lab.tile_due", "Due"), due_n, _STATE_COLOR["due"]),
            (t("pron_lab.tile_mastered", "Mastered"), mastered_n, _STATE_COLOR["mastered"]),
        ]:
            tile = tk.Frame(tiles, bg=p["surface"], highlightbackground=p["border"],
                             highlightthickness=1)
            tile.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4)
            tk.Label(tile, text=str(value), font=("Segoe UI", 18, "bold"), bg=p["surface"],
                     fg=color).pack(pady=(10, 0))
            tk.Label(tile, text=label, font=("Segoe UI", 8), bg=p["surface"],
                     fg=p["text_muted"]).pack(pady=(0, 10))

        if observed_n:
            tk.Label(parent, text=t(
                "pron_lab.observed_notice",
                "{n} were only caught in one session and aren't confirmed yet.", n=observed_n),
                font=("Segoe UI", 8, "italic"), bg=p["bg"], fg=p["text_muted"],
                wraplength=680, justify=tk.LEFT).pack(anchor="w", padx=14, pady=(2, 4))

        patterns: dict[str, int] = {}
        from app.analysis import pronunciation_evidence_policy as pep
        for item in items:
            key = pep.pattern(item.get("category") or "")
            patterns[key] = patterns.get(key, 0) + 1
        if self._active_pattern is not None and self._active_pattern not in patterns:
            self._active_pattern = None  # its pattern graduated away — fall back to All
        if len(patterns) > 1:
            chip_row = tk.Frame(parent, bg=p["bg"])
            chip_row.pack(fill=tk.X, padx=12, pady=(2, 6))
            self._render_pattern_chip(chip_row, None, t("pron_lab.filter_all", "All"), total)
            for pattern_key, count in sorted(patterns.items(), key=lambda kv: -kv[1]):
                self._render_pattern_chip(chip_row, pattern_key, pattern_key.replace("_", "·"), count)

        if self._active_pattern is not None:
            items = [i for i in items if pep.pattern(i.get("category") or "") == self._active_pattern]

        canvas = tk.Canvas(parent, bg=p["bg"], highlightthickness=0)
        vsb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=p["bg"])
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        for item in items:
            self._render_item_card(inner, item)

    def _render_pattern_chip(self, parent: tk.Widget, pattern: Optional[str], label: str,
                              count: int) -> None:
        from app.ui import theme
        p = theme.PALETTE
        active = pattern == self._active_pattern
        chip = tk.Label(parent, text=f"{label} ({count})", font=("Segoe UI", 8),
                         bg=(p["primary_bright"] if active else p["surface_alt"]),
                         fg=(p["on_primary"] if active else p["text"]),
                         padx=8, pady=2, cursor="hand2")
        chip.pack(side=tk.LEFT, padx=(0, 4))
        chip.bind("<Button-1>", lambda _e, pt=pattern: self._select_pattern(pt))

    def _select_pattern(self, pattern: Optional[str]) -> None:
        self._active_pattern = None if pattern == self._active_pattern else pattern
        self._show_hub()

    def _render_item_card(self, parent: tk.Widget, item: dict) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        bucket = _bucket_of(item)
        color = _STATE_COLOR[bucket]

        card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"],
                         highlightthickness=1, cursor="hand2")
        card.pack(fill=tk.X, padx=12, pady=4)
        row = tk.Frame(card, bg=p["surface"])
        row.pack(fill=tk.X, padx=10, pady=8)

        text_col = tk.Frame(row, bg=p["surface"])
        text_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        corrected = item.get("corrected", "")
        original = item.get("original", "")
        tk.Label(text_col, text=corrected, font=("Segoe UI", 10, "bold"), bg=p["surface"],
                 fg=p["text"]).pack(anchor="w")
        if original and original != corrected:
            tk.Label(text_col, text=original, font=("Segoe UI", 8), bg=p["surface"],
                     fg=p["text_muted"]).pack(anchor="w")

        from app.analysis import pronunciation_evidence_policy as pep
        pattern_label = pep.pattern(item.get("category") or "").replace("_", "·")
        tk.Label(row, text=pattern_label, font=("Segoe UI", 8), bg=p["surface_alt"],
                 fg=p["text_muted"], padx=6, pady=1).pack(side=tk.LEFT, padx=(0, 8))
        status_default = {"due": "Due", "learning": "Learning", "observed": "Noticed once",
                           "mastered": "Mastered"}[bucket]
        tk.Label(row, text=t(f"pron_lab.status_{bucket}", status_default),
                 font=("Segoe UI", 8, "bold"), bg=p["surface"], fg=color).pack(side=tk.RIGHT)

        for widget in (card, row, text_col):
            widget.bind("<Button-1>", lambda _e, it=item: self._show_detail(it))

    def _build_empty_state(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"],
                         highlightthickness=1)
        card.pack(fill=tk.X, padx=14, pady=24)
        tk.Label(card, text="🎙", font=("Segoe UI", 26), bg=p["surface"]).pack(pady=(18, 4))
        tk.Label(card, text=t("pron_lab.empty_title", "No pronunciation findings yet."),
                 font=("Segoe UI", 10, "bold"), bg=p["surface"], fg=p["text"]).pack()
        tk.Label(card, text=t("pron_lab.empty_body",
                               "Finish a practice session and anything worth drilling shows up here."),
                 font=("Segoe UI", 9), bg=p["surface"], fg=p["text_muted"],
                 wraplength=480, justify=tk.CENTER).pack(pady=(4, 18))

    # ── B. Detail ────────────────────────────────────────────────────────────

    def _build_detail(self, parent: tk.Widget, item: dict) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE

        header = tk.Frame(parent, bg=p["surface"])
        header.pack(fill=tk.X)
        back = tk.Label(header, text="← " + t("common.back", "Back"), font=("Segoe UI", 9),
                         bg=p["surface"], fg=p["info_ink"], cursor="hand2")
        back.pack(anchor="w", padx=12, pady=10)
        back.bind("<Button-1>", lambda _e: self._show_hub())

        target_card = tk.Frame(parent, bg=p["brand_tint"], highlightbackground=p["border"],
                                highlightthickness=1)
        target_card.pack(fill=tk.X, padx=12, pady=(0, 8))
        tk.Label(target_card, text=item.get("corrected", ""), font=("Segoe UI", 16, "bold"),
                 bg=p["brand_tint"], fg=p["text"], wraplength=560, justify=tk.CENTER).pack(
            padx=16, pady=(14, 4))
        if item.get("explanation"):
            tk.Label(target_card, text=item["explanation"], font=("Segoe UI", 9), bg=p["brand_tint"],
                     fg=p["text_muted"], wraplength=560, justify=tk.CENTER).pack(padx=16, pady=(0, 14))

        drill_area = tk.Frame(parent, bg=p["bg"])
        drill_area.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 12))

        from app.analysis.score_domains import is_everyday_domain
        domain = "everyday" if is_everyday_domain(item.get("domain")) else "clinical"

        from app.ui.pronunciation_drill_panel import PronunciationDrillPanel
        PronunciationDrillPanel(
            drill_area, item, domain=domain,
            on_result=lambda _passed: self._show_hub(),  # UI-05 §액션: 결과 적용 → 허브로 복귀
        ).pack(fill=tk.X)
