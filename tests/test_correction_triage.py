"""UI-27 completion gate (docs/parity/specs/UI-27.md) — the decision engine:
decisionKey, auto-save pre-fill, decide/reset/bulk-accept, and the
feedback-memory + corrections-JSON persistence side effects."""
import json

import pytest

from app.analysis import correction_triage as ct


def _corr(original="a", corrected="b", category="grammar", feedback_type="error",
          confidence=0.5, turn_index=0, pattern_id=""):
    return {"original": original, "corrected": corrected, "category": category,
            "feedback_type": feedback_type, "confidence": confidence,
            "turn_index": turn_index, "pattern_id": pattern_id}


# ── decision_key ──────────────────────────────────────────────────────────

class TestDecisionKey:
    def test_distinguishes_two_fixes_of_the_same_phrase(self):
        a = _corr(corrected="fix one")
        b = _corr(corrected="fix two")
        assert ct.decision_key(a) != ct.decision_key(b)

    def test_ignores_surrounding_whitespace(self):
        a = _corr(original="  a  ", corrected=" b ")
        b = _corr(original="a", corrected="b")
        assert ct.decision_key(a) == ct.decision_key(b)

    def test_distinguishes_by_turn_index(self):
        a = _corr(turn_index=0)
        b = _corr(turn_index=1)
        assert ct.decision_key(a) != ct.decision_key(b)

    def test_distinguishes_by_category(self):
        a = _corr(category="grammar")
        b = _corr(category="vocabulary")
        assert ct.decision_key(a) != ct.decision_key(b)

    def test_distinguishes_by_pattern_id(self):
        a = _corr(pattern_id="articles.missing")
        b = _corr(pattern_id="verb_tense.missing")
        assert ct.decision_key(a) != ct.decision_key(b)

    def test_missing_turn_index_does_not_crash(self):
        c = _corr()
        del c["turn_index"]
        assert ct.decision_key(c)  # just must not raise


# ── is_bulk_acceptable_correction / auto_save_correction_decision ──────────

class TestBulkAcceptable:
    def test_requires_error_type(self):
        assert ct.is_bulk_acceptable_correction(_corr(feedback_type="style", confidence=0.99)) is False

    def test_requires_high_confidence(self):
        assert ct.is_bulk_acceptable_correction(_corr(confidence=0.5)) is False
        assert ct.is_bulk_acceptable_correction(_corr(confidence=0.85)) is True

    def test_missing_confidence_is_false(self):
        c = _corr()
        del c["confidence"]
        assert ct.is_bulk_acceptable_correction(c) is False


class TestAutoSaveCorrectionDecision:
    def test_high_confidence_error_with_autosave_on(self):
        assert ct.auto_save_correction_decision(_corr(confidence=0.9), True) == ct.ACCEPTED

    def test_high_confidence_error_with_autosave_off(self):
        assert ct.auto_save_correction_decision(_corr(confidence=0.9), False) == ct.PENDING

    def test_style_suggestion_never_auto_saved(self):
        assert ct.auto_save_correction_decision(
            _corr(feedback_type="style", confidence=0.99), True) == ct.PENDING

    def test_low_confidence_stays_pending(self):
        assert ct.auto_save_correction_decision(_corr(confidence=0.3), True) == ct.PENDING


class TestInitialDecisions:
    def test_locked_evaluation_is_empty(self):
        corrections = [_corr(confidence=0.9)]
        assert ct.initial_decisions(corrections, auto_save_enabled=True, locked=True) == {}

    def test_prefills_high_confidence_errors_only(self):
        high = _corr(corrected="high", confidence=0.9)
        low = _corr(corrected="low", confidence=0.3)
        style = _corr(corrected="style", feedback_type="style", confidence=0.99)
        decisions = ct.initial_decisions([high, low, style], auto_save_enabled=True, locked=False)
        assert decisions[ct.decision_key(high)] == ct.ACCEPTED
        assert decisions[ct.decision_key(low)] == ct.PENDING
        assert decisions[ct.decision_key(style)] == ct.PENDING

    def test_autosave_disabled_prefills_nothing(self):
        high = _corr(confidence=0.9)
        decisions = ct.initial_decisions([high], auto_save_enabled=False, locked=False)
        assert decisions[ct.decision_key(high)] == ct.PENDING


# ── decide_correction / reset_correction_decision ───────────────────────────

class TestDecideCorrection:
    def test_accepts_a_correction(self):
        c = _corr()
        updated = ct.decide_correction(c, ct.ACCEPTED, {}, locked=False)
        assert updated[ct.decision_key(c)] == ct.ACCEPTED

    def test_pending_decision_is_a_noop(self):
        c = _corr()
        assert ct.decide_correction(c, ct.PENDING, {}, locked=False) is None

    def test_locked_evaluation_is_a_noop(self):
        c = _corr()
        assert ct.decide_correction(c, ct.ACCEPTED, {}, locked=True) is None

    def test_does_not_mutate_input_dict(self):
        c = _corr()
        original = {"other": ct.ACCEPTED}
        ct.decide_correction(c, ct.NOT_ERROR, original, locked=False)
        assert original == {"other": ct.ACCEPTED}

    @pytest.mark.parametrize("decision", [ct.NOT_ERROR, ct.STT_ERROR, ct.STYLE_ONLY])
    def test_all_terminal_decisions_accepted(self, decision):
        c = _corr()
        updated = ct.decide_correction(c, decision, {}, locked=False)
        assert updated[ct.decision_key(c)] == decision


class TestResetCorrectionDecision:
    def test_resets_a_decided_correction(self):
        c = _corr()
        decisions = {ct.decision_key(c): ct.ACCEPTED}
        updated = ct.reset_correction_decision(c, decisions, locked=False)
        assert updated[ct.decision_key(c)] == ct.PENDING

    def test_already_pending_is_a_noop(self):
        c = _corr()
        assert ct.reset_correction_decision(c, {}, locked=False) is None

    def test_locked_is_a_noop(self):
        c = _corr()
        decisions = {ct.decision_key(c): ct.ACCEPTED}
        assert ct.reset_correction_decision(c, decisions, locked=True) is None


class TestAcceptAllHighConfidence:
    def test_accepts_only_pending_high_confidence(self):
        high_pending = _corr(corrected="p", confidence=0.9)
        high_already_rejected = _corr(corrected="r", confidence=0.9)
        low = _corr(corrected="low", confidence=0.3)
        decisions = {ct.decision_key(high_already_rejected): ct.NOT_ERROR}
        updated = ct.accept_all_high_confidence_corrections(
            [high_pending, high_already_rejected, low], decisions, locked=False)
        assert updated[ct.decision_key(high_pending)] == ct.ACCEPTED
        assert updated[ct.decision_key(high_already_rejected)] == ct.NOT_ERROR
        assert ct.decision_key(low) not in updated

    def test_locked_returns_decisions_unchanged(self):
        c = _corr(confidence=0.9)
        assert ct.accept_all_high_confidence_corrections([c], {}, locked=True) == {}


# ── persist_decisions_into_corrections ──────────────────────────────────────

class TestPersistDecisions:
    def test_stamps_decision_onto_each_correction(self):
        c = _corr()
        decisions = {ct.decision_key(c): ct.ACCEPTED}
        stamped = ct.persist_decisions_into_corrections([c], decisions)
        assert stamped[0]["decision"] == ct.ACCEPTED

    def test_undecided_correction_stamped_pending(self):
        c = _corr()
        stamped = ct.persist_decisions_into_corrections([c], {})
        assert stamped[0]["decision"] == ct.PENDING

    def test_prediction_included_when_present(self):
        c = _corr()
        predictions = {ct.decision_key(c): "error"}
        stamped = ct.persist_decisions_into_corrections([c], {}, predictions)
        assert stamped[0]["learner_prediction"] == "error"

    def test_does_not_mutate_original_corrections(self):
        c = _corr()
        ct.persist_decisions_into_corrections([c], {ct.decision_key(c): ct.ACCEPTED})
        assert "decision" not in c

    def test_non_mapping_entries_skipped(self):
        c = _corr()
        stamped = ct.persist_decisions_into_corrections(["not a dict", c], {})
        assert len(stamped) == 1


# ── remember_correction_decision (LOG-07 feedback memory) ──────────────────

class TestRememberCorrectionDecision:
    def test_records_using_explicit_pattern_id(self, monkeypatch):
        from app.db import queries
        written = {}
        monkeypatch.setattr(queries, "get_setting", lambda key, default="": "{}")
        monkeypatch.setattr(queries, "set_setting", lambda key, value: written.__setitem__(key, value))
        c = _corr(pattern_id="articles.missing_indefinite")
        ct.remember_correction_decision(c, ct.NOT_ERROR)
        assert "articles.missing_indefinite" in written["correction_feedback_memory"]

    def test_derives_pattern_id_when_absent(self, monkeypatch):
        from app.db import queries
        written = {}
        monkeypatch.setattr(queries, "get_setting", lambda key, default="": "{}")
        monkeypatch.setattr(queries, "set_setting", lambda key, value: written.__setitem__(key, value))
        c = _corr(pattern_id="", original="he go", corrected="he goes", category="grammar")
        ct.remember_correction_decision(c, ct.ACCEPTED)
        assert "correction_feedback_memory" in written

    def test_db_failure_does_not_raise(self, monkeypatch):
        from app.db import queries
        def boom(*a, **k):
            raise RuntimeError("db gone")
        monkeypatch.setattr(queries, "get_setting", boom)
        ct.remember_correction_decision(_corr(), ct.ACCEPTED)  # must not raise
