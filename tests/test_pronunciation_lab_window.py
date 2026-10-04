"""UI-05 completion gate (docs/parity/specs/UI-05.md) — the Pronunciation Lab
hub (stats tiles, observed-state notice, pattern filter chips, sorted card
list) and its detail view (reusing UI-01's PronunciationDrillPanel, not a
second implementation of the attempt panel)."""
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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "pron_lab_test.db"))
    from app.db.database import init_db
    init_db()


def _texts(w):
    out = [w[k] for k in ("text",) if k in w.keys()]
    for c in w.winfo_children():
        out += _texts(c)
    return out


class TestBucketOf:
    def test_mastered_state_is_mastered_bucket(self, tmp_db):
        from app.ui.pronunciation_lab_window import _bucket_of
        assert _bucket_of({"state": "mastered"}) == "mastered"

    def test_observed_state_is_observed_bucket(self, tmp_db):
        from app.ui.pronunciation_lab_window import _bucket_of
        assert _bucket_of({"state": "observed"}) == "observed"

    def test_past_due_date_is_due_bucket(self, tmp_db):
        from app.ui.pronunciation_lab_window import _bucket_of
        assert _bucket_of({"state": "learning", "due_at": "2000-01-01T00:00:00"}) == "due"

    def test_future_due_date_is_learning_bucket(self, tmp_db):
        from app.ui.pronunciation_lab_window import _bucket_of
        assert _bucket_of({"state": "learning", "due_at": "2999-01-01T00:00:00"}) == "learning"

    def test_malformed_due_date_falls_back_to_learning(self, tmp_db):
        from app.ui.pronunciation_lab_window import _bucket_of
        assert _bucket_of({"state": "learning", "due_at": "not a date"}) == "learning"


class TestPronunciationItems:
    def test_only_pronunciation_category_items_included(self, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import _pronunciation_items
        q.upsert_error_item(key="k1", category="pronunciation:r_l", original="a",
                             corrected="b", explanation="", session_id=1)
        q.upsert_error_item(key="k2", category="grammar", original="c",
                             corrected="d", explanation="", session_id=1)
        items = _pronunciation_items()
        assert [i["key"] for i in items] == ["k1"]

    def test_sorted_due_before_learning_before_observed_before_mastered(self, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import _pronunciation_items
        q.upsert_error_item(key="mastered1", category="pronunciation:th", original="a",
                             corrected="b", explanation="", session_id=1)
        q.upsert_error_item(key="due1", category="pronunciation:th", original="c",
                             corrected="d", explanation="", session_id=1)
        q.upsert_error_item(key="observed1", category="pronunciation:th", original="e",
                             corrected="f", explanation="", session_id=1)
        conn = q.get_connection()
        conn.execute("UPDATE error_items SET state='mastered' WHERE key='mastered1'")
        conn.execute("UPDATE error_items SET due_at='2000-01-01T00:00:00' WHERE key='due1'")
        conn.execute("UPDATE error_items SET state='observed' WHERE key='observed1'")
        conn.commit()
        conn.close()
        items = _pronunciation_items()
        keys = [i["key"] for i in items]
        assert keys.index("due1") < keys.index("observed1") < keys.index("mastered1")


class TestHubRendering:
    def test_empty_state_shown_when_no_pronunciation_items(self, tk_root, tmp_db):
        from app.ui.pronunciation_lab_window import PronunciationLabWindow
        win = PronunciationLabWindow(tk_root)
        try:
            assert any("No pronunciation findings" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_stat_tiles_show_correct_counts(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import PronunciationLabWindow
        q.upsert_error_item(key="k1", category="pronunciation:r_l", original="a",
                             corrected="b", explanation="", session_id=1)
        q.upsert_error_item(key="k2", category="pronunciation:th", original="c",
                             corrected="d", explanation="", session_id=1)
        win = PronunciationLabWindow(tk_root)
        try:
            all_text = _texts(win.top)
            assert any(t == "2" for t in all_text)  # total tile
        finally:
            win.top.destroy()

    def test_observed_notice_shown_when_observed_items_exist(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import PronunciationLabWindow
        q.upsert_error_item(key="k1", category="pronunciation:r_l", original="a",
                             corrected="b", explanation="", session_id=1)
        conn = q.get_connection()
        conn.execute("UPDATE error_items SET state='observed' WHERE key='k1'")
        conn.commit()
        conn.close()
        win = PronunciationLabWindow(tk_root)
        try:
            assert any("only caught in one session" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_pattern_chips_hidden_with_single_pattern(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import PronunciationLabWindow
        q.upsert_error_item(key="k1", category="pronunciation:r_l", original="a",
                             corrected="b", explanation="", session_id=1)
        win = PronunciationLabWindow(tk_root)
        try:
            assert not any(t == "All (1)" for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_pattern_chips_shown_with_multiple_patterns(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import PronunciationLabWindow
        q.upsert_error_item(key="k1", category="pronunciation:r_l", original="a",
                             corrected="b", explanation="", session_id=1)
        q.upsert_error_item(key="k2", category="pronunciation:th", original="c",
                             corrected="d", explanation="", session_id=1)
        win = PronunciationLabWindow(tk_root)
        try:
            assert any("All (2)" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_pattern_filter_narrows_card_list(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import PronunciationLabWindow
        q.upsert_error_item(key="k1", category="pronunciation:r_l", original="park corrected",
                             corrected="park corrected", explanation="", session_id=1)
        q.upsert_error_item(key="k2", category="pronunciation:th", original="think corrected",
                             corrected="think corrected", explanation="", session_id=1)
        win = PronunciationLabWindow(tk_root)
        try:
            win._select_pattern("r_l")
            all_text = _texts(win.top)
            assert any("park corrected" in t for t in all_text)
            assert not any("think corrected" in t for t in all_text)
        finally:
            win.top.destroy()

    def test_invalid_filter_falls_back_to_all(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import PronunciationLabWindow
        q.upsert_error_item(key="k1", category="pronunciation:r_l", original="a",
                             corrected="b", explanation="", session_id=1)
        win = PronunciationLabWindow(tk_root)
        try:
            win._active_pattern = "vowel"  # no items have this pattern
            win._show_hub()
            assert win._active_pattern is None
        finally:
            win.top.destroy()


class TestDetailNavigation:
    def test_card_click_opens_detail(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import PronunciationLabWindow
        q.upsert_error_item(key="k1", category="pronunciation:r_l", original="pork",
                             corrected="park", explanation="", session_id=1)
        win = PronunciationLabWindow(tk_root)
        try:
            item = q.get_all_error_items()[0]
            win._show_detail(item)
            assert any("Back" in t for t in _texts(win.top))
            assert any("park" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_detail_uses_shared_pronunciation_drill_panel(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import PronunciationLabWindow
        from app.ui.pronunciation_drill_panel import PronunciationDrillPanel
        q.upsert_error_item(key="k1", category="pronunciation:r_l", original="pork",
                             corrected="park", explanation="", session_id=1)
        win = PronunciationLabWindow(tk_root)
        try:
            item = q.get_all_error_items()[0]
            win._show_detail(item)

            def find(w, cls):
                found = [w] if isinstance(w, cls) else []
                for c in w.winfo_children():
                    found += find(c, cls)
                return found
            assert find(win._body, PronunciationDrillPanel)
        finally:
            win.top.destroy()

    def test_back_from_detail_returns_to_hub(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.ui.pronunciation_lab_window import PronunciationLabWindow
        q.upsert_error_item(key="k1", category="pronunciation:r_l", original="pork",
                             corrected="park", explanation="", session_id=1)
        win = PronunciationLabWindow(tk_root)
        try:
            item = q.get_all_error_items()[0]
            win._show_detail(item)
            win._show_hub()
            assert not any("Back" in t for t in _texts(win.top))
        finally:
            win.top.destroy()
