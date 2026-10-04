"""UI-29 — the feedback sub-panels hidden behind UI-17's old "PARTIAL" label.

Each panel here consumes an analysis engine that already ships on desktop
(session_reflection.py / misconception_review.py / the acoustic block inside
``analysis["intelligibility"]`` / scoring_calibration.py) — the gap this
module closes is purely the render layer, exactly as
``docs/parity/specs/UI-29.md`` describes it. Panel numbers below (#1..#10)
match that spec card.

#1 (SpokenRedoPanel) and #8 (FixGroupContent, which needs UI-27's correction
triage) are not here — #1 already exists as ``app/ui/redo_panel.py``, and #8
is intentionally deferred to UI-27.
"""
from __future__ import annotations

import json
import tkinter as tk
from tkinter import ttk
from typing import Callable, Mapping, Optional, Sequence


# ── #6 Locked feedback panel — build first, reused by every other panel ────

class LockedFeedbackPanel(tk.Frame):
    """The generic 'this needs your free key' placeholder for demo sessions.

    Android substitutes this for whichever real panel would have rendered
    once ``evaluation.evaluationLocked`` is true, so a demo never shows an
    empty card that looks like real data came back blank.
    """

    def __init__(self, parent: tk.Widget, message: str, **kwargs) -> None:
        from app.ui import theme
        p = theme.PALETTE
        kwargs.setdefault("bg", p["surface"])
        super().__init__(parent, **kwargs)
        tk.Label(self, text="🔒", font=("Segoe UI", 22), bg=p["surface"]).pack(pady=(10, 2))
        tk.Label(self, text=message, font=("Segoe UI", 9), bg=p["surface"],
                 fg=p["text_muted"], wraplength=520, justify=tk.CENTER).pack(pady=(0, 10), padx=12)


# ── #9 Evidence confidence badge — small, reused inside OVERVIEW ───────────

_CONFIDENCE_COLORS = {
    "high": ("#dcfce7", "#166534", "✓"),
    "medium": ("#fef9c3", "#854d0e", "~"),
    "low": ("#fee2e2", "#991b1b", "⚠"),
}


def evidence_confidence_badge(
    parent: tk.Widget,
    confidence: str,
    word_count: Optional[int] = None,
    t: Optional[Callable[..., str]] = None,
) -> tk.Widget:
    """LOG-26's confidence value, visualized — LOW/MEDIUM/HIGH, 3 colors + icon."""
    t = t or (lambda key, default="", **kw: default.format(**kw) if kw else default)
    confidence = str(confidence or "medium").lower()
    if confidence not in _CONFIDENCE_COLORS:
        confidence = "medium"
    bg, fg, icon = _CONFIDENCE_COLORS[confidence]
    label_text = t(f"feedback.confidence_{confidence}", confidence)
    text = f"{icon} {label_text}"
    if word_count is not None:
        text += f" · {word_count} words"
    badge = tk.Label(parent, text=text, font=("Segoe UI", 9, "bold"),
                      bg=bg, fg=fg, padx=8, pady=3)
    return badge


# ── #2 Session reflection ────────────────────────────────────────────────

_FEELING_LABELS = {
    "stuck": ("feedback.feeling_stuck", "😣 Stuck"),
    "effortful": ("feedback.feeling_effortful", "😅 Effortful"),
    "comfortable": ("feedback.feeling_comfortable", "😌 Comfortable"),
}

_REASON_TEXT = {
    "retry": ("feedback.reflect_reason_retry", "You've tried this case before — how did it go this time?"),
    "new_mode": ("feedback.reflect_reason_new_mode", "First time in this mode — how did it feel?"),
    "performance_shift": (
        "feedback.reflect_reason_performance_shift",
        "This score moved a lot compared to your recent sessions — how did it feel?",
    ),
}


class SessionReflectionBlock(tk.Frame):
    """LOG-18's feeling picker. Auto-expands only when a learning event (a
    retry, a new mode, or a score swing) justifies asking — never on a timer.
    """

    def __init__(
        self,
        parent: tk.Widget,
        prompt_reason: Optional[str],
        selected_feeling: Optional[str],
        plan_count: int,
        on_select_feeling: Callable[[str], None],
        on_practice_now: Optional[Callable[[], None]] = None,
        t: Optional[Callable[..., str]] = None,
        **kwargs,
    ) -> None:
        from app.ui import theme
        p = theme.PALETTE
        t = t or (lambda key, default="", **kw: default.format(**kw) if kw else default)
        kwargs.setdefault("bg", p["surface"])
        super().__init__(parent, **kwargs)

        if prompt_reason and prompt_reason in _REASON_TEXT:
            key, default = _REASON_TEXT[prompt_reason]
            tk.Label(self, text=t(key, default), font=("Segoe UI", 9, "italic"),
                      bg=p["surface"], fg=p["text_muted"], wraplength=520,
                      justify=tk.LEFT).pack(anchor="w", pady=(0, 6))

        row = tk.Frame(self, bg=p["surface"])
        row.pack(anchor="w")
        for feeling in ("stuck", "effortful", "comfortable"):
            key, default = _FEELING_LABELS[feeling]
            selected = feeling == selected_feeling
            btn = tk.Button(
                row, text=t(key, default),
                font=("Segoe UI", 9, "bold" if selected else "normal"),
                bg=(p["primary_bright"] if selected else p["surface_alt"]),
                fg=(p["on_primary"] if selected else p["text"]),
                relief=tk.FLAT, padx=10, pady=4, cursor="hand2",
                command=lambda f=feeling: on_select_feeling(f),
            )
            btn.pack(side=tk.LEFT, padx=(0, 6))

        if selected_feeling and plan_count > 0 and on_practice_now:
            ttk.Button(
                self, text=t("feedback.reflect_practice_now", "Practice now →"),
                command=on_practice_now,
            ).pack(anchor="w", pady=(8, 0))


# ── #3 / #4 Misconception review + deep clinical review ────────────────────

class MisconceptionReviewBlock(tk.Frame):
    """LOG-08's findings, one card per spoken misconception. Collapsed by
    default only when there is nothing to show — otherwise open, since a
    finding here is the reason this block exists at all."""

    def __init__(
        self,
        parent: tk.Widget,
        findings: Sequence[Mapping],
        on_deep_review: Optional[Callable[[Mapping, Callable[[Optional[dict], Optional[str]], None]], None]] = None,
        t: Optional[Callable[..., str]] = None,
        **kwargs,
    ) -> None:
        from app.ui import theme
        p = theme.PALETTE
        t = t or (lambda key, default="", **kw: default.format(**kw) if kw else default)
        kwargs.setdefault("bg", p["surface"])
        super().__init__(parent, **kwargs)
        self._t = t
        self._on_deep_review = on_deep_review

        if not findings:
            tk.Label(self, text=t("feedback.no_misconception", "No spoken misconception found"),
                      font=("Segoe UI", 9), bg=p["surface"], fg=p["text_muted"]).pack(anchor="w")
            return

        for finding in findings:
            self._render_finding(finding)

    def _render_finding(self, finding: Mapping) -> None:
        from app.ui import theme
        p = theme.PALETTE
        t = self._t
        card = tk.Frame(self, bg=p["surface_alt"], highlightbackground=p["border"],
                         highlightthickness=1)
        card.pack(fill=tk.X, pady=4)
        tk.Label(card, text=finding.get("topic") or finding.get("learner_claim", ""),
                  font=("Segoe UI", 9, "bold"), bg=p["surface_alt"], fg=p["text"],
                  wraplength=560, justify=tk.LEFT).pack(anchor="w", padx=10, pady=(8, 2))
        tk.Label(card, text=f'"{finding.get("learner_claim", "")}"',
                  font=("Segoe UI", 9, "italic"), bg=p["surface_alt"], fg=p["danger_strong"],
                  wraplength=560, justify=tk.LEFT).pack(anchor="w", padx=10)
        tk.Label(card, text=finding.get("correct_concept", ""),
                  font=("Segoe UI", 9), bg=p["surface_alt"], fg=p["success"],
                  wraplength=560, justify=tk.LEFT).pack(anchor="w", padx=10, pady=(2, 6))

        result_frame = tk.Frame(card, bg=p["surface_alt"])
        result_frame.pack(fill=tk.X, padx=10, pady=(0, 8))

        if self._on_deep_review is not None:
            btn = ttk.Button(card, text=t("feedback.deep_review_btn", "See deeper review"))
            btn.pack(anchor="w", padx=10, pady=(0, 8))

            def trigger():
                btn.config(state=tk.DISABLED, text=t("feedback.deep_review_loading", "Loading…"))
                for child in result_frame.winfo_children():
                    child.destroy()

                def on_done(result: Optional[dict], error: Optional[str]):
                    btn.config(state=tk.NORMAL, text=t("feedback.deep_review_btn", "See deeper review"))
                    if error:
                        err_row = tk.Frame(result_frame, bg=p["surface_alt"])
                        err_row.pack(fill=tk.X)
                        tk.Label(err_row, text=error, font=("Segoe UI", 8), bg=p["surface_alt"],
                                  fg=p["danger_strong"], wraplength=520, justify=tk.LEFT).pack(
                            side=tk.LEFT, anchor="w")
                        tk.Label(err_row, text=t("feedback.deep_review_clear", "Clear"),
                                  font=("Segoe UI", 8, "underline"), bg=p["surface_alt"],
                                  fg=p["info_ink"], cursor="hand2").pack(side=tk.LEFT, padx=(6, 0))
                        return
                    if result is None:
                        return  # malformed — render nothing, per spec
                    render_deep_clinical_review(result_frame, result, t)

                self._on_deep_review(finding, on_done)

            btn.config(command=trigger)


def render_deep_clinical_review(parent: tk.Widget, review: Mapping, t: Callable[..., str]) -> None:
    """#4 — DeepClinicalReviewContent. Rendered only on a fully-parsed result;
    a malformed response is skipped entirely rather than shown half-built."""
    from app.ui import theme
    p = theme.PALETTE
    tk.Label(parent, text=review.get("explanation", ""), font=("Segoe UI", 9),
              bg=p["surface_alt"], fg=p["text"], wraplength=560, justify=tk.LEFT).pack(
        anchor="w", pady=(4, 4))
    reasoning = review.get("patient_specific_reasoning") or []
    if reasoning:
        tk.Label(parent, text=t("feedback.deep_review_reasoning", "For this patient:"),
                  font=("Segoe UI", 8, "bold"), bg=p["surface_alt"], fg=p["text_muted"]).pack(anchor="w")
        for line in reasoning:
            tk.Label(parent, text=f"• {line}", font=("Segoe UI", 9), bg=p["surface_alt"],
                      fg=p["text"], wraplength=540, justify=tk.LEFT).pack(anchor="w", padx=(8, 0))
    general_rule = review.get("general_rule")
    if general_rule:
        tk.Label(parent, text=general_rule, font=("Segoe UI", 9, "italic"),
                  bg=p["surface_alt"], fg=p["text_muted"], wraplength=560,
                  justify=tk.LEFT).pack(anchor="w", pady=(4, 0))
    memory_hook = review.get("memory_hook")
    if memory_hook:
        tk.Label(parent, text=f"💡 {memory_hook}", font=("Segoe UI", 9, "bold"),
                  bg=p["surface_alt"], fg=p["accent_hover"], wraplength=560,
                  justify=tk.LEFT).pack(anchor="w", pady=(4, 0))


def request_deep_clinical_review(
    finding: Mapping,
    case_json: str,
    native_language: str,
    backend: str,
    on_done: Callable[[Optional[dict], Optional[str]], None],
    win: tk.Widget,
) -> None:
    """Background-thread the deep-review LLM call (LOG-08's second, teaching-
    only pass) and marshal the result back onto the Tk main thread."""
    import threading
    from app.analysis import misconception_review
    from app.analysis.analysis_providers import call_analysis
    from app.ui.ui_dispatch import call_soon

    def worker():
        try:
            finding_json = json.dumps(finding, ensure_ascii=False)
            system, user = misconception_review.build_deep_review_prompts(
                finding_json, case_json, native_language,
            )
            raw, _usage = call_analysis(backend, user, system_prompt=system)
            result = misconception_review.sanitize_deep_review(raw)
        except Exception as exc:  # noqa: BLE001 — surfaced to the card, not the log
            call_soon(win, on_done, None, str(exc))
            return
        call_soon(win, on_done, result, None)

    threading.Thread(target=worker, daemon=True).start()


# ── #5 Blind observation card ───────────────────────────────────────────────

_OUTCOME_LABELS = {
    "effortful": ("pron.outcome_effortful", "Understood with some listener effort"),
    "critical_mismatch": ("pron.outcome_critical", "A meaning-critical word sounded different"),
    "could_not_assess": ("pron.outcome_unassessable", "Could not be assessed reliably"),
    "comfortable": ("pron.outcome_comfortable", "Comfortably understood"),
}


class BlindObservationCard(tk.Frame):
    """One turn's blind-listener verdict — what the app heard vs. what was
    intended, with critical differences highlighted when the mismatch could
    change clinical meaning."""

    def __init__(self, parent: tk.Widget, observation: Mapping,
                 t: Optional[Callable[..., str]] = None, **kwargs) -> None:
        from app.ui import theme
        p = theme.PALETTE
        t = t or (lambda key, default="", **kw: default.format(**kw) if kw else default)
        outcome = str(observation.get("outcome") or "could_not_assess")
        critical = outcome == "critical_mismatch"
        kwargs.setdefault("bg", p["danger_container"] if critical else p["surface_alt"])
        super().__init__(parent, highlightbackground=p["border"], highlightthickness=1, **kwargs)
        bg = self["bg"]

        key, default = _OUTCOME_LABELS.get(outcome, _OUTCOME_LABELS["could_not_assess"])
        tk.Label(self, text=t(key, default), font=("Segoe UI", 9, "bold"),
                  bg=bg, fg=p["text"]).pack(anchor="w", padx=10, pady=(8, 2))
        tk.Label(self, text=t("pron.intended_label", "Intended:"), font=("Segoe UI", 8),
                  bg=bg, fg=p["text_muted"]).pack(anchor="w", padx=10)
        tk.Label(self, text=observation.get("intended", ""), font=("Segoe UI", 9),
                  bg=bg, fg=p["text"], wraplength=520, justify=tk.LEFT).pack(anchor="w", padx=10)
        tk.Label(self, text=t("pron.heard_label", "Heard:"), font=("Segoe UI", 8),
                  bg=bg, fg=p["text_muted"]).pack(anchor="w", padx=10, pady=(4, 0))
        tk.Label(self, text=f'"{observation.get("heard", "")}"', font=("Segoe UI", 9, "bold"),
                  bg=bg, fg=p["text"], wraplength=520, justify=tk.LEFT).pack(anchor="w", padx=10)

        differences = observation.get("critical_differences") or []
        uncertain = observation.get("uncertain_words") or []
        if differences:
            tk.Label(self, text=t("pron.critical_difference", "Critical difference"),
                      font=("Segoe UI", 8, "bold"), bg=bg, fg=p["danger_strong"]).pack(
                anchor="w", padx=10, pady=(6, 0))
            for diff in differences:
                heard = diff.get("heard") or t("pron.not_heard", "not heard")
                tk.Label(self, text=f"• {diff.get('expected', '')} → {heard}",
                          font=("Segoe UI", 9), bg=bg, fg=p["text"], wraplength=520,
                          justify=tk.LEFT).pack(anchor="w", padx=10)
        elif uncertain:
            tk.Label(self, text=t("pron.focus_words", "Focus words: {words}",
                                    words=", ".join(uncertain)),
                      font=("Segoe UI", 9), bg=bg, fg=p["text_muted"], wraplength=520,
                      justify=tk.LEFT).pack(anchor="w", padx=10, pady=(4, 0))
        tk.Label(self, text="", bg=bg).pack(pady=2)  # bottom breathing room


def render_blind_observation_section(
    parent: tk.Widget,
    intelligibility: Mapping,
    t: Optional[Callable[..., str]] = None,
) -> None:
    """The acoustic block IntelligibilityContent renders above the transcript-
    clarity metrics — gated on ``acoustic_measured`` exactly like Android,
    since typed/imported sessions never set it (no real audio to measure)."""
    from app.ui import theme
    p = theme.PALETTE
    t = t or (lambda key, default="", **kw: default.format(**kw) if kw else default)
    if not intelligibility.get("acoustic_measured"):
        return

    outcome = str(intelligibility.get("acoustic_outcome") or "could_not_assess")
    bg = {
        "comfortable": "#dcfce7", "critical_mismatch": p["danger_container"],
    }.get(outcome, p["surface_alt"])
    header = tk.Frame(parent, bg=bg, highlightbackground=p["border"], highlightthickness=1)
    header.pack(fill=tk.X, pady=(0, 6))
    tk.Label(header, text=t("feedback.blind_audio_title", "Blind audio check"),
              font=("Segoe UI", 9, "bold"), bg=bg, fg=p["text"]).pack(anchor="w", padx=10, pady=(8, 0))
    key, default = _OUTCOME_LABELS.get(outcome, _OUTCOME_LABELS["could_not_assess"])
    tk.Label(header, text=t(key, default), font=("Segoe UI", 13, "bold"),
              bg=bg, fg=p["text"]).pack(anchor="w", padx=10, pady=(2, 2))
    understood = intelligibility.get("blind_understood_turns", 0)
    total = intelligibility.get("blind_total_turns", 0)
    tk.Label(header, text=t("feedback.blind_audio_turns", "{u}/{t} turns understood",
                              u=understood, t=total),
              font=("Segoe UI", 9), bg=bg, fg=p["text_muted"]).pack(anchor="w", padx=10)
    principle = intelligibility.get("acoustic_principle")
    if principle:
        tk.Label(header, text=principle, font=("Segoe UI", 8), bg=bg, fg=p["text_muted"],
                  wraplength=520, justify=tk.LEFT).pack(anchor="w", padx=10, pady=(2, 8))

    observations = intelligibility.get("blind_observations") or []
    attention = [o for o in observations if o.get("outcome") != "comfortable"][:5]
    if attention:
        tk.Label(parent, text=t("feedback.blind_audio_review", "Turns to review"),
                  font=("Segoe UI", 9, "bold"), bg=p["surface"]).pack(anchor="w", pady=(4, 2))
        tk.Label(parent, text=t("feedback.blind_audio_review_hint",
                                  "These are turns the blind listener found effortful or unclear."),
                  font=("Segoe UI", 8), bg=p["surface"], fg=p["text_muted"]).pack(anchor="w", pady=(0, 4))
        for obs in attention:
            BlindObservationCard(parent, obs, t=t).pack(fill=tk.X, pady=4)


# ── #7 Reminder opt-in card ─────────────────────────────────────────────────

class ReminderOptInCard(tk.Frame):
    """Practice-reminder opt-in shown at most once, gated behind the banner
    priority queue. Scheduling a real OS notification is INF-08 (still
    MISSING) — this records the learner's choice so INF-08's worker has a
    setting to read once it exists; opting in today does not yet fire a
    notification."""

    def __init__(
        self,
        parent: tk.Widget,
        on_opt_in: Callable[[], None],
        on_decline: Callable[[], None],
        t: Optional[Callable[..., str]] = None,
        **kwargs,
    ) -> None:
        from app.ui import theme
        p = theme.PALETTE
        t = t or (lambda key, default="", **kw: default.format(**kw) if kw else default)
        kwargs.setdefault("bg", p["info_bg"])
        super().__init__(parent, highlightbackground=p["border"], highlightthickness=1, **kwargs)
        tk.Label(self, text=t("early.reminder_title", "Want a reminder to practice tomorrow?"),
                  font=("Segoe UI", 10, "bold"), bg=p["info_bg"], fg=p["info_ink"]).pack(
            anchor="w", padx=12, pady=(10, 2))
        tk.Label(self, text=t("early.reminder_body",
                                "We'll nudge you once, about a day from now."),
                  font=("Segoe UI", 9), bg=p["info_bg"], fg=p["text_muted"],
                  wraplength=520, justify=tk.LEFT).pack(anchor="w", padx=12, pady=(0, 8))
        row = tk.Frame(self, bg=p["info_bg"])
        row.pack(anchor="w", padx=12, pady=(0, 10))
        ttk.Button(row, text=t("early.reminder_optin", "Remind me"),
                   command=on_opt_in).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(row, text=t("early.reminder_decline", "No thanks"),
                   command=on_decline).pack(side=tk.LEFT)
