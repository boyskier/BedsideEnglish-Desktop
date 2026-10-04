"""UI-17 skeleton — port of Android's ``FeedbackLayout.kt``.

The post-session report used to be eleven flat tabs, several of them barely
read. Android refactored it into six *groups* on one scrollable page,
collapsed by default except the summary, with each group header carrying
that group's headline numbers so a learner who never expands anything still
leaves with every group's conclusion. This module ports the pure logic
(section list, banner priority, correction ordering, headline builders) plus
the two accordion widgets, exactly as ``FeedbackLayout.kt`` declares them —
declaration order IS display order.

English-first ordering is load-bearing: the language groups (Overview, Fix,
Delivery) lead and the clinical-realism group sits at the tail so the report
never reads as "the app graded my medicine".
"""
from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from enum import Enum
from tkinter import ttk
from typing import Callable, Mapping, Optional, Sequence

from app.analysis.correction_triage import (
    ACCEPTED, HIGH_CONFIDENCE_CORRECTION, PENDING, decision_key,
    is_bulk_acceptable_correction,
)


class FeedbackSection(Enum):
    """Declaration order is display order — do not reorder without reason."""

    OVERVIEW = "feedback.group_overview"
    FIX = "feedback.group_fix"
    DELIVERY = "feedback.group_delivery"
    REFLECT = "feedback.group_reflect"
    TRANSCRIPT = "feedback.transcript_tab"
    CLINICAL = "feedback.group_clinical"

    @property
    def label_key(self) -> str:
        return self.value


def feedback_sections(everyday: bool) -> list[FeedbackSection]:
    return [s for s in FeedbackSection if not everyday or s != FeedbackSection.CLINICAL]


def default_expanded_sections() -> set[FeedbackSection]:
    """Only the conclusion opens itself; every other group is one tap away."""
    return {FeedbackSection.OVERVIEW}


class FeedbackBanner(Enum):
    EXPLAINER = "explainer"
    COST_PRIMER = "cost_primer"
    REMINDER_OPTIN = "reminder_optin"


def active_feedback_banner(
    explainer_pending: bool,
    cost_primer_pending: bool,
    reminder_pending: bool,
) -> Optional[FeedbackBanner]:
    """Strict priority queue, never a stack — at most one banner shows.

    A losing banner stays pending and gets its turn on a later session instead
    of competing for the same screen.
    """
    if explainer_pending:
        return FeedbackBanner.EXPLAINER
    if cost_primer_pending:
        return FeedbackBanner.COST_PRIMER
    if reminder_pending:
        return FeedbackBanner.REMINDER_OPTIN
    return None


#: How many corrections the FIX group preview shows before "show N more".
CORRECTION_PREVIEW_COUNT = 3


def order_corrections_by_impact(corrections: Sequence[dict]) -> list[dict]:
    """Real errors first, then by confidence, then original order.

    A long tail of low-confidence style suggestions is exactly what makes the
    triage list feel like homework, so the preview cut must take the top of
    *this* order, not the first three the model happened to emit.
    """
    indexed = list(enumerate(corrections))
    indexed.sort(key=lambda pair: (
        1 if pair[1].get("feedback_type") == "style" else 0,
        -float(pair[1].get("confidence") or 0.0),
        pair[0],
    ))
    return [item for _, item in indexed]


@dataclass(frozen=True)
class CorrectionTriageStats:
    total: int
    saved: int
    reviewed: int
    pending_bulk_acceptable: int

    @property
    def pending(self) -> int:
        return self.total - self.reviewed


def correction_triage_stats(
    corrections: Sequence[Mapping],
    decisions: Mapping[str, str],
) -> CorrectionTriageStats:
    def decision_of(correction: Mapping) -> str:
        return decisions.get(decision_key(correction), PENDING)

    total = len(corrections)
    saved = sum(1 for c in corrections if decision_of(c) == ACCEPTED)
    reviewed = sum(1 for c in corrections if decision_of(c) != PENDING)
    pending_bulk = sum(
        1 for c in corrections
        if is_bulk_acceptable_correction(c) and decision_of(c) == PENDING
    )
    return CorrectionTriageStats(total=total, saved=saved, reviewed=reviewed,
                                  pending_bulk_acceptable=pending_bulk)


def delivery_headline(
    fluency: Optional[Mapping],
    intelligibility: Optional[Mapping],
) -> str:
    """DELIVERY group's collapsed headline: grade, WPM, filler density.

    Falls back to the transcript-clarity grade when no fluency metrics were
    computed, and to "" when the session produced neither.
    """
    from app.analysis.fluency_metrics import fluency_grade

    parts: list[str] = []
    if fluency:
        grade_label, _color = fluency_grade(dict(fluency))
        parts.append(grade_label)
        wpm = fluency.get("words_per_minute") if fluency.get("words_per_minute") is not None else fluency.get("wpm")
        if wpm:
            parts.append(f"{round(float(wpm))} WPM")
        filler = fluency.get("filler_rate") if fluency.get("filler_rate") is not None else fluency.get("filler_density")
        if filler is not None:
            parts.append(f"{float(filler):.1f}% fillers")
    if not parts and intelligibility:
        grade = str(intelligibility.get("grade") or "").strip()
        score = intelligibility.get("score")
        if grade:
            parts.append(f"{grade} ({score}/10)" if score is not None else grade)
    return " · ".join(parts)


def overall_score_of(analysis: Mapping) -> Optional[float]:
    """Average of whatever dimensions this session's domain scored.

    Android's ``overallScoreOf`` reads a fixed field list per domain
    (clinical adds ``professionalism``); desktop's ``overall_scores`` dict is
    already keyed by exactly the fields the active domain produced, so
    averaging its values is the same number without needing to know which
    domain this session was.
    """
    scores = analysis.get("overall_scores") or {}
    values = []
    for v in scores.values():
        try:
            values.append(float(v))
        except (TypeError, ValueError):
            continue
    if not values:
        return None
    return sum(values) / len(values)


def overview_headline(analysis: Mapping, t: Callable[..., str]) -> str:
    if analysis.get("evaluation_locked") or analysis.get("_locked"):
        return t("demo.locked_title", "Locked")
    score = overall_score_of(analysis)
    reliability = analysis.get("score_reliability") or {}
    confidence = str(reliability.get("confidence") or "medium").lower()
    if confidence not in ("high", "medium", "low"):
        confidence = "medium"
    score_text = f"{round(score)}/100" if score is not None else "—/100"
    conf_key = f"feedback.confidence_{confidence}"
    conf_default = {"high": "high confidence", "medium": "medium confidence",
                     "low": "low confidence"}[confidence]
    return f"{score_text} · {t(conf_key, conf_default)}"


def corrections_headline(stats: CorrectionTriageStats, locked: bool, t: Callable[..., str]) -> str:
    if locked:
        return t("demo.locked_title", "Locked")
    if stats.total == 0:
        return t("feedback.headline_no_corrections", "No corrections — great work!")
    parts = [
        t("feedback.headline_corrections", "{n} corrections", n=stats.total),
        t("feedback.headline_saved", "{n} saved", n=stats.saved),
    ]
    if stats.pending > 0:
        parts.append(t("feedback.headline_to_review", "{n} to review", n=stats.pending))
    return " · ".join(parts)


def reflect_headline(plan_count: int, self_assessment_saved: bool, t: Callable[..., str]) -> str:
    parts = []
    if plan_count > 0:
        parts.append(t("feedback.headline_plan", "{n}-step plan", n=plan_count))
    parts.append(
        t("feedback.headline_self_done", "self-check done") if self_assessment_saved
        else t("feedback.headline_self_pending", "self-check not done")
    )
    return " · ".join(parts)


def clinical_headline(checklist: Sequence[Mapping], soap_saved: bool, t: Callable[..., str]) -> str:
    soap_part = (
        t("feedback.headline_soap_written", "SOAP note written") if soap_saved
        else t("feedback.headline_soap_missing", "SOAP note not written")
    )
    if not checklist:
        return soap_part
    applicable = [i for i in checklist if i.get("status") != "not_applicable"]
    required = [i for i in applicable if i.get("required")]
    checklist_part = t(
        "feedback.headline_checklist", "Passed {p}/{t} · Required {rp}/{rt}",
        p=sum(1 for i in applicable if i.get("passed")), t=len(applicable),
        rp=sum(1 for i in required if i.get("passed")), rt=len(required),
    )
    return f"{checklist_part} · {soap_part}"


def transcript_headline(turn_count: int, t: Callable[..., str]) -> str:
    return t("feedback.headline_transcript", "{n} turns", n=turn_count)


class FeedbackAccordionCard(tk.Frame):
    """A collapsible top-level group card.

    The header is always readable — title plus that group's headline numbers
    — so a learner who never expands anything still leaves with every
    group's conclusion.
    """

    def __init__(
        self,
        parent: tk.Widget,
        title: str,
        headline: Optional[str],
        expanded: bool,
        on_toggle: Callable[[], None],
        expand_label: str = "expand",
        collapse_label: str = "collapse",
        **kwargs,
    ) -> None:
        from app.ui import theme
        p = theme.PALETTE
        kwargs.setdefault("bg", p["surface"])
        kwargs.setdefault("highlightbackground", p["border"])
        kwargs.setdefault("highlightthickness", 1)
        super().__init__(parent, **kwargs)
        self._palette = p

        header = tk.Frame(self, bg=p["surface"], cursor="hand2")
        header.pack(fill=tk.X)
        text_col = tk.Frame(header, bg=p["surface"])
        text_col.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=16, pady=12)
        title_lbl = tk.Label(text_col, text=title, font=("Segoe UI", 12, "bold"),
                              bg=p["surface"], fg=p["text"], anchor="w")
        title_lbl.pack(fill=tk.X, anchor="w")
        self._headline_lbl = tk.Label(
            text_col, text=headline or "", font=("Segoe UI", 9),
            bg=p["surface"], fg=p["text_muted"], anchor="w",
            wraplength=560, justify=tk.LEFT,
        )
        if headline:
            self._headline_lbl.pack(fill=tk.X, anchor="w", pady=(2, 0))
        self._arrow = tk.Label(header, text=("▲" if expanded else "▼"),
                                font=("Segoe UI", 10), bg=p["surface"], fg=p["text_muted"])
        self._arrow.pack(side=tk.RIGHT, padx=16)

        self.body = tk.Frame(self, bg=p["surface"])
        if expanded:
            self.body.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 16))

        for widget in (header, text_col, title_lbl, self._arrow, self._headline_lbl):
            widget.bind("<Button-1>", lambda _e: on_toggle())

    def set_headline(self, headline: Optional[str]) -> None:
        """Refresh the group header's headline text (e.g. after a triage
        decision changes FIX's "N to review" count) without rebuilding the
        whole card."""
        self._headline_lbl.config(text=headline or "")
        if headline:
            if not self._headline_lbl.winfo_manager():
                self._headline_lbl.pack(fill=tk.X, anchor="w", pady=(2, 0))
        elif self._headline_lbl.winfo_manager():
            self._headline_lbl.pack_forget()

    def set_expanded(self, expanded: bool) -> None:
        self._arrow.config(text="▲" if expanded else "▼")
        if expanded:
            if not self.body.winfo_manager():
                self.body.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 16))
        else:
            if self.body.winfo_manager():
                self.body.pack_forget()


class FeedbackSubBlock(tk.Frame):
    """The same disclosure pattern one level down, inside a group."""

    def __init__(
        self,
        parent: tk.Widget,
        title: str,
        headline: Optional[str],
        expanded: bool,
        on_toggle: Callable[[], None],
        **kwargs,
    ) -> None:
        from app.ui import theme
        p = theme.PALETTE
        kwargs.setdefault("bg", p["surface_alt"])
        super().__init__(parent, **kwargs)

        header = tk.Frame(self, bg=p["surface_alt"], cursor="hand2")
        header.pack(fill=tk.X)
        text_col = tk.Frame(header, bg=p["surface_alt"])
        text_col.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=12, pady=10)
        title_lbl = tk.Label(text_col, text=title, font=("Segoe UI", 10, "bold"),
                              bg=p["surface_alt"], fg=p["text"], anchor="w")
        title_lbl.pack(fill=tk.X, anchor="w")
        headline_lbl: Optional[tk.Label] = None
        if headline:
            headline_lbl = tk.Label(
                text_col, text=headline, font=("Segoe UI", 8),
                bg=p["surface_alt"], fg=p["text_muted"], anchor="w",
                wraplength=520, justify=tk.LEFT,
            )
            headline_lbl.pack(fill=tk.X, anchor="w", pady=(2, 0))
        self._arrow = tk.Label(header, text=("▲" if expanded else "▼"),
                                font=("Segoe UI", 9), bg=p["surface_alt"], fg=p["text_muted"])
        self._arrow.pack(side=tk.RIGHT, padx=12)

        self.body = tk.Frame(self, bg=p["surface_alt"])
        if expanded:
            self.body.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 10))

        clickables = [header, text_col, title_lbl, self._arrow]
        if headline_lbl is not None:
            clickables.append(headline_lbl)
        for widget in clickables:
            widget.bind("<Button-1>", lambda _e: on_toggle())

    def set_expanded(self, expanded: bool) -> None:
        self._arrow.config(text="▲" if expanded else "▼")
        if expanded:
            if not self.body.winfo_manager():
                self.body.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 10))
        else:
            if self.body.winfo_manager():
                self.body.pack_forget()


class FeedbackExpansionState:
    """Which groups/sub-blocks are open. Desktop windows don't rotate, so
    this is plain in-memory state (Android's ``rememberSaveable`` equivalent
    exists only to survive a configuration change, which has no analogue
    here)."""

    def __init__(self, initial: Optional[set] = None) -> None:
        self._expanded: set = set(initial) if initial else set()

    def is_expanded(self, key) -> bool:
        return key in self._expanded

    def toggle(self, key) -> None:
        if key in self._expanded:
            self._expanded.discard(key)
        else:
            self._expanded.add(key)

    def expand(self, key) -> None:
        self._expanded.add(key)

    def collapse(self, key) -> None:
        self._expanded.discard(key)
