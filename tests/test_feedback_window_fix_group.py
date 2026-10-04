"""UI-27 completion gate — the FIX group's masked "Spot the issue" triage
wired into FeedbackWindow: predict/decide/reset/bulk-accept, SRS side
effects, and persistence back to sessions.corrections."""
import json
import tkinter as tk

import pytest


@pytest.fixture()
def tk_root():
    from app.i18n import reset_for_tests
    reset_for_tests("en")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "fix_group_test.db"))
    from app.db.database import init_db
    init_db()


def _corr(original="a", corrected="b", category="grammar", feedback_type="error",
          confidence=0.5, turn_index=0, pattern_id="", **extra):
    item = {"original": original, "corrected": corrected, "category": category,
            "feedback_type": feedback_type, "confidence": confidence,
            "turn_index": turn_index, "pattern_id": pattern_id, "explanation": "why"}
    item.update(extra)
    return item


def _expand_fix(win):
    from app.ui.feedback_layout import FeedbackSection
    win._toggle_section(FeedbackSection.FIX)


class TestInitialDecisionsFromSession:
    def test_reads_decision_field_already_stamped_by_analysis(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        c = _corr(confidence=0.95, decision="accepted")
        session = {"id": 1, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={"corrections": [c]})
        try:
            key = win._ctriage.decision_key(c)
            assert win._correction_decisions[key] == "accepted"
        finally:
            win.win.destroy()

    def test_missing_decision_field_defaults_pending(self, tk_root, tmp_db):
        """Sessions saved before this migration have no `decision` field."""
        from app.ui.feedback_window import FeedbackWindow
        c = _corr(confidence=0.95)  # no "decision" key at all
        session = {"id": 1, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={"corrections": [c]})
        try:
            key = win._ctriage.decision_key(c)
            assert win._correction_decisions[key] == "pending"
        finally:
            win.win.destroy()


class TestFixGroupRendering:
    def test_no_corrections_shows_great_work_message(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        from app.ui.feedback_layout import FeedbackSection
        session = {"id": 1, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={"corrections": []})
        try:
            _expand_fix(win)
            body = win._accordion_cards[FeedbackSection.FIX].body

            def texts(w):
                out = [w[k] for k in ("text",) if k in w.keys()]
                for c in w.winfo_children():
                    out += texts(c)
                return out
            assert any("great work" in t for t in texts(body))
        finally:
            win.win.destroy()

    def test_masked_card_hides_category_and_shows_predict_buttons(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        c = _corr(category="verb_tense", confidence=0.3)  # low confidence -> pending
        session = {"id": 1, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={"corrections": [c]})
        try:
            _expand_fix(win)

            def texts(w):
                out = [w[k] for k in ("text",) if k in w.keys()]
                for ch in w.winfo_children():
                    out += texts(ch)
                return out
            all_text = texts(win._fix_corrections_frame)
            assert any("Spot the issue" in t for t in all_text)
            assert not any(t == "verb_tense" for t in all_text)
            assert any("This is a mistake" in t for t in all_text)
        finally:
            win.win.destroy()

    def test_bulk_accept_button_hidden_when_one_or_fewer_pending(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        from tkinter import ttk
        c = _corr(confidence=0.95)  # exactly one bulk-acceptable
        session = {"id": 1, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={"corrections": [c]})
        try:
            _expand_fix(win)

            def buttons(w):
                out = [w] if isinstance(w, ttk.Button) else []
                for ch in w.winfo_children():
                    out += buttons(ch)
                return out
            btn_texts = [b["text"] for b in buttons(win._fix_corrections_frame)]
            assert not any("high-confidence" in t for t in btn_texts)
        finally:
            win.win.destroy()

    def test_bulk_accept_button_shown_when_multiple_pending(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        from tkinter import ttk
        corrections = [_corr(corrected="a", confidence=0.9), _corr(corrected="b", confidence=0.9)]
        session = {"id": 1, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={"corrections": corrections})
        try:
            _expand_fix(win)

            def buttons(w):
                out = [w] if isinstance(w, ttk.Button) else []
                for ch in w.winfo_children():
                    out += buttons(ch)
                return out
            btn_texts = [b["text"] for b in buttons(win._fix_corrections_frame)]
            assert any("high-confidence" in t for t in btn_texts)
        finally:
            win.win.destroy()

    def test_demo_session_shows_locked_panel_not_cards(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        c = _corr(confidence=0.9)
        session = {"id": 1, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session,
                              analysis={"_demo": True, "corrections": [c]})
        try:
            _expand_fix(win)

            def texts(w):
                out = [w[k] for k in ("text",) if k in w.keys()]
                for ch in w.winfo_children():
                    out += texts(ch)
                return out
            assert any("unlock" in t.lower() for t in texts(win._fix_corrections_frame))
        finally:
            win.win.destroy()


class TestFixGroupHandlers:
    def test_decide_accepted_ingests_into_srs(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        from app.db import queries as q
        c = _corr(corrected="he has pain", confidence=0.3)
        session_id = q.create_session(
            mode="encounter", case_name="Test Case", case_id=None, eval_template=None,
            voice_backend="gemini", raw_case_json={}, raw_eval_json=None,
        )
        session = {"id": session_id, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={"corrections": [c]})
        try:
            win._decide_correction(c, win._ctriage.ACCEPTED)
            items = q.get_all_error_items()
            assert any(i["corrected"] == "he has pain" for i in items)
        finally:
            win.win.destroy()

    def test_reset_after_accept_removes_from_srs(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        from app.db import queries as q
        c = _corr(corrected="he has pain", confidence=0.3)
        session_id = q.create_session(
            mode="encounter", case_name="Test Case", case_id=None, eval_template=None,
            voice_backend="gemini", raw_case_json={}, raw_eval_json=None,
        )
        session = {"id": session_id, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={"corrections": [c]})
        try:
            win._decide_correction(c, win._ctriage.ACCEPTED)
            assert any(i["corrected"] == "he has pain" for i in q.get_all_error_items())
            win._reset_correction_decision(c)
            assert not any(i["corrected"] == "he has pain" for i in q.get_all_error_items())
        finally:
            win.win.destroy()

    def test_decide_not_error_does_not_touch_srs(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        from app.db import queries as q
        c = _corr(corrected="he has pain", confidence=0.3)
        session = {"id": 7, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={"corrections": [c]})
        try:
            win._decide_correction(c, win._ctriage.NOT_ERROR)
            assert not any(i["corrected"] == "he has pain" for i in q.get_all_error_items())
        finally:
            win.win.destroy()

    def test_locked_evaluation_decisions_are_noop(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        c = _corr(confidence=0.9)
        session = {"id": 8, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session,
                              analysis={"evaluation_locked": True, "corrections": [c]})
        try:
            before = dict(win._correction_decisions)
            win._decide_correction(c, win._ctriage.ACCEPTED)
            assert win._correction_decisions == before
        finally:
            win.win.destroy()

    def test_persist_writes_decision_stamped_corrections_to_db(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        from app.db import queries as q
        c = _corr(corrected="he has pain", confidence=0.3)
        session_id = q.create_session(
            mode="encounter", case_name="Test Case", case_id=None, eval_template=None,
            voice_backend="gemini", raw_case_json={}, raw_eval_json=None,
        )
        session = {"id": session_id, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={"corrections": [c]})
        try:
            win._decide_correction(c, win._ctriage.STYLE_ONLY)
            conn = q.get_connection()
            row = conn.execute(
                "SELECT corrections FROM sessions WHERE id=?", (session_id,)).fetchone()
            conn.close()
            stored = json.loads(row["corrections"])
            assert stored[0]["decision"] == "style_only"
        finally:
            win.win.destroy()


class TestRemoveCorrectionFromSrs:
    def test_deletes_when_seen_once(self, tmp_db):
        from app.db import queries as q
        q.upsert_error_item(key="k1", category="grammar", original="a", corrected="b",
                             explanation="e", session_id=1)
        q.remove_correction_from_srs({"category": "grammar", "original": "a", "corrected": "b"}, 1)
        assert not any(i["key"] == "k1" or i["corrected"] == "b" for i in q.get_all_error_items())

    def test_decrements_when_seen_multiple_times(self, tmp_db):
        from app.db import queries as q
        q.upsert_error_item(key="k1", category="grammar", original="a", corrected="b",
                             explanation="e", session_id=1)
        q.upsert_error_item(key="k1", category="grammar", original="a", corrected="b",
                             explanation="e", session_id=2)
        q.remove_correction_from_srs({"category": "grammar", "original": "a", "corrected": "b"}, 2)
        items = q.get_all_error_items()
        match = next(i for i in items if i["corrected"] == "b")
        assert match["seen_count"] == 1

    def test_wrong_session_id_is_a_noop(self, tmp_db):
        from app.db import queries as q
        q.upsert_error_item(key="k1", category="grammar", original="a", corrected="b",
                             explanation="e", session_id=1)
        q.remove_correction_from_srs({"category": "grammar", "original": "a", "corrected": "b"}, 999)
        assert any(i["corrected"] == "b" for i in q.get_all_error_items())

    def test_no_matching_item_is_a_noop(self, tmp_db):
        from app.db import queries as q
        q.remove_correction_from_srs({"category": "grammar", "original": "x", "corrected": "y"}, 1)
        # must not raise
