"""Error Tracker window — the visible end of the longitudinal error loop.

Shows every tracked mistake with its mastery state, streak progress and next
review date, so the flywheel (mistake → drill → mastery) is something the
student can actually see turning, not just a one-line count.
"""
import tkinter as tk
from tkinter import ttk
from datetime import datetime, timezone

from app.db import queries

_STATE_ICON = {"new": "🆕", "learning": "📈", "mastered": "✅"}
_STATE_ORDER = {"learning": 0, "new": 1, "mastered": 2}


class ErrorTrackerWindow:
    def __init__(self, parent: tk.Misc):
        self.top = tk.Toplevel(parent)
        from app.i18n import t
        from app.ui import dialogs, theme
        self.top.title(t("error_tracker.window_title", "Error Tracker — your mistake mastery"))
        dialogs.place_window(self.top, parent, 860, 560, min_size=(720, 480))
        self.top.configure(bg=theme.PALETTE["bg"])
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        header = tk.Frame(self.top, bg="#f5f3ff")
        header.pack(fill=tk.X)
        self._summary_var = tk.StringVar(value="")
        tk.Label(
            header, textvariable=self._summary_var, bg="#f5f3ff",
            font=("Segoe UI", 11, "bold"), foreground="#5b21b6", anchor="w",
        ).pack(fill=tk.X, padx=12, pady=(10, 2))
        self._hint_var = tk.StringVar(value="")
        tk.Label(
            header, textvariable=self._hint_var, bg="#f5f3ff",
            font=("Segoe UI", 9), foreground="#6b7280", anchor="w",
            wraplength=820, justify=tk.LEFT,
        ).pack(fill=tk.X, padx=12, pady=(0, 4))

        # SRS progress dots legend
        legend_frame = tk.Frame(header, bg="#f5f3ff")
        legend_frame.pack(fill=tk.X, padx=12, pady=(0, 8))
        from app.i18n import t
        tk.Label(legend_frame, text=t("error_tracker.progress_dots_legend", "Progress dots: "), bg="#f5f3ff",
                 font=("Segoe UI", 8, "bold"), foreground="#6b7280").pack(side=tk.LEFT)
        legend_items = [
            ("●", t("error_tracker.progress_correct", "correct review")),
            ("○", t("error_tracker.progress_remaining", "remaining to mastery")),
            ("⚠", t("error_tracker.progress_stubborn", "stubborn — repeated lapses")),
            ("✅", t("error_tracker.progress_mastered", "mastered"))
        ]
        for icon, desc in legend_items:
            tk.Label(legend_frame, text=f"{icon} = {desc}",
                     bg="#f5f3ff", font=("Segoe UI", 8), foreground="#6b7280").pack(
                side=tk.LEFT, padx=(0, 10))

        from app.ui import theme as _theme
        list_frame = tk.Frame(self.top, bg=_theme.PALETTE["bg"])
        list_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 0))

        columns = ("state", "mistake", "category", "progress", "seen", "due")
        self._tree = ttk.Treeview(list_frame, columns=columns, show="headings", height=12)
        for col, label, width, anchor in [
            ("state", "State", 90, "center"),
            ("mistake", "was → aim", 360, "w"),
            ("category", "Category", 110, "center"),
            ("progress", "Progress", 90, "center"),
            ("seen", "Repeats", 70, "center"),
            ("due", "Next review", 110, "center"),
        ]:
            self._tree.heading(col, text=label, anchor=anchor)
            self._tree.column(col, width=width, anchor=anchor)
        vsb = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self._tree.pack(fill=tk.BOTH, expand=True)
        self._tree.tag_configure("mastered", foreground="#15803d")
        self._tree.tag_configure("leech", foreground="#b91c1c")
        self._tree.bind("<<TreeviewSelect>>", self._on_select)

        # Detail panel — shows full correction text when a row is selected
        detail_frame = tk.Frame(self.top, bg="#fffbeb", highlightthickness=1,
                                highlightbackground="#fde68a")
        detail_frame.pack(fill=tk.X, padx=8, pady=(4, 0))
        from app.i18n import t
        tk.Label(detail_frame, text=t("error_tracker.detail_header", "Selected correction detail:"),
                 bg="#fffbeb", font=("Segoe UI", 8, "bold"), foreground="#92400e",
                 anchor="w").pack(fill=tk.X, padx=8, pady=(4, 0))
        self._detail_text = tk.Text(
            detail_frame, wrap=tk.WORD, height=3, font=("Segoe UI", 10),
            bg="#fffbeb", relief=tk.FLAT, padx=8, pady=4, cursor="arrow",
        )
        self._detail_text.pack(fill=tk.X)
        self._detail_text.config(state=tk.DISABLED)
        self._detail_items: list[dict] = []

        from app.ui import theme
        btn = tk.Frame(self.top, bg=theme.PALETTE["bg"])
        btn.pack(fill=tk.X, padx=8, pady=(4, 8))
        ttk.Button(btn, text=t("common.refresh", "Refresh"), command=self.refresh).pack(side=tk.RIGHT)
        ttk.Button(btn, text=t("common.close", "Close"), command=self.top.destroy).pack(side=tk.RIGHT, padx=6)

    def _progress_dots(self, item: dict) -> str:
        target = max(1, queries._MASTERY_STREAK)
        if item.get("state") == "mastered":
            return "●" * target
        streak = min(item.get("correct_streak") or 0, target)
        return "●" * streak + "○" * (target - streak)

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

    def _on_select(self, event=None) -> None:
        sel = self._tree.selection()
        if not sel:
            return
        idx = self._tree.index(sel[0])
        if idx < 0 or idx >= len(self._detail_items):
            return
        it = self._detail_items[idx]
        was = (it.get("original") or "").strip()
        aim = (it.get("corrected") or "").strip()
        explanation = (it.get("explanation") or "").strip()
        lines = []
        if was:
            lines.append(f"Was:  {was}")
        if aim:
            lines.append(f"Aim:  {aim}")
        if explanation:
            lines.append(f"Why:  {explanation}")
        self._detail_text.config(state=tk.NORMAL)
        self._detail_text.delete("1.0", tk.END)
        self._detail_text.insert("1.0", "\n".join(lines))
        self._detail_text.config(state=tk.DISABLED)

    def refresh(self) -> None:
        self._tree.delete(*self._tree.get_children())
        try:
            items = queries.get_all_error_items()
            stats = queries.get_error_item_stats()
        except Exception:
            items, stats = [], {}
        items.sort(key=lambda d: (_STATE_ORDER.get(d.get("state"), 9),
                                  -(d.get("seen_count") or 0)))
        self._detail_items = items
        due_now = 0
        for it in items:
            leech = queries.is_leech(it)
            was = (it.get("original") or "").strip()
            aim = (it.get("corrected") or "").strip()
            mistake = f'{was}  →  {aim}' if was else aim
            due = self._due_str(it)
            if due == "due now":
                due_now += 1
            icon = _STATE_ICON.get(it.get("state"), "")
            if leech:
                icon = "⚠ " + icon
            tags = []
            if it.get("state") == "mastered":
                tags.append("mastered")
            if leech:
                tags.append("leech")
            self._tree.insert("", tk.END, values=(
                icon,
                mistake,
                it.get("category") or "—",
                self._progress_dots(it),
                it.get("seen_count") or 1,
                due,
            ), tags=tuple(tags))

        active = stats.get("active", 0)
        mastered = stats.get("mastered", 0)
        leech_n = stats.get("leech", 0)
        from app.i18n import t
        if stats.get("total", 0) == 0:
            self._summary_var.set(t("error_tracker.no_mistakes", "No tracked mistakes yet."))
            self._hint_var.set(
                "Finish a Patient Encounter and your tagged language errors will "
                "start showing up here, then graduate as you master them."
            )
        else:
            self._summary_var.set(
                f"{active} active · {mastered} mastered · {due_now} due now"
                + (f" · ⚠ {leech_n} stubborn" if leech_n else "")
            )
            self._hint_var.set(
                t("error_tracker.hint_text", "● = correct reviews toward mastery. Run “Practice My Mistakes” to clear what's due; ⚠ marks errors you keep slipping on — worth extra focus.")
            )
