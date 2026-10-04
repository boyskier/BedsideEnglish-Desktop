import json
import tkinter as tk
from datetime import date
from tkinter import ttk
from typing import Callable, Optional
from app.db import queries
from app.i18n import t
from app.ui import theme

# A gap of this many calendar days since the last analyzed session counts as a
# lapse and triggers the guilt-free win-back banner. Shorter gaps are normal
# rhythm (weekends, call weeks) and get no special treatment.
_WINBACK_AFTER_DAYS = 4

# UI-16 DashStage thresholds (Android's PracticeExperienceScreen/DashboardScreen
# constants, ported verbatim): below this many analyzed sessions, a RETURNING
# learner's insight groups start collapsed (avoids dumping a near-empty card
# wall on someone's first few sessions); at/above it they start expanded. At
# or above the POWER threshold, insights always start collapsed regardless —
# a heavy user keeps the action-first layout.
_INSIGHTS_HABIT_THRESHOLD = 4
_POWER_USER_SESSIONS = 12


class DashboardTab:
    def __init__(self, notebook: ttk.Notebook,
                 on_start_review: Optional[Callable] = None,
                 on_open_error_tracker: Optional[Callable] = None,
                 on_start_today_session: Optional[Callable] = None,
                 on_pick_other: Optional[Callable] = None,
                 on_start_skill: Optional[Callable] = None,
                 on_unlock_modes: Optional[Callable] = None,
                 on_present: Optional[Callable] = None,
                 on_open_import: Optional[Callable] = None):
        self.frame = tk.Frame(notebook, bg="#f9fafb")
        # Matplotlib is one of the slowest desktop imports. Do not pay for it
        # while a new learner is still on the unscored first-run dashboard.
        self._trend_chart_available: bool | None = None
        self._trend_chart_built = False
        self._category_chart_available: bool | None = None
        self._category_chart_built = False
        self._on_start_review = on_start_review
        self._on_open_error_tracker = on_open_error_tracker
        self._on_start_today_session = on_start_today_session
        self._on_pick_other = on_pick_other
        self._on_start_skill = on_start_skill
        self._on_unlock_modes = on_unlock_modes
        self._on_present = on_present
        self._on_open_import = on_open_import
        self._current_rec: dict = {}
        self._today_btn_action = "session"
        # UI-16: the 3 insight groups' *default* expand/collapse state is only
        # ever set once (RETURNING <4 analyzed sessions starts collapsed, ≥4
        # starts expanded, POWER always starts collapsed) — re-applying it on
        # every refresh() would fight a learner who just opened/closed one.
        self._insight_default_applied = False
        # UI-16: dismissing the import card is permanent (persisted setting);
        # dismissing the presentation nudge is per-session (instance-local,
        # keyed by session id so a *different* newly-presentable session still
        # gets its own nudge).
        self._presentation_nudge_dismissed_for: Optional[int] = None
        self._build_ui()
        self.frame.after(150, self.refresh)
        notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed, add="+")

    def _on_tab_changed(self, event) -> None:
        try:
            if event.widget.select() == str(self.frame):
                self.refresh()
        except Exception:
            pass

    # ── Top hero section ──────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        p = theme.PALETTE
        shell = tk.Frame(self.frame, bg=p["bg"])
        shell.pack(fill=tk.BOTH, expand=True, padx=16, pady=14)
        self._shell = shell
        self._first_run_intro = None  # built lazily for the zero-session state

        # ── Hero: one card, one primary action (today's mission) + streak ─────
        # The app title/tagline moved to the sidebar brand block, so the first
        # thing on this screen is the thing to *do*, not a logo.
        hero = tk.Frame(shell, bg=p["surface"], relief=tk.FLAT, bd=0,
                        highlightbackground=p["border"], highlightthickness=1)
        self._hero = hero
        hero.pack(fill=tk.X, pady=(0, 10))
        hero.columnconfigure(0, weight=1)
        hero.columnconfigure(2, weight=0, minsize=180)

        left = tk.Frame(hero, bg=p["surface"])
        left.grid(row=0, column=0, sticky="nsew", padx=20, pady=16)

        self._mission_label = tk.Label(
            left,
            text=t("dash.todays_mission", "TODAY'S 5-MINUTE CLINICAL MISSION"),
            font=theme.font(8, "bold"), bg=p["surface"],
            fg=p["primary_bright"],
        )
        self._mission_label.pack(anchor="w")

        self._rec_reason_label = tk.Label(
            left, text=t("dash.analyzing", "Analyzing your session history…"),
            font=theme.font(11), bg=p["surface"], fg=p["text"],
            wraplength=620, justify=tk.LEFT,
        )
        self._rec_reason_label.pack(anchor="w", pady=(6, 12))

        btn_row = tk.Frame(left, bg=p["surface"])
        btn_row.pack(anchor="w")

        self._today_btn = ttk.Button(
            btn_row,
            text=t("dash.start_now", "▶  Start Now"),
            style=theme.ACCENT_BUTTON,
            command=self._launch_today_session,
        )
        self._today_btn.pack(side=tk.LEFT)

        self._pick_other_btn = tk.Label(
            btn_row,
            text=t("dash.pick_other", "  Pick something else →"),
            font=theme.font(9, "underline"),
            bg=p["surface"], fg=p["primary"],
            cursor="hand2",
        )
        self._pick_other_btn.pack(side=tk.LEFT, padx=(12, 0), pady=4)
        self._pick_other_btn.bind("<Button-1>", lambda e: self._go_pick_other())

        self._browse_modes_btn = tk.Label(
            btn_row,
            text=t("library.browse_all", "  Browse all modes →"),
            font=theme.font(9, "underline"),
            bg=p["surface"], fg=p["text_muted"],
            cursor="hand2",
        )
        self._browse_modes_btn.pack(side=tk.LEFT, padx=(8, 0), pady=4)
        self._browse_modes_btn.bind("<Button-1>", lambda e: self._browse_all_modes())

        # UI-22 — the always-on home-screen entry point for the standalone
        # English Coach (no session required; leans on the learner's saved
        # mistake profile alone). Rendered unconditionally, unlike the demo/
        # survival hints below which only appear pre-unlock.
        self._coach_entry_btn = tk.Label(
            btn_row, text=t("dash.english_coach", "  \U0001f5e3 English Coach →"),
            font=theme.font(9, "underline"), bg=p["surface"], fg=p["primary"],
            cursor="hand2",
        )
        self._coach_entry_btn.pack(side=tk.LEFT, padx=(8, 0), pady=4)
        self._coach_entry_btn.bind("<Button-1>", lambda e: self._open_standalone_coach())

        # Quiet link shown only once the demo tour is complete (§3.5) — not
        # packed by default; _refresh_hero packs/forgets it.
        self._demo_replay_btn = tk.Label(
            btn_row,
            text=t("dash.demo_replay", "Replay a demo case →"),
            font=theme.font(9, "underline"),
            bg=p["surface"], fg=p["text_muted"],
            cursor="hand2",
        )
        self._demo_replay_btn.bind("<Button-1>", lambda e: self._replay_demo_case())

        # R2-8: the tour-complete hero used to dead-end into a binary
        # (unlock or replay). Survival English runs keylessly in typed demo
        # too, and everyday English is a declared primary use case — this
        # quiet third line keeps a daily habit alive for an undecided user
        # instead of "decide later" silently meaning churn. Own line (not
        # crammed into btn_row) since it reads as a distinct suggestion, not
        # another nav link. Not packed by default; _refresh_hero packs/forgets it.
        self._demo_survival_line = tk.Label(
            left,
            text=t("dash.demo_survival_hint",
                   "Everyday English (Survival English) also works in demo mode →"),
            font=theme.font(9, "underline"),
            bg=p["surface"], fg=p["text_muted"],
            cursor="hand2",
        )
        self._demo_survival_line.bind("<Button-1>", lambda e: self._go_to_survival_demo())

        self._cost_label = tk.Label(
            left, text="", font=theme.font(8),
            bg=p["surface"], fg=p["text_muted"],
        )
        self._cost_label.pack(anchor="w", pady=(8, 0))

        self._hero_divider = tk.Frame(hero, bg=p["border"], width=1)
        self._hero_divider.grid(row=0, column=1, sticky="ns", pady=14)

        streak_box = tk.Frame(hero, bg=p["surface"])
        self._streak_box = streak_box
        streak_box.grid(row=0, column=2, sticky="nsew", padx=18, pady=16)
        self._streak_num = tk.Label(streak_box, text="—",
                                    font=theme.font(24, "bold"),
                                    bg=p["surface"], fg=p["accent"])
        self._streak_num.pack(pady=(2, 0))
        tk.Label(streak_box, text=t("dash.streak_caption", "day streak"),
                 font=theme.font(9), bg=p["surface"], fg=p["text_muted"]).pack()
        self._streak_hint = tk.Label(streak_box, text="", font=theme.font(8),
                                     bg=p["surface"], fg=p["text_muted"],
                                     wraplength=150, justify=tk.CENTER)
        self._streak_hint.pack(pady=(4, 0))

        # Fixed slot right under the hero so banners never need pack(before=…).
        self._banner_slot = tk.Frame(shell, bg=p["bg"])
        self._banner_slot.pack(fill=tk.X)

        self._first_run_banner = tk.Frame(self._banner_slot, bg="#fffbeb",
                                           highlightbackground="#f59e0b",
                                           highlightthickness=1)
        inner = tk.Frame(self._first_run_banner, bg="#fffbeb")
        inner.pack(fill=tk.X, padx=12, pady=8)
        tk.Label(
            inner,
            text=t("dash.first_run",
                   "👋 New here? Press ▶ Start Now above for your first 5-minute "
                   "case — you'll get instant scored feedback when you finish."),
            font=theme.font(10), bg="#fffbeb", fg="#92400e",
            wraplength=720, justify=tk.LEFT, anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        dismiss = tk.Label(inner, text="✕", font=theme.font(11, "bold"),
                           bg="#fffbeb", fg="#92400e", cursor="hand2")
        dismiss.pack(side=tk.RIGHT, padx=(8, 0))
        dismiss.bind("<Button-1>", lambda e: self._dismiss_first_run())
        self._first_run_dismissed = False
        # Packed/unpacked dynamically by _refresh_hero; hidden by default.

        # Win-back banner: shown when a returning user has been away ≥ N days.
        # Deliberately guilt-free — a lapse is named as normal and the ask is
        # tiny (a no-scores 2-minute warm-up), because shame is why lapsed
        # learners uninstall instead of reopening.
        self._winback_banner = tk.Frame(self._banner_slot, bg="#eff6ff",
                                        highlightbackground="#bfdbfe",
                                        highlightthickness=1)
        wb_inner = tk.Frame(self._winback_banner, bg="#eff6ff")
        wb_inner.pack(fill=tk.X, padx=12, pady=8)
        self._winback_label = tk.Label(
            wb_inner, text="", font=theme.font(10),
            bg="#eff6ff", fg=p["info_ink"],
            wraplength=620, justify=tk.LEFT, anchor="w",
        )
        self._winback_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        wb_cta = tk.Label(
            wb_inner,
            text=t("dash.winback_cta", "▶ 2-minute warm-up"),
            font=theme.font(10, "bold underline"),
            bg="#eff6ff", fg=p["primary"], cursor="hand2",
        )
        wb_cta.pack(side=tk.RIGHT, padx=(10, 0))
        wb_cta.bind("<Button-1>", lambda e: self._start_winback_warmup())
        wb_dismiss = tk.Label(wb_inner, text="✕", font=theme.font(11, "bold"),
                              bg="#eff6ff", fg=p["info_ink"], cursor="hand2")
        wb_dismiss.pack(side=tk.RIGHT, padx=(8, 0))
        wb_dismiss.bind("<Button-1>", lambda e: self._dismiss_winback())
        self._winback_dismissed = False

        # ── Compact stats strip: one card, four numbers ────────────────────────
        # (was five separate bordered tiles — visually loud for what it says).
        # "Hard to fix" moved into the Error Tracker, where it can be acted on.
        stats_card = tk.Frame(shell, bg=p["surface"], relief=tk.FLAT, bd=0,
                              highlightbackground=p["border"], highlightthickness=1)
        stats_card.pack(fill=tk.X, pady=(0, 10))
        self._stats_row = stats_card  # kept name: first-run layout toggles it

        from app.ui import coach
        self._stat_frames: dict[str, tk.Label] = {}
        _TRACKER_KEYS = ("active", "mastered", "due")
        stats = [
            ("sessions", t("dash.stat_sessions", "Sessions done"), p["primary_bright"],
             t("dash.stat_sessions_tip", "Practice sessions you have completed.")),
            ("active", t("dash.stat_active", "Errors tracked"), p["danger"],
             t("dash.stat_active_tip",
               "Mistakes saved from your sessions to practice until you fix them.")),
            ("due", t("dash.stat_due", "Due for review"), p["accent"],
             t("dash.stat_due_tip",
               "Saved mistakes scheduled for review today (spaced repetition).")),
            ("mastered", t("dash.stat_mastered", "Mastered"), p["success"],
             t("dash.stat_mastered_tip",
               "Tracked mistakes you have corrected enough times to retire.")),
        ]

        for idx, (key, label, color, tip) in enumerate(stats):
            if idx:
                tk.Frame(stats_card, bg=p["border"], width=1).pack(
                    side=tk.LEFT, fill=tk.Y, pady=10)
            cell = tk.Frame(stats_card, bg=p["surface"])
            cell.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            val = tk.Label(cell, text="—", font=theme.font(15, "bold"),
                           bg=p["surface"], fg=color)
            val.pack(pady=(8, 0))
            sub = tk.Label(cell, text=label, font=theme.font(8),
                           bg=p["surface"], fg=p["text_muted"])
            sub.pack(pady=(0, 8))
            self._stat_frames[key] = val
            for w in (cell, val, sub):
                coach.attach_tooltip(w, tip)
            if key in _TRACKER_KEYS and self._on_open_error_tracker:
                _cb = self._on_open_error_tracker
                for w in (cell, val, sub):
                    w.config(cursor="hand2")
                    w.bind("<Button-1>", lambda e, cb=_cb: cb())

        # ── UI-16: dismissible cards between the stats strip and the insight
        # groups (import card is permanent-dismiss; presentation nudge is
        # per-session — see __init__ docstring comments). Built once, hidden
        # by default; refresh() decides visibility each pass.
        self._import_card = tk.Frame(shell, bg=p["surface"], relief=tk.FLAT, bd=0,
                                     highlightbackground=p["border"], highlightthickness=1)
        _import_inner = tk.Frame(self._import_card, bg=p["surface"])
        _import_inner.pack(fill=tk.X, padx=14, pady=10)
        _import_open = tk.Label(
            _import_inner, text=t("dash.import_card",
                                  "📄  Have a transcript from another app? Import it for feedback."),
            font=theme.font(9), bg=p["surface"], fg=p["text"], cursor="hand2")
        _import_open.pack(side=tk.LEFT)
        _import_open.bind("<Button-1>", lambda e: self._open_import_card())
        _import_dismiss = tk.Label(_import_inner, text="✕", font=theme.font(10, "bold"),
                                   bg=p["surface"], fg=p["text_muted"], cursor="hand2")
        _import_dismiss.pack(side=tk.RIGHT)
        _import_dismiss.bind("<Button-1>", lambda e: self._dismiss_import_card())

        self._presentation_nudge = tk.Frame(shell, bg=p["surface"], relief=tk.FLAT, bd=0,
                                            highlightbackground=p["border"], highlightthickness=1)
        _nudge_inner = tk.Frame(self._presentation_nudge, bg=p["surface"])
        _nudge_inner.pack(fill=tk.X, padx=14, pady=10)
        self._nudge_label = tk.Label(
            _nudge_inner, text=t("dash.presentation_nudge", "Ready to present this case?"),
            font=theme.font(9), bg=p["surface"], fg=p["text"], wraplength=520, justify=tk.LEFT,
        )
        self._nudge_label.pack(side=tk.LEFT)
        ttk.Button(_nudge_inner, text=t("dash.present_cta", "Present"),
                   command=self._present_latest_session).pack(side=tk.RIGHT, padx=(8, 0))
        _nudge_dismiss = tk.Label(_nudge_inner, text="✕", font=theme.font(10, "bold"),
                                  bg=p["surface"], fg=p["text_muted"], cursor="hand2")
        _nudge_dismiss.pack(side=tk.RIGHT)
        _nudge_dismiss.bind("<Button-1>", lambda e: self._dismiss_presentation_nudge())

        # ── showActions block (RETURNING/POWER only): the hero above already
        # is the Daily Mission card, so this starts with Ward Communication.
        from app.ui.widgets import CollapsibleSection
        self._ward_comm_card = CollapsibleSection(
            shell, t("dash.ward_comm", "Ward communication"), expanded=False, bg=p["bg"])
        # Not packed here: hidden until refresh()/_layout_action_cards decide
        # this is a RETURNING/POWER stage (DashStage), like the two cards above.
        _ward_row = tk.Frame(self._ward_comm_card.body, bg=p["bg"])
        _ward_row.pack(fill=tk.X, pady=(4, 4))
        for label_key, label_default, case_id in (
            ("dash.ward_sbar", "SBAR handover", "handover_stable_signout"),
            ("dash.ward_consult", "Consult", "consult_cardio_stable"),
            ("dash.ward_readback", "Read-back", "readback_routine_postop_orders"),
        ):
            ttk.Button(
                _ward_row, text=t(label_key, label_default),
                command=lambda cid=case_id: self._start_ward_communication(cid),
            ).pack(side=tk.LEFT, padx=(0, 8))

        # ── 3 insight groups (RETURNING/POWER only), in decision order: what
        # to practice → how am I doing → what keeps going wrong. One shared
        # scroll region since a single scrolling page (not tabs) is the point
        # of Android's journey-staged layout.
        detail_area = tk.Frame(shell, bg=p["bg"])
        self._detail_nb = detail_area  # kept name: first-run layout toggles it
        from app.ui.widgets import ScrollableFrame
        insight_scroll = ScrollableFrame(detail_area, bg=p["bg"])
        insight_scroll.pack(fill=tk.BOTH, expand=True)
        insight_body = insight_scroll.scrollable_frame

        self._group_practice = CollapsibleSection(
            insight_body, t("dash.group_practice", "What should I practice?"),
            expanded=False, bg=p["bg"])
        self._group_practice.pack(fill=tk.X, pady=(0, 8))
        self._group_standing = CollapsibleSection(
            insight_body, t("dash.group_standing", "How am I doing?"),
            expanded=False, bg=p["bg"])
        self._group_standing.pack(fill=tk.X, pady=(0, 8))
        self._group_weakspots = CollapsibleSection(
            insight_body, t("dash.group_weakspots", "What keeps going wrong?"),
            expanded=False, bg=p["bg"])
        self._group_weakspots.pack(fill=tk.X, pady=(0, 8))

        practice_tab = self._group_practice.body
        standing_tab = self._group_standing.body
        weakspots_tab = self._group_weakspots.body

        # Group 1 — "What should I practice?": diagnostic snapshot, guided
        # path, roadmap (in that priority order — the snapshot is the reason
        # the rest of the group exists).
        self._diagnostic_frame = tk.Frame(
            practice_tab, bg=p["surface"], relief=tk.FLAT, bd=0,
            highlightbackground=p["border"], highlightthickness=1)
        self._diagnostic_frame.pack(fill=tk.X, pady=(4, 6))

        guided_header = tk.Frame(practice_tab, bg=p["bg"])
        guided_header.pack(fill=tk.X, pady=(4, 0))
        tk.Label(
            guided_header, text=t("dash.guided_path", "Beginner Guided Path"),
            font=theme.font(11, "bold"), bg=p["bg"], fg=p["text"],
        ).pack(side=tk.LEFT)
        self._guided_progress_label = tk.Label(
            guided_header, text="", font=theme.font(8),
            bg=p["bg"], fg=p["text_muted"],
        )
        self._guided_progress_label.pack(side=tk.RIGHT)
        self._guided_frame = tk.Frame(practice_tab, bg=p["bg"])
        self._guided_frame.pack(fill=tk.X, pady=(4, 10))

        roadmap_header = tk.Frame(practice_tab, bg=p["bg"])
        roadmap_header.pack(fill=tk.X, pady=(4, 0))
        tk.Label(
            roadmap_header, text=t("dash.roadmap", "US Clinical English Roadmap"),
            font=theme.font(11, "bold"), bg=p["bg"], fg=p["text"],
        ).pack(side=tk.LEFT)
        tk.Label(
            roadmap_header,
            text=t("dash.roadmap_sub",
                   "English skills for IMGs: explain, clarify, read back, hand over, interview."),
            font=theme.font(8), bg=p["bg"], fg=p["text_muted"],
        ).pack(side=tk.LEFT, padx=(10, 0))
        self._roadmap_frame = tk.Frame(practice_tab, bg=p["bg"])
        self._roadmap_frame.pack(fill=tk.BOTH, expand=True, pady=(4, 8))

        # Group 2 — "How am I doing?": vocab coverage, confidence-this-week,
        # progress report, then the score-trend chart.
        vocab_tab = tk.Frame(standing_tab, bg=p["bg"])
        vocab_tab.pack(fill=tk.X)
        vocab_header = tk.Frame(vocab_tab, bg=p["bg"])
        vocab_header.pack(fill=tk.X, pady=(4, 0))
        tk.Label(vocab_header, text=t("dash.vocab", "OET Patient Vocabulary Coverage"),
                 font=theme.font(11, "bold"), bg=p["bg"], fg=p["text"]).pack(side=tk.LEFT)
        self.vocab_label = tk.Label(vocab_header, text="0 / 0 (0%)", font=theme.font(9),
                                    bg=p["bg"], fg=p["text_muted"])
        self.vocab_label.pack(side=tk.RIGHT)

        vocab_bar_frame = tk.Frame(vocab_tab, bg=p["bg"])
        vocab_bar_frame.pack(fill=tk.X, pady=(4, 8))
        self.vocab_progress_var = tk.DoubleVar()
        self.vocab_progress = ttk.Progressbar(
            vocab_bar_frame, variable=self.vocab_progress_var,
            maximum=100, mode="determinate",
        )
        self.vocab_progress.pack(fill=tk.X, expand=True)

        vocab_body = tk.Frame(vocab_tab, bg=p["bg"])
        vocab_body.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        vocab_body.columnconfigure(0, weight=1, uniform="vocab")
        vocab_body.columnconfigure(1, weight=1, uniform="vocab")
        vocab_body.rowconfigure(0, weight=1)
        
        left_v = tk.Frame(vocab_body, bg=p["surface"], relief=tk.FLAT, bd=0,
                          highlightbackground=p["border"], highlightthickness=1)
        left_v.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        tk.Label(left_v, text=t("dashboard.recently_unlocked", "Recently Unlocked"), font=theme.font(9, "bold"),
                 bg=p["surface"], fg=p["success"]).pack(anchor="w", padx=10, pady=(8, 2))
        
        unlocked_frame = tk.Frame(left_v, bg=p["surface"])
        unlocked_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        self.unlocked_text = tk.Text(unlocked_frame, height=10, font=theme.font(9),
                                     bg=p["surface"], relief=tk.FLAT, state=tk.DISABLED,
                                     wrap=tk.WORD)
        usv = ttk.Scrollbar(unlocked_frame, command=self.unlocked_text.yview)
        self.unlocked_text.configure(yscrollcommand=usv.set)
        usv.pack(side=tk.RIGHT, fill=tk.Y)
        self.unlocked_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        right_v = tk.Frame(vocab_body, bg=p["surface"], relief=tk.FLAT, bd=0,
                           highlightbackground=p["border"], highlightthickness=1)
        right_v.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        tk.Label(right_v, text=t("dashboard.next_goals_locked", "Next Goals (Locked)"), font=theme.font(9, "bold"),
                 bg=p["surface"], fg=p["accent"]).pack(anchor="w", padx=10, pady=(8, 2))
        
        locked_frame = tk.Frame(right_v, bg=p["surface"])
        locked_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        self.locked_text = tk.Text(locked_frame, height=10, font=theme.font(9),
                                   bg=p["surface"], relief=tk.FLAT, state=tk.DISABLED,
                                   wrap=tk.WORD)
        lsv = ttk.Scrollbar(locked_frame, command=self.locked_text.yview)
        self.locked_text.configure(yscrollcommand=lsv.set)
        lsv.pack(side=tk.RIGHT, fill=tk.Y)
        self.locked_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Confidence-this-week card lives with the other trend evidence (it used
        # to sit on the main dashboard stack, pushing the charts off-screen).
        self._confidence_card = tk.Frame(
            standing_tab, bg=p["surface"], relief=tk.FLAT, bd=0,
            highlightbackground="#bbf7d0", highlightthickness=1,
        )
        self._confidence_title_lbl = tk.Label(
            self._confidence_card,
            text=t("confidence.card_title", "Your confidence this week"),
            font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"],
        )
        self._confidence_title_lbl.pack(anchor="w", padx=14, pady=(10, 2))
        self._confidence_body_lbl = tk.Label(
            self._confidence_card, text="",
            font=theme.font(9), bg=p["surface"], fg=p["text"],
            wraplength=700, justify=tk.LEFT,
        )
        self._confidence_body_lbl.pack(anchor="w", padx=14, pady=(0, 4))
        self._confidence_delta_lbl = tk.Label(
            self._confidence_card, text="",
            font=theme.font(9), bg=p["surface"], fg=p["success"],
            wraplength=700, justify=tk.LEFT,
        )
        self._confidence_delta_lbl.pack(anchor="w", padx=14, pady=(0, 4))
        self._confidence_graduated_lbl = tk.Label(
            self._confidence_card, text="",
            font=theme.font(9, "bold"), bg=p["surface"], fg=p["success"],
            wraplength=700, justify=tk.LEFT,
        )
        self._confidence_graduated_lbl.pack(anchor="w", padx=14, pady=(0, 4))
        _share_row = tk.Frame(self._confidence_card, bg=p["surface"])
        _share_row.pack(anchor="w", padx=14, pady=(4, 10))
        self._share_row = _share_row
        self._share_week_btn = ttk.Button(
            _share_row,
            text=t("confidence.share_week", "Share my week"),
            command=self._share_week_card,
        )
        self._share_week_btn.pack(side=tk.LEFT)

        self._progress_frame = tk.Frame(
            standing_tab, bg=p["surface"], relief=tk.FLAT, bd=0,
            highlightbackground=p["border"], highlightthickness=1)
        self._progress_frame.pack(fill=tk.X, pady=(6, 6))

        chart_header = tk.Frame(standing_tab, bg=p["bg"])
        chart_header.pack(fill=tk.X, pady=(10, 0))
        self._trends_chart_header = chart_header
        tk.Label(chart_header, text=t("dash.longitudinal", "Longitudinal Progress"),
                 font=theme.font(11, "bold"), bg=p["bg"], fg=p["text"]).pack(side=tk.LEFT)
        ttk.Button(chart_header, text=t("dash.refresh", "Refresh"), command=self.refresh).pack(side=tk.RIGHT)

        self.chart_frame = tk.Frame(standing_tab, bg=p["bg"])
        self.chart_frame.pack(fill=tk.BOTH, expand=True, pady=(6, 12))

        # Group 3 — "What keeps going wrong?": mistake genome (+ 7-day
        # recurrence trend badge), then the L1-interference cluster chart.
        self._genome_frame = tk.Frame(
            weakspots_tab, bg=p["surface"], relief=tk.FLAT, bd=0,
            highlightbackground=p["border"], highlightthickness=1)
        self._genome_frame.pack(fill=tk.X, pady=(4, 8))

        cat_chart_header = tk.Frame(weakspots_tab, bg=p["bg"])
        cat_chart_header.pack(fill=tk.X, pady=(4, 0))
        tk.Label(cat_chart_header,
                 text=t("dash.l1_clusters", "Where your English errors cluster"),
                 font=theme.font(11, "bold"), bg=p["bg"], fg=p["text"]).pack(side=tk.LEFT)
        self.category_chart_frame = tk.Frame(weakspots_tab, bg=p["bg"])
        self.category_chart_frame.pack(fill=tk.BOTH, expand=True, pady=(6, 8))

    def _ensure_trend_chart(self) -> bool:
        """Create the score-trend chart (Group 2) after the first analyzed
        session. Split from the L1-cluster chart (UI-16: they belong to two
        different insight groups now, not one figure with two subplots)."""
        if self._trend_chart_built:
            return bool(self._trend_chart_available)
        self._trend_chart_built = True
        p = theme.PALETTE
        try:
            from matplotlib.figure import Figure
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
            try:
                dpi = max(72, round(self.frame.winfo_fpixels("1i")))
            except Exception:
                dpi = 100
            self.figure = Figure(figsize=(8.2, 2.6), dpi=dpi, facecolor=p["surface"])
            self.ax = self.figure.add_subplot(111)
            self.canvas = FigureCanvasTkAgg(self.figure, master=self.chart_frame)
            self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            self._trend_chart_available = True
        except Exception:
            self._trend_chart_available = False
            tk.Label(
                self.chart_frame,
                text=t(
                    "dashboard.matplotlib_unavailable",
                    "matplotlib unavailable — install it to see the progress dashboard.",
                ),
                font=theme.font(11), bg=p["bg"], foreground=p["text_subtle"],
            ).pack(pady=40)
        return bool(self._trend_chart_available)

    def _ensure_category_chart(self) -> bool:
        """Create the L1-interference cluster chart (Group 3)."""
        if self._category_chart_built:
            return bool(self._category_chart_available)
        self._category_chart_built = True
        p = theme.PALETTE
        try:
            from matplotlib.figure import Figure
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
            try:
                dpi = max(72, round(self.frame.winfo_fpixels("1i")))
            except Exception:
                dpi = 100
            self.figure_cat = Figure(figsize=(8.2, 2.6), dpi=dpi, facecolor=p["surface"])
            self.ax_cat = self.figure_cat.add_subplot(111)
            self.canvas_cat = FigureCanvasTkAgg(
                self.figure_cat, master=self.category_chart_frame)
            self.canvas_cat.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            self._category_chart_available = True
        except Exception:
            self._category_chart_available = False
            tk.Label(
                self.category_chart_frame,
                text=t(
                    "dashboard.matplotlib_unavailable",
                    "matplotlib unavailable — install it to see the progress dashboard.",
                ),
                font=theme.font(11), bg=p["bg"], foreground=p["text_subtle"],
            ).pack(pady=40)
        return bool(self._category_chart_available)

    def _style_axes(self, ax) -> None:
        """Brand chart chrome: recessive spines/grid/ticks so the data leads."""
        p = theme.PALETTE
        ax.set_facecolor(p["surface"])
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(p["border"])
        ax.tick_params(labelsize=8, colors=p["text_muted"], length=0)

    # ── CTA actions ───────────────────────────────────────────────────────────

    def _launch_review(self) -> None:
        if self._on_start_review:
            self._on_start_review()

    def _toggle_first_run_banner(self, show: bool) -> None:
        """Show the 'do this first' banner only before the first session and
        only until the user dismisses it."""
        banner = getattr(self, "_first_run_banner", None)
        if banner is None:
            return
        # Unconditional pack/forget: ``winfo_ismapped`` is False whenever this
        # tab isn't the visible one, which used to leave stale banners packed.
        if show and not getattr(self, "_first_run_dismissed", False):
            banner.pack(fill=tk.X, pady=(0, 10))
        else:
            banner.pack_forget()

    def _refresh_winback_banner(self, total_analyzed: int) -> None:
        """Show the welcome-back banner for a lapsed returning user."""
        days = None
        if total_analyzed > 0 and not self._winback_dismissed:
            try:
                days = queries.get_days_since_last_session()
            except Exception:
                days = None
        show = days is not None and days >= _WINBACK_AFTER_DAYS
        banner = getattr(self, "_winback_banner", None)
        if banner is None:
            return
        if show:
            self._winback_label.config(
                text=t("dash.winback",
                       "👋 Welcome back! It's been {n} days — completely normal. "
                       "Ease back in with a friendly warm-up: no scores, no "
                       "pressure, 2 minutes.", n=days))
            banner.pack(fill=tk.X, pady=(0, 10))
            self._track_winback_shown(days)
        else:
            banner.pack_forget()

    def _track_winback_shown(self, days: int) -> None:
        """Count the nudge once per day (impressions, not refresh calls)."""
        from datetime import date
        today = date.today().isoformat()
        try:
            if queries.get_setting("winback_nudge_date") == today:
                return
            queries.set_setting("winback_nudge_date", today)
            from app import telemetry
            telemetry.track("retention_nudge", kind="winback", days_away=days)
        except Exception:
            pass

    def _dismiss_winback(self) -> None:
        self._winback_dismissed = True
        try:
            self._winback_banner.pack_forget()
        except Exception:
            pass

    def _start_winback_warmup(self) -> None:
        """One-click re-entry: the same no-scores warm-up a new user gets."""
        self._dismiss_winback()
        if self._on_start_today_session:
            self._on_start_today_session({
                "priority": "warmup",
                "route": {"tab": "encounter", "system": "foundations",
                          "case_id": "warmup_chat"},
            })

    def _dismiss_first_run(self) -> None:
        self._first_run_dismissed = True
        try:
            self._first_run_banner.pack_forget()
        except Exception:
            pass

    # ── First-run vs full layout ──────────────────────────────────────────────

    def _build_first_run_intro(self) -> tk.Frame:
        """A compact three-step preview shown before the first session.

        New users need to understand the next two minutes, not scan the entire
        feature catalogue. The full analytics and practice library return after
        the first completed session.
        """
        p = theme.PALETTE
        frame = tk.Frame(self._shell, bg=p["surface"], relief=tk.FLAT, bd=0,
                         highlightbackground=p["border"], highlightthickness=1)
        tk.Label(frame, text=t("dash.intro_title", "Your first warm-up, step by step"),
                 font=theme.font(12, "bold"), bg=p["surface"], fg=p["text"]).pack(
            anchor="w", padx=16, pady=(14, 2))

        typed_demo = queries.get_setting("voice_backend", "gemini") == "demo"
        intro_text = (
            t(
                "dash.intro_sub_demo",
                "This preview uses typing, so you do not need a microphone or API key. "
                "Write the way you would speak.",
            )
            if typed_demo else
            t(
                "dash.intro_sub_live",
                "Use your microphone and speak naturally. This warm-up is unscored, "
                "so there is nothing to prepare.",
            )
        )
        tk.Label(frame,
                 text=intro_text,
                 font=theme.font(9), bg=p["surface"], fg=p["text_muted"],
                 wraplength=860, justify=tk.LEFT).pack(
                     anchor="w", padx=16, pady=(0, 12))

        grid = tk.Frame(frame, bg=p["surface"])
        grid.pack(fill=tk.X, padx=10, pady=(0, 12))
        for col in range(3):
            grid.columnconfigure(col, weight=1, uniform="firststeps")

        steps = [
            ("1", t("dash.first_step_start", "Start the warm-up"),
             t("dash.first_step_start_desc", "Use the orange button above.")),
            ("2", (t("dash.first_step_talk_demo", "Type naturally")
                   if typed_demo else
                   t("dash.first_step_talk_live", "Speak naturally")),
             t("dash.first_step_talk_desc",
               "Reply in your own words for about two minutes.")),
            ("3", t("dash.first_step_finish", "Finish when you are ready"),
             t("dash.first_step_finish_desc",
               "The app will suggest what to practise next.")),
        ]
        for idx, (number, title, desc) in enumerate(steps):
            cell = tk.Frame(
                grid, bg=p["bg"], highlightbackground=p["border"],
                highlightthickness=1,
            )
            cell.grid(row=0, column=idx, sticky="nsew", padx=6, pady=2)
            tk.Label(
                cell, text=number, font=theme.font(9, "bold"),
                bg=p["primary_bright"], fg=p["on_primary"], width=2,
            ).pack(anchor="w", padx=12, pady=(10, 6))
            tk.Label(
                cell, text=title, font=theme.font(9, "bold"),
                bg=p["bg"], fg=p["text"], anchor="w",
            ).pack(anchor="w", padx=12)
            tk.Label(
                cell, text=desc, font=theme.font(8), bg=p["bg"],
                fg=p["text_muted"], wraplength=230, justify=tk.LEFT,
                anchor="w",
            ).pack(anchor="w", padx=12, pady=(3, 12))

        reassurance = (
            t("dash.first_reassurance_demo",
              "No microphone  •  No API key  •  Stop whenever you want")
            if typed_demo else
            t("dash.first_reassurance_live",
              "No score  •  About 2 minutes  •  Stop whenever you want")
        )
        tk.Label(
            frame, text=reassurance, font=theme.font(8, "bold"),
            bg=p["surface"], fg=p["success"],
        ).pack(anchor="w", padx=16, pady=(0, 14))
        return frame

    def _apply_first_run_layout(self, is_first_run: bool) -> None:
        """Hide the dense analytics (and the all-zero stat strip) before the
        first session, showing a friendly modes intro instead.

        Deliberately unconditional (no ``winfo_ismapped`` guards): before the
        window is first mapped, ``winfo_ismapped()`` is False for everything,
        which used to leave the dense layout packed underneath the intro."""
        # UI-16: the action cards + insight groups (below the stats strip) are
        # a separate gate now (DashStage NEW *or* DEMO, not just "zero
        # sessions") — see _layout_action_cards/_hide_action_cards, called
        # from refresh() itself rather than from here.
        if is_first_run:
            self._stats_row.pack_forget()
            if self._first_run_intro is None:
                self._first_run_intro = self._build_first_run_intro()
            self._first_run_intro.pack(fill=tk.X, pady=(0, 8))
        else:
            if self._first_run_intro is not None:
                self._first_run_intro.pack_forget()
            # Re-packing moves this to the end of the shell's pack order,
            # which is exactly where it belongs (after hero + banner slot).
            self._stats_row.pack(fill=tk.X, pady=(0, 10))

    # ── UI-16: dismissible cards, Ward Communication, insight-group gating ────

    def _hide_action_cards(self) -> None:
        """NEW/DEMO stages (DashStage): no Mission/SRS actions, no insights."""
        for widget in (self._import_card, self._presentation_nudge,
                       self._ward_comm_card, self._detail_nb):
            widget.pack_forget()

    def _layout_action_cards(self) -> None:
        """Re-pack the visible action cards in spec order every call.

        ``pack()`` on an already-visible widget moves it to the end of its
        parent's stacking order, so the only way to keep a stable order across
        repeated refreshes is to unpack everything and repack whichever
        subset is currently visible, in order, every time.
        """
        self._hide_action_cards()
        if getattr(self, "_import_card_visible", False):
            self._import_card.pack(fill=tk.X, pady=(0, 10))
        if getattr(self, "_presentation_nudge_visible", False):
            self._presentation_nudge.pack(fill=tk.X, pady=(0, 10))
        self._ward_comm_card.pack(fill=tk.X, pady=(0, 10))
        self._detail_nb.pack(fill=tk.BOTH, expand=True)

    def _refresh_import_card(self) -> None:
        dismissed = queries.get_setting("dashboard_import_dismissed", "false") == "true"
        self._import_card_visible = not dismissed

    def _open_import_card(self) -> None:
        if self._on_open_import:
            self._on_open_import()

    def _dismiss_import_card(self) -> None:
        queries.set_setting("dashboard_import_dismissed", "true")
        self._import_card_visible = False
        self._layout_action_cards()

    def _refresh_presentation_nudge(self) -> None:
        try:
            session = queries.get_latest_presentable_session()
        except Exception:
            session = None
        self._presentable_session = session
        sid = session.get("id") if session else None
        self._presentation_nudge_visible = (
            session is not None and sid != self._presentation_nudge_dismissed_for)
        if session is not None:
            name = ""
            try:
                case = json.loads(session.get("raw_case_json") or "{}")
                name = str(case.get("patient_name") or "").strip()
            except Exception:
                name = ""
            self._nudge_label.config(text=(
                t("dash.presentation_nudge_named", "Ready to present {name}?", name=name)
                if name else
                t("dash.presentation_nudge", "Ready to present this case?")))

    def _present_latest_session(self) -> None:
        session = getattr(self, "_presentable_session", None)
        if self._on_present and session is not None:
            self._on_present(session)

    def _dismiss_presentation_nudge(self) -> None:
        session = getattr(self, "_presentable_session", None)
        self._presentation_nudge_dismissed_for = session.get("id") if session else None
        self._presentation_nudge_visible = False
        self._layout_action_cards()

    def _start_ward_communication(self, case_id: str) -> None:
        if self._on_start_today_session:
            self._on_start_today_session(
                {"route": {"tab": "team_communication", "case_id": case_id}})

    def _apply_insight_default_expand(self, total_analyzed: int) -> None:
        """Set the 3 insight groups' *initial* expand state once (DashStage
        §핵심 판단): RETURNING starts collapsed until a habit forms
        (``_INSIGHTS_HABIT_THRESHOLD`` analyzed sessions), then starts
        expanded; POWER (12+ sessions) always starts collapsed so a heavy
        user's action-first layout isn't buried. A later manual toggle by the
        learner is never overridden — this only runs once per window."""
        if self._insight_default_applied:
            return
        self._insight_default_applied = True
        is_power = total_analyzed >= _POWER_USER_SESSIONS
        expand = (not is_power) and total_analyzed >= _INSIGHTS_HABIT_THRESHOLD
        for group in (self._group_practice, self._group_standing, self._group_weakspots):
            group.set_expanded(expand)

    def _launch_today_session(self) -> None:
        if self._today_btn_action == "unlock":
            from app.ui import unlock_sheet
            unlock_sheet.open_unlock_dialog(self.frame, everyday=False, source="dashboard")
            return
        if self._on_start_today_session:
            self._on_start_today_session(self._current_rec)

    def _replay_demo_case(self) -> None:
        """Quiet re-entry once the tour is done — the last real case played,
        or the final one if none were ever completed."""
        from app.analysis import demo_tour
        completed = demo_tour.get_completed_demo_cases()
        last_id = completed[-1] if completed else demo_tour.get_first_unseen_demo_case_id()
        system, case_id = demo_tour.DEMO_CASE_PATIENT_FILE.get(
            last_id, ("cardio", "cardio_001"))
        if self._on_start_today_session:
            self._on_start_today_session(
                {"route": {"tab": "encounter", "system": system, "case_id": case_id}})

    def _go_to_survival_demo(self) -> None:
        """R2-8: the tour-complete hero's third, quiet option — Survival
        English keeps running keylessly in typed demo, so "not ready to
        unlock today" doesn't have to mean the daily habit stops. Routes
        directly via ``on_start_skill`` (not ``_launch_skill``, which
        redirects everything to the unlock sheet while touring)."""
        if self._on_start_skill:
            self._on_start_skill({"route": {"tab": "survival"}})

    def _go_pick_other(self) -> None:
        if self._on_pick_other:
            self._on_pick_other()

    def _browse_all_modes(self) -> None:
        """Unlock all practice modes + show the library showcase in a dialog."""
        if self._on_unlock_modes:
            self._on_unlock_modes()
        self._show_library_showcase()

    def _open_standalone_coach(self) -> None:
        """UI-22 — launch the English Coach with no session in play."""
        from app.ui.debrief_window import DebriefWindow
        DebriefWindow(self.frame, standalone=True)

    def _show_library_showcase(self) -> None:
        """One-click library: groups modes with one-line explanations + differentiators."""
        p = theme.PALETTE
        dlg = tk.Toplevel(self.frame)
        dlg.title(t("library.title", "Practice Library — all modes"))
        from app.ui import dialogs
        dlg.resizable(True, True)
        dialogs.place_window(dlg, self.frame, 600, 480)
        dlg.grab_set()

        from app.ui.widgets import ScrollableFrame
        sf = ScrollableFrame(dlg, bg=p["bg"])
        sf.pack(fill=tk.BOTH, expand=True)
        body = sf.scrollable_frame

        tk.Label(body,
                 text=t("library.headline", "Everything available in one place"),
                 font=theme.font(13, "bold"), bg=p["bg"], fg=p["text"]).pack(
            anchor="w", padx=20, pady=(16, 2))
        tk.Label(body,
                 text=t("library.subhead",
                         "Each mode trains a different speaking skill. You can switch anytime."),
                 font=theme.font(9), bg=p["bg"], fg=p["text_muted"]).pack(
            anchor="w", padx=20, pady=(0, 12))

        _GROUPS = [
            (t("library.group_encounter", "Patient encounters"), [
                ("Patient Encounter", t("library.encounter_desc",
                    "Full history-taking — graded on ICE, empathy, clinical structure")),
                ("Exam & Diagnostic", t("library.exam_desc",
                    "Scored on OSCE / OET rubrics; timed stations")),
            ]),
            (t("library.group_interview", "Interview & presentation"), [
                ("Residency Interview", t("library.interview_desc",
                    "US IMG-specific questions; scored on communication rubric")),
                ("Lecture Teach-back", t("library.teachback_desc",
                    "Present a case or topic back to test clarity and register")),
            ]),
            (t("library.group_drills", "Skill drills & free conversation"), [
                ("Free English Lounge", t("library.lounge_desc",
                    "Low-stakes free conversation — confidence without a rubric")),
                ("Survival English", t("library.survival_desc",
                    "Random real-life situations + accent & speed listening training")),
                ("Custom Scenario", t("library.custom_desc",
                    "Build your own case or paste in any situation")),
            ]),
        ]

        for group_title, items in _GROUPS:
            group = tk.Frame(body, bg=p["surface"], relief=tk.FLAT, bd=0,
                             highlightbackground=p["border"], highlightthickness=1)
            group.pack(fill=tk.X, padx=20, pady=(0, 10))
            tk.Label(group, text=group_title,
                     font=theme.font(10, "bold"), bg=p["surface"], fg=p["primary"]).pack(
                anchor="w", padx=12, pady=(8, 2))
            for name, desc in items:
                row = tk.Frame(group, bg=p["surface"])
                row.pack(fill=tk.X, padx=12, pady=2)
                tk.Label(row, text=f"• {name}",
                         font=theme.font(9, "bold"), bg=p["surface"], fg=p["text"]).pack(
                    anchor="w")
                tk.Label(row, text=f"  {desc}",
                         font=theme.font(8), bg=p["surface"], fg=p["text_muted"],
                         wraplength=520, justify=tk.LEFT).pack(anchor="w")
            tk.Frame(group, bg=p["bg"], height=6).pack(fill=tk.X)

        # Differentiator callout
        diff_frame = tk.Frame(body, bg="#eff6ff", relief=tk.FLAT, bd=0,
                              highlightbackground="#bfdbfe", highlightthickness=1)
        diff_frame.pack(fill=tk.X, padx=20, pady=(4, 16))
        tk.Label(diff_frame,
                 text=t("library.differentiator",
                         "Clinical modes remember mistakes and schedule review · "
                         "everyday modes track conversation growth separately · "
                         "all modes keep longitudinal practice evidence"),
                 font=theme.font(8, "italic"), bg="#eff6ff", fg=p["info_ink"],
                 wraplength=540, justify=tk.LEFT).pack(anchor="w", padx=12, pady=8)

        ttk.Button(body, text=t("library.close", "Close"),
                   command=dlg.destroy).pack(pady=(0, 16))

    # ── Refresh all widgets ───────────────────────────────────────────────────

    def refresh(self) -> None:
        total_analyzed = self._refresh_hero()
        is_demo = queries.get_setting("voice_backend", "gemini") == "demo"
        # UI-16 DashStage: NEW (no sessions) and DEMO both skip Mission/SRS
        # actions and every insight group — the hero alone is the guidance.
        # Empty analytics/vocabulary/matplotlib panels also add noticeable
        # first-launch work while teaching a new learner nothing.
        if total_analyzed == 0 or is_demo:
            self._hide_action_cards()
            return
        self._refresh_import_card()
        self._refresh_presentation_nudge()
        self._layout_action_cards()
        self._refresh_confidence_card()
        self._refresh_profile_and_genome()
        self._refresh_progress_report()
        self._refresh_guided_path()
        self._refresh_roadmap()
        self._refresh_vocabulary()
        self._apply_insight_default_expand(total_analyzed)
        if self._ensure_trend_chart():
            clinical = queries.list_clinical_sessions(limit=20)
            self._draw_trend(list(reversed(clinical)))
        if self._ensure_category_chart():
            sessions = queries.list_sessions(limit=100)
            self._draw_categories(sessions)

    def _refresh_hero(self) -> int:
        p = theme.PALETTE
        is_demo = queries.get_setting("voice_backend", "gemini") == "demo"
        streak = queries.get_streak()
        # A streak that counts through yesterday but not today is *at risk*:
        # say so explicitly (loss aversion) instead of showing a static trophy.
        # Not while touring the demo though — a streak built on scripted
        # content isn't worth loss-aversion pressure (§3.5).
        try:
            practiced_today = queries.has_session_today()
        except Exception:
            practiced_today = True
        self._streak_num.config(text=f"🔥 {streak}" if streak else "0")
        if streak == 0:
            self._streak_num.config(fg=p["text_subtle"])
            self._streak_hint.config(
                text=t("dash.streak_none_hint", "Complete a session to start one!"),
                fg=p["text_muted"])
        elif is_demo or practiced_today:
            self._streak_num.config(fg=p["accent"])
            self._streak_hint.config(
                text=t("dash.streak_keep_hint", "Keep it going!"),
                fg=p["text_muted"])
        else:
            self._streak_num.config(fg=p["accent_hover"])
            self._streak_hint.config(
                text=t("dash.streak_at_risk_hint", "Practice today to keep it!"),
                fg=p["accent_hover"])

        stats = queries.get_error_item_stats()
        due = queries.get_due_count()
        total_analyzed = queries.get_total_sessions_analyzed()

        # The mission card and the three-step preview already explain the first
        # action. The old yellow banner duplicated the CTA and incorrectly
        # promised a five-minute scored case.
        self._toggle_first_run_banner(False)
        self._refresh_winback_banner(total_analyzed)
        self._apply_first_run_layout(total_analyzed == 0)

        is_first_run = total_analyzed == 0
        if is_first_run:
            self._hero.columnconfigure(2, minsize=0)
            self._hero_divider.grid_remove()
            self._streak_box.grid_remove()
            self._browse_modes_btn.pack_forget()
            self._demo_replay_btn.pack_forget()
            self._demo_survival_line.pack_forget()
            self._mission_label.config(
                text=t("dash.first_mission_label", "YOUR FIRST 2-MINUTE WARM-UP"))
        else:
            self._hero.columnconfigure(2, minsize=180)
            self._hero_divider.grid()
            self._streak_box.grid()
            if not self._browse_modes_btn.winfo_manager():
                self._browse_modes_btn.pack(side=tk.LEFT, padx=(8, 0), pady=4)
            self._mission_label.config(
                text=t("dash.todays_mission", "TODAY'S 5-MINUTE CLINICAL MISSION"))

        self._stat_frames["sessions"].config(text=str(total_analyzed))
        self._stat_frames["active"].config(text=str(stats.get("active", 0)))
        self._stat_frames["mastered"].config(text=str(stats.get("mastered", 0)))
        self._stat_frames["due"].config(text=str(due))

        # The demo dashboard tells demo truth (§3.5, §3.6): while touring, the
        # hero speaks about tour progress — not a clinical mission the demo
        # cannot deliver (build_daily_mission() itself stays untouched; the
        # gate lives here so live logic keeps one code path).
        if is_demo and not is_first_run:
            self._today_btn_action = "session"
            self._demo_replay_btn.pack_forget()
            self._demo_survival_line.pack_forget()
            from app.analysis import demo_tour
            done, total = demo_tour.tour_progress()
            if demo_tour.is_tour_complete():
                self._mission_label.config(
                    text=t("dash.demo_finished_label", "DEMO TOUR — COMPLETE"))
                self._rec_reason_label.config(text=t(
                    "dash.demo_finished",
                    "Demo finished — everything from here runs on your real voice."))
                self._today_btn.config(text="🔓  " + t("dash.demo_unlock_cta", "Unlock with my free key"))
                self._today_btn_action = "unlock"
                self._demo_replay_btn.pack(side=tk.LEFT, padx=(12, 0), pady=4)
                self._demo_survival_line.pack(anchor="w", pady=(4, 0))
            else:
                from app.voice.mock_client import DEMO_CASES
                next_id = demo_tour.get_first_unseen_demo_case_id()
                next_case = next((c for c in DEMO_CASES if c["id"] == next_id), None)
                label = next_case["label"] if next_case else next_id
                self._mission_label.config(text=t(
                    "dash.demo_tour_label", "DEMO TOUR — PATIENT {n} OF {total}",
                    n=done + 1, total=total))
                self._rec_reason_label.config(text=label)
                system, case_id = demo_tour.DEMO_CASE_PATIENT_FILE.get(
                    next_id, ("cardio", "cardio_001"))
                self._current_rec = {
                    "route": {"tab": "encounter", "system": system, "case_id": case_id},
                }
                self._today_btn.config(
                    text="▶  " + t("dash.demo_next_cta", "Meet the next patient"))
            self._cost_label.config(text="")
            return total_analyzed

        self._today_btn_action = "session"
        self._demo_replay_btn.pack_forget()
        self._demo_survival_line.pack_forget()

        # Recommendation card
        try:
            rec = queries.get_daily_mission()
            self._current_rec = rec
            if is_first_run:
                title = t("dash.first_mission_title", "2-minute warm-up chat")
                reason = t(
                    "dash.first_mission_reason",
                    "A low-pressure first conversation to get comfortable. "
                    "No score and no preparation.",
                )
            else:
                title = rec.get("title")
                reason = rec.get("reason", "")
            self._rec_reason_label.config(text=f"{title}: {reason}" if title else reason)
            cta = (t("dash.first_mission_cta", "Start the warm-up")
                   if is_first_run else rec.get("cta", "Start a session"))
            self._today_btn.config(text=f"▶  {cta}")
        except Exception:
            self._rec_reason_label.config(text="Ready for another session today?")
            self._today_btn.config(text="▶  Start a session")

        # Weekly cost
        try:
            weekly = queries.get_weekly_cost()
            if weekly > 0:
                self._cost_label.config(text=f"This week's API usage: ${weekly:.2f}")
            else:
                self._cost_label.config(text="")
        except Exception:
            self._cost_label.config(text="")
        return total_analyzed

    # ── Confidence-this-week card ─────────────────────────────────────────────

    def _refresh_confidence_card(self) -> None:
        p = theme.PALETTE
        try:
            total_analyzed = queries.get_total_sessions_analyzed()
            if total_analyzed == 0:
                self._confidence_card.pack_forget()
                return

            trend = queries.get_confidence_trend(days=7)
            tw = trend.get("this_week") or {}
            pw = trend.get("prior_week") or {}

            if not tw:
                self._confidence_card.pack_forget()
                return

            minutes = tw.get("total_speaking_minutes", 0)
            sessions = tw.get("session_count", 0)
            body = t(
                "confidence.card_body",
                "You spoke {min} min across {n} session(s) this week.",
                min=round(minutes, 0) if minutes else "—",
                n=sessions,
            )
            self._confidence_body_lbl.config(text=body)

            # Deltas vs prior week
            deltas = []
            def _pct_delta(key_this, key_prior, lower_is_better=False):
                v_now = tw.get(key_this)
                v_prev = pw.get(key_prior)
                if v_now is None or v_prev is None or v_prev == 0:
                    return None
                pct = round((v_now - v_prev) / v_prev * 100)
                if lower_is_better:
                    pct = -pct
                return pct

            wpm_delta = _pct_delta("avg_wpm", "avg_wpm")
            if wpm_delta is not None and wpm_delta > 0:
                deltas.append(t("confidence.delta_wpm", "words/min ↑ {pct}%", pct=wpm_delta))
            filler_delta = _pct_delta("avg_filler_rate", "avg_filler_rate", lower_is_better=True)
            if filler_delta is not None and filler_delta > 0:
                deltas.append(t("confidence.delta_filler", "hesitation ↓ {pct}%", pct=filler_delta))
            elif filler_delta is not None and filler_delta < 0:
                # Neutral phrasing — never shame a regression
                pass

            # Empty rows collapse instead of reserving blank lines above the
            # share button.
            def _set_optional(lbl: tk.Label, text: str) -> None:
                lbl.config(text=text)
                if text:
                    lbl.pack(anchor="w", padx=14, pady=(0, 4),
                             before=self._share_row)
                else:
                    lbl.pack_forget()

            _set_optional(self._confidence_delta_lbl,
                          "  ".join(deltas) if deltas else "")
            self._confidence_delta_lbl.config(
                fg=p["success"] if deltas else p["text_muted"])

            mastered = queries.get_mastered_this_week(days=7)
            _set_optional(
                self._confidence_graduated_lbl,
                t("confidence.graduated", "Errors graduated this week: {n}", n=mastered)
                if mastered > 0 else "")

            self._confidence_card.pack(
                fill=tk.X, pady=(10, 0), before=self._trends_chart_header,
            )
        except Exception:
            pass

    def _share_week_card(self) -> None:
        from tkinter import filedialog, messagebox
        try:
            trend = queries.get_confidence_trend(days=7)
            tw = trend.get("this_week") or {}
            stats = queries.get_error_item_stats()
            streak = queries.get_streak()
            # PNG is the default: an image card is what actually gets posted
            # to KakaoTalk/WhatsApp/Reddit — text stays available for e-mail.
            path = filedialog.asksaveasfilename(
                defaultextension=".png",
                filetypes=[("PNG image", "*.png"), ("Text file", "*.txt")],
                initialfile=f"medvoice-week-{date.today().isoformat()}.png",
                title=t("confidence.share_save_title", "Save weekly confidence card"),
            )
            if not path:
                return
            if path.lower().endswith(".txt"):
                from app.export.share_report import build_weekly_confidence_card
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(build_weekly_confidence_card(tw, stats, streak))
            else:
                from app.export.share_card_image import render_weekly_card
                render_weekly_card(tw, stats, streak, path)
            messagebox.showinfo(
                t("confidence.share_saved_title", "Saved"),
                t("confidence.share_saved_body", "Weekly card saved to {path}", path=path),
            )
        except Exception as exc:
            from tkinter import messagebox
            messagebox.showerror("Share card error", str(exc))

    def _refresh_profile_and_genome(self) -> None:
        for frame in (self._diagnostic_frame, self._genome_frame):
            for child in frame.winfo_children():
                child.destroy()

        try:
            profile = queries.get_diagnostic_profile()
        except Exception:
            profile = {"has_profile": False, "summary": "Diagnostic profile unavailable.", "priorities": []}
        from app.ui import coach
        diag_title = tk.Label(
            self._diagnostic_frame, text=t("dashboard.diagnostic_profile", "Your snapshot"),
            font=theme.font(10, "bold"), bg="#ffffff", fg="#111827",
        )
        diag_title.pack(anchor="w", padx=10, pady=(8, 2))
        coach.attach_tooltip(diag_title, t("dash.diag_tip",
            "A short summary of your strengths and gaps from recent sessions."))
        tk.Label(
            self._diagnostic_frame, text=profile.get("summary", ""),
            font=theme.font(9), bg="#ffffff", fg="#374151",
            wraplength=390, justify=tk.LEFT,
        ).pack(anchor="w", padx=10, pady=(0, 4))
        priorities = profile.get("priorities") or []
        for item in priorities[:3]:
            tk.Label(
                self._diagnostic_frame, text=f"- {item}",
                font=theme.font(8), bg="#ffffff", fg="#6b7280",
                wraplength=390, justify=tk.LEFT,
            ).pack(anchor="w", padx=16, pady=1)

        try:
            genome = queries.get_mistake_genome()
        except Exception:
            genome = {"headline": "Mistake Genome unavailable", "advice": "", "top_categories": []}
        genome_title = tk.Label(
            self._genome_frame, text=t("dashboard.mistake_genome", "Your common mistakes"),
            font=theme.font(10, "bold"), bg="#ffffff", fg="#111827",
        )
        genome_title.pack(anchor="w", padx=10, pady=(8, 2))
        coach.attach_tooltip(genome_title, t("dash.genome_tip",
            "The error types that show up most across your sessions, so you know "
            "what to focus on."))
        tk.Label(
            self._genome_frame, text=genome.get("headline", ""),
            font=theme.font(9, "bold"), bg="#ffffff", fg="#7c2d12",
            wraplength=390, justify=tk.LEFT,
        ).pack(anchor="w", padx=10, pady=(0, 2))
        tk.Label(
            self._genome_frame, text=genome.get("advice", ""),
            font=theme.font(8), bg="#ffffff", fg="#6b7280",
            wraplength=390, justify=tk.LEFT,
        ).pack(anchor="w", padx=10, pady=(0, 6))
        for cat in (genome.get("top_categories") or [])[:3]:
            tk.Label(
                self._genome_frame,
                text=f"{cat.get('label')}: {cat.get('percentage')}%",
                font=theme.font(8), bg="#ffffff", fg="#374151",
            ).pack(anchor="w", padx=16, pady=1)

        # UI-16: 7-day recurrence trend for the dominant category — is it
        # actually getting better, or just showing up in a smaller snapshot?
        try:
            trend = queries.get_mistake_genome_trend(days=7)
        except Exception:
            trend = {"category": None, "direction": None}
        if trend.get("category") and trend.get("direction"):
            arrow = {"up": "▲", "down": "▼", "flat": "→"}[trend["direction"]]
            color = {"up": "#b91c1c", "down": "#166534", "flat": "#6b7280"}[trend["direction"]]
            tk.Label(
                self._genome_frame,
                text=t("dash.genome_trend", "{label} {arrow} {delta:+.1f}pp vs prior week",
                       label=trend["label"], arrow=arrow, delta=trend["delta_pct"]),
                font=theme.font(8, "bold"), bg="#ffffff", fg=color,
            ).pack(anchor="w", padx=10, pady=(2, 8))

    def _refresh_guided_path(self) -> None:
        for child in self._guided_frame.winfo_children():
            child.destroy()
        try:
            path = queries.get_beginner_guided_path()
        except Exception:
            path = {"completed": 0, "total": 0, "percentage": 0, "steps": []}
        self._guided_progress_label.config(
            text=f"{path.get('completed', 0)}/{path.get('total', 0)} complete"
        )
        steps = path.get("steps") or []
        if not steps:
            tk.Label(
                self._guided_frame, text="Guided path unavailable.",
                bg="#f9fafb", fg="#6b7280", font=theme.font(9),
            ).pack(anchor="w", padx=4, pady=4)
            return
        cols = 4
        for col in range(cols):
            self._guided_frame.columnconfigure(col, weight=1, uniform="guided")
        colors = {
            "Done": ("#ecfdf5", "#047857"),
            "Next": ("#eff6ff", "#1d4ed8"),
            "Locked": ("#f8fafc", "#64748b"),
        }
        for idx, step in enumerate(steps[:7]):
            status = step.get("status", "Locked")
            bg, fg = colors.get(status, ("#ffffff", "#374151"))
            card = tk.Frame(self._guided_frame, bg=bg, relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
            card.grid(row=idx // cols, column=idx % cols, sticky="nsew", padx=3, pady=3)
            tk.Label(card, text=status.upper(), font=theme.font(7, "bold"),
                     bg=bg, fg=fg).pack(anchor="w", padx=6, pady=(5, 0))
            tk.Label(card, text=step.get("title", ""), font=theme.font(8, "bold"),
                     bg=bg, fg="#111827", wraplength=190, justify=tk.LEFT).pack(
                anchor="w", padx=6, pady=(2, 0))
            tk.Label(card, text=step.get("target", ""), font=theme.font(7),
                     bg=bg, fg="#475569", wraplength=190, justify=tk.LEFT).pack(
                anchor="w", padx=6, pady=(2, 4))
            if status != "Done":
                is_demo = queries.get_setting("voice_backend", "gemini") == "demo"
                ttk.Button(
                    card, text="🔒 Start" if is_demo else "Start",
                    command=lambda s=step: self._launch_skill(s),
                ).pack(anchor="w", padx=6, pady=(0, 6))

    def _refresh_progress_report(self) -> None:
        for child in self._progress_frame.winfo_children():
            child.destroy()
        try:
            report = queries.get_progress_report()
        except Exception:
            report = {"headline": "Progress report unavailable", "summary": "", "bullets": []}

        header = tk.Frame(self._progress_frame, bg="#ffffff")
        header.pack(fill=tk.X, padx=10, pady=(8, 2))
        tk.Label(
            header, text=t("dashboard.progress_evidence", "Progress Evidence"),
            font=theme.font(10, "bold"), bg="#ffffff", fg="#111827",
        ).pack(side=tk.LEFT)
        ttk.Button(
            header, text=t("dashboard.copy_report", "Copy Report"), command=self._copy_progress_report
        ).pack(side=tk.RIGHT)

        tk.Label(
            self._progress_frame, text=report.get("headline", ""),
            font=theme.font(9, "bold"), bg="#ffffff", fg="#14532d",
            wraplength=760, justify=tk.LEFT,
        ).pack(anchor="w", padx=10, pady=(0, 2))
        tk.Label(
            self._progress_frame, text=report.get("summary", ""),
            font=theme.font(8), bg="#ffffff", fg="#475569",
            wraplength=760, justify=tk.LEFT,
        ).pack(anchor="w", padx=10, pady=(0, 4))
        for bullet in (report.get("bullets") or [])[:3]:
            tk.Label(
                self._progress_frame, text=f"- {bullet}",
                font=theme.font(8), bg="#ffffff", fg="#374151",
                wraplength=760, justify=tk.LEFT,
            ).pack(anchor="w", padx=16, pady=1)

    def _copy_progress_report(self) -> None:
        try:
            from app.analysis.progress_report import format_progress_report
            text = format_progress_report(queries.get_progress_report())
            self.frame.clipboard_clear()
            self.frame.clipboard_append(text)
        except Exception:
            return

    def _refresh_roadmap(self) -> None:
        for child in self._roadmap_frame.winfo_children():
            child.destroy()
        try:
            cards = queries.get_us_english_roadmap(max_items=4)
        except Exception:
            cards = []
        if not cards:
            tk.Label(
                self._roadmap_frame,
                text="Finish one session and this roadmap will adapt to your scores.",
                bg="#f9fafb", fg="#6b7280", font=theme.font(9),
            ).pack(anchor="w", padx=4, pady=4)
            return

        for col in range(4):
            self._roadmap_frame.columnconfigure(col, weight=1, uniform="roadmap")

        colors = {
            "Due now": ("#fff7ed", "#9a3412"),
            "Start here": ("#eff6ff", "#1d4ed8"),
            "Needs attention": ("#fef2f2", "#b91c1c"),
            "Build next": ("#f0fdf4", "#166534"),
            "Maintain": ("#f8fafc", "#475569"),
        }

        for idx, card in enumerate(cards):
            status = card.get("status", "Build next")
            bg, fg = colors.get(status, ("#ffffff", "#374151"))
            panel = tk.Frame(self._roadmap_frame, bg=bg, relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
            panel.grid(row=0, column=idx, sticky="nsew", padx=4, pady=4)

            tk.Label(
                panel, text=status.upper(), font=theme.font(7, "bold"),
                bg=bg, fg=fg,
            ).pack(anchor="w", padx=8, pady=(6, 0))
            tk.Label(
                panel, text=card.get("title", "Practice"),
                font=theme.font(9, "bold"), bg=bg, fg="#111827",
                wraplength=180, justify=tk.LEFT,
            ).pack(anchor="w", padx=8, pady=(2, 0))
            tk.Label(
                panel, text=card.get("target", ""),
                font=theme.font(8), bg=bg, fg="#374151",
                wraplength=180, justify=tk.LEFT,
            ).pack(anchor="w", padx=8, pady=(2, 0))
            tk.Label(
                panel, text=card.get("reason", ""),
                font=theme.font(8, "italic"), bg=bg, fg="#6b7280",
                wraplength=180, justify=tk.LEFT,
            ).pack(anchor="w", padx=8, pady=(4, 4))
            is_demo = queries.get_setting("voice_backend", "gemini") == "demo"
            cta = card.get("cta", "Start")
            ttk.Button(
                panel, text=("🔒 " + cta) if is_demo else cta,
                command=lambda c=card: self._launch_skill(c),
            ).pack(anchor="w", padx=8, pady=(0, 8))

    def _launch_skill(self, card: dict) -> None:
        # Roadmap/guided-path cards route to live-only surfaces the demo
        # can't deliver (they all collapse into the same 3 scripted
        # patients) — badge them 🔒 → the unlock sheet instead (§3.5), which
        # doubles as passive discovery of the full library.
        if queries.get_setting("voice_backend", "gemini") == "demo":
            from app.ui import unlock_sheet
            unlock_sheet.open_unlock_dialog(self.frame, everyday=False, source="dashboard")
            return
        if self._on_start_skill:
            self._on_start_skill(card)

    def _refresh_vocabulary(self) -> None:
        from app.analysis.vocabulary_tracker import calculate_vocabulary_coverage
        transcripts = queries.get_all_clinical_transcripts()
        cov = calculate_vocabulary_coverage(transcripts)
        
        pct = cov["percentage"]
        used = cov["used_count"]
        total = cov["total_count"]
        
        self.vocab_progress_var.set(pct)
        self.vocab_label.config(text=f"{used} / {total} ({pct}%)")
        
        self.unlocked_text.config(state=tk.NORMAL)
        self.unlocked_text.delete("1.0", tk.END)
        for item in reversed(cov["unlocked"]):
            self.unlocked_text.insert(tk.END, f"• {item['layman_term']} ({item['jargon']})\n")
        self.unlocked_text.config(state=tk.DISABLED)
        
        self.locked_text.config(state=tk.NORMAL)
        self.locked_text.delete("1.0", tk.END)
        for item in cov["locked"]:
            self.locked_text.insert(tk.END, f"• {item['layman_term']} ({item['category']})\n")
        self.locked_text.config(state=tk.DISABLED)

    # ── Charts (unchanged logic, resized) ─────────────────────────────────────

    def _draw_trend(self, sessions: list[dict]) -> None:
        self.ax.clear()
        self._style_axes(self.ax)

        from app.analysis.score_domains import clinical_sessions
        all_sessions = sessions or []
        sessions = clinical_sessions(all_sessions)

        if not sessions:
            message = (
                "Everyday Survival scores are kept separate from clinical trends."
                if any(s.get("mode") == "survival" for s in all_sessions)
                else "No clinical session data available."
            )
            self.ax.text(0.5, 0.5, message,
                         ha='center', va='center', fontsize=10,
                         color=theme.PALETTE["text_subtle"])
            self.figure.tight_layout(pad=1.0)
            self.canvas.draw()
            return

        dates = []
        metrics = {
            "grammar": [],
            "medical_accuracy": [],
            "clinical_reasoning": [],
            "professionalism": [],
            "fluency": []
        }

        for s in sessions:
            try:
                analysis = json.loads(s.get("raw_claude_response") or "{}")
                scores = analysis.get("overall_scores", {})
                if not scores:
                    continue
                try:
                    from datetime import timezone, datetime
                    dt = datetime.fromisoformat(s.get("created_at", ""))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    date_str = dt.astimezone().strftime("%m-%d")
                except Exception:
                    date_str = s.get("created_at", "")[5:10] if s.get("created_at") else f"S{s.get('id')}"
                dates.append(date_str)

                metrics["grammar"].append(scores.get("grammar"))
                metrics["medical_accuracy"].append(scores.get("medical_accuracy"))
                metrics["clinical_reasoning"].append(scores.get("clinical_reasoning"))
                metrics["professionalism"].append(scores.get("professionalism"))
                fluency_score = scores.get("fluency")
                if fluency_score is None:
                    fluency_score = scores.get("communication_fluency")
                metrics["fluency"].append(fluency_score)
            except Exception:
                continue

        if not dates:
            self.ax.text(0.5, 0.5, "No scored sessions yet.",
                         ha='center', va='center', fontsize=12, color='gray')
            self.figure.tight_layout(pad=1.0)
            self.canvas.draw()
            return

        x = range(len(dates))
        colors = {
            "grammar": "#3b82f6",
            "medical_accuracy": "#ef4444",
            "clinical_reasoning": "#8b5cf6",
            "professionalism": "#10b981",
            "fluency": "#f59e0b",
        }
        labels = {
            "grammar": "Grammar",
            "medical_accuracy": "Medical Accuracy",
            "clinical_reasoning": "Clinical Reasoning",
            "professionalism": "Professionalism",
            "fluency": "Fluency",
        }

        plotted_any = False
        for key, vals in metrics.items():
            x_valid = [i for i, v in enumerate(vals) if v is not None]
            y_valid = [v for v in vals if v is not None]
            if x_valid:
                self.ax.plot(x_valid, y_valid, marker='o', linestyle='-',
                             linewidth=2, markersize=4.5,
                             color=colors[key], label=labels[key])
                plotted_any = True

        p = theme.PALETTE
        self.ax.set_ylim(0, 10.5)
        self.ax.set_ylabel(t("dashboard.chart_y_axis", "Score (0-10)"),
                           fontsize=8, color=p["text_muted"])
        self.ax.set_title(
            t("dashboard.chart_trends_title", "Recent Performance Trends (Last 20 Sessions)"),
            fontsize=10, loc="left", color=p["text"], fontweight="bold", pad=10)
        self.ax.set_xticks(x)
        self.ax.set_xticklabels(dates)
        if plotted_any:
            self.ax.legend(loc='lower right', fontsize=8, frameon=False,
                           labelcolor=p["text_muted"], handlelength=1.4)
        self.ax.grid(True, axis="y", color="#eef0f3", linewidth=0.9)
        self.ax.grid(False, axis="x")
        self.ax.set_axisbelow(True)
        self.figure.tight_layout(pad=1.0)
        self.canvas.draw()

    def _draw_categories(self, sessions: list[dict]) -> None:
        from app.analysis.l1_stats import aggregate_categories, CATEGORY_LABELS

        ax = self.ax_cat
        ax.clear()
        self._style_axes(ax)
        p = theme.PALETTE
        counts = aggregate_categories(sessions)
        if not counts:
            ax.text(0.5, 0.5,
                    "No tagged corrections yet — newly analysed sessions will appear here.",
                    ha='center', va='center', fontsize=10,
                    color=p["text_subtle"])
            ax.set_xticks([])
            ax.set_yticks([])
            self.figure_cat.tight_layout(pad=1.0)
            self.canvas_cat.draw()
            return

        keys = list(counts.keys())[:8][::-1]
        labels = [CATEGORY_LABELS.get(k, k) for k in keys]
        values = [counts[k] for k in keys]
        ax.barh(labels, values, color=p["primary_bright"], height=0.55, zorder=2)
        for i, v in enumerate(values):
            ax.text(v, i, f" {v}", va='center', fontsize=8,
                    color=p["text_muted"])
        ax.set_xlabel(t("dashboard.chart_corrections_x_axis", "Corrections"),
                      fontsize=8, color=p["text_muted"])
        ax.set_title(t("dashboard.chart_corrections_title", "Where your English errors cluster (patterns shaped by your first language)"),
                     fontsize=10, loc="left", color=p["text"],
                     fontweight="bold", pad=16)
        ax.grid(True, axis='x', color="#eef0f3", linewidth=0.9)
        ax.grid(False, axis='y')
        ax.set_axisbelow(True)
        self.figure_cat.tight_layout(pad=1.0)
        self.canvas_cat.draw()
