import json
import os
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from typing import Optional

import config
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

        # One-time 'how to read your scores' banner above the tabs (first session).
        from app.ui import coach
        coach.maybe_feedback_explainer(self.win)

        # Keyless-demo framing: a persistent banner so the user never mistakes the
        # limited demo for the limits of the app.
        self._is_demo = bool(analysis.get("_demo"))
        if self._is_demo:
            self._build_demo_banner(self.win)

        self._notebook = ttk.Notebook(self.win)
        self._notebook.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        # Summary first — gives immediate "so what?" before detailed tabs
        self._build_summary_tab(self._notebook)
        self._build_next_practice_tab(self._notebook)
        self._build_scores_tab(self._notebook)
        self._build_self_assessment_tab(self._notebook)
        self._build_corrections_tab(self._notebook)
        if not self._everyday:
            self._build_checklist_tab(self._notebook)
        self._build_fluency_tab(self._notebook)
        self._build_intelligibility_tab(self._notebook)
        if not self._everyday:
            self._build_soap_tab(self._notebook)
        self._build_shadowing_tab(self._notebook)

        # Bottom action bar — shared surface + hairline rule (see app.ui.dialogs).
        action_bar = dialogs.action_bar(self.win)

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
            # "Practice again" — keep window open so user can still review corrections
            corrections = analysis.get("corrections") or []
            if corrections and on_practice_again:
                dialogs.button(
                    action_bar,
                    t("feedback.practice_corrections", "↩  Practice these {n} corrections", n=len(corrections)),
                    self._practice_again, variant="accent", scale=dpi_scale,
                ).pack(side=tk.LEFT, padx=6, pady=6)

            ttk.Button(action_bar, text=t("feedback.export_anki", "Export Anki"), command=self._export_anki).pack(side=tk.LEFT, padx=4, pady=6)
            ttk.Button(action_bar, text=t("feedback.save_docx", "Save Docx Report"), command=self._save_docx).pack(side=tk.LEFT, padx=4, pady=6)
            ttk.Button(action_bar, text=t("feedback.copy_share", "Copy Share Card"), command=self._copy_share_card).pack(side=tk.LEFT, padx=4, pady=6)
            ttk.Button(action_bar, text=t("feedback.share_image", "Save Card Image"), command=self._save_share_card_image).pack(side=tk.LEFT, padx=4, pady=6)
            if not self._everyday:
                ttk.Button(
                    action_bar,
                    text=t("feedback.debrief", "Debrief with AI Tutor"),
                    command=self._open_debrief,
                ).pack(side=tk.LEFT, padx=4, pady=6)

            ttk.Button(action_bar, text=t("feedback.close", "Close"), command=self._on_destroy).pack(side=tk.RIGHT, padx=6, pady=6)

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
        if self._on_close_cb:
            self._on_close_cb()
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

    def _build_next_practice_tab(self, nb: ttk.Notebook) -> None:
        from app.i18n import t

        frame = tk.Frame(nb, bg="#ffffff")
        nb.add(frame, text=t("feedback.next_practice_tab", "Next Practice"))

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

    def _build_self_assessment_tab(self, nb: ttk.Notebook) -> None:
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

        frame = tk.Frame(nb, bg="#f8fafc")
        nb.add(frame, text=t("feedback.self_assessment_tab", "Self-Assessment"))

        tk.Label(frame, text=t("feedback.self_assessment_q", "How did you feel you performed?"),
                 font=("Segoe UI", 11, "bold"), bg="#f8fafc").pack(pady=(16, 2))
        tk.Label(frame,
                 text=t("feedback.self_assessment_hint", "Rate yourself on each dimension then click Submit  (0 = poor · 10 = excellent)"),
                 font=("Segoe UI", 9), foreground="#6b7280", bg="#f8fafc").pack(pady=(0, 12))

        self._sa_sliders: dict[str, tk.DoubleVar] = {}

        # Pre-fill with any previously saved self scores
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
            var = tk.DoubleVar(value=float(initial) if initial is not None else 5.0)
            self._sa_sliders[key] = var
            scale = ttk.Scale(row, from_=0, to=10, orient=tk.HORIZONTAL,
                              variable=var, length=200)
            scale.pack(side=tk.LEFT, padx=8)
            val_lbl = tk.Label(row, text=f"{var.get():.1f}", width=4,
                               font=("Segoe UI", 10), bg="#f8fafc")
            val_lbl.pack(side=tk.LEFT)
            scale.config(command=lambda v, lbl=val_lbl: lbl.config(text=f"{float(v):.1f}"))

        self._sa_status_var = tk.StringVar(value="")
        tk.Label(frame, textvariable=self._sa_status_var, bg="#f8fafc",
                 font=("Segoe UI", 9, "italic"), foreground="#16a34a").pack(pady=(8, 0))

        ttk.Button(frame, text=t("feedback.submit_self_assessment", "Submit Self-Assessment"),
                   command=self._submit_self_assessment).pack(pady=8)

    def _submit_self_assessment(self) -> None:
        import json as _json
        from app.db import queries as _q
        self_scores = {k: round(v.get(), 1) for k, v in self._sa_sliders.items()}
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
        self._sa_status_var.set("Saved — the Scores tab now includes your rating and delta.")
        if hasattr(self, "_scores_tab_frame"):
            self._notebook.select(self._scores_tab_frame)

    # ── Scores Tab ────────────────────────────────────────────────────────────

    def _build_scores_tab(self, nb: ttk.Notebook) -> None:
        from app.i18n import t
        frame = tk.Frame(nb)
        self._scores_tab_frame = frame
        nb.add(frame, text=t("feedback.scores_tab", "Scores"))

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
            tk.Label(
                card, text=reliability.get("notice", ""),
                font=("Segoe UI", 9), bg=bg, fg="#374151",
                wraplength=700, justify=tk.LEFT,
            ).pack(anchor="w", padx=10, pady=(0, 8))

        for metric, score in scores.items():
            try:
                score = float(score)
            except (TypeError, ValueError):
                continue
            card = tk.Frame(inner, bg="#f0f9ff", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
            card.pack(fill=tk.X, padx=12, pady=6)

            label = metric.replace("_", " ").title()
            tk.Label(card, text=label, font=("Segoe UI", 11, "bold"),
                     bg="#f0f9ff").pack(anchor="w", padx=10, pady=(8, 2))

            bar_frame = tk.Frame(card, bg="#f0f9ff")
            bar_frame.pack(fill=tk.X, padx=10, pady=4)

            # Claude score bar
            self._draw_score_bar(bar_frame, f"Claude: {score:.1f}/10", score, "#3b82f6")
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
        self._draw_score_bar(area, f"Self: {self_val:.1f}/10", self_val, "#10b981")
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
        clamped = max(0.0, min(value, 10.0))
        fill_w = int(300 * clamped / 10)
        tk.Frame(bar_bg, bg=color, width=fill_w, height=16).place(x=0, y=0)

    # ── Checklist Tab ─────────────────────────────────────────────────────────

    def _build_checklist_tab(self, nb: ttk.Notebook) -> None:
        from app.i18n import t
        frame = tk.Frame(nb)
        nb.add(frame, text=t("feedback.checklist_tab", "Checklist"))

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

    def _build_soap_tab(self, nb: ttk.Notebook) -> None:
        from app.i18n import t
        frame = tk.Frame(nb)
        nb.add(frame, text=t("feedback.soap_tab", "SOAP"))

        if self._is_demo:
            self._demo_locked_panel(frame, t(
                "demo.locked_soap",
                "An AI-written SOAP note from your encounter — plus the model-answer "
                "reference to compare against — unlocks with your free key."))
            return

        soap = self.analysis.get("soap_note")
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

        def make_soap_panel(title: str, soap_dict: Optional[dict]) -> tk.Frame:
            panel = tk.Frame(paned)
            tk.Label(panel, text=title, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=4)
            if not soap_dict:
                tk.Label(panel, text=t("feedback.soap_na", "N/A"), foreground="#9ca3af", font=("Segoe UI", 9)).pack()
                return panel
            for key, label in [("subjective", "S"), ("objective", "O"), ("assessment", "A"), ("plan", "P")]:
                tk.Label(panel, text=f"{label}:", font=("Segoe UI", 10, "bold"), foreground="#1d4ed8").pack(anchor="w", padx=4, pady=(6, 0))
                # NB: must not be named ``t`` — that would shadow the i18n
                # lookup above and make the empty-panel branch crash.
                txt = tk.Text(panel, wrap=tk.WORD, height=4, font=("Segoe UI", 10), bg="#f8fafc", relief=tk.FLAT)
                txt.insert("1.0", soap_dict.get(key, ""))
                txt.config(state=tk.DISABLED)
                txt.pack(fill=tk.X, padx=4, pady=2)
            return panel

        left = make_soap_panel(t("feedback.soap_yours", "Your SOAP Note"), soap)
        paned.add(left, weight=1)

        ref_soap = None
        if ref_soap_str:
            try:
                ref_soap = json.loads(ref_soap_str) if isinstance(ref_soap_str, str) else ref_soap_str
            except Exception:
                pass
        right = make_soap_panel(t("feedback.soap_reference", "Reference SOAP (Model Answer)"), ref_soap)
        paned.add(right, weight=1)

    # ── Corrections Tab ───────────────────────────────────────────────────────

    def _build_corrections_tab(self, nb: ttk.Notebook) -> None:
        from app.i18n import t
        frame = tk.Frame(nb)
        nb.add(frame, text=t("feedback.corrections_tab", "Corrections"))

        if self._is_demo:
            self._demo_locked_panel(frame, t(
                "demo.locked_corrections",
                "Turn-by-turn corrections of what you actually said — with the fixed "
                "phrasing, an explanation, and Anki cards — unlock with your free key."))
            return

        corrections = self.analysis.get("corrections", [])
        if not corrections:
            tk.Label(frame, text=t("feedback.no_corrections", "No corrections — great work!"),
                     font=("Segoe UI", 10), foreground="#16a34a").pack(pady=40)
            return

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

        canvas = tk.Canvas(frame, bg="#ffffff")
        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg="#ffffff")
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        for i, corr in enumerate(corrections, 1):
            card = tk.Frame(inner, bg="#fff7ed", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
            card.pack(fill=tk.X, padx=10, pady=6)
            turn_idx = corr.get("turn_index")
            turn_label = t("feedback.turn_label", "Turn {n}", n=turn_idx) if turn_idx is not None else "?"
            tk.Label(card, text=f"#{i}  [{turn_label}]",
                     font=("Segoe UI", 9, "bold"), bg="#fff7ed", foreground="#92400e").pack(anchor="w", padx=8, pady=(6, 2))
            # Show what the student actually said at this turn for quick context.
            context = transcript_map.get(turn_idx, "") if turn_idx is not None else ""
            if context:
                short = (context[:110] + "…") if len(context) > 110 else context
                from app.i18n import t
                label_text = t("feedback.you_said", 'You said: "{short}"', short=short)
                tk.Label(card, text=label_text,
                         font=("Segoe UI", 9, "italic"), bg="#fff7ed", foreground="#78350f",
                         wraplength=680, justify=tk.LEFT).pack(anchor="w", padx=8, pady=(0, 2))
            tk.Label(card, text=f"Original: {corr.get('original', '')}",
                     font=("Segoe UI", 10), bg="#fff7ed", foreground="#dc2626",
                     wraplength=680, justify=tk.LEFT).pack(anchor="w", padx=8, pady=2)
            tk.Label(card, text=f"Corrected: {corr.get('corrected', '')}",
                     font=("Segoe UI", 10), bg="#fff7ed", foreground="#16a34a",
                     wraplength=680, justify=tk.LEFT).pack(anchor="w", padx=8, pady=2)
            tk.Label(card, text=corr.get("explanation", ""),
                     font=("Segoe UI", 9, "italic"), bg="#fff7ed", foreground="#6b7280",
                     wraplength=680, justify=tk.LEFT).pack(anchor="w", padx=8, pady=(2, 8))

    # ── Fluency Tab ───────────────────────────────────────────────────────────

    def _build_fluency_tab(self, nb: ttk.Notebook) -> None:
        from app.i18n import t
        frame = tk.Frame(nb, bg="#ffffff")
        nb.add(frame, text=t("feedback.fluency_tab", "Fluency"))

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

    def _build_intelligibility_tab(self, nb: ttk.Notebook) -> None:
        from app.i18n import t
        frame = tk.Frame(nb, bg="#ffffff")
        nb.add(frame, text=t("feedback.intelligibility_tab", "Intelligibility"))

        data = self.analysis.get("intelligibility") or {}
        if not data:
            tk.Label(
                frame, text=t("feedback.no_intelligibility", "No intelligibility data for this session."),
                font=("Segoe UI", 10), foreground="#9ca3af", bg="#ffffff",
            ).pack(pady=40)
            return

        if self._is_demo:
            self._demo_real_badge(frame)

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

    def _build_shadowing_tab(self, nb: ttk.Notebook) -> None:
        from app.i18n import t
        frame = tk.Frame(nb, bg="#ffffff")
        nb.add(frame, text=t("feedback.shadowing_tab", "Shadowing"))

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
            self.win.after(0, lambda: self._on_tts_ready(result, btn))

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

    def _build_summary_tab(self, nb: ttk.Notebook) -> None:
        from app.i18n import t
        frame = tk.Frame(nb)
        nb.add(frame, text=t("feedback.summary_tab", "Summary"))

        summary = self.analysis.get("summary_feedback", "")

        from app.i18n import t as i18n_t
        text_widget = tk.Text(frame, wrap=tk.WORD, font=("Segoe UI", 11), bg="#f8fafc", relief=tk.FLAT,
                    padx=16, pady=12)
        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=text_widget.yview)
        text_widget.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        text_widget.pack(fill=tk.BOTH, expand=True)
        text_widget.insert("1.0", summary or i18n_t("feedback.no_summary", "No summary feedback available."))
        text_widget.config(state=tk.DISABLED)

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
