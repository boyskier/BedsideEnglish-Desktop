import json
import os
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from typing import Optional

import config
from app.analysis import score_scale
from app.db.queries import get_setting, save_docx_path


class FeedbackWindow:
    def __init__(self, parent: tk.Widget, session: dict, analysis: dict,
                 on_practice_again=None, on_close=None, on_try_another_demo=None):
        self.session = session
        self.analysis = analysis
        from app.analysis.score_domains import is_everyday_session
        self._everyday = is_everyday_session(session)
        self._on_practice_again = on_practice_again
        self._on_close_cb = on_close
        self._on_try_another_demo_cb = on_try_another_demo
        self._parent = parent
        # Guards the auto-decision-screen-after-close: suppressed once the
        # user has already been routed (try-another / decision screen) so the
        # close handler doesn't show it a second time for the same session.
        self._demo_next_shown = False

        from app.i18n import t
        self.win = tk.Toplevel(parent)
        self.win.title(t("feedback.title", "Session Feedback"))
        try:
            dpi = max(72, round(self.win.winfo_fpixels("1i")))
            dpi_scale = dpi / 96.0
        except Exception:
            dpi_scale = 1.0

        w, h = map(int, config.FEEDBACK_WINDOW_SIZE.split("x"))
        from app.ui import dialogs as _dialogs
        self.win.resizable(True, True)
        _dialogs.place_window(self.win, parent, w, h, scale=dpi_scale)
        self.win.protocol("WM_DELETE_WINDOW", self._on_destroy)

        # Shared branded header — the same brand-blue banner every popup uses.
        from app.ui import dialogs
        dialogs.banner(
            self.win, dpi_scale,
            t("feedback.title", "Session Feedback"),
            subtitle=t("feedback.header_subtitle",
                       "Your results for this session — scores, corrections, and what to practice next."),
        )

        # Keyless-demo framing: a persistent banner so the user never mistakes the
        # limited demo for the limits of the app.
        self._is_demo = bool(analysis.get("_demo"))
        if self._is_demo:
            self._build_demo_banner(self.win)

        # Nursing sessions only ({} otherwise): the card data is rebuilt from
        # the case snapshot, the analysis response and the transcript, so the
        # live finish and a History reopen draw the identical card.
        self._nursing_card = self._load_nursing_card()

        # UI-17: six-group accordion (docs/parity/specs/UI-17.md), replacing the
        # old eleven-tab Notebook. Declaration order in feedback_layout.FeedbackSection
        # IS display order — English-first groups lead, CLINICAL sits at the tail.
        from app.ui import feedback_layout as fl
        self._fl = fl
        self._expansion = fl.FeedbackExpansionState(fl.default_expanded_sections())
        self._accordion_cards: dict = {}
        self._self_assessment_saved = bool(self._saved_self_scores())
        self._soap_saved = bool((self.session.get("student_soap_note") or "").strip())

        # UI-27: each correction's `decision` field is already stamped by
        # feedback_engine.run_analysis() at finalize time (fresh sessions) — or
        # absent (sessions saved before this migration, or the demo path,
        # which never runs that stamping step), which correctly defaults to
        # PENDING. Either way this dict is the single source of truth the FIX
        # group reads and writes for the life of this window.
        from app.analysis import correction_triage as ctriage
        self._ctriage = ctriage
        self._corrections = self.analysis.get("corrections") or []
        self._correction_decisions = {
            ctriage.decision_key(c): c.get("decision", ctriage.PENDING)
            for c in self._corrections if isinstance(c, dict)
        }
        self._correction_predictions: dict[str, str] = {}

        # Bottom action bar — shared surface + hairline rule (see app.ui.dialogs).
        # Built before the scrolling body so pack gives it its space first: a
        # short window shrinks the results, never the buttons that close it.
        action_bar = dialogs.action_bar(self.win)

        self._build_top_of_screen(self.win)

        # The results fill the window's width (a fixed-width column inside a
        # wide window read like a phone screen), and the mouse wheel is bound
        # only while the pointer is over them — a window-global binding kept
        # scrolling a destroyed canvas after this window closed.
        from app.ui.widgets import ScrollableFrame
        scroll = ScrollableFrame(self.win, bg=self.win.cget("bg"))
        scroll.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self._sections_frame = scroll.scrollable_frame

        self._render_sections()

        if self._is_demo:
            # Under demo mode, only show the two requested buttons:
            # 1. Try another demo case
            # 2. See what unlocks → the decision screen (demo_next_dialog)
            def _try_another():
                self._demo_next_shown = True
                self._on_destroy()
                if self._on_try_another_demo_cb:
                    self._on_try_another_demo_cb()

            dialogs.button(
                action_bar, t("demo.try_another", "Try another demo case"),
                _try_another, variant="neutral", scale=dpi_scale,
            ).pack(side=tk.LEFT, padx=6, pady=6)

            dialogs.button(
                action_bar,
                t("demo.see_what_unlocks", "See what unlocks →"),
                self._open_demo_next, variant="primary", scale=dpi_scale,
            ).pack(side=tk.RIGHT, padx=6, pady=6)
        else:
            # Two rows, so nothing is ever clipped off the right edge at a
            # normal window width: what to do next (practice, tutor, close) on
            # top, and the file/export actions beneath.
            main_row = tk.Frame(action_bar, bg=action_bar.cget("bg"))
            main_row.pack(fill=tk.X)
            export_row = tk.Frame(action_bar, bg=action_bar.cget("bg"))
            export_row.pack(fill=tk.X)

            # Packed first so it keeps its place however narrow the window is.
            ttk.Button(main_row, text=t("feedback.close", "Close"), command=self._on_destroy).pack(side=tk.RIGHT, padx=6, pady=(6, 2))

            # "Practice again" — keep window open so user can still review corrections
            corrections = analysis.get("corrections") or []
            if corrections and on_practice_again:
                dialogs.button(
                    main_row,
                    t("feedback.practice_corrections", "↩  Practice these {n} corrections", n=len(corrections)),
                    self._practice_again, variant="accent", scale=dpi_scale,
                ).pack(side=tk.LEFT, padx=6, pady=(6, 2))

            # UI-22: the Speaking Tutor/English Coach now covers everyday
            # sessions too (its own title/opener already adapt to domain) —
            # unlike the old Socratic-clinical debrief this replaced, it is
            # no longer clinical-only.
            ttk.Button(
                main_row,
                text=(t("feedback.coach", "English Coach") if self._everyday
                      else t("feedback.debrief", "Speaking Tutor")),
                command=self._open_debrief,
            ).pack(side=tk.LEFT, padx=4, pady=(6, 2))

            ttk.Button(export_row, text=t("feedback.export_anki", "Export Anki"), command=self._export_anki).pack(side=tk.LEFT, padx=(6, 4), pady=(2, 6))
            ttk.Button(export_row, text=t("feedback.save_docx", "Save Docx Report"), command=self._save_docx).pack(side=tk.LEFT, padx=4, pady=(2, 6))
            ttk.Button(export_row, text=t("feedback.copy_share", "Copy Share Card"), command=self._copy_share_card).pack(side=tk.LEFT, padx=4, pady=(2, 6))
            ttk.Button(export_row, text=t("feedback.share_image", "Save Card Image"), command=self._save_share_card_image).pack(side=tk.LEFT, padx=4, pady=(2, 6))

        # Auto-save docx if enabled
        if get_setting("auto_save_docx") == "true":
            self._auto_save_docx()

        # Funnel instrumentation: reaching this window IS the product's "aha"
        # moment. `first=True` marks activation; `demo` separates keyless demo
        # aha from the full-voice one. Counters only — no content.
        try:
            from app import telemetry
            from app.db.queries import set_setting
            first = get_setting("first_feedback_seen", "false") != "true"
            if first:
                set_setting("first_feedback_seen", "true")
            telemetry.track("feedback_viewed", demo=self._is_demo, first=first,
                            mode=session.get("mode"))
        except Exception:
            pass

    # ── UI-17 top-of-screen (outside every accordion group) ────────────────────

    def _build_top_of_screen(self, parent: tk.Widget) -> None:
        """docs/parity/specs/UI-17.md §"상단" — case name, AI-report entry point
        ②, then the one-time banner priority queue. OpenBookUsedBadge (UI-02)
        and PhrasebookRecapCard (UI-03) are not built yet, so this section
        degrades gracefully when their data is absent."""
        from app.i18n import t

        # The learner-facing case name, not the internal id ("found_001").
        case_name = str(self.session.get("case_name") or self.session.get("case_id") or "").strip()
        # One header row: the case on the left, the report entry point on the
        # right — stacking them cost a whole row of the results' height.
        head = tk.Frame(parent)
        head.pack(fill=tk.X, padx=12, pady=(8, 0))
        if not self._is_demo and self.analysis.get("summary_feedback"):
            ttk.Button(head, text=t("ai_report.entry_btn", "⚑ Report"),
                       command=self._report_summary_feedback).pack(side=tk.RIGHT)
        if case_name:
            tk.Label(head, text=case_name, font=("Segoe UI", 13, "bold"),
                     anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)

        self._banner_area = tk.Frame(parent)
        self._banner_area.pack(fill=tk.X)
        self._render_banner()

    def _is_live_session(self) -> bool:
        """Cost primer / reminder opt-in only make sense for a real voice
        session — a demo or a typed/imported transcript burned no API quota
        and has no "come back tomorrow" moment to earn."""
        backend = str(self.session.get("voice_backend") or "").lower()
        return not self._is_demo and backend not in ("demo", "imported")

    def _render_banner(self) -> None:
        for child in self._banner_area.winfo_children():
            child.destroy()
        from app.i18n import t
        from app.ui import coach

        if getattr(self, "_reminder_scheduled", False):
            self._render_dismissible_note(
                t("early.reminder_scheduled", "Reminder set — see you tomorrow!"))
            return

        locked = bool(self.analysis.get("evaluation_locked") or self._is_demo)
        live = self._is_live_session()
        banner = self._fl.active_feedback_banner(
            explainer_pending=not coach.seen(coach.KEY_FEEDBACK_EXPLAINER),
            cost_primer_pending=live and not locked and not coach.seen(coach.KEY_FIRST_COST_PRIMER),
            reminder_pending=live and not coach.seen(coach.KEY_REMINDER_OPTIN),
        )
        if getattr(self, "_banner_dismissed", False):
            banner = None
        if banner is None:
            return

        # "Seen" is recorded only once the banner actually reaches the screen —
        # marking all three up front would silently burn the two the queue
        # never showed (docs/parity/specs/UI-17.md §배너 우선순위 큐).
        if banner == self._fl.FeedbackBanner.EXPLAINER:
            coach.mark_seen(coach.KEY_FEEDBACK_EXPLAINER)
            self._render_dismissible_note(t(
                "coach.feedback_explainer",
                "👋 First feedback! Each group covers one thing — Overview is the "
                "big picture, Fix is what to correct, and nothing here is graded "
                "for real, it's practice."))
        elif banner == self._fl.FeedbackBanner.COST_PRIMER:
            coach.mark_seen(coach.KEY_FIRST_COST_PRIMER)
            self._render_dismissible_note(t(
                "early.cost_primer",
                "This analysis used a small amount of your free API quota — most "
                "learners can practice for weeks before it runs low."))
        else:
            from app.ui.feedback_subpanels import ReminderOptInCard
            card = ReminderOptInCard(
                self._banner_area, on_opt_in=self._on_reminder_opt_in,
                on_decline=self._on_reminder_decline, t=t,
            )
            card.pack(fill=tk.X, pady=(6, 0))

    def _render_dismissible_note(self, text: str) -> None:
        from app.ui import theme
        p = theme.PALETTE
        bar = tk.Frame(self._banner_area, bg=p["info_bg"], highlightbackground=p["border"],
                       highlightthickness=1)
        bar.pack(fill=tk.X, pady=(6, 0))
        tk.Label(bar, text=text, font=("Segoe UI", 9), bg=p["info_bg"], fg=p["info_ink"],
                 wraplength=680, justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X, expand=True,
                                                        padx=10, pady=6)
        dismiss = tk.Label(bar, text="✕", font=("Segoe UI", 10, "bold"), bg=p["info_bg"],
                           fg=p["info_ink"], cursor="hand2")
        dismiss.pack(side=tk.RIGHT, padx=(4, 8))
        dismiss.bind("<Button-1>", lambda e: self._dismiss_banner())

    def _dismiss_banner(self) -> None:
        self._banner_dismissed = True
        self._render_banner()

    def _on_reminder_opt_in(self) -> None:
        """Records the choice for INF-08's worker to read once it exists.
        INF-08 (background jobs + notifications) is still MISSING, so this
        does not yet schedule a real OS notification — see
        docs/parity/specs/UI-29.md #7."""
        from app.ui import coach
        from app.db.queries import set_setting
        coach.mark_seen(coach.KEY_REMINDER_OPTIN)
        set_setting("practice_reminder_enabled", "true")
        self._reminder_scheduled = True
        self._render_banner()

    def _on_reminder_decline(self) -> None:
        from app.ui import coach
        coach.mark_seen(coach.KEY_REMINDER_OPTIN)
        self._banner_dismissed = True
        self._render_banner()

    # ── UI-17 accordion groups ──────────────────────────────────────────────────

    def _render_sections(self) -> None:
        fl = self._fl
        sections = fl.feedback_sections(self._everyday)
        for section in sections:
            headline = self._section_headline(section)
            card = fl.FeedbackAccordionCard(
                self._sections_frame,
                title=self._section_title(section),
                headline=headline,
                expanded=self._expansion.is_expanded(section),
                on_toggle=lambda s=section: self._toggle_section(s),
            )
            card.pack(fill=tk.X, pady=6)
            self._accordion_cards[section] = card
            if self._expansion.is_expanded(section):
                self._render_section_body(section, card.body)

    def _toggle_section(self, section) -> None:
        self._expansion.toggle(section)
        card = self._accordion_cards[section]
        expanded = self._expansion.is_expanded(section)
        card.set_expanded(expanded)
        if expanded and not card.body.winfo_children():
            self._render_section_body(section, card.body)

    def _section_title(self, section) -> str:
        from app.i18n import t
        fl = self._fl
        defaults = {
            fl.FeedbackSection.OVERVIEW: "Overview",
            fl.FeedbackSection.FIX: "Fix & practice",
            fl.FeedbackSection.DELIVERY: "Delivery",
            fl.FeedbackSection.REFLECT: "Reflect & next",
            fl.FeedbackSection.TRANSCRIPT: "Transcript",
            fl.FeedbackSection.CLINICAL: "Clinical realism",
        }
        return t(section.label_key, defaults[section])

    def _section_headline(self, section) -> str:
        from app.i18n import t
        fl = self._fl
        if section == fl.FeedbackSection.OVERVIEW:
            return fl.overview_headline(self.analysis, t)
        if section == fl.FeedbackSection.FIX:
            stats = fl.correction_triage_stats(self._corrections, self._correction_decisions)
            return fl.corrections_headline(stats, bool(self.analysis.get("evaluation_locked")), t)
        if section == fl.FeedbackSection.DELIVERY:
            return fl.delivery_headline(self.analysis.get("fluency_metrics"),
                                         self.analysis.get("intelligibility"))
        if section == fl.FeedbackSection.REFLECT:
            plan = self._next_practice_plan()
            return fl.reflect_headline(len(plan), self._self_assessment_saved, t)
        if section == fl.FeedbackSection.TRANSCRIPT:
            try:
                turns = json.loads(self.session.get("raw_transcript") or "[]")
            except Exception:
                turns = []
            return fl.transcript_headline(len(turns), t)
        if section == fl.FeedbackSection.CLINICAL:
            return fl.clinical_headline(self.analysis.get("checklist_results") or [],
                                         self._soap_saved, t)
        return ""

    def _next_practice_plan(self) -> list:
        if self._is_demo:
            return []
        from app.analysis.learning_roadmap import build_post_session_practice_plan
        return build_post_session_practice_plan(self.analysis, self.session)

    def _render_section_body(self, section, parent: tk.Widget) -> None:
        fl = self._fl
        if section == fl.FeedbackSection.OVERVIEW:
            self._build_nursing_scorecard(parent)
            self._build_summary_tab(parent)
            ttk.Separator(parent).pack(fill=tk.X, pady=8)
            self._build_scores_tab(parent)
        elif section == fl.FeedbackSection.FIX:
            self._build_corrections_tab(parent)
            ttk.Separator(parent).pack(fill=tk.X, pady=8)
            self._build_shadowing_tab(parent)
        elif section == fl.FeedbackSection.DELIVERY:
            self._build_fluency_tab(parent)
            ttk.Separator(parent).pack(fill=tk.X, pady=8)
            self._build_intelligibility_tab(parent)
        elif section == fl.FeedbackSection.REFLECT:
            self._build_reflect_group(parent)
        elif section == fl.FeedbackSection.TRANSCRIPT:
            self._build_transcript_tab(parent)
        elif section == fl.FeedbackSection.CLINICAL:
            self._build_clinical_group(parent)

    # ── Nursing track: scorecard card + score labels ───────────────────────────

    def _load_nursing_card(self) -> dict:
        """``nursing_scorecard.card_for_session`` for this window's session.

        ``{}`` for a non-nursing or everyday session and for a locked
        evaluation (the keyless demo) — the cases in which Android draws no
        card. When the analysis in hand has no ``nursing_assessment`` (History
        rebuilt it from the row's columns), the stored response is consulted
        instead, so the card does not lose its criteria on reopen.
        """
        if self._is_demo or self.analysis.get("evaluation_locked"):
            return {}
        try:
            from app.analysis import nursing_scorecard
            analysis = self.analysis if "nursing_assessment" in self.analysis else None
            if analysis is None and self.analysis.get("_locked") is True:
                return {}
            card = nursing_scorecard.card_for_session(self.session, analysis)
            if not card and isinstance(self.analysis.get("nursing_scorecard"), dict):
                card = self.analysis["nursing_scorecard"]
            return card if isinstance(card, dict) else {}
        except Exception:
            return {}

    def _build_nursing_scorecard(self, parent: tk.Widget) -> None:
        """The nursing half of the Overview, above the summary (Android order)."""
        from app.ui.nursing_scorecard_card import render_nursing_scorecard
        card = render_nursing_scorecard(
            parent, getattr(self, "_nursing_card", None), bg=parent.cget("bg"))
        self._nursing_card_widget = card
        if card is None:
            return
        card.pack(fill=tk.X)
        ttk.Separator(parent).pack(fill=tk.X, pady=8)

    def _score_rows(self, scores: dict) -> list:
        """``[(heading | None, [(label, metric key), …]), …]`` for the score bars.

        A nursing session re-scopes the clinical score keys (see
        ``nursing_track.SCORING_NOTE``), so the physician labels would describe
        something that was not scored: its bars are relabelled and grouped with
        ``nursing_scorecard.SCORE_GROUPS``. Every other session keeps one
        ungrouped list labelled from the key.
        """
        from app.ui.nursing_scorecard_card import has_card
        if not has_card(getattr(self, "_nursing_card", None)):
            return [(None, [(key.replace("_", " ").title(), key) for key in scores])]
        from app.analysis import nursing_scorecard
        from app.ui.nursing_i18n import tr
        aliases = {"fluency": ("fluency", "communication_fluency")}
        used: set = set()
        groups = []
        for heading, pairs in nursing_scorecard.SCORE_GROUPS:
            rows = []
            for label, key in pairs:
                actual = next((k for k in aliases.get(key, (key,)) if k in scores), None)
                if actual is not None:
                    rows.append((tr(label), actual))
                    used.add(actual)
            if rows:
                groups.append((tr(heading), rows))
        leftover = [(key.replace("_", " ").title(), key) for key in scores if key not in used]
        if leftover:
            groups.append((None, leftover))
        return groups

    def _build_reflect_group(self, parent: tk.Widget) -> None:
        """REFLECT = session reflection (UI-29 #2) + next-practice plan +
        self-assessment (opt-in, 0-100 scale per LOG-32)."""
        if not self.analysis.get("evaluation_locked") and not self._is_demo:
            self._build_session_reflection(parent)
            ttk.Separator(parent).pack(fill=tk.X, pady=8)
        self._build_next_practice_tab(parent)
        ttk.Separator(parent).pack(fill=tk.X, pady=8)
        self._build_self_assessment_tab(parent)

    def _build_session_reflection(self, parent: tk.Widget) -> None:
        """UI-29 #2 — LOG-18's feeling picker, unwired until now."""
        from app.analysis import session_reflection
        from app.db import queries as q
        from app.i18n import t

        session_id = self.session.get("id")
        sessions = q.list_sessions(limit=50)
        reason = None
        if session_id:
            reason = session_reflection.automatic_prompt_reason(
                sessions, session_id,
                q.get_setting(session_reflection.LAST_AUTO_DATE_KEY, ""),
                int(q.get_setting(session_reflection.LAST_AUTO_SESSION_KEY, "0") or 0),
            )
        history = session_reflection.parse_history(
            q.get_setting(session_reflection.HISTORY_KEY, "[]"))
        selected = next((r["feeling"] for r in history if r["session_id"] == session_id), None)

        from app.ui.feedback_subpanels import SessionReflectionBlock

        def on_select(feeling: str) -> None:
            import datetime
            today = datetime.date.today().isoformat()
            new_history = session_reflection.record(
                q.get_setting(session_reflection.HISTORY_KEY, "[]"),
                session_id or 0, feeling, today, reason or "manual",
            )
            q.set_setting(session_reflection.HISTORY_KEY, new_history)
            if reason:
                q.set_setting(session_reflection.LAST_AUTO_DATE_KEY, today)
                q.set_setting(session_reflection.LAST_AUTO_SESSION_KEY, str(session_id or 0))
            self._refresh_reflect_group(parent)

        plan_count = len(self._next_practice_plan())
        SessionReflectionBlock(
            parent, prompt_reason=reason, selected_feeling=selected, plan_count=plan_count,
            on_select_feeling=on_select,
            on_practice_now=self._open_debrief,
            t=t,
        ).pack(fill=tk.X, pady=(0, 4))

    def _refresh_reflect_group(self, parent: tk.Widget) -> None:
        for child in parent.winfo_children():
            child.destroy()
        self._build_reflect_group(parent)
        card = self._accordion_cards.get(self._fl.FeedbackSection.REFLECT)
        # Headline text lives in the (already-drawn) card header — not refreshed
        # here since only the feeling selection changed, not the plan/self-check.

    def _build_clinical_group(self, parent: tk.Widget) -> None:
        """CLINICAL = misconception review (UI-29 #3/#4) + checklist + SOAP
        (restructured per UI-29 #10: your note, AI note, reference note)."""
        from app.analysis import misconception_review
        from app.i18n import t

        from app.analysis.pe_atlas import exam_maneuvers
        from app.ui.pe_atlas_window import atlas_links
        atlas_links(parent,exam_maneuvers(self.session.get('raw_case_json') or '{}'),'en')

        if self.analysis.get("evaluation_locked"):
            from app.ui.feedback_subpanels import LockedFeedbackPanel
            LockedFeedbackPanel(parent, t(
                "demo.locked_clinical",
                "Clinical-realism review — misconception check, checklist, and "
                "SOAP comparison — unlocks with your free key.")).pack(fill=tk.X)
            return

        findings = misconception_review.parse_json(
            self.analysis.get("misconception_review_json")
            or json.dumps(self.analysis.get("misconception_review") or []))
        if findings:
            from app.ui.feedback_subpanels import MisconceptionReviewBlock
            MisconceptionReviewBlock(
                parent, findings, on_deep_review=self._request_deep_review, t=t,
            ).pack(fill=tk.X, pady=(0, 8))
            ttk.Separator(parent).pack(fill=tk.X, pady=8)

        self._build_checklist_tab(parent)
        ttk.Separator(parent).pack(fill=tk.X, pady=8)
        self._build_soap_tab(parent)

    def _request_deep_review(self, finding: dict, on_done) -> None:
        from app.db import queries as q
        from app.ui.feedback_subpanels import request_deep_clinical_review

        case_json = self.session.get("raw_case_json") or "{}"
        native_language = q.get_setting("native_language", "ko")
        backend = q.get_setting("feedback_backend", "gemini")
        request_deep_clinical_review(
            finding, case_json, native_language, backend, on_done, self.win)

    # ── Keyless-demo framing ──────────────────────────────────────────────────

    def _build_demo_banner(self, parent: tk.Widget) -> None:
        from app.i18n import t
        bar = tk.Frame(parent, bg="#1e3a8a")
        bar.pack(fill=tk.X, side=tk.TOP)
        tk.Label(bar, text=t("demo.banner_title", "🧪 Free Demo"),
                 font=("Segoe UI", 10, "bold"), bg="#1e3a8a", fg="#ffffff").pack(
            side=tk.LEFT, padx=(12, 6), pady=8)
        tk.Label(
            bar,
            text=(t("demo.banner_body_everyday",
                       "The Fluency & Intelligibility tabs are REAL analysis of your words. "
                       "The 🔒 tabs unlock everyday speaking feedback on your own voice when "
                       "you add a free Gemini key.")
                  if self._everyday else
                  t("demo.banner_body",
                       "The Fluency & Intelligibility tabs are REAL analysis of your words. "
                       "The 🔒 tabs unlock AI clinical coaching on your own voice when you add "
                       "a free Gemini key.")),
            font=("Segoe UI", 9), bg="#1e3a8a", fg="#dbeafe",
            wraplength=620, justify=tk.LEFT,
        ).pack(side=tk.LEFT, padx=4, pady=8)
        tk.Button(
            bar, text=t("demo.unlock_btn", "🔓 Unlock the full app"),
            font=("Segoe UI", 9, "bold"), bg="#f59e0b", fg="#1c1917",
            activebackground="#d97706", relief=tk.FLAT, cursor="hand2",
            padx=10, pady=3, command=lambda: self._open_unlock_dialog("banner"),
        ).pack(side=tk.RIGHT, padx=12, pady=6)
        self._build_tour_strip(parent)

    def _build_tour_strip(self, parent: tk.Widget) -> None:
        """Four-dot progress strip: Warm-up ✓ · Patient 1 · Patient 2 · Patient 3.
        Makes the demo's bounded length visible instead of implied. §3.2."""
        from app.i18n import t
        from app.analysis import demo_tour
        from app.voice.mock_client import DEMO_CASES

        completed = demo_tour.get_completed_demo_cases()
        row = tk.Frame(parent, bg="#1e293b")
        row.pack(fill=tk.X, side=tk.TOP)
        inner = tk.Frame(row, bg="#1e293b")
        inner.pack(padx=12, pady=4)
        tk.Label(inner, text=t("demo.tour_warmup", "Warm-up ✓"),
                 font=("Segoe UI", 8, "bold"), bg="#1e293b", fg="#86efac").pack(
            side=tk.LEFT, padx=(0, 10))
        for idx, case in enumerate(DEMO_CASES, 1):
            done = case["id"] in completed
            label = f"{'✓ ' if done else ''}{t('demo.tour_patient', 'Patient {n}', n=idx)}"
            tk.Label(inner, text=label, font=("Segoe UI", 8, "bold" if done else "normal"),
                     bg="#1e293b", fg="#86efac" if done else "#94a3b8").pack(
                side=tk.LEFT, padx=(0, 10))

    def _demo_locked_panel(self, frame: tk.Widget, desc: str) -> None:
        """Render a 'this feature unlocks with your free key' card in a tab."""
        from app.i18n import t
        card = tk.Frame(frame, bg="#fff7ed", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        card.pack(padx=28, pady=36, fill=tk.X)
        tk.Label(card, text="🔒", font=("Segoe UI", 30), bg="#fff7ed").pack(pady=(18, 2))
        tk.Label(card, text=t("demo.locked_title", "Unlocks with your free key"),
                 font=("Segoe UI", 13, "bold"), bg="#fff7ed", fg="#9a3412").pack()
        tk.Label(card, text=desc, font=("Segoe UI", 10), bg="#fff7ed", fg="#7c2d12",
                 wraplength=560, justify=tk.CENTER).pack(padx=20, pady=(6, 12))
        tk.Button(
            card, text=t("demo.unlock_btn", "🔓 Unlock the full app"),
            font=("Segoe UI", 10, "bold"), bg="#2563eb", fg="#ffffff",
            activebackground="#1d4ed8", relief=tk.FLAT, cursor="hand2",
            padx=14, pady=6, command=self._open_unlock_dialog,
        ).pack(pady=(0, 18))

    def _demo_real_badge(self, frame: tk.Widget) -> None:
        """A small green strip marking a tab as genuine offline analysis."""
        from app.i18n import t
        strip = tk.Frame(frame, bg="#dcfce7")
        strip.pack(fill=tk.X, side=tk.TOP)
        tk.Label(strip, text=t("demo.real_badge", "✓ Real — computed offline from your own words"),
                 font=("Segoe UI", 9, "bold"), bg="#dcfce7", fg="#166534").pack(
            anchor="w", padx=12, pady=4)

    def _open_unlock_dialog(self, source: str = "locked_tab") -> None:
        from app.ui import unlock_sheet
        unlock_sheet.open_unlock_dialog(self.win, everyday=self._everyday, source=source)

    def _open_demo_next(self) -> None:
        """Primary demo CTA: close this window and show the decision screen
        (§3.3) instead of jumping straight to the unlock dialog."""
        self._demo_next_shown = True
        self._on_destroy()
        from app.ui.demo_next_dialog import show_demo_next_dialog
        show_demo_next_dialog(
            self._parent, session=self.session, analysis=self.analysis,
            everyday=self._everyday, on_try_another_demo=self._on_try_another_demo_cb,
        )

    def _on_destroy(self) -> None:
        # Shadowing audio must not keep playing from a window that is gone.
        player = getattr(self, "_shadow_player", None)
        if player is not None:
            try:
                player.stop()
            except Exception:
                pass
            self._shadow_player = None
        try:
            if self._on_close_cb:
                self._on_close_cb()
        finally:
            # A failing refresh hook (History, milestones) must never leave the
            # learner with a Feedback window that refuses to close.
            self.win.destroy()
        # The tour just finished and the user closed the window without an
        # explicit choice (X button, not "Try another" / "See what unlocks")
        # — this is the last, strongest unlock ask, shown at most once a day
        # after a "decide later" (app.analysis.demo_tour.should_auto_show_decision).
        if self._is_demo and not self._demo_next_shown:
            try:
                from app.analysis import demo_tour
                if demo_tour.is_tour_complete() and demo_tour.should_auto_show_decision():
                    self._demo_next_shown = True
                    from app.ui.demo_next_dialog import show_demo_next_dialog
                    show_demo_next_dialog(
                        self._parent, session=self.session, analysis=self.analysis,
                        everyday=self._everyday,
                        on_try_another_demo=self._on_try_another_demo_cb,
                    )
            except Exception:
                pass

    def _build_next_practice_tab(self, parent: tk.Widget) -> None:
        from app.i18n import t

        frame = tk.Frame(parent, bg="#ffffff")
        frame.pack(fill=tk.BOTH, expand=True)

        if self._is_demo:
            self._demo_locked_panel(frame, t(
                "demo.locked_next",
                "A personalized next-practice plan, built from your weak spots, comes "
                "from the AI feedback — add your free key to generate it."))
            return

        from app.analysis.learning_roadmap import build_post_session_practice_plan
        plan = build_post_session_practice_plan(self.analysis, self.session)

        header = tk.Frame(frame, bg="#eef2ff", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        header.pack(fill=tk.X, padx=12, pady=(12, 6))
        tk.Label(
            header, text=t("feedback.next_10_min", "Next 10-minute practice"),
            font=("Segoe UI", 12, "bold"), bg="#eef2ff", fg="#312e81",
        ).pack(anchor="w", padx=12, pady=(8, 0))
        tk.Label(
            header,
            text=t("feedback.focus_one", "Focus on one spoken-English constraint at a time."),
            font=("Segoe UI", 9), bg="#eef2ff", fg="#4f46e5",
        ).pack(anchor="w", padx=12, pady=(2, 8))

        canvas = tk.Canvas(frame, bg="#ffffff")
        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg="#ffffff")
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        for idx, item in enumerate(plan, 1):
            card = tk.Frame(inner, bg="#f8fafc", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
            card.pack(fill=tk.X, padx=12, pady=6)
            tk.Label(
                card, text=item.get("title", f"Step {idx}"),
                font=("Segoe UI", 10, "bold"), bg="#f8fafc", fg="#111827",
                wraplength=680, justify=tk.LEFT,
            ).pack(anchor="w", padx=10, pady=(8, 2))
            tk.Label(
                card, text=item.get("target", ""),
                font=("Segoe UI", 10), bg="#f8fafc", fg="#1f2937",
                wraplength=680, justify=tk.LEFT,
            ).pack(anchor="w", padx=10, pady=2)
            reason = item.get("reason")
            if reason:
                tk.Label(
                    card, text=reason,
                    font=("Segoe UI", 9, "italic"), bg="#f8fafc", fg="#6b7280",
                    wraplength=680, justify=tk.LEFT,
                ).pack(anchor="w", padx=10, pady=(2, 8))
            if item.get("cta") == "Practice corrections" and self._on_practice_again:
                ttk.Button(
                    card, text=t("feedback.practice_corrections_now", "Practice corrections now"),
                    command=self._practice_again,
                ).pack(anchor="w", padx=10, pady=(0, 10))

    # ── Self-Assessment Tab ───────────────────────────────────────────────────

    def _saved_self_scores(self) -> dict:
        """Load every rubric key, including everyday-only dimensions."""
        try:
            saved = json.loads(self.session.get("self_scores_json") or "{}")
        except (TypeError, ValueError):
            saved = {}
        if not isinstance(saved, dict):
            saved = {}
        legacy = {
            "grammar": self.session.get("self_grammar"),
            "medical_accuracy": self.session.get("self_medical_accuracy"),
            "clinical_reasoning": self.session.get("self_clinical_reasoning"),
            "professionalism": self.session.get("self_professionalism"),
            "communication_fluency": self.session.get("self_fluency"),
            "fluency": self.session.get("self_fluency"),
            "naturalness": self.session.get("self_grammar"),
        }
        if self._everyday:
            # Before self_scores_json, these legacy columns carried everyday
            # labels in Survival/Lounge. Recover them only in that domain.
            legacy.update({
                "interaction": self.session.get("self_medical_accuracy"),
                "comprehension_repair": self.session.get("self_clinical_reasoning"),
            })
        for key, value in legacy.items():
            if value is not None:
                saved.setdefault(key, value)
        return saved

    def _build_self_assessment_tab(self, parent: tk.Widget) -> None:
        """Allow the user to rate their own performance after seeing the summary.

        Scores are saved to the DB and the delta vs. AI is reflected in the
        Scores tab when the user submits. This replaces the old blocking popup.
        """
        from app.i18n import t
        if self._is_demo:
            return  # No AI scores to compare a self-rating against in the demo.

        raw_eval = self.session.get("raw_eval_json")
        try:
            metrics = json.loads(raw_eval).get("metrics") if raw_eval else None
        except Exception:
            metrics = None
        if not metrics and self.analysis.get("overall_scores"):
            # Fall back to AI scores as the metric list source
            metrics = {k: {"label": k.replace("_", " ").title()}
                       for k in self.analysis["overall_scores"]}
        if not metrics:
            return  # No metrics to rate — skip this tab entirely

        frame = tk.Frame(parent, bg="#f8fafc")
        frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(frame, text=t("feedback.self_assessment_q", "How did you feel you performed?"),
                 font=("Segoe UI", 11, "bold"), bg="#f8fafc").pack(pady=(16, 2))
        tk.Label(frame,
                 text=t("feedback.self_assessment_hint",
                        "Rate yourself on each dimension then click Submit  (0 = poor · 100 = excellent)"),
                 font=("Segoe UI", 9), foreground="#6b7280", bg="#f8fafc").pack(pady=(0, 12))

        self._sa_sliders: dict[str, tk.IntVar] = {}

        # Pre-fill with any previously saved self scores. LOG-32: the storage
        # scale is 0-100 integer, but rows written before that migration are
        # 0-10 — lift them the same way the Scores tab's bar already does.
        from app.analysis import score_scale
        saved = self._saved_self_scores()

        sliders_frame = tk.Frame(frame, bg="#f8fafc")
        sliders_frame.pack(fill=tk.X, padx=40)
        for key, meta in metrics.items():
            row = tk.Frame(sliders_frame, bg="#f8fafc")
            row.pack(fill=tk.X, pady=4)
            label = meta.get("label", key) if isinstance(meta, dict) else key
            tk.Label(row, text=label, width=26, anchor="w",
                     font=("Segoe UI", 10), bg="#f8fafc").pack(side=tk.LEFT)
            initial = saved.get(key)
            if initial is not None:
                initial_val = float(initial)
                initial_val = initial_val * 10 if 0 < initial_val <= 10 else initial_val
            else:
                initial_val = float(score_scale.SELF_ASSESSMENT_DEFAULT)
            var = tk.IntVar(value=round(initial_val))
            self._sa_sliders[key] = var
            scale = ttk.Scale(row, from_=0, to=score_scale.STORAGE_MAX, orient=tk.HORIZONTAL,
                              variable=var, length=200)
            scale.pack(side=tk.LEFT, padx=8)
            val_lbl = tk.Label(row, text=str(var.get()), width=4,
                               font=("Segoe UI", 10), bg="#f8fafc")
            val_lbl.pack(side=tk.LEFT)
            scale.config(command=lambda v, lbl=val_lbl: lbl.config(text=str(round(float(v)))))

        self._sa_status_var = tk.StringVar(value="")
        tk.Label(frame, textvariable=self._sa_status_var, bg="#f8fafc",
                 font=("Segoe UI", 9, "italic"), foreground="#16a34a").pack(pady=(8, 0))

        ttk.Button(frame, text=t("feedback.submit_self_assessment", "Submit Self-Assessment"),
                   command=self._submit_self_assessment).pack(pady=8)

    def _submit_self_assessment(self) -> None:
        import json as _json
        from app.db import queries as _q
        from app.i18n import t
        self_scores = {k: int(round(v.get())) for k, v in self._sa_sliders.items()}
        session_id = self.session.get("id")
        if session_id:
            _q.save_self_scores(session_id, self_scores)
        self.session["self_scores_json"] = _json.dumps(self_scores)
        # Compute delta and inject into analysis so the Scores tab can show it
        ai_scores = self.analysis.get("overall_scores", {})
        from app.analysis.feedback_engine import _compute_self_delta
        delta = _compute_self_delta(ai_scores, self_scores)
        if delta:
            self.analysis["self_assessment_delta"] = delta
        # Update session snapshot so Scores tab reads fresh values
        for k, v in self_scores.items():
            col_map = {
                "grammar": "self_grammar",
                "medical_accuracy": "self_medical_accuracy",
                "clinical_reasoning": "self_clinical_reasoning",
                "professionalism": "self_professionalism",
                "communication_fluency": "self_fluency",
                "fluency": "self_fluency",
                "naturalness": "self_grammar",
            }
            col = col_map.get(k)
            if col:
                self.session[col] = v
        for metric in getattr(self, "_score_self_areas", {}):
            self._render_self_score(metric)
        self._sa_status_var.set(t(
            "feedback.self_assessment_saved",
            "Saved — see your rating and delta in the Overview group above."))
        self._self_assessment_saved = True

    # ── Scores Tab ────────────────────────────────────────────────────────────

    def _build_scores_tab(self, parent: tk.Widget) -> None:
        from app.i18n import t
        frame = tk.Frame(parent)
        self._scores_tab_frame = frame
        frame.pack(fill=tk.BOTH, expand=True)

        if self._is_demo:
            self._demo_locked_panel(frame, (
                t("demo.locked_scores_everyday",
                    "AI everyday-speaking scores — naturalness, interaction, comprehension "
                    "repair, fluency, and a reliability badge — need your free Gemini key.")
                if self._everyday else
                t("demo.locked_scores",
                    "AI clinical scoring — grammar, medical accuracy, clinical reasoning, "
                    "and a score-reliability badge — needs your own free Gemini key."
                )))
            return

        scores = self.analysis.get("overall_scores", {})
        self._score_self_areas = {}

        canvas = tk.Canvas(frame, bg="#ffffff")
        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg="#ffffff")
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        reliability = self.analysis.get("score_reliability") or {}
        if reliability:
            conf = reliability.get("confidence", "unknown")
            band = reliability.get("practice_band")
            percent = reliability.get("practice_percent")
            bg = {"high": "#dcfce7", "medium": "#fef9c3", "low": "#fee2e2"}.get(conf, "#f8fafc")
            card = tk.Frame(inner, bg=bg, relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
            card.pack(fill=tk.X, padx=12, pady=(10, 6))
            title = f"Score reliability: {conf.upper()}"
            if percent is not None:
                title += f"  |  Practice estimate: {percent:.1f}%"
            if band:
                title += f" ({band})"
            tk.Label(
                card, text=title, font=("Segoe UI", 10, "bold"), bg=bg, fg="#111827",
                wraplength=700, justify=tk.LEFT,
            ).pack(anchor="w", padx=10, pady=(8, 2))
            # UI-29 #9 — the LOW/MEDIUM/HIGH badge Android puts next to the score.
            from app.ui.feedback_subpanels import evidence_confidence_badge
            word_count = (self.analysis.get("fluency_metrics") or {}).get("user_word_count")
            evidence_confidence_badge(card, conf, word_count=word_count, t=t).pack(
                anchor="w", padx=10, pady=(0, 4))
            tk.Label(
                card, text=reliability.get("notice", ""),
                font=("Segoe UI", 9), bg=bg, fg="#374151",
                wraplength=700, justify=tk.LEFT,
            ).pack(anchor="w", padx=10, pady=(0, 8))

        self._score_group_headings = []
        self._score_labels = {}
        score_rows = []
        for heading, rows in self._score_rows(scores):
            score_rows.append((heading, None, None))
            score_rows.extend((None, label, metric) for label, metric in rows)
        for heading, label, metric in score_rows:
            if metric is None:
                if heading:
                    self._score_group_headings.append(heading)
                    tk.Label(inner, text=heading, font=("Segoe UI", 10, "bold"),
                             bg="#ffffff", fg="#1e40af", anchor="w").pack(
                        fill=tk.X, padx=12, pady=(10, 0))
                continue
            score = scores.get(metric)
            try:
                score = float(score)
            except (TypeError, ValueError):
                continue
            card = tk.Frame(inner, bg="#f0f9ff", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
            card.pack(fill=tk.X, padx=12, pady=6)

            self._score_labels[metric] = label
            tk.Label(card, text=label, font=("Segoe UI", 11, "bold"),
                     bg="#f0f9ff").pack(anchor="w", padx=10, pady=(8, 2))

            bar_frame = tk.Frame(card, bg="#f0f9ff")
            bar_frame.pack(fill=tk.X, padx=10, pady=4)

            # Claude score bar
            self._draw_score_bar(bar_frame, f"AI: {score:.0f}/100", score, "#3b82f6")
            self_area = tk.Frame(card, bg="#f0f9ff")
            self_area.pack(fill=tk.X, padx=10, pady=(0, 4))
            self._score_self_areas[metric] = (self_area, score, label)
            self._render_self_score(metric)

    def _render_self_score(self, metric: str) -> None:
        """Refresh one score card after the non-blocking self assessment."""
        from app.i18n import t
        payload = getattr(self, "_score_self_areas", {}).get(metric)
        if not payload:
            return
        area, ai_score, label = payload
        for child in area.winfo_children():
            child.destroy()
        self_val = self._saved_self_scores().get(metric)
        if self_val is None:
            return
        try:
            self_val = float(self_val)
        except (TypeError, ValueError):
            return
        self._draw_score_bar(area, f"Self: {self_val:.0f}/100", self_val, "#10b981")
        d = (self.analysis.get("self_assessment_delta") or {}).get(metric)
        if d is None:
            # Self scores are stored after the AI response. Recompute on reopen
            # instead of requiring a rewrite of the immutable raw analysis JSON.
            d = ai_score - self_val
        try:
            d = float(d) if d is not None else None
        except (TypeError, ValueError):
            d = None
        if d is None:
            return
        direction = (
            t("feedback.delta_under", "You underestimated yourself") if d > 0 else
            t("feedback.delta_over", "You overestimated yourself") if d < 0 else
            t("feedback.delta_accurate", "Accurate self-assessment")
        )
        color = "#16a34a" if d > 0 else ("#dc2626" if d < 0 else "#4b5563")
        tk.Label(
            area,
            text=t(
                "feedback.delta_line", "Delta: {delta}  ({direction})",
                delta=f"{d:+.1f}", direction=direction,
            ),
            font=("Segoe UI", 9, "italic"), bg="#f0f9ff", foreground=color,
        ).pack(anchor="w", pady=(0, 4))
        if abs(d) >= 2.0:
            reflection_text = (
                f"Reflection Prompt: AI rated {label} as {ai_score:.1f}, but you rated "
                f"yourself {self_val:.1f}. Why do you think there is a difference?"
            )
            tk.Label(
                area, text=reflection_text, font=("Segoe UI", 9, "bold"),
                bg="#fef08a", foreground="#854d0e", wraplength=650, justify=tk.LEFT,
            ).pack(anchor="w", fill=tk.X, pady=(0, 4))

    def _draw_score_bar(self, parent: tk.Frame, label: str, value: float, color: str) -> None:
        row = tk.Frame(parent, bg="#f0f9ff")
        row.pack(fill=tk.X, pady=2)
        tk.Label(row, text=label, width=18, anchor="w", font=("Segoe UI", 10),
                 bg="#f0f9ff").pack(side=tk.LEFT)
        bar_bg = tk.Frame(row, bg="#e5e7eb", width=300, height=16)
        bar_bg.pack(side=tk.LEFT, padx=4)
        bar_bg.pack_propagate(False)
        # Scores are stored 0-100 (LOG-32). Legacy rows written before that
        # migration are 0-10 and would otherwise render as a 1%-wide sliver, so
        # they are lifted here the same way Kotlin's Diagnostic does it.
        value = value * 10 if 0 < value <= 10 else value
        clamped = max(0.0, min(value, float(score_scale.STORAGE_MAX)))
        fill_w = int(300 * clamped / score_scale.STORAGE_MAX)
        tk.Frame(bar_bg, bg=color, width=fill_w, height=16).place(x=0, y=0)

    # ── Checklist Tab ─────────────────────────────────────────────────────────

    def _build_checklist_tab(self, parent: tk.Widget) -> None:
        from app.i18n import t
        frame = tk.Frame(parent)
        frame.pack(fill=tk.BOTH, expand=True)

        if self._is_demo:
            self._demo_locked_panel(frame, t(
                "demo.locked_checklist",
                "Automated grading of the case checklist — which required steps you "
                "covered, with evidence from your words — unlocks with your free key."))
            return

        checklist = self.analysis.get("checklist_results", [])
        if not checklist:
            tk.Label(frame, text=t("feedback.no_checklist", "No checklist data."), font=("Segoe UI", 10),
                     foreground="#9ca3af").pack(pady=40)
            return

        passed_n = sum(1 for i in checklist if i.get("passed"))
        required = [i for i in checklist if i.get("required")]
        req_passed_n = sum(1 for i in required if i.get("passed"))
        req_ok = req_passed_n == len(required)
        summary = f"Passed {passed_n}/{len(checklist)}"
        if required:
            summary += f"  ·  Required: {req_passed_n}/{len(required)}"
            if not req_ok:
                summary += "  — review the missed required items below"
        tk.Label(frame, text=summary, font=("Segoe UI", 10, "bold"),
                 foreground="#16a34a" if req_ok else "#dc2626",
                 ).pack(anchor="w", padx=10, pady=(8, 0))

        try:
            dpi = max(72, round(frame.winfo_fpixels("1i")))
            scale_factor = dpi / 96.0
        except Exception:
            scale_factor = 1.0

        tree = ttk.Treeview(frame, columns=("required", "result", "evidence"), show="tree headings")
        tree.heading("#0", text=t("feedback.checklist_item", "Item"))
        tree.heading("required", text=t("feedback.checklist_required", "Required"))
        tree.heading("result", text=t("feedback.checklist_result", "Result"))
        tree.heading("evidence", text=t("feedback.checklist_evidence", "Evidence"))
        tree.column("#0", width=int(280 * scale_factor))
        tree.column("required", width=int(70 * scale_factor), anchor="center")
        tree.column("result", width=int(70 * scale_factor), anchor="center")
        tree.column("evidence", width=int(280 * scale_factor))

        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        for item in checklist:
            passed = item.get("passed")
            result_text = "✓ Pass" if passed else "✗ Fail"
            tag = "pass" if passed else "fail"
            tree.insert("", tk.END,
                        text=item.get("item", ""),
                        values=(
                            "Yes" if item.get("required") else "No",
                            result_text,
                            item.get("evidence") or "",
                        ),
                        tags=(tag,))

        tree.tag_configure("pass", background="#dcfce7")
        tree.tag_configure("fail", background="#fee2e2")

    # ── SOAP Tab ──────────────────────────────────────────────────────────────

    def _build_soap_tab(self, parent: tk.Widget) -> None:
        """UI-29 #10 — three parts: ① the learner's own SOAP note (editable,
        saved to the same `student_soap_note` column the pre-session dialog
        writes), ② the AI-generated note, ③ the case's reference note."""
        from app.i18n import t
        frame = tk.Frame(parent)
        frame.pack(fill=tk.BOTH, expand=True)

        if self._is_demo:
            self._demo_locked_panel(frame, t(
                "demo.locked_soap",
                "An AI-written SOAP note from your encounter — plus the model-answer "
                "reference to compare against — unlocks with your free key."))
            return

        self._build_student_soap_editor(frame)
        ttk.Separator(frame).pack(fill=tk.X, pady=8)

        soap = self.analysis.get("soap_note")
        if isinstance(soap, str):
            # The schema asks for an object, but providers sometimes answer with
            # the whole note in one labelled string. Split it here rather than
            # letting make_soap_panel call .get() on a str and take the tab down.
            from app.analysis.soap_note_formatter import soap_sections
            soap = soap_sections(soap) or None
        ref_soap_str = self.session.get("reference_soap")
        if not ref_soap_str and self.session.get("raw_case_json"):
            try:
                case_data = json.loads(self.session["raw_case_json"])
                ref_soap = case_data.get("reference_soap")
                if ref_soap:
                    ref_soap_str = json.dumps(ref_soap)
            except Exception:
                pass

        if not soap and not ref_soap_str:
            tk.Label(frame, text=t("feedback.no_soap", "No SOAP data for this session."), font=("Segoe UI", 10),
                     foreground="#9ca3af").pack(pady=40)
            return

        paned = ttk.PanedWindow(frame, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        from app.analysis.soap_note_formatter import (
            format_soap_subjective, not_elicited_ranges,
        )

        def make_soap_panel(title: str, soap_dict: Optional[dict],
                            mark_not_elicited: bool = False) -> tk.Frame:
            panel = tk.Frame(paned)
            tk.Label(panel, text=title, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=4)
            if not soap_dict:
                tk.Label(panel, text=t("feedback.soap_na", "N/A"), foreground="#9ca3af", font=("Segoe UI", 9)).pack()
                return panel
            for key, label in [("subjective", "S"), ("objective", "O"), ("assessment", "A"), ("plan", "P")]:
                tk.Label(panel, text=f"{label}:", font=("Segoe UI", 10, "bold"), foreground="#1d4ed8").pack(anchor="w", padx=4, pady=(6, 0))
                # Subjective arrives as the six history-taking subsections;
                # everything else is plain text. The formatter passes an older
                # plain-string subjective through untouched.
                body = (format_soap_subjective(soap_dict.get(key))
                        if key == "subjective" else str(soap_dict.get(key) or ""))
                # NB: must not be named ``t`` — that would shadow the i18n
                # lookup above and make the empty-panel branch crash.
                txt = tk.Text(panel, wrap=tk.WORD,
                              height=7 if key == "subjective" else 4,
                              font=("Segoe UI", 10), bg="#f8fafc", relief=tk.FLAT)
                txt.insert("1.0", body)
                if mark_not_elicited:
                    # The colour is decided here, never by the model: the
                    # evaluator is told to emit the plain marker and no markup,
                    # so a provider cannot forget the visual signal that
                    # separates "never asked" from "the patient said no".
                    txt.tag_configure("not_elicited", foreground="#dc2626",
                                      font=("Segoe UI", 10, "bold"))
                    # Tk 8.6 counts an emoji as two indices, Python as one;
                    # shift Python offsets by the astral characters before them
                    # whenever this Tk build does so (Tk 9 does not).
                    try:
                        tk_len = int(txt.count("1.0", "end-1c", "chars")[0])
                    except Exception:
                        tk_len = len(body)
                    astral_extra = 1 if tk_len > len(body) else 0

                    def _tk_off(i: int) -> int:
                        return i + astral_extra * sum(
                            1 for ch in body[:i] if ord(ch) > 0xFFFF)

                    for start, end in not_elicited_ranges(body):
                        txt.tag_add("not_elicited", f"1.0+{_tk_off(start)}c",
                                    f"1.0+{_tk_off(end)}c")
                txt.config(state=tk.DISABLED)
                txt.pack(fill=tk.X, padx=4, pady=2)
            return panel

        left = make_soap_panel(t("feedback.soap_ai", "AI-generated SOAP"), soap,
                               mark_not_elicited=True)
        if soap:
            tk.Label(
                left,
                text=t("feedback.soap_not_elicited_legend",
                       'Red "Not elicited" marks history you never asked about. '
                       'A stated denial (e.g. "denies smoking") is a real answer '
                       'and is written out instead.'),
                font=("Segoe UI", 8), foreground="#6b7280",
                wraplength=380, justify=tk.LEFT,
            ).pack(anchor="w", padx=4, pady=(6, 0))
        paned.add(left, weight=1)

        ref_soap = None
        if ref_soap_str:
            try:
                ref_soap = json.loads(ref_soap_str) if isinstance(ref_soap_str, str) else ref_soap_str
            except Exception:
                pass
        right = make_soap_panel(t("feedback.soap_reference", "Reference SOAP (Model Answer)"), ref_soap)
        paned.add(right, weight=1)

    def _build_student_soap_editor(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.db import queries as q

        try:
            existing = json.loads(self.session.get("student_soap_note") or "{}")
            if not isinstance(existing, dict):
                existing = {}
        except Exception:
            existing = {}

        header = tk.Frame(parent)
        header.pack(fill=tk.X)
        tk.Label(header, text=t("feedback.soap_yours", "Your SOAP Note"),
                 font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT, anchor="w", pady=4)

        fields: dict[str, tk.Text] = {}
        for key, label in [("subjective", "S"), ("objective", "O"), ("assessment", "A"), ("plan", "P")]:
            tk.Label(parent, text=f"{label}:", font=("Segoe UI", 10, "bold"),
                     foreground="#1d4ed8").pack(anchor="w", padx=4, pady=(6, 0))
            txt = tk.Text(parent, wrap=tk.WORD, height=3, font=("Segoe UI", 10),
                          bg="#f8fafc", relief=tk.FLAT)
            txt.insert("1.0", existing.get(key, ""))
            txt.pack(fill=tk.X, padx=4, pady=2)
            fields[key] = txt

        status_var = tk.StringVar(value="")

        def save():
            note = {k: w.get("1.0", tk.END).strip() for k, w in fields.items()}
            session_id = self.session.get("id")
            combined = json.dumps(note)
            if session_id:
                q.save_student_soap(session_id, combined)
            self.session["student_soap_note"] = combined
            self._soap_saved = bool(any(v.strip() for v in note.values()))
            status_var.set(t("feedback.soap_saved", "Saved."))

        row = tk.Frame(parent)
        row.pack(fill=tk.X, pady=(4, 0))
        ttk.Button(row, text=t("feedback.soap_save_btn", "Save my SOAP note"),
                   command=save).pack(side=tk.LEFT)
        tk.Label(row, textvariable=status_var, font=("Segoe UI", 9, "italic"),
                 foreground="#16a34a").pack(side=tk.LEFT, padx=8)

    # ── Corrections Tab ───────────────────────────────────────────────────────

    def _build_corrections_tab(self, parent: tk.Widget) -> None:
        """UI-27 — correction triage ("Spot the issue"): masked cards that
        reveal only once the learner predicts or decides, plus bulk-accept
        and a progress bar. `docs/parity/specs/UI-27.md`."""
        from app.i18n import t
        self._fix_corrections_frame = tk.Frame(parent)
        self._fix_corrections_frame.pack(fill=tk.BOTH, expand=True)
        frame = self._fix_corrections_frame

        if self._is_demo:
            self._demo_locked_panel(frame, t(
                "demo.locked_corrections",
                "Turn-by-turn corrections of what you actually said — with the fixed "
                "phrasing, an explanation, and Anki cards — unlock with your free key."))
            return

        corrections = self._corrections
        if not corrections:
            tk.Label(frame, text=t("feedback.no_corrections", "No corrections — great work!"),
                     font=("Segoe UI", 10), foreground="#16a34a").pack(pady=40)
            return

        ordered = self._fl.order_corrections_by_impact(corrections)
        self._fix_show_all = getattr(self, "_fix_show_all", False)

        stats = self._fl.correction_triage_stats(corrections, self._correction_decisions)
        header = tk.Frame(frame, bg="#f8fafc")
        header.pack(fill=tk.X, padx=4, pady=(4, 8))
        tk.Label(header, text=t("feedback.review_lesson_title", "Review your corrections"),
                 font=("Segoe UI", 11, "bold"), bg="#f8fafc").pack(anchor="w")
        tk.Label(header, text=t(
            "feedback.correction_auto_note",
            "High-confidence errors are pre-saved; you decide the rest."),
            font=("Segoe UI", 9), bg="#f8fafc", foreground="#6b7280").pack(anchor="w")
        pb = ttk.Progressbar(header, mode="determinate", maximum=max(stats.total, 1),
                              value=stats.reviewed)
        pb.pack(fill=tk.X, pady=(6, 2))
        tk.Label(header, text=t(
            "feedback.review_lesson_progress", "{done}/{total} reviewed",
            done=stats.reviewed, total=stats.total),
            font=("Segoe UI", 9), bg="#f8fafc", foreground="#6b7280").pack(anchor="w")

        if stats.pending_bulk_acceptable > 1:
            ttk.Button(
                header, text="✓ " + t(
                    "feedback.save_all_high_confidence",
                    "Save all {count} high-confidence errors", count=stats.pending_bulk_acceptable),
                command=self._accept_all_high_confidence,
            ).pack(fill=tk.X, pady=(6, 0))

        # Build lookup from turn_index → what the student actually said, so we
        # can show context alongside each correction without tab-switching.
        transcript_map: dict[int, str] = {}
        try:
            for transcript_turn in json.loads(self.session.get("raw_transcript", "[]")):
                if transcript_turn.get("role") not in ("patient", "interviewer"):
                    idx = transcript_turn.get("turn_index")
                    if idx is not None:
                        transcript_map[idx] = transcript_turn.get("text", "")
        except Exception:
            pass

        cards_area = tk.Frame(frame, bg="#ffffff")
        cards_area.pack(fill=tk.BOTH, expand=True)

        visible = ordered if self._fix_show_all else ordered[: self._fl.CORRECTION_PREVIEW_COUNT]
        for i, corr in enumerate(ordered, 1):
            if corr not in visible:
                continue
            self._render_correction_card(cards_area, corr, i, transcript_map)

        if len(ordered) > self._fl.CORRECTION_PREVIEW_COUNT:
            toggle_text = (
                t("feedback.review_show_less", "Show less")
                if self._fix_show_all else
                t("feedback.review_show_more", "Show {n} more",
                  n=len(ordered) - self._fl.CORRECTION_PREVIEW_COUNT)
            )
            ttk.Button(frame, text=toggle_text, command=self._toggle_fix_show_all).pack(
                anchor="w", pady=(4, 0))

        self._fix_redo_area = tk.Frame(frame, bg="#ffffff")
        self._fix_redo_area.pack(fill=tk.X)
        self._build_redo_panel(self._fix_redo_area)

    def _toggle_fix_show_all(self) -> None:
        self._fix_show_all = not getattr(self, "_fix_show_all", False)
        self._refresh_fix_corrections()

    def _refresh_fix_corrections(self) -> None:
        """Re-render the corrections card list + progress header in place,
        after any decision/prediction/bulk-accept changes state.

        A no-op if the FIX group has never been expanded (accordion groups
        render lazily, §_render_section_body) — an action can still update
        `self._correction_decisions` and its DB/SRS side effects even when
        there is no visible card list to refresh yet.
        """
        if not hasattr(self, "_fix_corrections_frame") or not self._fix_corrections_frame.winfo_exists():
            return
        parent = self._fix_corrections_frame.master
        self._fix_corrections_frame.destroy()
        self._build_corrections_tab(parent)
        fl = self._fl
        card = self._accordion_cards.get(fl.FeedbackSection.FIX)
        if card is not None:
            from app.i18n import t
            stats = fl.correction_triage_stats(self._corrections, self._correction_decisions)
            card.set_headline(fl.corrections_headline(
                stats, bool(self.analysis.get("evaluation_locked")), t))

    def _render_correction_card(self, parent: tk.Widget, corr: dict, index: int,
                                 transcript_map: dict) -> None:
        from app.i18n import t
        ctriage = self._ctriage
        key = ctriage.decision_key(corr)
        decision = self._correction_decisions.get(key, ctriage.PENDING)
        prediction = self._correction_predictions.get(key)
        revealed = decision != ctriage.PENDING or prediction is not None
        pronunciation_candidate = "pronunciation" in str(corr.get("category") or "").lower()

        card = tk.Frame(parent, bg="#fff7ed" if not revealed else "#f8fafc",
                         relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        card.pack(fill=tk.X, padx=10, pady=6)

        label = f"#{index} · {corr.get('category', '') if revealed else t('feedback.review_spot_issue', 'Spot the issue')}"
        tk.Label(card, text=label, font=("Segoe UI", 9, "bold"), bg=card["bg"],
                 foreground="#92400e").pack(anchor="w", padx=8, pady=(6, 2))

        turn_idx = corr.get("turn_index")
        context = transcript_map.get(turn_idx, "") if turn_idx is not None else ""
        if context and revealed:
            short = (context[:110] + "…") if len(context) > 110 else context
            tk.Label(card, text=t("feedback.you_said", 'You said: "{short}"', short=short),
                     font=("Segoe UI", 9, "italic"), bg=card["bg"], foreground="#78350f",
                     wraplength=680, justify=tk.LEFT).pack(anchor="w", padx=8, pady=(0, 2))

        if not revealed and pronunciation_candidate:
            original_text = t("feedback.review_listen_first", "Listen first, before you look.")
        else:
            original_text = corr.get("original", "")
        tk.Label(
            card, text=original_text, font=("Segoe UI", 10, "bold" if not revealed else "normal"),
            bg=card["bg"],
            foreground="#dc2626" if revealed else "#111827",
            wraplength=680, justify=tk.LEFT,
        ).pack(anchor="w", padx=8, pady=2)

        if not revealed:
            tk.Label(card, text=t("feedback.review_predict_prompt", "Is this a mistake, or not?"),
                     font=("Segoe UI", 9), bg=card["bg"], foreground="#6b7280",
                     wraplength=680, justify=tk.LEFT).pack(anchor="w", padx=8)
            row = tk.Frame(card, bg=card["bg"])
            row.pack(fill=tk.X, padx=8, pady=(4, 4))
            ttk.Button(row, text=t("feedback.review_predict_error", "This is a mistake"),
                       command=lambda: self._predict_correction(corr, True)).pack(
                side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
            ttk.Button(row, text=t("feedback.review_predict_okay", "No, it's fine"),
                       command=lambda: self._predict_correction(corr, False)).pack(
                side=tk.LEFT, fill=tk.X, expand=True)
            ttk.Button(card, text=t("feedback.correction_stt_error", "This was a transcript error"),
                       command=lambda: self._decide_correction(corr, ctriage.STT_ERROR)).pack(
                anchor="w", padx=8, pady=(0, 6))
        else:
            if prediction is not None:
                pred_key, pred_default = (
                    ("feedback.review_prediction_error", "You predicted: mistake")
                    if prediction == "error" else
                    ("feedback.review_prediction_okay", "You predicted: fine")
                )
                tk.Label(card, text=t(pred_key, pred_default), font=("Segoe UI", 8, "bold"),
                         bg=card["bg"], foreground="#1d4ed8").pack(anchor="w", padx=8)
            tk.Label(card, text=corr.get("corrected", ""), font=("Segoe UI", 10, "bold"),
                     bg=card["bg"], foreground="#16a34a",
                     wraplength=680, justify=tk.LEFT).pack(anchor="w", padx=8, pady=2)
            type_key, type_default = (
                ("feedback.correction_type_style", "Style suggestion")
                if corr.get("feedback_type") == "style" else
                ("feedback.correction_type_error", "Error")
            )
            tk.Label(card, text=t(type_key, type_default), font=("Segoe UI", 8),
                     bg=card["bg"], foreground="#6b7280").pack(anchor="w", padx=8)
            if corr.get("explanation"):
                tk.Label(card, text=corr["explanation"], font=("Segoe UI", 9, "italic"),
                         bg=card["bg"], foreground="#6b7280",
                         wraplength=680, justify=tk.LEFT).pack(anchor="w", padx=8, pady=(2, 2))
            if corr.get("pattern_id"):
                tk.Label(card, text=t("feedback.review_rule", "Rule: {value}", value=corr["pattern_id"]),
                         font=("Segoe UI", 8), bg=card["bg"], foreground="#6b7280").pack(
                    anchor="w", padx=8)
            confidence = corr.get("confidence")
            if confidence is not None:
                try:
                    pct = round(float(confidence) * 100)
                    tk.Label(card, text=t("feedback.correction_confidence",
                                           "Model confidence: {value}%", value=pct),
                             font=("Segoe UI", 8), bg=card["bg"], foreground="#6b7280").pack(
                        anchor="w", padx=8, pady=(0, 4))
                except (TypeError, ValueError):
                    pass

        if revealed and decision == ctriage.PENDING:
            tk.Label(card, text=t("feedback.review_final_decision", "Final decision:"),
                     font=("Segoe UI", 9, "bold"), bg=card["bg"]).pack(anchor="w", padx=8, pady=(4, 2))
            row1 = tk.Frame(card, bg=card["bg"])
            row1.pack(fill=tk.X, padx=8)
            ttk.Button(row1, text=t("feedback.correction_save", "Save as my error"),
                       command=lambda: self._decide_correction(corr, ctriage.ACCEPTED)).pack(
                side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
            ttk.Button(row1, text=t("feedback.correction_not_error", "Not an error"),
                       command=lambda: self._decide_correction(corr, ctriage.NOT_ERROR)).pack(
                side=tk.LEFT, fill=tk.X, expand=True)
            row2 = tk.Frame(card, bg=card["bg"])
            row2.pack(fill=tk.X, padx=8, pady=(4, 8))
            ttk.Button(row2, text=t("feedback.correction_stt_error", "Transcript error"),
                       command=lambda: self._decide_correction(corr, ctriage.STT_ERROR)).pack(
                side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
            ttk.Button(row2, text=t("feedback.correction_style_only", "Style only"),
                       command=lambda: self._decide_correction(corr, ctriage.STYLE_ONLY)).pack(
                side=tk.LEFT, fill=tk.X, expand=True)
        elif decision != ctriage.PENDING:
            status_map = {
                ctriage.ACCEPTED: ("feedback.correction_saved", "Saved to your mistake tracker"),
                ctriage.NOT_ERROR: ("feedback.correction_marked_not_error", "Marked: not an error"),
                ctriage.STT_ERROR: ("feedback.correction_marked_stt", "Marked: transcript error"),
                ctriage.STYLE_ONLY: ("feedback.correction_marked_style", "Marked: style only"),
            }
            status_key, status_default = status_map.get(decision, ("", ""))
            row = tk.Frame(card, bg=card["bg"])
            row.pack(fill=tk.X, padx=8, pady=(4, 8))
            tk.Label(row, text=t(status_key, status_default), font=("Segoe UI", 9, "bold"),
                     bg=card["bg"], foreground="#1d4ed8").pack(side=tk.LEFT)
            change_btn = tk.Label(row, text=t("feedback.correction_change_decision", "Change decision"),
                                   font=("Segoe UI", 9, "underline"), bg=card["bg"],
                                   foreground="#6b7280", cursor="hand2")
            change_btn.pack(side=tk.RIGHT)
            change_btn.bind("<Button-1>", lambda _e: self._reset_correction_decision(corr))

    # ── UI-27 triage handlers ────────────────────────────────────────────────

    def _predict_correction(self, correction: dict, predicts_error: bool) -> None:
        key = self._ctriage.decision_key(correction)
        self._correction_predictions[key] = "error" if predicts_error else "okay"
        self._refresh_fix_corrections()

    def _decide_correction(self, correction: dict, decision: str) -> None:
        locked = bool(self.analysis.get("evaluation_locked"))
        key = self._ctriage.decision_key(correction)
        previous = self._correction_decisions.get(key, self._ctriage.PENDING)
        if previous == decision:
            # Android 8d2af47a: deciding the same thing twice is a no-op.
            # Without this a second click re-recorded the decision in the
            # false-alarm memory, double-counting one judgement.
            return
        updated = self._ctriage.decide_correction(
            correction, decision, self._correction_decisions, locked)
        if updated is None:
            return
        self._correction_decisions = updated
        self._ctriage.remember_correction_decision(correction, decision)

        session_id = self.session.get("id")
        if decision == self._ctriage.ACCEPTED and previous != self._ctriage.ACCEPTED:
            from app.analysis.srs_engine import ingest_corrections
            if session_id:
                ingest_corrections([correction], session_id)
        elif previous == self._ctriage.ACCEPTED and decision != self._ctriage.ACCEPTED:
            self._remove_correction_from_srs(correction)

        self._persist_correction_decisions()
        self._refresh_fix_corrections()

    def _reset_correction_decision(self, correction: dict) -> None:
        locked = bool(self.analysis.get("evaluation_locked"))
        key = self._ctriage.decision_key(correction)
        previous = self._correction_decisions.get(key)
        updated = self._ctriage.reset_correction_decision(
            correction, self._correction_decisions, locked)
        if updated is None:
            return
        self._correction_decisions = updated
        if previous == self._ctriage.ACCEPTED:
            self._remove_correction_from_srs(correction)
        self._persist_correction_decisions()
        self._refresh_fix_corrections()

    def _accept_all_high_confidence(self) -> None:
        locked = bool(self.analysis.get("evaluation_locked"))
        before = dict(self._correction_decisions)
        updated = self._ctriage.accept_all_high_confidence_corrections(
            self._corrections, self._correction_decisions, locked)
        self._correction_decisions = updated
        session_id = self.session.get("id")
        newly_accepted = [
            c for c in self._corrections
            if isinstance(c, dict)
            and updated.get(self._ctriage.decision_key(c)) == self._ctriage.ACCEPTED
            and before.get(self._ctriage.decision_key(c)) != self._ctriage.ACCEPTED
        ]
        for c in newly_accepted:
            self._ctriage.remember_correction_decision(c, self._ctriage.ACCEPTED)
        if session_id and newly_accepted:
            from app.analysis.srs_engine import ingest_corrections
            ingest_corrections(newly_accepted, session_id)
        self._persist_correction_decisions()
        self._refresh_fix_corrections()

    def _remove_correction_from_srs(self, correction: dict) -> None:
        try:
            from app.db import queries as q
            q.remove_correction_from_srs(correction, self.session.get("id"))
        except Exception:
            pass

    def _persist_correction_decisions(self) -> None:
        session_id = self.session.get("id")
        if not session_id:
            return
        try:
            from app.db import queries as q
            stamped = self._ctriage.persist_decisions_into_corrections(
                self._corrections, self._correction_decisions, self._correction_predictions)
            q.update_session_corrections(session_id, json.dumps(stamped))
            self._corrections = stamped
            self.analysis["corrections"] = stamped
        except Exception:
            pass

    def _build_redo_panel(self, parent: tk.Widget) -> None:
        """Ledger LOG-06 / UI-29. Say the top corrections out loud, now.

        Below the list rather than above it: the targets are the corrections the
        learner has just read, and a redo card offered first is a phrase with
        nothing behind it.
        """
        try:
            from app.analysis import redo_session
            from app.ui.redo_panel import SpokenRedoPanel
            targets = redo_session.redo_targets(self.analysis, self._correction_decisions)
        except Exception:
            return
        if not targets:
            return
        panel = SpokenRedoPanel(parent, targets)
        panel.pack(fill=tk.X, padx=10, pady=(4, 10))

    # ── Transcript Tab (UI-12) ──────────────────────────────────────────────────

    def _build_transcript_tab(self, parent: tk.Widget) -> None:
        """docs/parity/specs/UI-12.md — shared by this window's two entry
        points (fresh feedback and History's "view feedback" reopen)."""
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        frame = tk.Frame(parent, bg=p["surface"])
        frame.pack(fill=tk.BOTH, expand=True)

        # Not demo-gated (unlike Corrections/SOAP/Shadowing): this is the raw
        # record of what was said, not an AI-computed insight — the same
        # "real, computed from your own words" bucket as Fluency/Intelligibility.
        # Demo sessions are typed (no `learner_audio_path`), so it degrades to
        # text-only automatically via playable_transcript's own has_audio check.
        try:
            raw_transcript = json.loads(self.session.get("raw_transcript") or "[]")
        except Exception:
            raw_transcript = []
        if not raw_transcript:
            tk.Label(frame, text=t("feedback.no_transcript", "No transcript for this session."),
                     font=("Segoe UI", 10), foreground="#9ca3af", bg=p["surface"]).pack(pady=40)
            return

        canvas = tk.Canvas(frame, bg=p["surface"], highlightthickness=0)
        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=p["surface"])
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        from app.ui.playable_transcript import render_playable_transcript
        render_playable_transcript(inner, raw_transcript)

    # ── Fluency Tab ───────────────────────────────────────────────────────────

    def _build_fluency_tab(self, parent: tk.Widget) -> None:
        from app.i18n import t
        frame = tk.Frame(parent, bg="#ffffff")
        frame.pack(fill=tk.BOTH, expand=True)

        fm = self.analysis.get("fluency_metrics", {})
        if not fm:
            tk.Label(frame, text=t("feedback.no_fluency", "No fluency data for this session."),
                     font=("Segoe UI", 10), foreground="#9ca3af", bg="#ffffff").pack(pady=40)
            return

        from app.analysis.fluency_metrics import fluency_grade

        if self._is_demo:
            self._demo_real_badge(frame)

        # Header grade badge
        header = tk.Frame(frame, bg="#f0f9ff", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        header.pack(fill=tk.X, padx=12, pady=(12, 6))
        tk.Label(header, text=t("feedback.overall_fluency", "Overall Fluency"), font=("Segoe UI", 11, "bold"),
                 bg="#f0f9ff").pack(anchor="w", padx=12, pady=(8, 0))
        if self._is_demo:
            # WPM/hesitation are speech metrics — withheld for typed input rather
            # than shown as a misleading low grade. Frame this as text analysis.
            tk.Label(header, text=t("demo.fluency_demo_header", "Text analysis (demo)"),
                     font=("Segoe UI", 16, "bold"), fg="#1d4ed8", bg="#f0f9ff").pack(
                anchor="w", padx=12, pady=(2, 2))
            tk.Label(
                header,
                text=t("demo.fluency_note",
                       "Word counts and turn structure below are measured from your text. "
                       "Speaking pace, hesitation, and pronunciation need live voice — add "
                       "your key to measure them."),
                font=("Segoe UI", 9), fg="#475569", bg="#f0f9ff",
                wraplength=640, justify=tk.LEFT,
            ).pack(anchor="w", padx=12, pady=(0, 8))
        else:
            grade_label, grade_color = fluency_grade(fm)
            tk.Label(header, text=grade_label, font=("Segoe UI", 22, "bold"),
                     fg=grade_color, bg="#f0f9ff").pack(anchor="w", padx=12, pady=(2, 8))

        # Metrics grid
        metrics_frame = tk.Frame(frame, bg="#ffffff")
        metrics_frame.pack(fill=tk.X, padx=12, pady=4)

        def metric_card(parent: tk.Frame, col: int, value: str, label: str, color: str, tip: str = "") -> None:
            card = tk.Frame(parent, bg="#f9fafb", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
            card.grid(row=0, column=col, padx=6, pady=6, sticky="nsew")
            tk.Label(card, text=value, font=("Segoe UI", 20, "bold"),
                     fg=color, bg="#f9fafb").pack(pady=(10, 0))
            tk.Label(card, text=label, font=("Segoe UI", 9),
                     fg="#6b7280", bg="#f9fafb").pack(pady=(0, 4))
            if tip:
                tk.Label(card, text=tip, font=("Segoe UI", 8),
                         fg="#9ca3af", bg="#f9fafb", wraplength=110).pack(pady=(0, 8))

        wpm = fm.get("wpm")
        filler_density = fm.get("filler_density", 0)
        filler_count = fm.get("filler_count", 0)
        turn_count = fm.get("user_turn_count", 0)
        avg_len = fm.get("avg_turn_length", 0)
        word_count = fm.get("user_word_count", 0)

        # WPM color coding: 110+ green, 80-110 amber, <80 red
        wpm_color = "#16a34a" if (wpm or 0) >= 110 else ("#d97706" if (wpm or 0) >= 80 else "#dc2626")
        # Filler density: <5% green, 5-10% amber, >10% red
        filler_color = "#16a34a" if filler_density <= 5 else ("#d97706" if filler_density <= 10 else "#dc2626")

        metric_card(metrics_frame, 0,
                    f"{wpm:.0f}" if wpm else "—", "WPM", wpm_color,
                    "Use as a personal trend, not a fixed target" if self._everyday
                    else "Target: 100–130 for IMGs")
        metric_card(metrics_frame, 1,
                    f"{filler_density:.1f}%", "Filler Words", filler_color,
                    f"{filler_count} total  ·  aim < 5%")
        metric_card(metrics_frame, 2,
                    str(turn_count), "Your Turns", "#3b82f6", "")
        metric_card(metrics_frame, 3,
                    f"{avg_len:.0f}", "Avg Words/Turn", "#8b5cf6",
                    f"{word_count} total words")

        for col in range(4):
            metrics_frame.columnconfigure(col, weight=1)

        # Context card
        ctx = tk.Frame(frame, bg="#fef9c3", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        ctx.pack(fill=tk.X, padx=12, pady=(8, 12))
        tk.Label(ctx, text=(
                     t("feedback.fluency_meaning_everyday", "What this means in everyday conversation:")
                     if self._everyday else
                     t("feedback.fluency_meaning", "What this means for your OSCE / interview:")
                 ),
                 font=("Segoe UI", 9, "bold"), bg="#fef9c3").pack(anchor="w", padx=10, pady=(6, 2))
        tips = []
        if wpm and wpm < 80:
            tips.append(
                "• Your response pace was slow. Practise the same idea once more with easier wording."
                if self._everyday else
                "• WPM < 80: Examiners may perceive you as uncertain. Aim to increase pace gradually."
            )
        elif wpm and wpm > 160:
            tips.append(
                "• Your pace was very fast. Add a small pause where the listener needs the key detail."
                if self._everyday else
                "• WPM > 160: Very fast — patients and examiners may struggle to follow. Slow down slightly."
            )
        if filler_density > 10:
            tips.append(f"• Filler density {filler_density:.1f}%: High. Replace 'um/uh' with a brief pause (silence sounds more confident).")
        elif filler_density > 5:
            tips.append(f"• Filler density {filler_density:.1f}%: Moderate. Awareness is the first step — try to catch yourself.")
        if not tips:
            tips.append("• Fluency metrics look solid. Keep practising to maintain consistency under pressure.")
        tk.Label(ctx, text="\n".join(tips), font=("Segoe UI", 9),
                 bg="#fef9c3", fg="#713f12", wraplength=640, justify=tk.LEFT).pack(
            anchor="w", padx=10, pady=(0, 8))

    # ── Shadowing Tab ─────────────────────────────────────────────────────────

    def _build_intelligibility_tab(self, parent: tk.Widget) -> None:
        from app.i18n import t
        frame = tk.Frame(parent, bg="#ffffff")
        frame.pack(fill=tk.BOTH, expand=True)

        data = self.analysis.get("intelligibility") or {}
        if not data:
            tk.Label(
                frame, text=t("feedback.no_intelligibility", "No intelligibility data for this session."),
                font=("Segoe UI", 10), foreground="#9ca3af", bg="#ffffff",
            ).pack(pady=40)
            return

        if self._is_demo:
            self._demo_real_badge(frame)

        # UI-29 #5 — blind-listener observations, unwired render layer. The
        # underlying acoustic_metrics() data is already merged into this same
        # `intelligibility` dict by pronunciation_session.merge_into_result
        # for any live session that captured audio (see session_base.py).
        blind_area = tk.Frame(frame, bg="#ffffff")
        blind_area.pack(fill=tk.X, padx=12)
        from app.ui.feedback_subpanels import render_blind_observation_section
        render_blind_observation_section(blind_area, data, t=t)

        score = data.get("score")
        grade = data.get("grade", "")
        header = tk.Frame(frame, bg="#ecfdf5", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        header.pack(fill=tk.X, padx=12, pady=(12, 6))
        tk.Label(
            header, text=(
                t("feedback.intelligibility_header_everyday", "Comfortably Intelligible Everyday English")
                if self._everyday else
                t("feedback.intelligibility_header", "Comfortably Intelligible Clinical English")
            ),
            font=("Segoe UI", 11, "bold"), bg="#ecfdf5", fg="#14532d",
        ).pack(anchor="w", padx=12, pady=(8, 0))
        tk.Label(
            header, text=f"{grade}  ({score}/10)",
            font=("Segoe UI", 20, "bold"), bg="#ecfdf5", fg="#047857",
        ).pack(anchor="w", padx=12, pady=(2, 2))
        tk.Label(
            header, text=data.get("principle", ""),
            font=("Segoe UI", 9), bg="#ecfdf5", fg="#166534",
            wraplength=700, justify=tk.LEFT,
        ).pack(anchor="w", padx=12, pady=(0, 8))

        metrics = tk.Frame(frame, bg="#ffffff")
        metrics.pack(fill=tk.X, padx=12, pady=4)
        items = [
            (t("feedback.metric_avg_words", "Avg words/turn"), data.get("avg_words_per_turn")),
            (t("feedback.metric_long_turns", "Long turns"), data.get("long_turn_count")),
            (t("feedback.metric_repair", "Repair phrases"), data.get("repair_phrase_count")),
        ]
        if not self._everyday:
            items[2:2] = [
                (t("feedback.metric_signposts", "Signposts"), data.get("signpost_count")),
            ]
            items.append((
                t("feedback.metric_jargon", "Jargon density"),
                f"{data.get('jargon_density', 0)}%",
            ))
        for col, (label, value) in enumerate(items):
            card = tk.Frame(metrics, bg="#f8fafc", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
            card.grid(row=0, column=col, sticky="nsew", padx=4, pady=4)
            tk.Label(card, text=str(value), font=("Segoe UI", 15, "bold"),
                     bg="#f8fafc", fg="#1d4ed8").pack(pady=(8, 0))
            tk.Label(card, text=label, font=("Segoe UI", 8),
                     bg="#f8fafc", fg="#6b7280").pack(pady=(0, 8))
            metrics.columnconfigure(col, weight=1)

        body = tk.Frame(frame, bg="#fff7ed", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        body.pack(fill=tk.BOTH, expand=True, padx=12, pady=(8, 12))
        tk.Label(body, text=t("feedback.coach_focus", "Coach focus"), font=("Segoe UI", 10, "bold"),
                 bg="#fff7ed", fg="#9a3412").pack(anchor="w", padx=10, pady=(8, 2))
        for item in data.get("coaching", []):
            tk.Label(
                body, text=f"- {item}", font=("Segoe UI", 9),
                bg="#fff7ed", fg="#374151", wraplength=700, justify=tk.LEFT,
            ).pack(anchor="w", padx=16, pady=2)
        examples = data.get("jargon_examples") or []
        if examples:
            tk.Label(
                body, text=t("feedback.jargon_examples", "Jargon to translate next time: {examples}", examples=", ".join(examples)),
                font=("Segoe UI", 9, "italic"), bg="#fff7ed", fg="#6b7280",
                wraplength=700, justify=tk.LEFT,
            ).pack(anchor="w", padx=10, pady=(8, 8))

    def _build_shadowing_tab(self, parent: tk.Widget) -> None:
        from app.i18n import t
        frame = tk.Frame(parent, bg="#ffffff")
        frame.pack(fill=tk.BOTH, expand=True)

        if self._is_demo:
            self._demo_locked_panel(frame, (
                t("demo.locked_shadowing_everyday",
                    "Natural everyday alternatives for your difficult turns, with "
                    "listen-and-repeat audio, unlock with your free key.")
                if self._everyday else
                t("demo.locked_shadowing",
                    "Senior-attending rewrites of your weak sentences, with listen-and-repeat "
                    "audio to train fluent phrasing, unlock with your free key."
                )))
            return

        items = self.analysis.get("shadowing_items", [])
        if not items:
            from app.i18n import t
            tk.Label(frame,
                     text=t("feedback.no_shadowing_material", "No shadowing material for this session.\n(Requires at least 2 student turns and an API backend.)"),
                     font=("Segoe UI", 10), foreground="#9ca3af", bg="#ffffff").pack(pady=40)
            return

        intro = tk.Frame(frame, bg="#f0fdf4", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        intro.pack(fill=tk.X, padx=12, pady=(10, 6))
        from app.i18n import t
        tk.Label(intro,
                 text=(t(
                     "feedback.shadowing_intro_everyday",
                     "🎯  Shadowing: listen to the natural alternative, then say it out loud.\n"
                     "This builds fast retrieval for ordinary real-life English."
                 ) if self._everyday else t(
                     "feedback.shadowing_intro",
                     "🎯  Shadowing: listen to the ideal version, then imitate it out loud.\n"
                     "This trains your mouth to produce fluent clinical English automatically."
                 )),
                 font=("Segoe UI", 10), bg="#f0fdf4", fg="#14532d",
                 justify=tk.LEFT).pack(padx=12, pady=10)

        canvas = tk.Canvas(frame, bg="#ffffff")
        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg="#ffffff")
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        for idx, item in enumerate(items, 1):
            card = tk.Frame(inner, bg="#f0f9ff", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
            card.pack(fill=tk.X, padx=12, pady=8)

            tk.Label(card, text=f"#{idx}", font=("Segoe UI", 9, "bold"),
                     bg="#f0f9ff", fg="#1d4ed8").pack(anchor="w", padx=10, pady=(8, 0))

            # You said
            from app.i18n import t
            tk.Label(card, text=t("feedback.shadowing_you_said", "You said:"), font=("Segoe UI", 9, "bold"),
                     bg="#f0f9ff", fg="#dc2626").pack(anchor="w", padx=10, pady=(4, 0))
            tk.Label(card, text=item.get("student_said", ""),
                     font=("Segoe UI", 10), bg="#fee2e2", fg="#7f1d1d",
                     wraplength=660, justify=tk.LEFT).pack(anchor="w", fill=tk.X, padx=10, pady=(2, 6))

            # Ideal version
            from app.i18n import t
            tk.Label(card, text=t("feedback.shadowing_ideal_version", "Ideal version:"), font=("Segoe UI", 9, "bold"),
                     bg="#f0f9ff", fg="#16a34a").pack(anchor="w", padx=10)
            ideal_text = item.get("ideal_version", "")
            tk.Label(card, text=ideal_text,
                     font=("Segoe UI", 10, "italic"), bg="#dcfce7", fg="#14532d",
                     wraplength=660, justify=tk.LEFT).pack(anchor="w", fill=tk.X, padx=10, pady=(2, 4))

            # Why
            why = item.get("why", "")
            if why:
                tk.Label(card, text=f"💡 {why}",
                         font=("Segoe UI", 9), bg="#f0f9ff", fg="#6b7280",
                         wraplength=660, justify=tk.LEFT).pack(anchor="w", padx=10, pady=(0, 4))

            # Listen button (TTS)
            btn_row = tk.Frame(card, bg="#f0f9ff")
            btn_row.pack(anchor="w", padx=10, pady=(4, 10))
            from app.i18n import t
            listen_btn = ttk.Button(btn_row, text=t("feedback.shadowing_listen_btn", "▶ Listen (TTS)"))
            listen_btn.pack(side=tk.LEFT)
            listen_btn.config(
                command=lambda t=ideal_text, b=listen_btn: self._play_shadowing_tts(t, b)
            )
            tk.Label(btn_row, text="  " + t("feedback.shadowing_instruction", "then shadow aloud immediately after"),
                     font=("Segoe UI", 9), bg="#f0f9ff", fg="#6b7280").pack(side=tk.LEFT)

    def _play_shadowing_tts(self, text: str, btn: ttk.Button) -> None:
        """Generate TTS in background then play via AudioPlayer."""
        from app.i18n import t
        btn.config(state=tk.DISABLED, text=t("feedback.shadowing_generating", "Generating…"))

        def worker():
            from app.analysis.shadowing_engine import synthesize_tts
            result = synthesize_tts(text)
            from app.ui.ui_dispatch import call_soon
            call_soon(btn, self._on_tts_ready, result, btn)

        threading.Thread(target=worker, daemon=True).start()

    def _on_tts_ready(self, result: Optional[tuple[Optional[bytes], int]], btn: ttk.Button) -> None:
        from app.i18n import t
        btn.config(state=tk.NORMAL, text=t("feedback.shadowing_listen_btn", "▶ Listen (TTS)"))
        if not result or not result[0]:
            messagebox.showwarning(
                "Shadowing TTS",
                "Could not generate audio.\n"
                "Check your API keys or Windows TTS settings.",
                parent=self.win,
            )
            return
            
        audio, sample_rate = result
        try:
            from app.voice.audio_io import AudioPlayer
            # Stop any previous shadowing player
            if getattr(self, "_shadow_player", None) is not None:
                try:
                    self._shadow_player.stop()
                except Exception:
                    pass
            player = AudioPlayer(sample_rate)
            player.start()
            player.play(audio)
            self._shadow_player = player
            # Schedule stop after audio drains
            bytes_per_ms = (sample_rate * 2) / 1000 # 2 bytes per sample for int16
            duration_ms = int(len(audio) / bytes_per_ms) + 500
            self.win.after(duration_ms, self._stop_shadow_player)
        except Exception as exc:
            messagebox.showwarning(t("feedback.tts_title", "Shadowing TTS"), t("feedback.tts_failed", "Audio playback failed: {error}", error=exc), parent=self.win)

    def _stop_shadow_player(self) -> None:
        if getattr(self, "_shadow_player", None) is not None:
            try:
                self._shadow_player.stop()
            except Exception:
                pass
            self._shadow_player = None

    # ── Summary Tab ───────────────────────────────────────────────────────────

    def _build_summary_tab(self, parent: tk.Widget) -> None:
        from app.i18n import t
        frame = tk.Frame(parent)
        frame.pack(fill=tk.BOTH, expand=True)

        summary = self.analysis.get("summary_feedback", "")

        # UI-13 · AI-response report entry point ② (surface="feedback_summary").
        ttk.Button(frame, text=t("ai_report.entry_btn", "⚑ Report"),
                  command=self._report_summary_feedback).pack(anchor="e",
                                                               padx=8, pady=(6, 0))

        from app.i18n import t as i18n_t
        # Sized to its own text (re-measured on resize): a fixed-height box
        # with a scrollbar inside the already-scrolling window left a large
        # empty panel under a short summary and nested two scroll areas.
        text_widget = tk.Text(frame, wrap=tk.WORD, font=("Segoe UI", 11), bg="#f8fafc", relief=tk.FLAT,
                    padx=16, pady=12, height=4)
        text_widget.pack(fill=tk.X)
        text_widget.insert("1.0", summary or i18n_t("feedback.no_summary", "No summary feedback available."))
        text_widget.config(state=tk.DISABLED)

        def _fit_height(_event=None) -> None:
            try:
                lines = text_widget.count("1.0", "end", "displaylines")
                lines = int(lines[0]) if lines else 1
                if int(text_widget.cget("height")) != max(2, lines):
                    text_widget.config(height=max(2, lines))
            except (tk.TclError, TypeError, ValueError):
                pass

        text_widget.bind("<Configure>", _fit_height, add="+")

        # Fluency strip — compact, non-judgmental, always visible in Summary
        fm = self.analysis.get("fluency_metrics") or {}
        if fm:
            strip = tk.Frame(frame, bg="#f0fdf4", relief=tk.FLAT, bd=0,
                             highlightbackground="#bbf7d0", highlightthickness=1)
            strip.pack(fill=tk.X, padx=8, pady=(4, 0))
            parts = []
            wpm_val = fm.get("words_per_minute") or fm.get("wpm")
            if wpm_val:
                parts.append(f"{int(wpm_val)} wpm")
            frate = fm.get("filler_rate") or fm.get("filler_density")
            if frate is not None:
                parts.append(f"fillers {frate:.1f}%")
            ttr = fm.get("talk_time_ratio")
            if ttr is not None:
                parts.append(f"talk share {int(ttr * 100)}%")
            band = fm.get("confidence_band", "")
            if band:
                parts.append(band)
            strip_text = "  ·  ".join(parts) if parts else ""
            if strip_text:
                tk.Label(strip, text=strip_text,
                         font=("Segoe UI", 9), bg="#f0fdf4", fg="#166534",
                         anchor="w").pack(side=tk.LEFT, padx=10, pady=5)
            wpc = fm.get("user_word_count", 0)
            if wpc:
                tk.Label(strip,
                         text=t("feedback.fluency_words_spoken", "You spoke {n} words", n=wpc),
                         font=("Segoe UI", 9, "italic"), bg="#f0fdf4", fg="#166534",
                         anchor="e").pack(side=tk.RIGHT, padx=10, pady=5)

        # Debrief-promise check — verdicts on commitments the student made to
        # the AI tutor in a previous debrief (the debrief→practice closed loop).
        commitment_results = self.analysis.get("commitment_results") or []
        if isinstance(commitment_results, list) and commitment_results:
            promise_box = tk.Frame(frame, bg="#eff6ff", relief=tk.FLAT, bd=0,
                                   highlightbackground="#bfdbfe", highlightthickness=1)
            promise_box.pack(fill=tk.X, padx=8, pady=(4, 0))
            tk.Label(promise_box,
                     text=t("feedback.promise_title", "Debrief promises checked this session"),
                     font=("Segoe UI", 9, "bold"), bg="#eff6ff", fg="#1e40af",
                     anchor="w").pack(fill=tk.X, padx=10, pady=(6, 0))
            _ICONS = {"kept": "✅", "missed": "⚠️", "not_applicable": "➖"}
            for item in commitment_results[:3]:
                if not isinstance(item, dict):
                    continue
                verdict = str(item.get("result") or "").strip().lower()
                icon = _ICONS.get(verdict, "➖")
                commitment_text = str(item.get("commitment") or "").strip()
                evidence = str(item.get("evidence") or "").strip()
                line = f"{icon} {commitment_text}"
                if evidence:
                    line += f" — {evidence}"
                tk.Label(promise_box, text=line, font=("Segoe UI", 9),
                         bg="#eff6ff", fg="#1e3a8a", wraplength=640,
                         justify=tk.LEFT, anchor="w").pack(
                    fill=tk.X, padx=10, pady=(2, 0))
            tk.Frame(promise_box, bg="#eff6ff", height=6).pack()

        # UI-03 §B4 — the Everyday Phrasebook recap, only for Survival/Lounge/
        # Listening sessions and only when the sheet actually offered something
        # (matches Open Book's "no aids, no badge" rule).
        if self._everyday:
            try:
                from app.analysis import everyday_phrasebook as _ephrase
                aids = _ephrase.aids_from_case_json(self.session.get("raw_case_json") or "{}")
            except Exception:
                aids = None
            if aids is not None and aids.any and aids.offered:
                from app.ui.phrasebook_widgets import PhrasebookRecapCard, open_drill
                case_name = str(self.session.get("case_name") or "Everyday")
                PhrasebookRecapCard(
                    frame, aids.offered, aids.used,
                    on_drill_unused=lambda unused: open_drill(self.win, unused),
                    source=f"Everyday · {case_name}",
                ).pack(fill=tk.X, padx=8, pady=(4, 0))

        footer = tk.Frame(frame, bg="#f9fafb")
        footer.pack(fill=tk.X, padx=8, pady=(2, 4))

        # Anki cards preview
        cards = self.analysis.get("anki_cards", [])
        if cards:
            from app.i18n import t as i18n_t
            tk.Label(footer, text=i18n_t("feedback.anki_generated", "{n} Anki card(s) generated — use 'Export Anki' to save.", n=len(cards)),
                     font=("Segoe UI", 9, "italic"), foreground="#6b7280",
                     bg="#f9fafb").pack(side=tk.LEFT)

        # Session cost — shown here rather than buried in the action bar
        session_id = self.session.get("id")
        if session_id:
            try:
                from app.db.queries import get_session_cost
                cost_val = get_session_cost(session_id)
                if cost_val and cost_val > 0:
                    tk.Label(
                        footer,
                        text=t("feedback.api_cost", "API cost this session: ${cost}", cost=f"{cost_val:.3f}"),
                        font=("Segoe UI", 9), bg="#f9fafb", fg="#9ca3af",
                    ).pack(side=tk.RIGHT)
            except Exception:
                pass

    def _report_summary_feedback(self) -> None:
        from app.db import queries
        from app.ui.report_dialogs import show_ai_response_report_dialog
        show_ai_response_report_dialog(
            self.win,
            ai_response=self.analysis.get("summary_feedback", "") or "",
            surface="feedback_summary",
            provider=queries.get_setting("feedback_backend", "gemini"),
            model=str(self.analysis.get("analysis_model") or ""),
        )

    # ── Actions ───────────────────────────────────────────────────────────────

    def _practice_again(self) -> None:
        if self._on_practice_again:
            self._on_practice_again()
        # Keep the feedback window open so the user can still review their corrections.
        # Iconify so it's out of the way but retrievable. A transient window can't be
        # iconified on Windows ("it is a transient"), so drop that relationship first.
        try:
            self.win.transient()
        except tk.TclError:
            pass
        self.win.iconify()

    def _open_debrief(self) -> None:
        from app.ui.debrief_window import DebriefWindow
        DebriefWindow(self.win, self.session, self.analysis)

    def _export_anki(self) -> None:
        from app.i18n import t
        path = filedialog.asksaveasfilename(
            defaultextension=".apkg",
            filetypes=[("Anki Package", "*.apkg")],
            title="Save Anki Deck",
        )
        if not path:
            return
        from app.export.anki_exporter import export_sessions_to_apkg
        # The fresh analysis may not be in self.session yet (it was loaded at
        # window-open time) — re-read the row so the cards are found.
        session = self.session
        sid = session.get("id")
        if sid:
            from app.db.queries import get_session
            session = get_session(sid) or session
        saved = export_sessions_to_apkg([session], path)
        if saved:
            messagebox.showinfo(t("export.anki_title", "Export Anki"), t("common.saved_to", "Saved: {path}", path=saved))
        else:
            messagebox.showinfo(t("export.anki_title", "Export Anki"), t("feedback.anki_none", "No Anki cards found for this session — nothing exported."))

    def _save_docx(self) -> None:
        from app.i18n import t
        from app.export.docx_exporter import generate_report, suggest_filename
        export_dir = get_setting("docx_export_dir")
        initial_dir = export_dir if export_dir and os.path.isdir(export_dir) else None
        path = filedialog.asksaveasfilename(
            defaultextension=".docx",
            filetypes=[("Word Document", "*.docx")],
            initialfile=suggest_filename(self.session),
            initialdir=initial_dir,
            title="Save Docx Report",
        )
        if path:
            generate_report(self.session, path)
            save_docx_path(self.session.get("id", 0), path)
            messagebox.showinfo(t("feedback.docx_title", "Save Docx"), t("common.saved_to", "Saved: {path}", path=path))

    def _copy_share_card(self) -> None:
        from app.i18n import t
        from app.export.share_report import build_share_card
        text = build_share_card(self.session)
        try:
            self.win.clipboard_clear()
            self.win.clipboard_append(text)
            messagebox.showinfo(t("share.card_title", "Share Card"), t("share.copied", "Copied a de-identified progress card to the clipboard."), parent=self.win)
        except Exception as exc:
            messagebox.showwarning(t("share.card_title", "Share Card"), t("share.copy_failed", "Could not copy to clipboard: {error}", error=exc), parent=self.win)

    def _save_share_card_image(self) -> None:
        """Save this session's de-identified card as a shareable PNG — an image
        is what actually travels in messengers, unlike copied text."""
        from datetime import date
        from app.i18n import t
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
            render_session_card(self.session, path)
            messagebox.showinfo(
                t("share.image_saved_title", "Saved"),
                t("share.image_saved_body", "Share card image saved to {path}", path=path),
                parent=self.win,
            )
        except Exception as exc:
            messagebox.showwarning(t("share.card_title", "Share Card"), t("share.image_failed", "Could not save the card image: {error}", error=exc), parent=self.win)

    def _auto_save_docx(self) -> None:
        from app.export.docx_exporter import generate_report, suggest_filename
        export_dir = get_setting("docx_export_dir")
        if not export_dir or not os.path.isdir(export_dir):
            return
        fname = suggest_filename(self.session)
        path = os.path.join(export_dir, fname)
        try:
            generate_report(self.session, path)
            save_docx_path(self.session.get("id", 0), path)
        except Exception:
            pass
