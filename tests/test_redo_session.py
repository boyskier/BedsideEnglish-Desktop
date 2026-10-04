"""LOG-06 wiring — the two ends of the loop the engine vectors cannot see.

`tests/golden/vectors/redo_transfer.golden.json` pins the selection rules and
the transfer frames against Kotlin, and `tests/test_redo_transfer.py` pins the
pool invariants. Neither can say where the candidates came from or what a
verdict does afterwards — which is exactly the part that had no caller until
now.
"""
from __future__ import annotations

import pytest

from app.analysis import correction_triage, redo_session, redo_transfer
from app.db import queries


def correction(original: str, corrected: str, category: str = "grammar", **extra) -> dict:
    item = {"original": original, "corrected": corrected,
            "explanation": "why", "category": category, "turn_index": 0}
    item.update(extra)
    return item


def _accept_all(corrections: list[dict]) -> dict[str, str]:
    """UI-27's real caller (FeedbackWindow) always passes a fully-initialized
    decisions map, never an empty one — see redo_targets' own docstring."""
    return {redo_session.decision_key(c): redo_session.ACCEPTED for c in corrections}


# ── redo_targets: what reaches the panel ────────────────────────────────────
def test_targets_come_from_the_analysis_corrections():
    corrections = [correction("I give pain killer", "I will give you pain medicine")]
    analysis = {"corrections": corrections}
    targets = redo_session.redo_targets(analysis, _accept_all(corrections))
    assert [t.corrected for t in targets] == ["I will give you pain medicine"]
    assert targets[0].category == "grammar"


def test_a_locked_demo_evaluation_offers_nothing():
    """There are no real corrections behind a locked report.

    Offering to re-say invented ones would be a claim about a session the
    learner did not have.
    """
    analysis = {"_locked": True, "corrections": [correction("a", "b")]}
    assert redo_session.redo_targets(analysis) == []
    assert redo_session.redo_targets(
        {"evaluation_locked": True, "corrections": [correction("a", "b")]}) == []


def test_rejected_corrections_are_dropped_before_the_cap_is_spent():
    """The cap is three. A rejected correction must not consume one of them.

    Filtering after selection would let one dismissed item silently cost the
    learner a third of the exercise.
    """
    corrections = [
        correction("wrong one", "rejected target"),
        correction("a1", "target one"),
        correction("a2", "target two"),
        correction("a3", "target three"),
    ]
    decisions = _accept_all(corrections)
    decisions[redo_session.decision_key(corrections[0])] = correction_triage.NOT_ERROR
    targets = redo_session.redo_targets({"corrections": corrections}, decisions)
    assert [t.corrected for t in targets] == [
        "target one", "target two", "target three"]


def test_an_undecided_correction_is_excluded():
    """UI-27: real triage exists now, so an absent/PENDING decision is not
    accepted by default (Android `redoTargets`: strict `== ACCEPTED`)."""
    analysis = {"corrections": [correction("a1", "target one")]}
    assert redo_session.redo_targets(analysis, {}) == []


def test_selection_rules_still_apply_through_this_layer():
    """A rewrite that normalizes to the original changes no sound at all."""
    corrections = [
        correction("the patient", "The patient."),
        correction("a2", "a real change"),
    ]
    analysis = {"corrections": corrections}
    targets = redo_session.redo_targets(analysis, _accept_all(corrections))
    assert [t.corrected for t in targets] == ["a real change"]


def test_non_mapping_corrections_are_skipped():
    valid = correction("a1", "target one")
    analysis = {"corrections": ["not a dict", valid]}
    targets = redo_session.redo_targets(analysis, _accept_all([valid]))
    assert len(targets) == 1


def test_missing_corrections_key_is_not_an_error():
    assert redo_session.redo_targets({}) == []


def test_decision_key_distinguishes_two_fixes_of_the_same_phrase():
    a = correction("I give pain killer", "I will give you pain medicine")
    b = correction("I give pain killer", "I'll get you something for the pain")
    assert redo_session.decision_key(a) != redo_session.decision_key(b)


def test_decision_key_ignores_surrounding_whitespace():
    assert (redo_session.decision_key(correction("  a  ", " b "))
            == redo_session.decision_key(correction("a", "b")))


# ── apply_redo_result: what the verdict does ────────────────────────────────
@pytest.fixture
def tracked(monkeypatch):
    """One tracked mistake, with the SRS write captured rather than performed."""
    calls = []
    item = {"key": "k1", "original": "I give pain killer",
            "corrected": "I will give you pain medicine", "category": "grammar",
            "seen_count": 2}
    monkeypatch.setattr(queries, "get_all_error_items", lambda order_recent=True: [item])
    monkeypatch.setattr(
        queries, "update_error_item_review",
        lambda key, correct, counts_toward_mastery=True: calls.append(
            (key, correct, counts_toward_mastery)))
    monkeypatch.setattr(queries, "get_setting", lambda key, default="": default)
    monkeypatch.setattr(queries, "set_setting", lambda key, value: None)
    return item, calls


def test_a_passed_redo_credits_the_matched_item(tracked):
    item, calls = tracked
    target = redo_transfer.RedoTarget(
        original=item["original"], corrected=item["corrected"], category="grammar")
    assert redo_session.apply_redo_result(target, True) == "k1"
    assert calls == [("k1", True, False)]


def test_a_redo_never_counts_toward_mastery(tracked):
    """Saying a phrase seconds after reading it is encoding, not retrieval.

    Crediting it toward the streak would let a learner reach "mastered" without
    ever recalling the phrase cold, which is the one thing the ladder measures.
    """
    item, calls = tracked
    target = redo_transfer.RedoTarget(
        original=item["original"], corrected=item["corrected"], category="grammar")
    redo_session.apply_redo_result(target, True)
    assert calls[0][2] is False


def test_a_failed_redo_is_still_recorded(tracked):
    item, calls = tracked
    target = redo_transfer.RedoTarget(
        original=item["original"], corrected=item["corrected"], category="grammar")
    redo_session.apply_redo_result(target, False)
    assert calls == [("k1", False, False)]


def test_an_untracked_correction_credits_nothing(tracked):
    """Normal, not an error: the matcher only claims an item it is sure about."""
    _, calls = tracked
    target = redo_transfer.RedoTarget(
        original="completely unrelated sentence about parking",
        corrected="an entirely different phrase about the car park",
        category="vocabulary")
    assert redo_session.apply_redo_result(target, True) is None
    assert calls == []


def test_no_tracked_items_at_all_is_not_an_error(monkeypatch):
    monkeypatch.setattr(queries, "get_all_error_items", lambda order_recent=True: [])
    target = redo_transfer.RedoTarget(original="a", corrected="b")
    assert redo_session.apply_redo_result(target, True) is None


def test_a_failing_query_layer_does_not_propagate(monkeypatch):
    """The learner has already done the work; a bookkeeping error must not
    take down the feedback window and cost them the rest of the report."""
    def boom(*args, **kwargs):
        raise RuntimeError("db gone")

    monkeypatch.setattr(queries, "get_all_error_items", boom)
    target = redo_transfer.RedoTarget(original="a", corrected="b")
    assert redo_session.apply_redo_result(target, True) is None


# ── pronunciation practice log: LOG-33's missing producer ───────────────────
def test_a_pronunciation_redo_is_logged_to_the_weekly_history(monkeypatch):
    written = {}
    monkeypatch.setattr(queries, "get_setting", lambda key, default="": "[]")
    monkeypatch.setattr(queries, "set_setting",
                        lambda key, value: written.__setitem__(key, value))
    redo_session.record_pronunciation_attempt(
        "pronunciation:vowel_length", "bit", True)
    assert "pronunciation_practice_history" in written
    assert "vowel_length" in written["pronunciation_practice_history"]


def test_a_grammar_redo_is_not_logged_as_pronunciation(monkeypatch):
    written = {}
    monkeypatch.setattr(queries, "get_setting", lambda key, default="": "[]")
    monkeypatch.setattr(queries, "set_setting",
                        lambda key, value: written.__setitem__(key, value))
    redo_session.record_pronunciation_attempt("grammar", "a phrase", True)
    assert written == {}


# ── transfer_prompt_for: the rotation that makes it a transfer ──────────────
def test_transfer_rotates_with_the_items_repeat_count():
    """Meeting a correction in one fixed sentence memorises a sentence."""
    base = {"corrected": "Could you tell me more about that?", "category": "grammar"}
    frames = {
        redo_session.transfer_prompt_for({**base, "seen_count": n}).frame_id
        for n in range(6)
    }
    assert len(frames) > 1


def test_transfer_prompt_carries_the_target_phrase():
    prompt = redo_session.transfer_prompt_for(
        {"corrected": "I will give you pain medicine", "seen_count": 0})
    assert prompt.target_phrase == "I will give you pain medicine"
    assert prompt.scenario and prompt.instruction


def test_transfer_prompt_survives_a_row_with_no_counts():
    prompt = redo_session.transfer_prompt_for({"corrected": "Take this twice a day."})
    assert prompt.frame_id
