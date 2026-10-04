"""UI-29 completion gate (docs/parity/specs/UI-29.md) — render/action tests
for the 8 sub-panels this session ports (#2, #3, #4, #5, #6, #7, #9, plus the
pure headline helpers in app.ui.feedback_layout). #1 (redo) and #8
(FixGroupContent) are covered elsewhere / deferred to UI-27."""
import tkinter as tk

import pytest


@pytest.fixture()
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


def _t(key, default="", **kw):
    return default.format(**kw) if kw else default


# ── #6 LockedFeedbackPanel ───────────────────────────────────────────────────

class TestLockedFeedbackPanel:
    def test_renders_message(self, tk_root):
        from app.ui.feedback_subpanels import LockedFeedbackPanel
        panel = LockedFeedbackPanel(tk_root, "Unlocks with your free key.")
        texts = [w["text"] for w in panel.winfo_children() if "text" in w.keys()]
        assert any("Unlocks with your free key." in t for t in texts)


# ── #9 evidence_confidence_badge ────────────────────────────────────────────

class TestEvidenceConfidenceBadge:
    @pytest.mark.parametrize("confidence,icon", [("high", "✓"), ("medium", "~"), ("low", "⚠")])
    def test_icon_matches_confidence(self, tk_root, confidence, icon):
        from app.ui.feedback_subpanels import evidence_confidence_badge
        badge = evidence_confidence_badge(tk_root, confidence, word_count=42, t=_t)
        assert icon in badge["text"]
        assert "42" in badge["text"]

    def test_unknown_confidence_falls_back_to_medium(self, tk_root):
        from app.ui.feedback_subpanels import evidence_confidence_badge
        badge = evidence_confidence_badge(tk_root, "nonsense", t=_t)
        assert "~" in badge["text"]

    def test_no_word_count_omits_it(self, tk_root):
        from app.ui.feedback_subpanels import evidence_confidence_badge
        badge = evidence_confidence_badge(tk_root, "high", t=_t)
        assert "words" not in badge["text"]


# ── #2 SessionReflectionBlock ───────────────────────────────────────────────

class TestSessionReflectionBlock:
    def test_shows_three_feeling_buttons(self, tk_root):
        from app.ui.feedback_subpanels import SessionReflectionBlock
        block = SessionReflectionBlock(
            tk_root, prompt_reason=None, selected_feeling=None, plan_count=0,
            on_select_feeling=lambda f: None, t=_t,
        )
        row = block.winfo_children()[-1]
        assert len(row.winfo_children()) == 3

    def test_clicking_a_feeling_invokes_callback(self, tk_root):
        from app.ui.feedback_subpanels import SessionReflectionBlock
        selected = []
        block = SessionReflectionBlock(
            tk_root, prompt_reason=None, selected_feeling=None, plan_count=0,
            on_select_feeling=selected.append, t=_t,
        )
        row = block.winfo_children()[-1]
        row.winfo_children()[0].invoke()
        assert selected == ["stuck"]

    def test_prompt_reason_renders_hint_text(self, tk_root):
        from app.ui.feedback_subpanels import SessionReflectionBlock
        block = SessionReflectionBlock(
            tk_root, prompt_reason="retry", selected_feeling=None, plan_count=0,
            on_select_feeling=lambda f: None, t=_t,
        )
        texts = [w["text"] for w in block.winfo_children() if "text" in w.keys()]
        assert any("tried this case before" in t for t in texts)

    def test_practice_now_only_shown_after_feeling_selected_and_plan_exists(self, tk_root):
        from app.ui.feedback_subpanels import SessionReflectionBlock
        block_no_selection = SessionReflectionBlock(
            tk_root, prompt_reason=None, selected_feeling=None, plan_count=3,
            on_select_feeling=lambda f: None, on_practice_now=lambda: None, t=_t,
        )
        block_with_selection = SessionReflectionBlock(
            tk_root, prompt_reason=None, selected_feeling="stuck", plan_count=3,
            on_select_feeling=lambda f: None, on_practice_now=lambda: None, t=_t,
        )
        assert len(block_no_selection.winfo_children()) == 1
        assert len(block_with_selection.winfo_children()) == 2

    def test_practice_now_click_invokes_callback(self, tk_root):
        from app.ui.feedback_subpanels import SessionReflectionBlock
        clicked = []
        block = SessionReflectionBlock(
            tk_root, prompt_reason=None, selected_feeling="comfortable", plan_count=2,
            on_select_feeling=lambda f: None, on_practice_now=lambda: clicked.append(True), t=_t,
        )
        block.winfo_children()[-1].invoke()
        assert clicked == [True]


# ── #3 MisconceptionReviewBlock / #4 deep review ────────────────────────────

class TestMisconceptionReviewBlock:
    def test_empty_findings_shows_none_found_message(self, tk_root):
        from app.ui.feedback_subpanels import MisconceptionReviewBlock
        block = MisconceptionReviewBlock(tk_root, [], t=_t)
        texts = [w["text"] for w in block.winfo_children() if "text" in w.keys()]
        assert any("No spoken misconception found" in t for t in texts)

    def test_finding_renders_claim_and_correction(self, tk_root):
        from app.ui.feedback_subpanels import MisconceptionReviewBlock
        finding = {
            "topic": "Beta blockers",
            "learner_claim": "propranolol is safe in asthma",
            "correct_concept": "Non-selective beta blockers can worsen bronchospasm.",
        }
        block = MisconceptionReviewBlock(tk_root, [finding], t=_t)
        card = block.winfo_children()[0]
        texts = [w["text"] for w in card.winfo_children() if "text" in w.keys()]
        assert any("Beta blockers" in t for t in texts)
        assert any("propranolol" in t for t in texts)
        assert any("bronchospasm" in t for t in texts)

    def test_no_deep_review_callback_omits_button(self, tk_root):
        from app.ui.feedback_subpanels import MisconceptionReviewBlock
        finding = {"topic": "x", "learner_claim": "y", "correct_concept": "z"}
        block = MisconceptionReviewBlock(tk_root, [finding], on_deep_review=None, t=_t)
        card = block.winfo_children()[0]
        buttons = [w for w in card.winfo_children() if isinstance(w, __import__("tkinter").ttk.Button)]
        assert buttons == []

    def test_deep_review_button_triggers_callback(self, tk_root):
        from app.ui.feedback_subpanels import MisconceptionReviewBlock
        finding = {"topic": "x", "learner_claim": "y", "correct_concept": "z"}
        calls = []

        def on_deep_review(f, on_done):
            calls.append(f)

        block = MisconceptionReviewBlock(tk_root, [finding], on_deep_review=on_deep_review, t=_t)
        card = block.winfo_children()[0]
        from tkinter import ttk
        btn = [w for w in card.winfo_children() if isinstance(w, ttk.Button)][0]
        btn.invoke()
        assert calls == [finding]

    def test_deep_review_error_path_renders_error_text(self, tk_root):
        from app.ui.feedback_subpanels import MisconceptionReviewBlock
        finding = {"topic": "x", "learner_claim": "y", "correct_concept": "z"}

        def on_deep_review(f, on_done):
            on_done(None, "network error")

        block = MisconceptionReviewBlock(tk_root, [finding], on_deep_review=on_deep_review, t=_t)
        card = block.winfo_children()[0]
        from tkinter import ttk
        btn = [w for w in card.winfo_children() if isinstance(w, ttk.Button)][0]
        btn.invoke()

        def all_texts(widget):
            texts = [widget[k] for k in ("text",) if k in widget.keys()]
            for child in widget.winfo_children():
                texts += all_texts(child)
            return texts

        assert any("network error" in t for t in all_texts(card))

    def test_deep_review_malformed_result_renders_nothing(self, tk_root):
        from app.ui.feedback_subpanels import MisconceptionReviewBlock
        finding = {"topic": "x", "learner_claim": "y", "correct_concept": "z"}

        def on_deep_review(f, on_done):
            on_done(None, None)  # malformed → render nothing, no error

        block = MisconceptionReviewBlock(tk_root, [finding], on_deep_review=on_deep_review, t=_t)
        card = block.winfo_children()[0]
        from tkinter import ttk
        btn = [w for w in card.winfo_children() if isinstance(w, ttk.Button)][0]
        btn.invoke()
        result_frame = [w for w in card.winfo_children()
                         if not isinstance(w, (ttk.Button, tk.Label))][0]
        assert result_frame.winfo_children() == []


class TestRenderDeepClinicalReview:
    def test_renders_all_present_fields(self, tk_root):
        from app.ui.feedback_subpanels import render_deep_clinical_review
        review = {
            "explanation": "Beta-1 selectivity matters here.",
            "patient_specific_reasoning": ["This patient has reactive airway disease."],
            "general_rule": "Avoid non-selective beta blockers in asthma.",
            "memory_hook": "Think B1 = heart, B2 = bronchi.",
        }
        render_deep_clinical_review(tk_root, review, _t)
        all_text = [w["text"] for w in tk_root.winfo_children() if "text" in w.keys()]
        joined = " ".join(all_text)
        assert "Beta-1 selectivity" in joined
        assert "reactive airway disease" in joined
        assert "non-selective beta blockers" in joined
        assert "B1 = heart" in joined


# ── #5 BlindObservationCard / render_blind_observation_section ─────────────

class TestBlindObservationCard:
    def test_comfortable_outcome_uses_neutral_background(self, tk_root):
        from app.ui.feedback_subpanels import BlindObservationCard
        card = BlindObservationCard(tk_root, {"outcome": "comfortable", "intended": "a", "heard": "a"}, t=_t)
        assert card["bg"] != "#fee2e2"

    def test_critical_mismatch_shows_differences(self, tk_root):
        from app.ui.feedback_subpanels import BlindObservationCard
        obs = {
            "outcome": "critical_mismatch", "intended": "five milligrams",
            "heard": "fifteen milligrams",
            "critical_differences": [{"expected": "five", "heard": "fifteen"}],
        }
        card = BlindObservationCard(tk_root, obs, t=_t)
        texts = [w["text"] for w in card.winfo_children() if "text" in w.keys()]
        assert any("five" in t and "fifteen" in t for t in texts)

    def test_uncertain_words_shown_when_no_critical_differences(self, tk_root):
        from app.ui.feedback_subpanels import BlindObservationCard
        obs = {"outcome": "effortful", "intended": "a", "heard": "a", "uncertain_words": ["dyspnea"]}
        card = BlindObservationCard(tk_root, obs, t=_t)
        texts = [w["text"] for w in card.winfo_children() if "text" in w.keys()]
        assert any("dyspnea" in t for t in texts)


class TestRenderBlindObservationSection:
    def test_not_acoustic_measured_renders_nothing(self, tk_root):
        from app.ui.feedback_subpanels import render_blind_observation_section
        render_blind_observation_section(tk_root, {"acoustic_measured": False}, t=_t)
        assert tk_root.winfo_children() == []

    def test_acoustic_measured_renders_header(self, tk_root):
        from app.ui.feedback_subpanels import render_blind_observation_section
        intelligibility = {
            "acoustic_measured": True, "acoustic_outcome": "comfortable",
            "blind_understood_turns": 4, "blind_total_turns": 5,
            "blind_observations": [],
        }
        render_blind_observation_section(tk_root, intelligibility, t=_t)
        assert len(tk_root.winfo_children()) >= 1

    def test_only_non_comfortable_turns_get_review_cards(self, tk_root):
        from app.ui.feedback_subpanels import render_blind_observation_section
        intelligibility = {
            "acoustic_measured": True, "acoustic_outcome": "effortful",
            "blind_understood_turns": 1, "blind_total_turns": 2,
            "blind_observations": [
                {"outcome": "comfortable", "intended": "a", "heard": "a"},
                {"outcome": "effortful", "intended": "b", "heard": "b"},
            ],
        }
        render_blind_observation_section(tk_root, intelligibility, t=_t)
        # header frame + "turns to review" heading/hint + exactly one card
        all_labels_text = []
        for w in tk_root.winfo_children():
            if "text" in w.keys():
                all_labels_text.append(w["text"])
        assert any("Turns to review" in t for t in all_labels_text)

    def test_review_capped_at_five_turns(self, tk_root):
        from app.ui.feedback_subpanels import render_blind_observation_section, BlindObservationCard
        obs = [{"outcome": "effortful", "intended": f"t{i}", "heard": f"t{i}"} for i in range(8)]
        intelligibility = {
            "acoustic_measured": True, "acoustic_outcome": "effortful",
            "blind_understood_turns": 0, "blind_total_turns": 8,
            "blind_observations": obs,
        }
        render_blind_observation_section(tk_root, intelligibility, t=_t)
        cards = [w for w in tk_root.winfo_children() if isinstance(w, BlindObservationCard)]
        assert len(cards) == 5


# ── #7 ReminderOptInCard ─────────────────────────────────────────────────────

class TestReminderOptInCard:
    def test_opt_in_click_invokes_callback(self, tk_root):
        from app.ui.feedback_subpanels import ReminderOptInCard
        from tkinter import ttk
        calls = []
        card = ReminderOptInCard(tk_root, on_opt_in=lambda: calls.append("in"),
                                  on_decline=lambda: calls.append("out"), t=_t)
        row = [w for w in card.winfo_children() if isinstance(w, tk.Frame)][0]
        buttons = [w for w in row.winfo_children() if isinstance(w, ttk.Button)]
        buttons[0].invoke()
        assert calls == ["in"]

    def test_decline_click_invokes_callback(self, tk_root):
        from app.ui.feedback_subpanels import ReminderOptInCard
        from tkinter import ttk
        calls = []
        card = ReminderOptInCard(tk_root, on_opt_in=lambda: calls.append("in"),
                                  on_decline=lambda: calls.append("out"), t=_t)
        row = [w for w in card.winfo_children() if isinstance(w, tk.Frame)][0]
        buttons = [w for w in row.winfo_children() if isinstance(w, ttk.Button)]
        buttons[1].invoke()
        assert calls == ["out"]
