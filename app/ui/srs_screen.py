"""UI-01 — the SRS screen: flashcard drill (Practice) + full mistake browser
(All Mistakes), unified in one window with a segmented control.

Android's ``SrsScreen.kt`` merges what the desktop used to split across a
missing flashcard drill and the standalone `error_tracker_window.py` (now
folded into this file's "All Mistakes" mode, §_build_browser_mode).
"""
from __future__ import annotations

import tkinter as tk
from datetime import datetime, timezone
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional

from app.db import queries

_STATE_ICON = {"new": "🆕", "learning": "📈", "mastered": "✅"}
_STATE_ORDER = {"learning": 0, "new": 1, "mastered": 2}

#: Android `SRS_DAILY_CAP` — the oldest-due 15 cards, so a backlog never
#: confronts the learner all at once (docs/parity/specs/UI-01.md §일일 상한).
SRS_DAILY_CAP = 15
#: A rule family earns its own focus chip only once at least this many cards
#: share it — otherwise the chip list would be one chip per card.
_MIN_FOCUS_GROUP_SIZE = 3


def _focus_category(item: dict) -> str:
    """Group pronunciation findings together; everything else by its
    normalized rule family (Android `srsFocusCategory`)."""
    from app.analysis import pronunciation_evidence_policy as pep
    category = item.get("category") or ""
    if pep.is_pronunciation(category):
        return "pronunciation"
    from app.analysis import l1_stats
    return l1_stats.normalize_category(category) or category or "other"


class SrsWindow:
    def __init__(self, parent: tk.Misc, on_practice_my_mistakes: Optional[Callable[[], None]] = None):
        from app.i18n import t
        from app.ui import theme
        self.top = tk.Toplevel(parent)
        self.top.title(t("srs.window_title", "My Mistakes"))
        from app.ui import dialogs
        dialogs.place_window(self.top, parent, 900, 620, min_size=(760, 520))
        self.top.configure(bg=theme.PALETTE["bg"])
        self._on_practice_my_mistakes = on_practice_my_mistakes
        self._mode = "practice"
        self._active_focus: Optional[str] = None
        self._card_index = 0
        self._flipped = False
        self._drill_host: Optional[tk.Widget] = None
        self._build_shell()
        self._render()

    # ── shell: header + segmented control + body ────────────────────────────

    def _build_shell(self) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        header = tk.Frame(self.top, bg=p["surface"])
        header.pack(fill=tk.X)
        row = tk.Frame(header, bg=p["surface"])
        row.pack(fill=tk.X, padx=12, pady=(10, 4))
        tk.Label(row, text=t("srs.title", "My Mistakes"), font=("Segoe UI", 13, "bold"),
                 bg=p["surface"], fg=p["text"]).pack(side=tk.LEFT)
        ttk.Button(row, text=t("srs.export_csv", "Export CSV"),
                   command=self._export_csv).pack(side=tk.RIGHT)

        seg = tk.Frame(header, bg=p["surface"])
        seg.pack(fill=tk.X, padx=12, pady=(0, 8))
        self._practice_btn = ttk.Button(seg, text=t("srs.mode_practice", "Practice"),
                                         command=lambda: self._set_mode("practice"))
        self._practice_btn.pack(side=tk.LEFT, padx=(0, 6))
        self._browse_btn = ttk.Button(seg, text=t("srs.mode_all_mistakes", "All Mistakes"),
                                       command=lambda: self._set_mode("browse"))
        self._browse_btn.pack(side=tk.LEFT)

        self._body = tk.Frame(self.top, bg=p["bg"])
        self._body.pack(fill=tk.BOTH, expand=True)

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self._card_index = 0
        self._flipped = False
        self._render()

    def _render(self) -> None:
        for child in self._body.winfo_children():
            child.destroy()
        self._practice_btn.state(["pressed"] if self._mode == "practice" else ["!pressed"])
        self._browse_btn.state(["pressed"] if self._mode == "browse" else ["!pressed"])
        if self._mode == "practice":
            self._build_practice_mode(self._body)
        else:
            self._build_browse_mode(self._body)

    # ── CSV export (INF-05's Anki-compatible CSV, brought forward for UI-01) ──

    def _export_csv(self) -> None:
        from app.i18n import t
        items = queries.get_all_error_items()
        if not items:
            messagebox.showinfo(t("srs.export_csv", "Export CSV"),
                                 t("srs.export_csv_empty", "No tracked mistakes to export yet."))
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV", "*.csv")],
            initialfile="my_mistakes.csv", parent=self.top,
        )
        if not path:
            return
        import csv
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["original", "corrected", "explanation", "category", "state"])
            for it in items:
                writer.writerow([
                    it.get("original", ""), it.get("corrected", ""),
                    it.get("explanation", ""), it.get("category", ""), it.get("state", ""),
                ])
        messagebox.showinfo(t("srs.export_csv", "Export CSV"),
                             t("srs.export_csv_done", "Saved {n} cards to {path}",
                               n=len(items), path=path))

    # ── Practice mode ────────────────────────────────────────────────────────

    def _due_queue(self) -> list[dict]:
        """Oldest-due first, capped at SRS_DAILY_CAP, filtered by focus if set."""
        items = queries.get_due_error_items(max_items=SRS_DAILY_CAP * 4)
        if self._active_focus:
            filtered = [i for i in items if _focus_category(i) == self._active_focus]
            # A focus that graduated below the group-size floor silently
            # falls back to the unfiltered deck (spec: "포커스가 무효해짐").
            if len(filtered) < 1:
                self._active_focus = None
            else:
                items = filtered
        return items[:SRS_DAILY_CAP]

    def _focus_groups(self, all_active: list[dict]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for it in all_active:
            key = _focus_category(it)
            counts[key] = counts.get(key, 0) + 1
        return {k: v for k, v in counts.items() if v >= _MIN_FOCUS_GROUP_SIZE}

    def _build_practice_mode(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE

        canvas = tk.Canvas(parent, bg=p["bg"], highlightthickness=0)
        vsb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=p["bg"])
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        # ① "Speak through my mistakes" CTA
        cta = tk.Frame(inner, bg=p["brand_tint"], highlightbackground=p["border"],
                        highlightthickness=1)
        cta.pack(fill=tk.X, padx=12, pady=(12, 8))
        tk.Label(cta, text=t("srs.speak_my_mistakes_title", "🎤 Speak through my mistakes"),
                 font=("Segoe UI", 11, "bold"), bg=p["brand_tint"], fg=p["text"]).pack(
            anchor="w", padx=10, pady=(8, 2))
        tk.Label(cta, text=t("srs.speak_my_mistakes_body",
                              "Build a session from your own past corrections."),
                 font=("Segoe UI", 9), bg=p["brand_tint"], fg=p["text_muted"]).pack(
            anchor="w", padx=10, pady=(0, 8))
        ttk.Button(cta, text=t("srs.speak_my_mistakes_btn", "Start"),
                   command=self._start_personalized_session).pack(anchor="w", padx=10, pady=(0, 8))

        # ② weekly pronunciation snapshot
        weekly = self._weekly_pronunciation_summary()
        if weekly:
            tk.Label(inner, text=weekly, font=("Segoe UI", 9), bg=p["bg"], fg=p["text_muted"],
                     wraplength=760, justify=tk.LEFT).pack(anchor="w", padx=14, pady=(0, 6))

        all_active = queries.get_all_active_error_items(max_items=1000)
        groups = self._focus_groups(all_active)
        if groups:
            chip_row = tk.Frame(inner, bg=p["bg"])
            chip_row.pack(fill=tk.X, padx=12, pady=(0, 8))
            self._render_focus_chip(chip_row, None, t("srs.focus_all", "All"), len(all_active))
            for name, count in sorted(groups.items()):
                self._render_focus_chip(chip_row, name, name.replace("_", " ").title(), count)

        queue = self._due_queue()
        if not queue:
            self._render_all_caught_up(inner)
            return

        self._card_index = min(self._card_index, len(queue) - 1)
        self._render_flashcard(inner, queue)

    def _render_focus_chip(self, parent: tk.Widget, focus: Optional[str], label: str, count: int) -> None:
        from app.ui import theme
        p = theme.PALETTE
        active = focus == self._active_focus
        btn = tk.Button(
            parent, text=f"{label} ({count})", font=("Segoe UI", 9, "bold" if active else "normal"),
            bg=(p["primary_bright"] if active else p["surface_alt"]),
            fg=(p["on_primary"] if active else p["text"]),
            relief=tk.FLAT, padx=10, pady=4, cursor="hand2",
            command=lambda f=focus: self._select_focus(f),
        )
        btn.pack(side=tk.LEFT, padx=(0, 6))

    def _select_focus(self, focus: Optional[str]) -> None:
        self._active_focus = focus
        self._card_index = 0
        self._flipped = False
        self._render()

    def _weekly_pronunciation_summary(self) -> str:
        from app.analysis import pronunciation_progress_tracker as ppt
        from datetime import timedelta
        from app.i18n import t
        since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        raw = queries.get_setting("pronunciation_practice_history", "[]")
        summary = ppt.summarize(raw, since)
        if summary.attempts == 0:
            return ""
        parts = [t(
            "srs.weekly_pronunciation", "This week's pronunciation: {passed}/{attempts} clear ({pct}%)",
            passed=summary.passed, attempts=summary.attempts, pct=summary.pass_rate_percent,
        )]
        if summary.focus_pattern:
            parts.append(t("srs.weekly_focus", "Next focus: {pattern}", pattern=summary.focus_pattern))
        return " · ".join(parts)

    def _render_all_caught_up(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"],
                         highlightthickness=1)
        card.pack(fill=tk.X, padx=12, pady=20)
        tk.Label(card, text="✅", font=("Segoe UI", 26), bg=p["surface"]).pack(pady=(16, 4))
        tk.Label(card, text=t("srs.all_caught_up", "All caught up 🎉"),
                 font=("Segoe UI", 13, "bold"), bg=p["surface"], fg=p["text"]).pack()
        tk.Label(card, text=t("srs.all_caught_up_hint",
                               "No cards are due right now. Come back tomorrow, or browse "
                               "everything you're tracking."),
                 font=("Segoe UI", 9), bg=p["surface"], fg=p["text_muted"],
                 wraplength=560, justify=tk.CENTER).pack(pady=(4, 16))
        ttk.Button(card, text=t("srs.mode_all_mistakes", "All Mistakes"),
                   command=lambda: self._set_mode("browse")).pack(pady=(0, 16))

    def _render_flashcard(self, parent: tk.Widget, queue: list[dict]) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        item = queue[self._card_index]

        progress = tk.Frame(parent, bg=p["bg"])
        progress.pack(fill=tk.X, padx=14, pady=(4, 2))
        tk.Label(progress, text=t("srs.card_progress", "CARD {n} OF {total}",
                                    n=self._card_index + 1, total=len(queue)),
                 font=("Segoe UI", 9, "bold"), bg=p["bg"], fg=p["text_muted"]).pack(side=tk.LEFT)
        streak = item.get("correct_streak") or 0
        if streak:
            tk.Label(progress, text=f"🔥 {streak}", font=("Segoe UI", 9), bg=p["bg"],
                     fg=p["accent_hover"]).pack(side=tk.RIGHT)
        pb = ttk.Progressbar(parent, mode="determinate", maximum=len(queue),
                              value=self._card_index + 1)
        pb.pack(fill=tk.X, padx=14, pady=(0, 8))

        card_bg = p["brand_tint"] if self._flipped else p["surface"]
        card = tk.Frame(parent, bg=card_bg, highlightbackground=p["border"],
                         highlightthickness=1, cursor="hand2")
        card.pack(fill=tk.X, padx=14, pady=(0, 8))
        card.bind("<Button-1>", lambda _e: self._flip_card())

        front = str(item.get("original") or item.get("corrected") or "")
        back = str(item.get("corrected") or "")
        if not self._flipped:
            label = tk.Label(card, text=front, font=("Segoe UI", 14), bg=card_bg,
                              fg=p["text"], wraplength=700, justify=tk.CENTER)
            label.pack(padx=20, pady=40)
            label.bind("<Button-1>", lambda _e: self._flip_card())
        else:
            tk.Label(card, text=front, font=("Segoe UI", 10), bg=card_bg,
                     fg=p["text_muted"], wraplength=700, justify=tk.CENTER).pack(
                padx=20, pady=(20, 4))
            tk.Label(card, text=back, font=("Segoe UI", 15, "bold"), bg=card_bg,
                     fg=p["success"], wraplength=700, justify=tk.CENTER).pack(padx=20, pady=(0, 8))
            explanation = item.get("explanation")
            if explanation:
                tk.Label(card, text=explanation, font=("Segoe UI", 9, "italic"), bg=card_bg,
                         fg=p["text_muted"], wraplength=700, justify=tk.CENTER).pack(
                    padx=20, pady=(0, 16))

        actions = tk.Frame(parent, bg=p["bg"])
        actions.pack(fill=tk.X, padx=14, pady=(0, 4))
        if not self._flipped:
            ttk.Button(actions, text=t("srs.reveal", "REVEAL"),
                       command=self._flip_card).pack(fill=tk.X)
        else:
            row = tk.Frame(actions, bg=p["bg"])
            row.pack(fill=tk.X)
            ttk.Button(row, text=t("srs.still_learning", "STILL LEARNING"),
                       command=lambda: self._submit_srs_answer(item, False)).pack(
                side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
            ttk.Button(row, text=t("srs.got_it", "GOT IT"),
                       command=lambda: self._submit_srs_answer(item, True)).pack(
                side=tk.LEFT, fill=tk.X, expand=True)

            self._drill_area = tk.Frame(parent, bg=p["bg"])
            self._drill_area.pack(fill=tk.X, padx=14, pady=(8, 12))
            self._render_speaking_stage(self._drill_area, item)

    def _flip_card(self) -> None:
        self._flipped = True
        self._render()

    def _submit_srs_answer(self, item: dict, passed: bool) -> None:
        key = item.get("key")
        if key:
            try:
                queries.update_error_item_review(key, passed)
            except Exception:
                pass
        self._flipped = False
        self._card_index = 0  # the queue itself changes after a review; restart at its head
        self._render()

    # ── the speaking stage: perception quiz (pronunciation) or transfer challenge ──

    def _render_speaking_stage(self, parent: tk.Widget, item: dict) -> None:
        """docs/parity/specs/UI-01.md §발화 단계 — completely different UI by
        card type. Both paths call `queries.update_error_item_review` through
        their own widget, not through the manual GOT IT/STILL LEARNING pair
        above (a spoken pass is separately-graded evidence)."""
        from app.analysis import pronunciation_evidence_policy as pep
        category = str(item.get("category") or "")
        if pep.is_pronunciation(category):
            from app.ui.pronunciation_drill_panel import PronunciationDrillPanel
            PronunciationDrillPanel(parent, item, on_result=lambda _p: self._render()).pack(
                fill=tk.X)
        else:
            from app.ui.redo_panel import TransferDrillPanel
            from app.analysis.score_domains import is_everyday_domain
            domain = "everyday" if is_everyday_domain(item.get("domain")) else "clinical"
            TransferDrillPanel(parent, item, domain=domain,
                                on_result=lambda _p: self._render()).pack(fill=tk.X)

    def _start_personalized_session(self) -> None:
        from app.i18n import t
        from app.analysis import review_builder
        targets = review_builder.prepare_targets()
        if len(targets) < review_builder.MIN_TARGETS:
            messagebox.showinfo(
                t("srs.speak_my_mistakes_btn", "Start"),
                t("srs.not_enough_data",
                  "Not enough data yet — {n}/{min} corrections collected. Finish a few more "
                  "practice sessions and I'll build a personalised drill.",
                  n=len(targets), min=review_builder.MIN_TARGETS))
            return
        if self._on_practice_my_mistakes is None:
            # Opened from a surface (e.g. History) with no route back to the
            # Encounter tab — tell the learner where to go instead of closing
            # a window that has nowhere to hand off to.
            messagebox.showinfo(
                t("srs.speak_my_mistakes_btn", "Start"),
                t("srs.open_from_encounter",
                  "Open the Patient Encounter tab and press \"🎯 My Mistakes\" "
                  "there to start this session."))
            return
        self.top.destroy()
        self._on_practice_my_mistakes()

    # ── All Mistakes mode (the former error_tracker_window.py) ─────────────

    def _build_browse_mode(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE

        header = tk.Frame(parent, bg="#f5f3ff")
        header.pack(fill=tk.X)
        summary_var = tk.StringVar(value="")
        tk.Label(header, textvariable=summary_var, bg="#f5f3ff", font=("Segoe UI", 11, "bold"),
                 foreground="#5b21b6", anchor="w").pack(fill=tk.X, padx=12, pady=(10, 2))
        hint_var = tk.StringVar(value="")
        tk.Label(header, textvariable=hint_var, bg="#f5f3ff", font=("Segoe UI", 9),
                 foreground="#6b7280", anchor="w", wraplength=820, justify=tk.LEFT).pack(
            fill=tk.X, padx=12, pady=(0, 4))

        legend_frame = tk.Frame(header, bg="#f5f3ff")
        legend_frame.pack(fill=tk.X, padx=12, pady=(0, 8))
        tk.Label(legend_frame, text=t("error_tracker.progress_dots_legend", "Progress dots: "),
                 bg="#f5f3ff", font=("Segoe UI", 8, "bold"), foreground="#6b7280").pack(side=tk.LEFT)
        for icon, desc in [
            ("●", t("error_tracker.progress_correct", "correct review")),
            ("○", t("error_tracker.progress_remaining", "remaining to mastery")),
            ("⚠", t("error_tracker.progress_stubborn", "stubborn — repeated lapses")),
            ("✅", t("error_tracker.progress_mastered", "mastered")),
        ]:
            tk.Label(legend_frame, text=f"{icon} = {desc}", bg="#f5f3ff", font=("Segoe UI", 8),
                     foreground="#6b7280").pack(side=tk.LEFT, padx=(0, 10))

        list_frame = tk.Frame(parent, bg=p["bg"])
        list_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 0))
        columns = ("state", "mistake", "category", "progress", "seen", "due")
        tree = ttk.Treeview(list_frame, columns=columns, show="headings", height=12)
        for col, label, width, anchor in [
            ("state", "State", 90, "center"), ("mistake", "was → aim", 360, "w"),
            ("category", "Category", 110, "center"), ("progress", "Progress", 90, "center"),
            ("seen", "Repeats", 70, "center"), ("due", "Next review", 110, "center"),
        ]:
            tree.heading(col, text=label, anchor=anchor)
            tree.column(col, width=width, anchor=anchor)
        vsb = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        tree.pack(fill=tk.BOTH, expand=True)
        tree.tag_configure("mastered", foreground="#15803d")
        tree.tag_configure("leech", foreground="#b91c1c")

        detail_frame = tk.Frame(parent, bg="#fffbeb", highlightthickness=1,
                                 highlightbackground="#fde68a")
        detail_frame.pack(fill=tk.X, padx=8, pady=(4, 8))
        tk.Label(detail_frame, text=t("error_tracker.detail_header", "Selected correction detail:"),
                 bg="#fffbeb", font=("Segoe UI", 8, "bold"), foreground="#92400e",
                 anchor="w").pack(fill=tk.X, padx=8, pady=(4, 0))
        detail_text = tk.Text(detail_frame, wrap=tk.WORD, height=3, font=("Segoe UI", 10),
                               bg="#fffbeb", relief=tk.FLAT, padx=8, pady=4, cursor="arrow")
        detail_text.pack(fill=tk.X)
        detail_text.config(state=tk.DISABLED)

        transfer_host: dict[str, tk.Widget] = {}

        def close_transfer():
            host = transfer_host.pop("w", None)
            if host is not None:
                try:
                    host.destroy()
                except tk.TclError:
                    pass

        detail_items = list(queries.get_all_error_items())
        detail_items.sort(key=lambda d: (_STATE_ORDER.get(d.get("state"), 9),
                                          -(d.get("seen_count") or 0)))
        due_now = 0
        for it in detail_items:
            leech = queries.is_leech(it)
            was = (it.get("original") or "").strip()
            aim = (it.get("corrected") or "").strip()
            mistake = f"{was}  →  {aim}" if was else aim
            due = self._due_str(it)
            if due == t("error_tracker.due_now", "due now"):
                due_now += 1
            icon = _STATE_ICON.get(it.get("state"), "")
            if leech:
                icon = "⚠ " + icon
            tags = []
            if it.get("state") == "mastered":
                tags.append("mastered")
            if leech:
                tags.append("leech")
            target = max(1, queries._MASTERY_STREAK)
            if it.get("state") == "mastered":
                dots = "●" * target
            else:
                streak = min(it.get("correct_streak") or 0, target)
                dots = "●" * streak + "○" * (target - streak)
            tree.insert("", tk.END, values=(icon, mistake, it.get("category") or "—", dots,
                                             it.get("seen_count") or 1, due), tags=tuple(tags))

        stats = queries.get_error_item_stats()
        if stats.get("total", 0) == 0:
            summary_var.set(t("error_tracker.no_mistakes", "No tracked mistakes yet."))
            hint_var.set(t("srs.no_mistakes_hint",
                            "Finish an Encounter and your tagged language errors will start "
                            "showing up here, then graduate as you master them."))
        else:
            leech_n = stats.get("leech", 0)
            summary_var.set(
                f"{stats.get('active', 0)} active · {stats.get('mastered', 0)} mastered · "
                f"{due_now} due now" + (f" · ⚠ {leech_n} stubborn" if leech_n else ""))
            hint_var.set(t("error_tracker.hint_text",
                            "● = correct reviews toward mastery. Run “Practice My Mistakes” to "
                            "clear what's due; ⚠ marks errors you keep slipping on — worth "
                            "extra focus."))

        transfer_btn = ttk.Button(
            parent, text=t("error_tracker.transfer_drill", "🔁 Speak it in a new situation"),
            state=tk.DISABLED)
        transfer_btn.pack(anchor="w", padx=8, pady=(0, 8))

        def on_select(_e=None):
            sel = tree.selection()
            if not sel:
                return
            idx = tree.index(sel[0])
            if idx < 0 or idx >= len(detail_items):
                return
            it = detail_items[idx]
            was = (it.get("original") or "").strip()
            aim = (it.get("corrected") or "").strip()
            explanation = (it.get("explanation") or "").strip()
            lines = [f"Was:  {was}"] if was else []
            if aim:
                lines.append(f"Aim:  {aim}")
            if explanation:
                lines.append(f"Why:  {explanation}")
            detail_text.config(state=tk.NORMAL)
            detail_text.delete("1.0", tk.END)
            detail_text.insert("1.0", "\n".join(lines))
            detail_text.config(state=tk.DISABLED)
            close_transfer()
            transfer_btn.config(state=tk.NORMAL if aim else tk.DISABLED,
                                 command=lambda: open_transfer(it))

        def open_transfer(item: dict):
            close_transfer()
            from app.analysis.score_domains import is_everyday_domain
            from app.ui.redo_panel import TransferDrillPanel
            domain = "everyday" if is_everyday_domain(item.get("domain")) else "clinical"
            host = tk.Frame(parent, bg="#eef2ff")
            host.pack(fill=tk.X, padx=8, pady=(0, 8))
            TransferDrillPanel(host, item, domain=domain,
                                on_result=lambda _p: (close_transfer(), self._render())).pack(
                fill=tk.X)
            transfer_host["w"] = host

        tree.bind("<<TreeviewSelect>>", on_select)

    def _due_str(self, item: dict) -> str:
        from app.i18n import t
        if item.get("state") == "mastered":
            return "—"
        raw = item.get("due_at") or ""
        try:
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            local = dt.astimezone()
            now = datetime.now().astimezone()
            days = (local.date() - now.date()).days
            if days <= 0:
                return t("error_tracker.due_now", "due now")
            if days == 1:
                return t("error_tracker.due_tomorrow", "tomorrow")
            return f"in {days}d"
        except Exception:
            return raw[:10]
