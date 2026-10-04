"""UI-04 completion gate (docs/parity/specs/UI-04.md) — Say It / Listen &
Repeat: source switching (Clinical/Everyday/Mine), topic cards, sorted
phrase lists, the 3-state progress line, take saving/tagging/deletion, and
the shared playback slot."""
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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "say_it_test.db"))
    from app.db.database import init_db
    init_db()


def _texts(w):
    out = [w[k] for k in ("text",) if k in w.keys()]
    for c in w.winfo_children():
        out += _texts(c)
    return out


def _category(name="Cat", phrases=("Hello there", "Nice to meet you")):
    from app.analysis import everyday_phrasebook as ep
    return ep.EverydayPhraseCategory(
        id=name, name=name, goal=None,
        phrases=tuple(
            ep.EverydayPhrase(en=p, function="", gloss=None, register=None, why=None,
                               skeleton=p, category_id=name, category_name=name)
            for p in phrases
        ),
    )


class TestLoadCategories:
    def test_clinical_bank_parses_real_data_file(self, tmp_db):
        from app.ui.say_it_window import _load_categories, _SOURCE_CLINICAL
        categories = _load_categories(_SOURCE_CLINICAL)
        assert len(categories) > 0
        assert all(c.phrases for c in categories)

    def test_everyday_bank_parses_real_data_file(self, tmp_db):
        from app.ui.say_it_window import _load_categories, _SOURCE_EVERYDAY
        categories = _load_categories(_SOURCE_EVERYDAY)
        assert len(categories) > 0

    def test_mine_is_empty_with_no_kept_phrases(self, tmp_db):
        from app.ui.say_it_window import _load_categories, _SOURCE_MINE
        assert _load_categories(_SOURCE_MINE) == []

    def test_mine_reflects_kept_phrases(self, tmp_db):
        from app.db import queries as q
        from app.analysis import my_phrasebook
        from app.ui.say_it_window import _load_categories, _SOURCE_MINE
        phrase = my_phrasebook.MyPhrase(en="I appreciate your patience.", original="wait pls",
                                         note="more polite", source="Everyday", added_at=1)
        kept = my_phrasebook.add((), phrase)
        q.set_setting(my_phrasebook.SETTING_KEY, my_phrasebook.write(kept))
        categories = _load_categories(_SOURCE_MINE)
        assert len(categories) == 1
        assert categories[0].phrases[0].en == "I appreciate your patience."


class TestWindowNavigation:
    def test_opens_on_topics_view(self, tk_root, tmp_db):
        from app.ui.say_it_window import SayItWindow
        win = SayItWindow(tk_root)
        try:
            assert win._category is None
            assert any("Say It" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_source_switch_updates_state(self, tk_root, tmp_db):
        from app.ui.say_it_window import SayItWindow, _SOURCE_EVERYDAY
        win = SayItWindow(tk_root)
        try:
            win._select_source(_SOURCE_EVERYDAY)
            assert win._source == _SOURCE_EVERYDAY
        finally:
            win.top.destroy()

    def test_topic_card_opens_category(self, tk_root, tmp_db):
        from app.ui.say_it_window import SayItWindow
        win = SayItWindow(tk_root)
        try:
            cat = _category()
            win._show_category(cat)
            assert win._category is cat
            assert any("Back" in t for t in _texts(win.top))
            assert any("Hello there" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_back_returns_to_topics(self, tk_root, tmp_db):
        from app.ui.say_it_window import SayItWindow
        win = SayItWindow(tk_root)
        try:
            win._show_category(_category())
            win._show_topics()
            assert win._category is None
        finally:
            win.top.destroy()


class TestProgressLine:
    def test_no_attempts_shows_no_progress_line(self, tk_root, tmp_db):
        from app.ui.say_it_window import SayItWindow
        win = SayItWindow(tk_root)
        try:
            win._show_category(_category())
            all_text = _texts(win.top)
            assert not any("Done" in t or "Try again" in t for t in all_text)
        finally:
            win.top.destroy()

    def test_mastered_shows_done(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.analysis import say_it
        from app.ui.say_it_window import SayItWindow
        cat = _category()
        pid = say_it.phrase_id(cat.name, cat.phrases[0].en)
        progress = {pid: {"attempts": 2, "comfortablePasses": 2, "consecutivePasses": 2,
                           "lastOutcome": "COMFORTABLE", "focusWords": [],
                           "nextReviewDate": "2099-01-01", "mastered": True}}
        q.set_setting(say_it.PROGRESS_SETTING_KEY, say_it.write_progress(progress))
        win = SayItWindow(tk_root)
        try:
            win._show_category(cat)
            assert any("Done" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_streak_in_progress_shows_one_more(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.analysis import say_it
        from app.ui.say_it_window import SayItWindow
        cat = _category()
        pid = say_it.phrase_id(cat.name, cat.phrases[0].en)
        progress = {pid: {"attempts": 1, "comfortablePasses": 1, "consecutivePasses": 1,
                           "lastOutcome": "COMFORTABLE", "focusWords": [],
                           "nextReviewDate": "2026-08-25", "mastered": False}}
        q.set_setting(say_it.PROGRESS_SETTING_KEY, say_it.write_progress(progress))
        win = SayItWindow(tk_root)
        try:
            win._show_category(cat)
            assert any("one more" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_failed_attempt_shows_try_again_distinct_from_streak(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.analysis import say_it
        from app.ui.say_it_window import SayItWindow
        cat = _category()
        pid = say_it.phrase_id(cat.name, cat.phrases[0].en)
        progress = {pid: {"attempts": 1, "comfortablePasses": 0, "consecutivePasses": 0,
                           "lastOutcome": "EFFORTFUL", "focusWords": ["think"],
                           "nextReviewDate": "", "mastered": False}}
        q.set_setting(say_it.PROGRESS_SETTING_KEY, say_it.write_progress(progress))
        win = SayItWindow(tk_root)
        try:
            win._show_category(cat)
            all_text = _texts(win.top)
            assert any("Try again" in t for t in all_text)
            assert not any("one more" in t for t in all_text)
        finally:
            win.top.destroy()


class TestTakeSaveTagDelete:
    def test_save_take_persists_untagged(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.analysis import say_it
        from app.ui.say_it_window import SayItWindow
        win = SayItWindow(tk_root)
        try:
            pid = "cat|phrase"
            win._save_take(pid, b"\x00\x01" * 8000)
            takes = say_it.read_takes(q.get_setting(say_it.TAKES_SETTING_KEY, "{}"))
            assert pid in takes
            assert takes[pid][0]["outcome"] == ""
        finally:
            win.top.destroy()

    def test_tag_latest_take_after_save(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.analysis import say_it
        from app.ui.say_it_window import SayItWindow
        win = SayItWindow(tk_root)
        try:
            pid = "cat|phrase"
            win._save_take(pid, b"\x00\x01" * 8000)
            win._tag_latest_take(pid, "COMFORTABLE")
            takes = say_it.read_takes(q.get_setting(say_it.TAKES_SETTING_KEY, "{}"))
            assert takes[pid][0]["outcome"] == "COMFORTABLE"
        finally:
            win.top.destroy()

    def test_tag_with_no_outcome_is_a_noop(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.analysis import say_it
        from app.ui.say_it_window import SayItWindow
        win = SayItWindow(tk_root)
        try:
            pid = "cat|phrase"
            win._save_take(pid, b"\x00\x01" * 8000)
            win._tag_latest_take(pid, None)
            takes = say_it.read_takes(q.get_setting(say_it.TAKES_SETTING_KEY, "{}"))
            assert takes[pid][0]["outcome"] == ""
        finally:
            win.top.destroy()

    def test_delete_take_removes_it_from_log(self, tk_root, tmp_db):
        from app.db import queries as q
        from app.analysis import say_it
        from app.ui.say_it_window import SayItWindow
        win = SayItWindow(tk_root)
        try:
            pid = "cat|phrase"
            win._save_take(pid, b"\x00\x01" * 8000)
            takes = say_it.read_takes(q.get_setting(say_it.TAKES_SETTING_KEY, "{}"))
            take = takes[pid][0]
            win._delete_take(pid, take)
            takes_after = say_it.read_takes(q.get_setting(say_it.TAKES_SETTING_KEY, "{}"))
            assert pid not in takes_after
        finally:
            win.top.destroy()


class TestSharedAttemptPanelCallback:
    def test_on_attempt_recorded_fires_with_pcm(self, tk_root, tmp_db):
        from app.ui.speaking_attempt_panel import SpeakingAttemptPanel
        received = []
        panel = SpeakingAttemptPanel(
            tk_root, target_text="hello", on_attempt_recorded=received.append)
        try:
            panel._recorder.stop = lambda: b"\x00\x01" * 4000
            panel._finish_recording()
            assert received == [b"\x00\x01" * 4000]
        finally:
            panel.destroy()

    def test_omitted_callback_does_not_crash(self, tk_root, tmp_db):
        from app.ui.speaking_attempt_panel import SpeakingAttemptPanel
        panel = SpeakingAttemptPanel(tk_root, target_text="hello")
        try:
            panel._recorder.stop = lambda: b"\x00\x01" * 4000
            panel._finish_recording()  # must not raise
        finally:
            panel.destroy()
