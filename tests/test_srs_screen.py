"""UI-01 completion gate (docs/parity/specs/UI-01.md) — the unified SRS
screen: Practice mode (flashcard + focus chips + daily cap + drill routing)
and All Mistakes mode (the former error_tracker_window.py), plus CSV export.
"""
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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "srs_test.db"))
    from app.db.database import init_db
    init_db()


def _item(key="k1", category="grammar", original="he go", corrected="he goes",
          explanation="3rd person s", state="learning", correct_streak=0,
          seen_count=1, domain="clinical", due_at="2020-01-01T00:00:00"):
    return {"key": key, "category": category, "original": original, "corrected": corrected,
            "explanation": explanation, "state": state, "correct_streak": correct_streak,
            "seen_count": seen_count, "domain": domain, "due_at": due_at}


class TestFocusCategory:
    def test_pronunciation_groups_together(self):
        from app.ui.srs_screen import _focus_category
        assert _focus_category(_item(category="pronunciation:r_l")) == "pronunciation"
        assert _focus_category(_item(category="pronunciation:th")) == "pronunciation"

    def test_non_pronunciation_uses_normalized_category(self):
        from app.ui.srs_screen import _focus_category
        assert _focus_category(_item(category="verb_tense")) == "verb_tense"


class TestDueQueue:
    def test_capped_at_daily_cap(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow, SRS_DAILY_CAP
        from app.db import queries as q
        items = [_item(key=f"k{i}") for i in range(SRS_DAILY_CAP + 10)]
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: items)
        win = SrsWindow(tk_root)
        try:
            assert len(win._due_queue()) == SRS_DAILY_CAP
        finally:
            win.top.destroy()

    def test_focus_filter_applied(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.db import queries as q
        items = [_item(key="a", category="verb_tense"), _item(key="b", category="articles")]
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: items)
        win = SrsWindow(tk_root)
        try:
            win._active_focus = "verb_tense"
            queue = win._due_queue()
            assert [i["key"] for i in queue] == ["a"]
        finally:
            win.top.destroy()

    def test_invalid_focus_falls_back_to_unfiltered(self, tk_root, tmp_db, monkeypatch):
        """A focus that graduated below the group floor auto-resets rather
        than showing an empty deck (spec: '포커스가 무효해짐')."""
        from app.ui.srs_screen import SrsWindow
        from app.db import queries as q
        items = [_item(key="a", category="grammar")]
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: items)
        win = SrsWindow(tk_root)
        try:
            win._active_focus = "vocabulary"  # no items match
            queue = win._due_queue()
            assert win._active_focus is None
            assert len(queue) == 1
        finally:
            win.top.destroy()


class TestFocusGroups:
    def test_group_needs_minimum_size(self, tk_root, tmp_db):
        from app.ui.srs_screen import SrsWindow
        win = SrsWindow(tk_root)
        try:
            items = [_item(key="a", category="verb_tense"), _item(key="b", category="verb_tense")]
            assert win._focus_groups(items) == {}
            items.append(_item(key="c", category="verb_tense"))
            assert win._focus_groups(items) == {"verb_tense": 3}
        finally:
            win.top.destroy()


class TestPracticeModeRendering:
    def test_all_caught_up_when_no_due_cards(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.db import queries as q
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [])
        win = SrsWindow(tk_root)
        try:
            def texts(w):
                out = [w[k] for k in ("text",) if k in w.keys()]
                for c in w.winfo_children():
                    out += texts(c)
                return out
            assert any("All caught up" in t for t in texts(win._body))
        finally:
            win.top.destroy()

    def test_flashcard_shows_front_before_flip(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.db import queries as q
        item = _item(original="he go", corrected="he goes")
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [item])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [item])
        win = SrsWindow(tk_root)
        try:
            def texts(w):
                out = [w[k] for k in ("text",) if k in w.keys()]
                for c in w.winfo_children():
                    out += texts(c)
                return out
            all_text = texts(win._body)
            assert any("he go" in t for t in all_text)
            assert not any("he goes" in t for t in all_text)
            assert any("REVEAL" in t for t in all_text)
        finally:
            win.top.destroy()

    def test_flipping_reveals_back_and_drill(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.db import queries as q
        item = _item(original="he go", corrected="he goes", category="grammar")
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [item])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [item])
        win = SrsWindow(tk_root)
        try:
            win._flip_card()

            def texts(w):
                out = [w[k] for k in ("text",) if k in w.keys()]
                for c in w.winfo_children():
                    out += texts(c)
                return out
            all_text = texts(win._body)
            assert any("he goes" in t for t in all_text)
            assert any("GOT IT" in t for t in all_text)
            assert any("STILL LEARNING" in t for t in all_text)
        finally:
            win.top.destroy()

    def test_pronunciation_card_uses_pronunciation_drill_panel(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.ui.pronunciation_drill_panel import PronunciationDrillPanel
        from app.db import queries as q
        item = _item(category="pronunciation:r_l", corrected="park")
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [item])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [item])
        win = SrsWindow(tk_root)
        try:
            win._flip_card()

            def find(w, cls):
                found = [w] if isinstance(w, cls) else []
                for c in w.winfo_children():
                    found += find(c, cls)
                return found
            assert find(win._body, PronunciationDrillPanel)
        finally:
            win.top.destroy()

    def test_non_pronunciation_card_uses_transfer_drill_panel(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.ui.redo_panel import TransferDrillPanel
        from app.db import queries as q
        item = _item(category="grammar")
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [item])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [item])
        win = SrsWindow(tk_root)
        try:
            win._flip_card()

            def find(w, cls):
                found = [w] if isinstance(w, cls) else []
                for c in w.winfo_children():
                    found += find(c, cls)
                return found
            assert find(win._body, TransferDrillPanel)
        finally:
            win.top.destroy()

    def test_submit_srs_answer_calls_update_error_item_review(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.db import queries as q
        item = _item(key="k1")
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [item])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [item])
        calls = []
        monkeypatch.setattr(q, "update_error_item_review",
                             lambda key, correct, counts_toward_mastery=True: calls.append((key, correct)))
        win = SrsWindow(tk_root)
        try:
            win._submit_srs_answer(item, True)
            assert calls == [("k1", True)]
        finally:
            win.top.destroy()


class TestPersonalizedSessionCta:
    def test_not_enough_data_shows_info_dialog_not_crash(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.analysis import review_builder
        from app.db import queries as q
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [])
        monkeypatch.setattr(review_builder, "prepare_targets", lambda: [])
        shown = []
        import app.ui.srs_screen as mod
        monkeypatch.setattr(mod.messagebox, "showinfo", lambda title, msg: shown.append(msg))
        win = SrsWindow(tk_root)
        try:
            win._start_personalized_session()
            assert shown
            assert not win.top.winfo_ismapped() is False or win.top.winfo_exists()
        finally:
            win.top.destroy()

    def test_enough_data_with_no_callback_shows_redirect_message(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.analysis import review_builder
        from app.db import queries as q
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [])
        monkeypatch.setattr(review_builder, "prepare_targets",
                             lambda: [{"original": "a", "corrected": "b"}] * 3)
        shown = []
        import app.ui.srs_screen as mod
        monkeypatch.setattr(mod.messagebox, "showinfo", lambda title, msg: shown.append(msg))
        win = SrsWindow(tk_root, on_practice_my_mistakes=None)
        try:
            win._start_personalized_session()
            assert any("Encounter" in m for m in shown)
            assert win.top.winfo_exists()  # not destroyed — nowhere to hand off to
        finally:
            win.top.destroy()

    def test_enough_data_with_callback_destroys_window_and_calls_back(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.analysis import review_builder
        from app.db import queries as q
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [])
        monkeypatch.setattr(review_builder, "prepare_targets",
                             lambda: [{"original": "a", "corrected": "b"}] * 3)
        calls = []
        win = SrsWindow(tk_root, on_practice_my_mistakes=lambda: calls.append(True))
        win._start_personalized_session()
        tk_root.update_idletasks()
        assert calls == [True]


class TestCsvExport:
    def test_no_items_shows_empty_message_not_dialog(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.db import queries as q
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [])
        monkeypatch.setattr(q, "get_all_error_items", lambda: [])
        shown = []
        import app.ui.srs_screen as mod
        monkeypatch.setattr(mod.messagebox, "showinfo", lambda title, msg: shown.append(msg))
        win = SrsWindow(tk_root)
        try:
            win._export_csv()
            assert any("No tracked" in m for m in shown)
        finally:
            win.top.destroy()

    def test_writes_csv_with_expected_columns(self, tk_root, tmp_db, monkeypatch, tmp_path):
        from app.ui.srs_screen import SrsWindow
        from app.db import queries as q
        items = [_item(key="a", original="he go", corrected="he goes")]
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [])
        monkeypatch.setattr(q, "get_all_error_items", lambda: items)
        out_path = str(tmp_path / "out.csv")
        import app.ui.srs_screen as mod
        monkeypatch.setattr(mod.filedialog, "asksaveasfilename", lambda **kw: out_path)
        monkeypatch.setattr(mod.messagebox, "showinfo", lambda *a, **k: None)
        win = SrsWindow(tk_root)
        try:
            win._export_csv()
            content = open(out_path, encoding="utf-8").read()
            assert "he go" in content
            assert "he goes" in content
        finally:
            win.top.destroy()


class TestAllMistakesMode:
    def test_no_mistakes_shows_empty_state(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.db import queries as q
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [])
        monkeypatch.setattr(q, "get_all_error_items", lambda: [])
        win = SrsWindow(tk_root)
        try:
            win._set_mode("browse")

            def texts(w):
                out = [w[k] for k in ("text",) if k in w.keys()]
                for c in w.winfo_children():
                    out += texts(c)
                return out
            assert any("No tracked mistakes" in t for t in texts(win._body))
        finally:
            win.top.destroy()

    def test_mode_switch_preserves_window(self, tk_root, tmp_db, monkeypatch):
        from app.ui.srs_screen import SrsWindow
        from app.db import queries as q
        monkeypatch.setattr(q, "get_due_error_items", lambda max_items=100: [])
        monkeypatch.setattr(q, "get_all_active_error_items", lambda max_items=1000: [])
        monkeypatch.setattr(q, "get_all_error_items", lambda: [])
        win = SrsWindow(tk_root)
        try:
            win._set_mode("browse")
            win._set_mode("practice")
            assert win.top.winfo_exists()
        finally:
            win.top.destroy()
