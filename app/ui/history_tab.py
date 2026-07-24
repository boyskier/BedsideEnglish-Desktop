import json
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime
from typing import Optional

from app.db import queries
from app.i18n import t
from app.ui import theme


class HistoryTab:
    def __init__(self, parent: ttk.Notebook, on_present=None):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        self._on_present = on_present
        self._selected_sessions: list[dict] = []
        self._all_sessions: list[dict] = []
        self._displayed_sessions: list[dict] = []
        self._in_trash_view = False
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        # Search / filter bar
        filter_frame = tk.Frame(self.frame, bg="#f9fafb", relief=tk.FLAT, bd=0,
                                highlightbackground="#e5e7eb", highlightthickness=1)
        filter_frame.pack(fill=tk.X, padx=6, pady=(4, 0))
        tk.Label(filter_frame, text=t("history.search_label", "Search:"), bg="#f9fafb",
                 font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=(8, 4), pady=4)
        self._search_var = tk.StringVar()
        self._search_var.trace_add("write", lambda *_: self._apply_filter())
        search_entry = tk.Entry(filter_frame, textvariable=self._search_var,
                                font=("Segoe UI", 10), width=28)
        search_entry.pack(side=tk.LEFT, pady=4)
        tk.Label(filter_frame, text=t("history.mode_label", "Mode:"), bg="#f9fafb",
                 font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=(12, 4))
        self._mode_var = tk.StringVar(value="All")
        mode_cb = ttk.Combobox(filter_frame, textvariable=self._mode_var,
                               values=["All", "Encounter", "Interview", "Custom", "Survival", "Lounge", "Teachback"],
                               state="readonly", width=12)
        mode_cb.pack(side=tk.LEFT, pady=4)
        mode_cb.bind("<<ComboboxSelected>>", lambda *_: self._apply_filter())
        ttk.Button(filter_frame, text=t("history.clear_btn", "Clear"), command=self._clear_filter).pack(
            side=tk.LEFT, padx=8, pady=4)

        # Session list
        list_frame = tk.Frame(self.frame, bg=theme.PALETTE["bg"])
        list_frame.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)
        self._list_frame = list_frame

        try:
            dpi = max(72, round(self.frame.winfo_fpixels("1i")))
            scale_factor = dpi / 96.0
        except Exception:
            scale_factor = 1.0

        columns = ("date", "mode", "case", "score", "duration")
        self._tree = ttk.Treeview(list_frame, columns=columns, show="headings", selectmode="extended", height=10)
        for col, label, width, anchor in [
            ("date", t("history.col_date", "Date"), int(150 * scale_factor), "center"),
            ("mode", t("history.col_mode", "Mode"), int(100 * scale_factor), "center"),
            ("case", t("history.col_case", "Case / Scenario"), int(240 * scale_factor), "w"),
            ("score", t("history.col_score", "Avg Score"), int(100 * scale_factor), "center"),
            ("duration", t("history.col_duration", "Duration"), int(100 * scale_factor), "center"),
        ]:
            self._tree.heading(col, text=label, anchor=anchor)
            self._tree.column(col, width=width, anchor=anchor)

        vsb = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self._tree.pack(fill=tk.BOTH, expand=True)
        self._tree.bind("<<TreeviewSelect>>", self._on_select)

        # Friendly empty state — shown over the (blank) list before any session.
        self._empty_label = tk.Label(
            list_frame,
            text=t("history.empty",
                   "No sessions yet.\n\nFinish a practice session and it will appear "
                   "here — with your scores, a progress chart, and export options."),
            font=("Segoe UI", 11), fg="#6b7280", bg="#ffffff", justify=tk.CENTER,
        )

        # Action buttons (normal view)
        self._btn_frame = tk.Frame(self.frame, bg="#f3f4f6", relief=tk.FLAT, bd=0,
                                   highlightbackground="#e5e7eb", highlightthickness=1)
        self._btn_frame.pack(fill=tk.X, padx=6, pady=2)
        ttk.Button(self._btn_frame, text=t("history.view_feedback_btn", "View Feedback"), command=self._view_feedback).pack(side=tk.LEFT, padx=6, pady=6)
        ttk.Button(self._btn_frame, text=t("history.present_case_btn", "📋 Present Case"), command=self._present_case).pack(side=tk.LEFT, padx=4, pady=6)
        ttk.Button(self._btn_frame, text=t("history.export_docx_btn", "Export Docx"), command=self._export_docx).pack(side=tk.LEFT, padx=4, pady=6)
        ttk.Button(self._btn_frame, text=t("history.export_anki_btn", "Export Anki"), command=self._export_anki).pack(side=tk.LEFT, padx=4, pady=6)
        ttk.Button(self._btn_frame, text=t("history.share_card_btn", "Copy Share Card"), command=self._copy_share_card).pack(side=tk.LEFT, padx=4, pady=6)
        ttk.Button(self._btn_frame, text=t("history.share_image_btn", "Save Card Image"), command=self._save_share_card_image).pack(side=tk.LEFT, padx=4, pady=6)
        ttk.Button(self._btn_frame, text=t("history.trash_btn", "🗑 Move to Trash"), command=self._soft_delete_session).pack(side=tk.LEFT, padx=4, pady=6)
        ttk.Button(self._btn_frame, text=t("history.error_tracker_btn", "🎯 Error Tracker"), command=self._open_error_tracker).pack(side=tk.LEFT, padx=4, pady=6)
        self._trash_toggle_btn = ttk.Button(self._btn_frame, text=t("history.view_trash_btn", "🗑 View Trash"), command=self._toggle_trash_view)
        self._trash_toggle_btn.pack(side=tk.LEFT, padx=4, pady=6)
        ttk.Button(self._btn_frame, text=t("history.refresh_btn", "Refresh"), command=self.refresh).pack(side=tk.RIGHT, padx=6, pady=6)

        # Action buttons (trash view) — hidden until user switches to Trash
        self._trash_btn_frame = tk.Frame(self.frame, bg="#fee2e2", relief=tk.FLAT, bd=0,
                                         highlightbackground="#fecaca", highlightthickness=1)
        ttk.Button(self._trash_btn_frame, text=t("history.restore_btn", "↩ Restore"), command=self._restore_session).pack(side=tk.LEFT, padx=6, pady=6)
        ttk.Button(self._trash_btn_frame, text=t("history.delete_forever_btn", "Delete Forever"), command=self._permanently_delete).pack(side=tk.LEFT, padx=4, pady=6)
        ttk.Button(self._trash_btn_frame, text=t("history.back_btn", "← Back to Sessions"), command=self._toggle_trash_view).pack(side=tk.LEFT, padx=4, pady=6)
        self._trash_info_label = tk.Label(self._trash_btn_frame,
                                          text=t("history.trash_info", "Sessions in Trash are permanently removed after 7 days."),
                                          font=("Segoe UI", 8), bg="#fee2e2", fg="#7f1d1d")
        self._trash_info_label.pack(side=tk.LEFT, padx=8)

        # Error tracker mastery stats
        self._mastery_var = tk.StringVar(value="")
        mastery_label = tk.Label(
            self.frame, textvariable=self._mastery_var,
            font=("Segoe UI", 9), foreground="#6d28d9", anchor="w",
        )
        mastery_label.pack(padx=8, pady=(2, 0), anchor="w")

        # Comparison bar
        self._compare_var = tk.StringVar(value="")
        compare_label = tk.Label(self.frame, textvariable=self._compare_var,
                                  font=("Segoe UI", 9, "italic"), foreground="#4b5563",
                                  wraplength=800, justify=tk.LEFT)
        compare_label.pack(padx=8, pady=2, anchor="w")

        # Score trend chart
        chart_frame = tk.Frame(self.frame, bg=theme.PALETTE["surface"], relief=tk.FLAT, bd=0,
                               highlightbackground="#e5e7eb", highlightthickness=1)
        self._chart_frame = chart_frame
        self._chart_built = False
        self._chart_available = False

    def activate(self) -> None:
        """Materialize the expensive chart only when History is actually seen."""
        if not self._all_sessions:
            self._chart_frame.pack_forget()
            return
        if not self._chart_frame.winfo_manager():
            self._chart_frame.pack(fill=tk.X, padx=6, pady=4)
        if not self._chart_built:
            self._build_chart(self._chart_frame)
        self._update_chart()

    def _build_chart(self, container: tk.Frame) -> None:
        self._chart_built = True
        try:
            import matplotlib
            matplotlib.use("TkAgg")
            from matplotlib.figure import Figure
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

            try:
                dpi = max(72, round(self.frame.winfo_fpixels("1i")))
            except Exception:
                dpi = 96
            self._fig = Figure(figsize=(8, 2.4), dpi=dpi, facecolor="#ffffff")
            self._ax = self._fig.add_subplot(111)
            self._ax.set_title(t("history.score_trend_title", "Score Trend (last 10 sessions)"), fontsize=9)
            self._ax.set_ylim(0, 10)
            self._ax.tick_params(labelsize=8)
            self._fig.tight_layout(pad=1.0)

            self._canvas = FigureCanvasTkAgg(self._fig, master=container)
            self._canvas.get_tk_widget().pack(fill=tk.X, padx=4, pady=4)
            self._chart_available = True
        except Exception:
            self._chart_available = False
            tk.Label(container, text=t("history.matplotlib_unavailable", "matplotlib unavailable — install to see score trend chart."),
                     font=("Segoe UI", 9), foreground="#9ca3af").pack(pady=8)

    def _toggle_trash_view(self) -> None:
        self._in_trash_view = not self._in_trash_view
        if self._in_trash_view:
            self._btn_frame.pack_forget()
            self._trash_btn_frame.pack(fill=tk.X, padx=6, pady=2)
            self._trash_toggle_btn.config(text=t("history.back_btn", "← Back to Sessions"))
        else:
            self._trash_btn_frame.pack_forget()
            self._btn_frame.pack(fill=tk.X, padx=6, pady=2)
            self._trash_toggle_btn.config(text=t("history.view_trash_btn", "🗑 View Trash"))
        self.refresh()

    def _apply_filter(self) -> None:
        query = self._search_var.get().lower().strip()
        mode_filter = self._mode_var.get()
        filtered = []
        source = self._all_sessions
        if mode_filter != "All" and not self._in_trash_view:
            source = queries.list_sessions_by_mode(mode_filter, limit=200)
        for s in source:
            if mode_filter != "All" and s.get("mode", "").lower() != mode_filter.lower():
                continue
            if query and query not in (s.get("case_name") or "").lower():
                continue
            filtered.append(s)
        self._populate_tree(filtered)

    def _clear_filter(self) -> None:
        self._search_var.set("")
        self._mode_var.set("All")
        self._populate_tree(self._all_sessions)

    def refresh(self) -> None:
        if self._in_trash_view:
            self._all_sessions = queries.list_trash_sessions(200)
            queries.purge_old_trash(days=7)
        else:
            self._all_sessions = queries.list_sessions(200)
        self._apply_filter()

    def _populate_tree(self, sessions: list) -> None:
        self._displayed_sessions = list(sessions)
        self._tree.delete(*self._tree.get_children())
        for s in sessions:
            avg = self._avg_score(s)
            score_str = f"{avg:.1f}" if avg is not None else "—"
            dur = s.get("duration_seconds") or 0
            dur_str = f"{dur // 60}m {dur % 60}s"
            try:
                from datetime import timezone
                dt = datetime.fromisoformat(s["created_at"])
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                date_str = dt.astimezone().strftime("%Y-%m-%d %H:%M")
            except Exception:
                date_str = s.get("created_at", "")[:16]
            self._tree.insert("", tk.END, iid=str(s["id"]), values=(
                date_str,
                s.get("mode", "").capitalize(),
                s.get("case_name", ""),
                score_str,
                dur_str,
            ))
        # Empty state: overlay the friendly note when there are genuinely no
        # sessions (not merely a filter that matched nothing), and only outside
        # the Trash view.
        if not self._all_sessions and not self._in_trash_view:
            self._empty_label.place(relx=0.5, rely=0.45, anchor="center")
        else:
            self._empty_label.place_forget()

        # Chart and mastery stats always reflect all sessions, not just the filtered view
        self._update_chart()
        self._update_mastery_stats()

    def _update_mastery_stats(self) -> None:
        try:
            stats = queries.get_error_item_stats()
            active = stats.get("active", 0)
            mastered = stats.get("mastered", 0)
            total = stats.get("total", 0)
            if total == 0:
                self._mastery_var.set("")
            else:
                due_items = queries.get_due_error_items(max_items=99)
                due = len(due_items)
                due_str = f" · {due} due for review" if due else ""
                leech = stats.get("leech", 0)
                leech_str = f" · ⚠ {leech} stubborn" if leech else ""
                self._mastery_var.set(
                    f"Error tracker: {active} active · {mastered} mastered{due_str}{leech_str}"
                )
        except Exception:
            self._mastery_var.set("")

    def _open_error_tracker(self) -> None:
        from app.ui.error_tracker_window import ErrorTrackerWindow
        ErrorTrackerWindow(self.frame)

    def _avg_score(self, s: dict) -> Optional[float]:
        from app.analysis.score_domains import is_everyday_session, normalize_survival_scores
        if is_everyday_session(s):
            try:
                analysis = json.loads(s.get("raw_claude_response") or "{}")
            except (TypeError, ValueError):
                analysis = {}
            scores = normalize_survival_scores(analysis.get("overall_scores") or {})
            values = [float(value) for value in scores.values() if value is not None]
            return sum(values) / len(values) if values else None
        scores = [s.get(k) for k in ("grammar_score", "medical_accuracy_score",
                                      "clinical_reasoning_score",
                                      "professionalism_score", "fluency_score")]
        valid = [v for v in scores if v is not None]
        return sum(valid) / len(valid) if valid else None

    def _on_select(self, event=None) -> None:
        selected_ids = self._tree.selection()
        self._selected_sessions = [
            s for s in self._displayed_sessions if str(s["id"]) in selected_ids
        ]
        if len(self._selected_sessions) == 1:
            self._show_comparison(self._selected_sessions[0])
        else:
            self._compare_var.set("")

    def _show_comparison(self, session: dict) -> None:
        case_id = session.get("case_id")
        if not case_id:
            self._compare_var.set("")
            return
        prior = queries.get_sessions_for_case(case_id)
        # Compare against the most recent attempt that came BEFORE this one
        # (the list is ordered most-recent-first).
        current_ts = session.get("created_at", "")
        prior = [
            p for p in prior
            if p["id"] != session["id"]
            and self._avg_score(p) is not None
            and p.get("created_at", "") < current_ts
        ]
        if not prior:
            self._compare_var.set("No prior sessions for this case.")
            return
        last = prior[0]
        parts = []
        from app.analysis.score_domains import is_everyday_session, normalize_survival_scores
        if is_everyday_session(session):
            try:
                current_analysis = json.loads(session.get("raw_claude_response") or "{}")
                prior_analysis = json.loads(last.get("raw_claude_response") or "{}")
            except (TypeError, ValueError):
                current_analysis = prior_analysis = {}
            current_scores = normalize_survival_scores(
                current_analysis.get("overall_scores") or {}
            )
            prior_scores = normalize_survival_scores(
                prior_analysis.get("overall_scores") or {}
            )
            labels = {
                "naturalness": "Naturalness",
                "interaction": "Interaction",
                "comprehension_repair": "Comprehension/Repair",
                "fluency": "Fluency",
            }
            for metric, label in labels.items():
                curr = current_scores.get(metric)
                prev = prior_scores.get(metric)
                if curr is not None and prev is not None:
                    diff = float(curr) - float(prev)
                    arrow = "▲" if diff > 0 else ("▼" if diff < 0 else "—")
                    parts.append(f"{label} {arrow}{abs(diff):.1f}")
            if parts:
                self._compare_var.set("vs. your last attempt: " + " | ".join(parts))
            return
        for metric, col in [
            ("Grammar", "grammar_score"),
            ("Accuracy", "medical_accuracy_score"),
            ("Reasoning", "clinical_reasoning_score"),
            ("Professionalism", "professionalism_score"),
            ("Fluency", "fluency_score"),
        ]:
            curr = session.get(col)
            prev = last.get(col)
            if curr is not None and prev is not None:
                diff = curr - prev
                arrow = "▲" if diff > 0 else ("▼" if diff < 0 else "—")
                parts.append(f"{metric} {arrow}{abs(diff):.1f}")
        if parts:
            self._compare_var.set("vs. your last attempt: " + " | ".join(parts))

    def _update_chart(self) -> None:
        if not self._chart_available:
            return
        from app.analysis.score_domains import clinical_sessions
        chart_rows = (
            self._all_sessions
            if self._in_trash_view else queries.list_clinical_sessions(limit=10)
        )
        sessions = list(reversed(clinical_sessions(chart_rows)[:10]))
        dates = []
        grammar, accuracy, reasoning, professionalism, fluency = [], [], [], [], []
        for s in sessions:
            try:
                from datetime import timezone
                dt = datetime.fromisoformat(s["created_at"])
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                dates.append(dt.astimezone().strftime("%m/%d"))
            except Exception:
                dates.append("")
            grammar.append(s.get("grammar_score"))
            accuracy.append(s.get("medical_accuracy_score"))
            reasoning.append(s.get("clinical_reasoning_score"))
            professionalism.append(s.get("professionalism_score"))
            fluency.append(s.get("fluency_score"))

        from app.ui import theme
        p = theme.PALETTE
        self._ax.clear()
        self._ax.set_facecolor(p["surface"])
        for side in ("top", "right"):
            self._ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            self._ax.spines[side].set_color(p["border"])
        self._ax.set_title(
            t("history.clinical_score_trend_title", "Clinical Score Trend (last 10 clinical sessions)"),
            fontsize=9, loc="left", color=p["text"], fontweight="bold", pad=8,
        )
        self._ax.set_ylim(0, 10)
        self._ax.tick_params(labelsize=8, colors=p["text_muted"], length=0)
        self._ax.grid(True, axis="y", color="#eef0f3", linewidth=0.9)
        self._ax.set_axisbelow(True)
        xs = range(len(dates))
        plotted_any = False
        for label, vals, color in [
            ("Grammar", grammar, "#3b82f6"),
            ("Accuracy", accuracy, "#10b981"),
            ("Reasoning", reasoning, "#f59e0b"),
            ("Professionalism", professionalism, "#8b5cf6"),
            ("Fluency", fluency, "#ef4444"),
        ]:
            y = [v for v in vals if v is not None]
            x = [i for i, v in enumerate(vals) if v is not None]
            if x:
                self._ax.plot(x, y, marker="o", label=label, color=color,
                              linewidth=2, markersize=4.5)
                plotted_any = True
        if dates:
            self._ax.set_xticks(list(xs))
            self._ax.set_xticklabels(dates, fontsize=7)
        if plotted_any:
            self._ax.legend(loc="upper left", fontsize=7, ncol=5, frameon=False,
                            labelcolor=p["text_muted"], handlelength=1.4)
        self._fig.tight_layout(pad=1.0)
        self._canvas.draw()

    def get_selected_sessions(self) -> list[dict]:
        return self._selected_sessions

    # ── Actions ───────────────────────────────────────────────────────────────

    def _present_case(self) -> None:
        """Deferred encounter→presentation chaining: present a past encounter's
        patient to an AI attending, whenever the student feels ready."""
        if not self._selected_sessions:
            messagebox.showinfo(t("history.present_title", "Present Case"), t("history.present_select", "Select a past patient encounter first."))
            return
        session = self._selected_sessions[0]
        from app.analysis.presentation_builder import is_presentable
        if not is_presentable(session):
            messagebox.showinfo(
                "Present Case",
                "This session can't be presented.\n\n"
                "Pick a finished Patient Encounter session (skill drills, reviews, "
                "and sessions without a transcript don't have a patient to present).",
            )
            return
        if self._on_present is None:
            messagebox.showinfo(t("history.present_title", "Present Case"), t("history.present_unavailable", "Presentation launcher unavailable."))
            return
        self._on_present(session)

    def _view_feedback(self) -> None:
        if not self._selected_sessions:
            messagebox.showinfo(t("history.view_feedback_title", "View Feedback"), t("common.select_session_first", "Select a session first."))
            return
        session = self._selected_sessions[0]
        analysis = {}
        if session.get("raw_claude_response"):
            try:
                analysis = json.loads(session["raw_claude_response"])
            except Exception:
                pass
        if not analysis:
            messagebox.showinfo(t("history.view_feedback_title", "View Feedback"), t("history.no_analysis", "No analysis data for this session."))
            return
        from app.ui.feedback_window import FeedbackWindow
        FeedbackWindow(self.frame, session=session, analysis=analysis)

    def _export_docx(self) -> None:
        if not self._selected_sessions:
            messagebox.showinfo(t("export.docx_title", "Export Docx"), t("common.select_session_first", "Select a session first."))
            return
        session = self._selected_sessions[0]
        from tkinter import filedialog
        from app.export.docx_exporter import generate_report, suggest_filename
        path = filedialog.asksaveasfilename(
            defaultextension=".docx",
            filetypes=[("Word Document", "*.docx")],
            initialfile=suggest_filename(session),
        )
        if path:
            generate_report(session, path)
            messagebox.showinfo(t("export.docx_title", "Export Docx"), t("common.saved_to", "Saved: {path}", path=path))

    def _export_anki(self) -> None:
        if not self._selected_sessions:
            messagebox.showinfo(t("export.anki_title", "Export Anki"), t("export.anki_select", "Select one or more sessions first."))
            return
        from tkinter import filedialog
        from app.export.anki_exporter import export_sessions_to_apkg
        path = filedialog.asksaveasfilename(
            defaultextension=".apkg",
            filetypes=[("Anki Package", "*.apkg")],
        )
        if path:
            saved = export_sessions_to_apkg(self._selected_sessions, path)
            if saved:
                messagebox.showinfo(t("export.anki_title", "Export Anki"), t("common.saved_to", "Saved: {path}", path=saved))
            else:
                messagebox.showinfo(t("export.anki_title", "Export Anki"), t("export.anki_none", "No Anki cards found in the selected session(s) — nothing exported."))

    def _copy_share_card(self) -> None:
        if not self._selected_sessions:
            messagebox.showinfo(t("share.card_title", "Share Card"), t("common.select_session_first", "Select a session first."))
            return
        from app.export.share_report import build_share_card
        text = build_share_card(self._selected_sessions[0])
        try:
            self.frame.clipboard_clear()
            self.frame.clipboard_append(text)
            messagebox.showinfo(t("share.card_title", "Share Card"), t("share.copied", "Copied a de-identified progress card to the clipboard."))
        except Exception as exc:
            messagebox.showwarning(t("share.card_title", "Share Card"), t("share.copy_failed", "Could not copy to clipboard: {error}", error=exc))

    def _save_share_card_image(self) -> None:
        """Save the selected session's de-identified card as a shareable PNG —
        an image is what actually travels in messengers, unlike copied text."""
        if not self._selected_sessions:
            messagebox.showinfo(t("share.card_title", "Share Card"), t("common.select_session_first", "Select a session first."))
            return
        from tkinter import filedialog
        from datetime import date
        path = filedialog.asksaveasfilename(
            defaultextension=".png",
            filetypes=[("PNG image", "*.png")],
            initialfile=f"medvoice-session-{date.today().isoformat()}.png",
            title=t("share.image_dialog_title", "Save share card image"),
        )
        if not path:
            return
        try:
            from app.export.share_card_image import render_session_card
            render_session_card(self._selected_sessions[0], path)
            messagebox.showinfo(
                t("share.image_saved_title", "Saved"),
                t("share.image_saved_body", "Share card image saved to {path}", path=path),
            )
        except Exception as exc:
            messagebox.showwarning(t("share.card_title", "Share Card"), t("share.image_failed", "Could not save the card image: {error}", error=exc))

    def _soft_delete_session(self) -> None:
        if not self._selected_sessions:
            messagebox.showinfo(t("history.trash_title", "Move to Trash"), t("common.select_session_first", "Select a session first."))
            return
        count = len(self._selected_sessions)
        if not messagebox.askyesno(
            t("history.trash_title", "Move to Trash"),
            t("history.trash_confirm", "Move {count} session(s) to Trash?\n\nThey will be recoverable for 7 days.", count=count),
        ):
            return
        for s in self._selected_sessions:
            queries.soft_delete_session(s["id"])
        self._selected_sessions = []
        self.refresh()

    def _restore_session(self) -> None:
        if not self._selected_sessions:
            messagebox.showinfo(t("history.restore_title", "Restore"), t("history.restore_select", "Select a session to restore."))
            return
        for s in self._selected_sessions:
            queries.restore_session(s["id"])
        self._selected_sessions = []
        self.refresh()

    def _permanently_delete(self) -> None:
        if not self._selected_sessions:
            messagebox.showinfo(t("history.delete_title", "Delete Forever"), t("common.select_session_first", "Select a session first."))
            return
        count = len(self._selected_sessions)
        if not messagebox.askyesno(
            t("history.delete_title", "Delete Forever"),
            t("history.delete_confirm", "Permanently delete {count} session(s)?\n\nThis cannot be undone.", count=count),
            icon="warning",
        ):
            return
        for s in self._selected_sessions:
            queries.delete_session(s["id"])
        self._selected_sessions = []
        self.refresh()
