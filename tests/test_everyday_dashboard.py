"""UI-03 completion gate (docs/parity/specs/UI-03.md) — the Everyday English
home tab (§A EverydayDashboardScreen) plus the home-slot swap wired in
main_window.py."""
import tkinter as tk
from tkinter import ttk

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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "everyday_dash_test.db"))
    from app.db.database import init_db
    init_db()


def _notebook(tk_root):
    return ttk.Notebook(tk_root)


def _all_text(widget) -> str:
    out = []
    try:
        out.append(str(widget["text"]))
    except (tk.TclError, KeyError):
        pass
    for child in widget.winfo_children():
        out.append(_all_text(child))
    return " ".join(out)


class TestEverydayDashboardTab:
    def test_builds_without_error(self, tk_root, tmp_db):
        from app.ui.everyday_dashboard_tab import EverydayDashboardTab
        tab = EverydayDashboardTab(_notebook(tk_root))
        assert tab.frame is not None

    def test_shows_all_five_feature_cards(self, tk_root, tmp_db):
        from app.ui.everyday_dashboard_tab import EverydayDashboardTab
        tab = EverydayDashboardTab(_notebook(tk_root))
        text = _all_text(tab.frame)
        for title in ("Survival English", "Listening Lab", "Free English Lounge",
                      "Say It: Everyday", "Pronunciation Lab"):
            assert title in text

    def test_feature_card_click_routes_to_its_mode(self, tmp_db):
        from app.i18n import reset_for_tests
        from app.ui.everyday_dashboard_tab import EverydayDashboardTab
        reset_for_tests("en")
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            pytest.skip(f"no Tk display: {exc}")
        # A withdrawn toplevel does not deliver synthetic events to its
        # children (confirmed in test_practice_experience.py) — this needs a
        # window that was never withdrawn, unlike the shared tk_root fixture.
        try:
            opened = []
            notebook = _notebook(root)
            notebook.pack(fill=tk.BOTH, expand=True)
            tab = EverydayDashboardTab(notebook, on_open_practice_mode=opened.append)
            # A widget with no geometry manager applied is never mapped (0x0,
            # ismapped()==False) even inside a mapped toplevel, and an unmapped
            # widget does not receive dispatched synthetic events — pack the
            # frame the way main_window.py's notebook.add() would.
            tab.frame.pack(fill=tk.BOTH, expand=True)
            root.update()
            # The last feature card built is pronunciation_lab; find and click it.
            # (The cards live in the tab's scrolling body since Free Talk
            # made the list taller than a default-height window.)
            card = tab._shell.winfo_children()[-2]
            card.event_generate("<Button-1>")
            assert opened == ["pronunciation_lab"]
        finally:
            root.destroy()

    def test_start_cta_fires_callback(self, tk_root, tmp_db):
        from app.ui.everyday_dashboard_tab import EverydayDashboardTab
        started = []
        tab = EverydayDashboardTab(_notebook(tk_root), on_start_conversation=lambda: started.append(True))
        tab._start_conversation()
        assert started == [True]

    def test_change_experience_fires_callback(self, tk_root, tmp_db):
        from app.ui.everyday_dashboard_tab import EverydayDashboardTab
        changed = []
        tab = EverydayDashboardTab(_notebook(tk_root), on_change_experience=lambda: changed.append(True))
        tab._change_experience()
        assert changed == [True]

    def test_stat_tiles_reflect_kept_phrase_count(self, tk_root, tmp_db):
        from app.analysis import my_phrasebook
        from app.db import queries
        from app.ui.everyday_dashboard_tab import EverydayDashboardTab

        phrases = my_phrasebook.add(
            [], my_phrasebook.MyPhrase(en="Kept one", source="test", added_at=1))
        queries.set_setting(my_phrasebook.SETTING_KEY, my_phrasebook.write(phrases))

        tab = EverydayDashboardTab(_notebook(tk_root))
        tab.refresh()
        assert tab._kept_tile["num"]["text"] == "1"

    def test_stat_tiles_reflect_everyday_session_count(self, tk_root, tmp_db):
        from app.db import queries
        from app.ui.everyday_dashboard_tab import EverydayDashboardTab

        sid = queries.create_session(
            mode="survival", case_name="Test", case_id="c1", eval_template="survival",
            voice_backend="gemini", raw_case_json={}, raw_eval_json=None,
        )
        queries.finalize_session(sid, 60, {"summary_feedback": "ok"})

        tab = EverydayDashboardTab(_notebook(tk_root))
        tab.refresh()
        assert tab._sessions_tile["num"]["text"] == "1"

    def test_demo_backend_swaps_cta_headline(self, tk_root, tmp_db):
        from app.db import queries
        from app.ui.everyday_dashboard_tab import EverydayDashboardTab
        queries.set_setting("voice_backend", "demo")
        tab = EverydayDashboardTab(_notebook(tk_root))
        tab.refresh()
        assert "demo" in tab._cta_headline["text"].lower()


class TestHomeTabSwap:
    """The routing added to main_window.py: home slot swaps content, not
    the rest of the sidebar (Android only swaps ``currentTab == 0``)."""

    def test_home_frame_picks_everyday_tab_when_track_selected(self, tk_root, tmp_db):
        from app.practice_experience import EVERYDAY_ENGLISH, set_experience
        from app.ui.dashboard_tab import DashboardTab
        from app.ui.everyday_dashboard_tab import EverydayDashboardTab

        class _Stub:
            pass

        stub = _Stub()
        stub.dashboard_tab = DashboardTab(_notebook(tk_root))
        stub.everyday_dashboard_tab = EverydayDashboardTab(_notebook(tk_root))
        from app.ui.main_window import MainWindow
        stub._home_frame = MainWindow._home_frame.__get__(stub)

        set_experience(EVERYDAY_ENGLISH)
        assert stub._home_frame() is stub.everyday_dashboard_tab.frame

    def test_home_frame_picks_clinical_tab_by_default(self, tk_root, tmp_db):
        from app.ui.dashboard_tab import DashboardTab
        from app.ui.everyday_dashboard_tab import EverydayDashboardTab

        class _Stub:
            pass

        stub = _Stub()
        stub.dashboard_tab = DashboardTab(_notebook(tk_root))
        stub.everyday_dashboard_tab = EverydayDashboardTab(_notebook(tk_root))
        from app.ui.main_window import MainWindow
        stub._home_frame = MainWindow._home_frame.__get__(stub)

        assert stub._home_frame() is stub.dashboard_tab.frame
