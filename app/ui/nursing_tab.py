"""Nursing track tab (Beta) — OET Nursing role-plays, ward English, job interviews.

Port of the Nursing parts of Android ``ui/screens/PracticeScreen.kt`` (tile,
picker with goal / task chips, progress line, help dialog, case cards with a
content-report button, the pre-session brief) and ``MainActivity.kt`` (session
labels, the station length beside the clock, the brief reopenable mid-session).
All the copy and filtering logic lives in :mod:`app.analysis.nursing_track` and
:mod:`app.analysis.nursing_scorecard`; this module only lays it out.

Desktop layout, not a phone column: the tab is one of two full-size views.

* **Picker** — header (title, subtitle, progress, help), the goal and task chip
  rows, then every matching scenario as a full-width row. Clicking a row opens
  the brief sheet (shared with Team Communication); Start begins the session.
* **Session** — a slim header naming the scenario, then the shared
  ``SessionBase`` transcript and controls. "← Scenarios" returns to the picker
  once the conversation has ended.

Three things the logic layer requires of this class:

* ``self.mode = "nursing"`` — ``session_base`` stamps the case's
  ``session_mode`` with ``self.mode`` after building the live prompt, so a
  nursing case run under any other mode would lose its scoring note, its output
  contract and its feedback card.
* The session is *not* time-limited by ``station_minutes``. Android shows the
  station length next to the clock so the learner can pace an OET role-play,
  and never ends or interrupts the conversation.
* Progress is rebuilt from stored sessions off the Tk thread.
"""
from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from tkinter import ttk
from typing import Optional

from app.analysis import nursing_scorecard, nursing_track
from app.analysis.prompt_builder import build_patient_prompt
from app.db import queries
from app.i18n import t
from app.ui import dialogs, theme
from app.ui.chip_widgets import ChipFlow
from app.ui.nursing_i18n import tr
from app.ui.session_base import SessionBase
from app.ui.team_communication_brief import show_team_communication_brief
from app.ui.widgets import ScrollableFrame

#: How many stored nursing sessions progress is computed from. A nurse's
#: history is small; this only bounds a pathological database.
_PROGRESS_SESSION_LIMIT = 2000

_ALL = "__all__"  # chip key for "All goals" / "All nursing tasks"


def tab_label() -> str:
    """Sidebar label: the tile name plus its Beta marker (Android ``BETA_PRACTICE_MODES``)."""
    label = t("tab.nursing", nursing_track.TILE_LABEL)
    if nursing_track.BETA:
        label += " · " + tr(nursing_track.BETA_LABEL)
    return label


def voice_backend_can_run_nursing(dev_mode: bool = False) -> bool:
    """Android's ``canStart = voiceBackend != "demo"``.

    The keyless demo backend only knows its three scripted patients, so it
    cannot voice a nursing counterpart. ``--dev`` always runs the mock client
    whatever the saved backend is, so it is never blocked.
    """
    if dev_mode:
        return True
    return queries.get_setting("voice_backend", "gemini") != "demo"


def station_clock_text(elapsed_seconds: int, station_seconds: int, wrap_up: str) -> tuple[str, bool]:
    """``("⏱ 03:12 / 05:00", over)`` — the clock with the station length beside it.

    Mirrors ``MainActivity``'s session header for nursing: the length is shown
    as ``/ MM:00`` and, once reached, the wrap-up nudge is appended. Nothing
    ends the session.
    """
    elapsed = max(0, int(elapsed_seconds))
    text = f"⏱ {elapsed // 60:02d}:{elapsed % 60:02d}"
    if station_seconds <= 0:
        return text, False
    text += f" / {station_seconds // 60:02d}:00"
    over = elapsed >= station_seconds
    if over:
        text += " · " + wrap_up
    return text, over


def _difficulty_label(difficulty: str) -> str:
    # Same labels (and locale keys) as the Patient Encounter difficulty filter.
    return {
        "beginner": t("enc.difficulty_beginner", "Beginner"),
        "intermediate": t("enc.difficulty_intermediate", "Intermediate"),
        "advanced": t("enc.difficulty_advanced", "Advanced"),
    }.get(difficulty, difficulty.capitalize())


class NursingTab(SessionBase):
    def __init__(self, parent: ttk.Notebook, dev_mode: bool = False):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        super().__init__(self.frame, dev_mode=dev_mode)
        self.mode = nursing_track.SESSION_MODE
        self._cards: list[nursing_track.Card] = nursing_track.load_cards()
        self._selected_pathway: Optional[str] = None
        self._selected_task: Optional[str] = None
        self._progress: dict[str, nursing_scorecard.CaseProgress] = {}
        self._recent_oet: Optional[int] = None
        self._active_card: Optional[nursing_track.Card] = None
        self._brief_window: Optional[tk.Toplevel] = None
        self._help_window: Optional[tk.Toplevel] = None
        self._progress_generation = 0
        self._build_ui()
        self._render_picker()
        try:
            parent.bind("<<NotebookTabChanged>>", self._on_tab_changed, add="+")
        except tk.TclError:
            pass
        self.frame.after(200, self.refresh_progress)

    # ── build ────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        p = theme.PALETTE

        # Picker view ---------------------------------------------------------
        self._picker_frame = tk.Frame(self.frame, bg=p["bg"])
        header = tk.Frame(self._picker_frame, bg=p["bg"])
        header.pack(fill=tk.X, padx=20, pady=(16, 6))
        self._help_btn = ttk.Button(
            header, text=t("nursing.help_btn", "?  About this track"),
            command=self._show_help)
        self._help_btn.pack(side=tk.RIGHT, anchor="n")
        title_col = tk.Frame(header, bg=p["bg"])
        title_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        title_row = tk.Frame(title_col, bg=p["bg"])
        title_row.pack(fill=tk.X)
        tk.Label(title_row, text=tr(nursing_track.PICKER_TITLE),
                 font=theme.font_headline_medium(), bg=p["bg"], fg=p["text"],
                 anchor="w").pack(side=tk.LEFT)
        if nursing_track.BETA:
            tk.Label(title_row, text=tr(nursing_track.BETA_LABEL).upper(),
                     font=theme.font(8, "bold"), bg=p["brand_tint"], fg=p["primary"],
                     padx=6, pady=1).pack(side=tk.LEFT, padx=(10, 0))
        tk.Label(title_col, text=tr(nursing_track.PICKER_SUBTITLE), font=theme.font(10),
                 bg=p["bg"], fg=p["text_muted"], anchor="w", justify=tk.LEFT).pack(
            fill=tk.X, pady=(2, 0))
        self._progress_label = tk.Label(
            title_col, text="", font=theme.font(10, "bold"), bg=p["bg"],
            fg=p["primary"], anchor="w")
        # Packed only once there is progress to report (Android: ``done > 0``).

        self._goal_chips = ChipFlow(self._picker_frame, bg=p["bg"])
        self._task_chips = ChipFlow(self._picker_frame, bg=p["bg"])

        self._list_wrap = ScrollableFrame(self._picker_frame, bg=p["bg"])
        self._list_wrap.pack(fill=tk.BOTH, expand=True, padx=(20, 8), pady=(6, 10))
        self._list = self._list_wrap.scrollable_frame

        # Session view --------------------------------------------------------
        self._session_frame = tk.Frame(self.frame, bg=p["bg"])
        bar = tk.Frame(self._session_frame, bg=p["surface"], highlightthickness=1,
                       highlightbackground=p["border"])
        bar.pack(fill=tk.X, padx=6, pady=(4, 0))
        self._back_btn = ttk.Button(
            bar, text=t("nursing.back_to_scenarios", "←  Scenarios"),
            command=self.show_picker)
        self._back_btn.pack(side=tk.LEFT, padx=8, pady=6)
        text_col = tk.Frame(bar, bg=p["surface"])
        text_col.pack(side=tk.LEFT, fill=tk.X, expand=True, pady=6)
        self._session_title = tk.Label(text_col, text="", font=theme.font_title_medium(),
                                       bg=p["surface"], fg=p["text"], anchor="w")
        self._session_title.pack(fill=tk.X)
        self._session_context = tk.Label(text_col, text="", font=theme.font(9),
                                         bg=p["surface"], fg=p["text_muted"], anchor="w")
        self._session_context.pack(fill=tk.X)

        session_container = tk.Frame(self._session_frame)
        session_container.pack(fill=tk.BOTH, expand=True)
        self._build_session_ui(session_container)
        # One finish label for every nursing task family (SESSION_LABELS[3]).
        self._stop_btn.config(text="■ " + tr(nursing_track.SESSION_LABELS[3]))

        self._picker_frame.pack(fill=tk.BOTH, expand=True)

    # ── view switching ───────────────────────────────────────────────────────

    def showing_session(self) -> bool:
        return bool(self._session_frame.winfo_manager())

    def show_picker(self) -> None:
        """Back to the scenario list. Ignored while a conversation is live —
        leaving the screen must not silently strand a running session."""
        if getattr(self, "_running", False):
            return
        self._session_frame.pack_forget()
        if not self._picker_frame.winfo_manager():
            self._picker_frame.pack(fill=tk.BOTH, expand=True)
        self.refresh_progress()

    def _show_session(self) -> None:
        card = self._active_card
        self._session_title.config(text=card.title if card else "")
        self._session_context.config(
            text=nursing_track.card_context_label(card, _difficulty_label) if card else "")
        self._picker_frame.pack_forget()
        if not self._session_frame.winfo_manager():
            self._session_frame.pack(fill=tk.BOTH, expand=True)

    def _on_session_running_changed(self, running: bool) -> None:
        try:
            self._back_btn.config(state=tk.DISABLED if running else tk.NORMAL)
        except (AttributeError, tk.TclError):
            pass

    def _on_tab_changed(self, event) -> None:
        try:
            if event.widget.select() == str(self.frame) and not self.showing_session():
                self.refresh_progress()
        except Exception:
            pass

    # ── picker ───────────────────────────────────────────────────────────────

    def visible_cards(self) -> list[nursing_track.Card]:
        return nursing_track.filter_cards(
            self._cards, pathway=self._selected_pathway, task_family=self._selected_task)

    def select_pathway(self, pathway: Optional[str]) -> None:
        """Goal chip. Changing goal clears the task chip: a family chosen under
        one goal may have no cases under the next, leaving an empty list."""
        self._selected_pathway = pathway
        self._selected_task = None
        self._render_picker()

    def select_task(self, task_family: Optional[str]) -> None:
        self._selected_task = task_family
        self._render_picker()

    def _render_picker(self) -> None:
        self._render_chips()
        self._render_progress_line()
        self._render_rows()

    def _render_chips(self) -> None:
        pathways = nursing_track.ordered_pathways(self._cards)
        if len(pathways) > 1:
            chips = [(_ALL, tr(nursing_track.ALL_GOALS_LABEL), self._selected_pathway is None)]
            chips += [(pathway, tr(nursing_track.pathway_label(pathway)),
                       self._selected_pathway == pathway) for pathway in pathways]
            self._goal_chips.set_chips(
                chips, lambda key: self.select_pathway(None if key == _ALL else key))
            if not self._goal_chips.winfo_manager():
                self._goal_chips.pack(fill=tk.X, padx=20, pady=(6, 0), before=self._list_wrap)
        elif self._goal_chips.winfo_manager():
            self._goal_chips.pack_forget()

        tasks = nursing_track.task_families_for(self._cards, self._selected_pathway)
        if len(tasks) > 1:
            chips = [(_ALL, tr(nursing_track.ALL_TASKS_LABEL), self._selected_task is None)]
            chips += [(task, tr(task), self._selected_task == task) for task in tasks]
            self._task_chips.set_chips(
                chips, lambda key: self.select_task(None if key == _ALL else key))
            if not self._task_chips.winfo_manager():
                self._task_chips.pack(fill=tk.X, padx=20, pady=(6, 0), before=self._list_wrap)
        elif self._task_chips.winfo_manager():
            self._task_chips.pack_forget()

    def progress_text(self) -> str:
        return nursing_track.progress_summary(
            self._cards, self._progress, self._recent_oet, translate=tr)

    def _render_progress_line(self) -> None:
        text = self.progress_text()
        self._progress_label.config(text=text)
        if text:
            if not self._progress_label.winfo_manager():
                self._progress_label.pack(fill=tk.X, pady=(4, 0))
        elif self._progress_label.winfo_manager():
            self._progress_label.pack_forget()

    def _render_rows(self) -> None:
        p = theme.PALETTE
        for child in self._list.winfo_children():
            child.destroy()
        self._rows: dict[str, tk.Frame] = {}
        cards = self.visible_cards()
        if not cards:
            tk.Label(self._list,
                     text=t("nursing.no_cases", "No nursing scenarios found."),
                     font=theme.font(10), bg=p["bg"], fg=p["text_muted"]).pack(
                anchor="w", pady=16)
            return
        for card in cards:
            self._rows[card.id] = self._build_row(card)

    def _build_row(self, card: nursing_track.Card) -> tk.Frame:
        p = theme.PALETTE
        row = tk.Frame(self._list, bg=p["surface"], highlightthickness=1,
                       highlightbackground=p["border"], cursor="hand2")
        row.pack(fill=tk.X, pady=3, padx=(0, 10))
        actions = tk.Frame(row, bg=p["surface"])
        actions.pack(side=tk.RIGHT, padx=10, pady=8)
        open_btn = ttk.Button(actions, text=t("nursing.open_brief_btn", "Open brief  ›"),
                              style=theme.PRIMARY_BUTTON,
                              command=lambda c=card: self.open_brief(c))
        open_btn.pack(anchor="e")
        report_btn = ttk.Button(actions, text=t("content_report.action", "⚑ Report an issue"),
                                command=lambda c=card: self.report_card(c))
        report_btn.pack(anchor="e", pady=(6, 0))
        row.open_button = open_btn  # type: ignore[attr-defined]
        row.report_button = report_btn  # type: ignore[attr-defined]

        body = tk.Frame(row, bg=p["surface"])
        body.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=14, pady=10)
        title = tk.Label(body, text=card.title, font=theme.font_title_medium(),
                         bg=p["surface"], fg=p["text"], anchor="w", justify=tk.LEFT)
        title.pack(fill=tk.X)
        clickable: list[tk.Widget] = [row, body, title]
        wrapping: list[tk.Label] = [title]

        progress = self._progress.get(card.id)
        row.progress_text = ""  # type: ignore[attr-defined]
        if progress is not None:
            text = "✓ " + nursing_scorecard.progress_label(progress)
            row.progress_text = text  # type: ignore[attr-defined]
            label = tk.Label(body, text=text, font=theme.font(9, "bold"), bg=p["surface"],
                             fg=p["success"], anchor="w")
            label.pack(fill=tk.X, pady=(2, 0))
            clickable.append(label)

        description = tk.Label(body, text=nursing_track.card_description(card),
                               font=theme.font(10), bg=p["surface"], fg=p["text_muted"],
                               anchor="w", justify=tk.LEFT)
        description.pack(fill=tk.X, pady=(2, 0))
        clickable.append(description)
        wrapping.append(description)

        context = nursing_track.card_context_label(
            card, lambda difficulty: _difficulty_label(difficulty))
        if context:
            # The family name is content; translate it the way its chip is.
            context = " • ".join(tr(part) for part in context.split(" • "))
            label = tk.Label(body, text=context, font=theme.font(9, "bold"),
                             bg=p["surface"], fg=p["primary"], anchor="w")
            label.pack(fill=tk.X, pady=(4, 0))
            clickable.append(label)

        for widget in clickable:
            widget.bind("<Button-1>", lambda _e, c=card: self.open_brief(c))

        # Wrap to the width this row's text column really has (it depends on
        # the window width, the DPI scale and the translated button labels).
        def _rewrap(event, labels=tuple(wrapping), body=body) -> None:
            if event.widget is not body:
                return
            for label in labels:
                try:
                    label.config(wraplength=max(200, event.width - 6))
                except tk.TclError:
                    pass

        body.bind("<Configure>", _rewrap)
        return row

    # ── progress (off the Tk thread) ─────────────────────────────────────────

    @staticmethod
    def _compute_progress() -> tuple[dict, Optional[int]]:
        rows = queries.list_sessions_by_mode(
            nursing_track.SESSION_MODE, limit=_PROGRESS_SESSION_LIMIT)
        attempts = nursing_scorecard.attempts_from_sessions(rows)
        return (nursing_scorecard.progress_by_case(attempts),
                nursing_scorecard.recent_oet_estimate(attempts))

    def _apply_progress(self, generation: int, progress: dict, recent_oet: Optional[int]) -> None:
        if generation != self._progress_generation:
            return  # a newer refresh is already on its way
        if progress == self._progress and recent_oet == self._recent_oet:
            return
        self._progress = progress
        self._recent_oet = recent_oet
        self._render_progress_line()
        self._render_rows()

    def refresh_progress(self, sync: bool = False) -> None:
        """Rebuild per-card and track progress from stored nursing sessions.

        Each attempt's scorecard is rebuilt exactly as History rebuilds it,
        which is not free, so it runs on a worker thread. The worker never
        touches Tk (and holds no reference to this tab): it drops its result
        in a queue that the Tk thread polls. ``sync=True`` (tests) does the
        same work inline.
        """
        self._progress_generation += 1
        generation = self._progress_generation
        if sync:
            self._apply_progress(generation, *self._compute_progress())
            return

        results: queue.Queue = queue.Queue(maxsize=1)
        compute = self._compute_progress

        def worker() -> None:
            try:
                results.put(compute())
            except Exception:
                results.put(None)

        threading.Thread(target=worker, name="nursing-progress", daemon=True).start()
        self._poll_progress(generation, results)

    def _poll_progress(self, generation: int, results: "queue.Queue") -> None:
        if generation != self._progress_generation:
            return  # superseded; the newer refresh has its own poller
        try:
            outcome = results.get_nowait()
        except queue.Empty:
            try:
                self.frame.after(60, self._poll_progress, generation, results)
            except tk.TclError:
                pass
            return
        if outcome is not None:
            self._apply_progress(generation, *outcome)

    # ── help / report / brief ────────────────────────────────────────────────

    def _show_help(self) -> tk.Toplevel:
        if self._help_window is not None:
            try:
                if self._help_window.winfo_exists():
                    self._help_window.lift()
                    return self._help_window
            except tk.TclError:
                pass
        p = theme.PALETTE
        win = tk.Toplevel(self.frame)
        win.title(tr(nursing_track.HELP_TITLE))
        win.configure(bg=p["surface"])
        scale = dialogs.dpi_scale(win)
        dialogs.banner(win, scale, tr(nursing_track.HELP_TITLE))
        bar = dialogs.action_bar(win)
        dialogs.button(bar, t("nursing.help_got_it", "Got it"), win.destroy,
                       variant="primary", scale=scale).pack(side=tk.RIGHT, padx=8, pady=8)
        tk.Label(win, text=tr(nursing_track.HELP_TEXT), font=theme.font(10),
                 bg=p["surface"], fg=p["text"], wraplength=int(460 * scale),
                 justify=tk.LEFT).pack(fill=tk.BOTH, expand=True, padx=int(20 * scale),
                                       pady=int(16 * scale))
        win.bind("<Escape>", lambda _e: win.destroy())
        dialogs.place_window(win, self.frame, width=520, height=360, scale=scale,
                             min_size=(380, 260))
        self._help_window = win
        return win

    def report_card(self, card: nursing_track.Card):
        """Beta content: the fastest signal that a nursing scenario is wrong is
        the nurse reading it, so every card carries the report affordance."""
        from app.ui.report_dialogs import show_content_issue_report_dialog
        return show_content_issue_report_dialog(
            self.frame, content_type=nursing_track.CONTENT_REPORT_TYPE,
            content_id=card.id, content_title=card.title,
            surface="practice_case_list",
        )

    def can_start(self) -> bool:
        return voice_backend_can_run_nursing(self.dev_mode)

    def open_brief(self, card: nursing_track.Card) -> Optional[tk.Toplevel]:
        """Open the pre-session brief for ``card`` (one at a time — a second
        click while it is open must not stack a second sheet or a second start)."""
        if getattr(self, "_running", False):
            return None
        if self._brief_window is not None:
            try:
                if self._brief_window.winfo_exists():
                    self._brief_window.lift()
                    return self._brief_window
            except tk.TclError:
                pass
            self._brief_window = None
        case = nursing_track.load_case(card)
        if case is None:
            from tkinter import messagebox
            messagebox.showerror(
                tr(nursing_track.TILE_LABEL),
                t("nursing.case_unreadable",
                  "This scenario could not be loaded. Please report it."),
                parent=self.frame.winfo_toplevel())
            return None
        self._brief_window = show_team_communication_brief(
            self.frame, case,
            on_start=lambda: self.start_case(card, case),
            can_start=self.can_start(),
            blocked_reason=nursing_track.DEMO_BLOCKED_REASON,
        )
        return self._brief_window

    def select_case_by_id(self, case_id: str) -> bool:
        """Open the brief for a scenario by its JSON ``id`` (dashboard shortcuts)."""
        for card in self._cards:
            if card.id == case_id:
                return self.open_brief(card) is not None
        return False

    # ── session ──────────────────────────────────────────────────────────────

    def load_case(self, card: nursing_track.Card, case: dict) -> None:
        """Make ``case`` the tab's current case without starting it."""
        self._active_card = card
        self.current_case = dict(case)
        self.current_eval = nursing_track.load_eval_template(case) or None

    def start_case(self, card: nursing_track.Card, case: dict) -> None:
        """Start the scenario the learner just confirmed on its brief."""
        self._brief_window = None
        if not self.can_start():
            return
        self.load_case(card, case)
        self._show_session()
        SessionBase._on_start(self)
        if self._running:
            self._track("nursing_started", surface="practice", task=card.task_family)

    @staticmethod
    def _track(event: str, **props) -> None:
        """Anonymous funnel counters, as on Android (``nursing_started`` /
        ``nursing_completed``): the track is a beta whose whole purpose is a
        start/finish funnel per task family. Task family only — never content."""
        try:
            from app import telemetry
            telemetry.track(event, **props)
        except Exception:
            pass

    def _deliver_feedback(self, result, self_scores, session_id, finishing_generation) -> None:
        task = str((self.current_case or {}).get("nursing_task") or self.mode)
        self._track("nursing_completed", task=task, mode=self.mode)
        super()._deliver_feedback(result, self_scores, session_id, finishing_generation)

    def _on_start(self) -> None:
        """● Start in the session view: show the brief again first, exactly as
        the picker does — the brief is the scenario."""
        card = self._active_card
        if card is None or not self.current_case:
            self.show_picker()
            return
        self.open_brief(card)

    def _add_extra_controls(self, ctrl_frame: tk.Frame) -> None:
        # The brief stays available during the conversation: these scenarios
        # assess structured communication, not memory of the chart.
        self._brief_btn = ttk.Button(
            ctrl_frame, text=t("nursing.reopen_brief_btn", "▤ Brief"),
            command=self._reopen_brief)
        self._brief_btn.pack(side=tk.RIGHT, padx=6, pady=6)

    def _reopen_brief(self) -> Optional[tk.Toplevel]:
        if not self.current_case:
            return None
        return show_team_communication_brief(
            self.frame, self.current_case, on_start=None, modal=False)

    def _build_system_prompt(self) -> str:
        return build_patient_prompt(self.current_case or {})

    def _session_display_name(self, case_snapshot: dict) -> str:
        # The card title (the brief's own title), as Android stores it — a
        # nursing case's `patient_name` is a description of the counterpart.
        if self._active_card is not None and self._active_card.title.strip():
            return self._active_card.title
        return super()._session_display_name(case_snapshot)

    def _transcript_role_label(self, role: str) -> str:
        learner, counterpart = nursing_track.SESSION_LABELS[0], nursing_track.SESSION_LABELS[1]
        return tr(counterpart if role in ("patient", "interviewer") else learner)

    # ── clock: station length is shown, never enforced ───────────────────────

    def _resolve_time_limit(self) -> Optional[int]:
        return None

    def _tick_timer(self) -> None:
        super()._tick_timer()
        if not self._running or not self._start_time:
            return
        station = nursing_track.station_seconds(self.current_case)
        if station <= 0:
            return
        text, over = station_clock_text(
            int(time.time() - self._start_time), station, tr("TIME — wrap up"))
        self._timer_label.config(text=text, foreground="#d97706" if over else "#374151")
