"""UI-17 skeleton — pure-logic tests for app.ui.feedback_layout.

Mirrors the Kotlin unit tests implied by FeedbackLayout.kt's own doc comments
(section ordering, banner priority queue, correction impact ordering,
bulk-acceptable threshold, delivery headline fallback chain).
"""
import pytest

from app.ui import feedback_layout as fl


# ── FeedbackSection / feedback_sections ─────────────────────────────────────

def test_section_declaration_order_is_display_order():
    names = [s.name for s in fl.FeedbackSection]
    assert names == ["OVERVIEW", "FIX", "DELIVERY", "REFLECT", "TRANSCRIPT", "CLINICAL"]


def test_feedback_sections_clinical_included_for_clinical_session():
    sections = fl.feedback_sections(everyday=False)
    assert fl.FeedbackSection.CLINICAL in sections
    assert sections[-1] == fl.FeedbackSection.CLINICAL


def test_feedback_sections_excludes_clinical_for_everyday_session():
    sections = fl.feedback_sections(everyday=True)
    assert fl.FeedbackSection.CLINICAL not in sections
    assert len(sections) == 5


def test_default_expanded_sections_is_overview_only():
    assert fl.default_expanded_sections() == {fl.FeedbackSection.OVERVIEW}


# ── Banner priority queue ────────────────────────────────────────────────────

def test_banner_priority_explainer_wins_over_all():
    assert fl.active_feedback_banner(True, True, True) == fl.FeedbackBanner.EXPLAINER


def test_banner_priority_cost_primer_when_no_explainer():
    assert fl.active_feedback_banner(False, True, True) == fl.FeedbackBanner.COST_PRIMER


def test_banner_priority_reminder_last():
    assert fl.active_feedback_banner(False, False, True) == fl.FeedbackBanner.REMINDER_OPTIN


def test_banner_priority_none_when_nothing_pending():
    assert fl.active_feedback_banner(False, False, False) is None


# ── orderCorrectionsByImpact port ────────────────────────────────────────────

def _corr(original, feedback_type="error", confidence=0.5):
    return {"original": original, "feedback_type": feedback_type, "confidence": confidence}


def test_order_corrections_errors_before_style():
    corrections = [_corr("a", "style", 0.99), _corr("b", "error", 0.1)]
    ordered = fl.order_corrections_by_impact(corrections)
    assert [c["original"] for c in ordered] == ["b", "a"]


def test_order_corrections_by_confidence_within_same_type():
    corrections = [_corr("low", "error", 0.2), _corr("high", "error", 0.9)]
    ordered = fl.order_corrections_by_impact(corrections)
    assert [c["original"] for c in ordered] == ["high", "low"]


def test_order_corrections_stable_on_ties():
    corrections = [_corr("first", "error", 0.5), _corr("second", "error", 0.5)]
    ordered = fl.order_corrections_by_impact(corrections)
    assert [c["original"] for c in ordered] == ["first", "second"]


def test_order_corrections_empty_list():
    assert fl.order_corrections_by_impact([]) == []


def test_correction_preview_count_is_three():
    assert fl.CORRECTION_PREVIEW_COUNT == 3


# ── is_bulk_acceptable_correction / correction_triage_stats ────────────────

def test_bulk_acceptable_requires_error_type():
    assert fl.is_bulk_acceptable_correction(_corr("x", "style", 0.99)) is False


def test_bulk_acceptable_requires_high_confidence():
    assert fl.is_bulk_acceptable_correction(_corr("x", "error", 0.5)) is False
    assert fl.is_bulk_acceptable_correction(_corr("x", "error", 0.85)) is True


def test_bulk_acceptable_missing_confidence_is_false():
    assert fl.is_bulk_acceptable_correction({"feedback_type": "error"}) is False


def test_triage_stats_all_pending_when_no_decisions():
    corrections = [_corr("a", "error", 0.9), _corr("b", "style", 0.99)]
    stats = fl.correction_triage_stats(corrections, {})
    assert stats.total == 2
    assert stats.reviewed == 0
    assert stats.saved == 0
    assert stats.pending == 2
    assert stats.pending_bulk_acceptable == 1  # only the high-confidence error


def test_triage_stats_counts_accepted_as_saved():
    from app.analysis.redo_session import ACCEPTED, decision_key
    corrections = [_corr("a", "error", 0.9)]
    decisions = {decision_key(corrections[0]): ACCEPTED}
    stats = fl.correction_triage_stats(corrections, decisions)
    assert stats.saved == 1
    assert stats.reviewed == 1
    assert stats.pending == 0
    assert stats.pending_bulk_acceptable == 0


# ── delivery_headline ────────────────────────────────────────────────────────

def test_delivery_headline_uses_fluency_when_present():
    fluency = {"wpm": 120, "filler_density": 3.2}
    headline = fl.delivery_headline(fluency, None)
    assert "120 WPM" in headline
    assert "3.2% fillers" in headline
    assert "Fluent" in headline


def test_delivery_headline_falls_back_to_intelligibility_grade():
    intelligibility = {"grade": "Comfortable", "score": 8}
    headline = fl.delivery_headline(None, intelligibility)
    assert headline == "Comfortable (8/10)"


def test_delivery_headline_empty_when_neither_present():
    assert fl.delivery_headline(None, None) == ""


def test_delivery_headline_prefers_fluency_over_intelligibility():
    fluency = {"wpm": 100, "filler_density": 1.0}
    intelligibility = {"grade": "Comfortable", "score": 8}
    headline = fl.delivery_headline(fluency, intelligibility)
    assert "Comfortable" not in headline


# ── FeedbackExpansionState ───────────────────────────────────────────────────

def test_expansion_state_default_empty():
    state = fl.FeedbackExpansionState()
    assert state.is_expanded(fl.FeedbackSection.OVERVIEW) is False


def test_expansion_state_toggle():
    state = fl.FeedbackExpansionState()
    state.toggle(fl.FeedbackSection.FIX)
    assert state.is_expanded(fl.FeedbackSection.FIX) is True
    state.toggle(fl.FeedbackSection.FIX)
    assert state.is_expanded(fl.FeedbackSection.FIX) is False


# ── Group headline builders (ported from FeedbackScreen.kt) ────────────────

def _t(key, default="", **kw):
    return default.format(**kw) if kw else default


def test_overall_score_of_averages_dimension_scores():
    analysis = {"overall_scores": {"grammar": 80, "fluency": 60}}
    assert fl.overall_score_of(analysis) == 70


def test_overall_score_of_none_when_no_scores():
    assert fl.overall_score_of({}) is None


def test_overview_headline_locked():
    assert fl.overview_headline({"evaluation_locked": True}, _t) == "Locked"


def test_overview_headline_includes_score_and_confidence():
    analysis = {"overall_scores": {"grammar": 90}, "score_reliability": {"confidence": "high"}}
    headline = fl.overview_headline(analysis, _t)
    assert "90/100" in headline
    assert "high confidence" in headline


def test_overview_headline_unknown_confidence_falls_back_to_medium():
    analysis = {"overall_scores": {"grammar": 50}, "score_reliability": {"confidence": "bogus"}}
    assert "medium confidence" in fl.overview_headline(analysis, _t)


def test_corrections_headline_locked():
    stats = fl.CorrectionTriageStats(total=5, saved=0, reviewed=0, pending_bulk_acceptable=0)
    assert fl.corrections_headline(stats, True, _t) == "Locked"


def test_corrections_headline_no_corrections():
    stats = fl.CorrectionTriageStats(total=0, saved=0, reviewed=0, pending_bulk_acceptable=0)
    assert "great work" in fl.corrections_headline(stats, False, _t)


def test_corrections_headline_includes_pending_only_when_nonzero():
    stats = fl.CorrectionTriageStats(total=3, saved=3, reviewed=3, pending_bulk_acceptable=0)
    headline = fl.corrections_headline(stats, False, _t)
    assert "to review" not in headline
    stats2 = fl.CorrectionTriageStats(total=3, saved=1, reviewed=1, pending_bulk_acceptable=0)
    assert "to review" in fl.corrections_headline(stats2, False, _t)


def test_reflect_headline_with_plan_and_self_done():
    headline = fl.reflect_headline(3, True, _t)
    assert "3-step plan" in headline
    assert "self-check done" in headline


def test_reflect_headline_no_plan_self_pending():
    headline = fl.reflect_headline(0, False, _t)
    assert "step plan" not in headline
    assert "self-check not done" in headline


def test_clinical_headline_no_checklist_shows_only_soap():
    assert fl.clinical_headline([], True, _t) == "SOAP note written"


def test_clinical_headline_with_checklist_and_required():
    checklist = [
        {"passed": True, "required": True},
        {"passed": False, "required": True},
        {"passed": True, "required": False},
        {"passed": False, "status": "not_applicable"},
    ]
    headline = fl.clinical_headline(checklist, False, _t)
    assert "Passed 2/3" in headline
    assert "Required 1/2" in headline
    assert "SOAP note not written" in headline


def test_transcript_headline():
    assert fl.transcript_headline(7, _t) == "7 turns"


def test_expansion_state_expand_and_collapse():
    state = fl.FeedbackExpansionState({fl.FeedbackSection.OVERVIEW})
    state.expand(fl.FeedbackSection.DELIVERY)
    assert state.is_expanded(fl.FeedbackSection.OVERVIEW) is True
    assert state.is_expanded(fl.FeedbackSection.DELIVERY) is True
    state.collapse(fl.FeedbackSection.OVERVIEW)
    assert state.is_expanded(fl.FeedbackSection.OVERVIEW) is False
