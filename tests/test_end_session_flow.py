"""UI-18 completion gate: EndSessionSheet's 3 choices, the AnalyzingScreen's
accumulating checklist + skip/continue-in-background actions, and the
main-window quit guard for an in-flight analysis."""
import tkinter as tk

import pytest
from tkinter import ttk
from unittest.mock import Mock, patch


@pytest.fixture()
def tk_root():
    from app.i18n import reset_for_tests
    reset_for_tests("en")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    yield root
    root.destroy()


@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "end_session_test.db"))
    from app.db.database import init_db
    init_db()


@pytest.fixture()
def tab(tk_root, tmp_db):
    nb = ttk.Notebook(tk_root)
    from app.ui.encounter_tab import EncounterTab
    t = EncounterTab(nb, dev_mode=True)
    nb.add(t.frame, text="Encounter")
    tk_root.update()
    yield t


def _toplevels(widget):
    return [w for w in widget.winfo_children() if isinstance(w, tk.Toplevel)]


def _find_buttons(widget):
    found = []
    for c in widget.winfo_children():
        if isinstance(c, (tk.Button, ttk.Button)):
            found.append(c)
        found += _find_buttons(c)
    return found


class TestEndSessionSheet:
    def test_end_button_opens_the_sheet_not_on_stop_directly(self, tab):
        tab._on_start()
        tab.frame.update()
        assert str(tab._stop_btn.cget("command")) != ""
        # The button's command is now the sheet opener, not a direct stop —
        # confirmed by actually invoking it and checking a sheet appears.
        tab._stop_btn.invoke()
        tab.frame.update()
        sheets = _toplevels(tab.parent_frame)
        assert any(s.title() == "End session?" for s in sheets)
        for s in sheets:
            s.destroy()
        tab._on_stop()

    def test_closing_the_sheet_window_is_keep_talking(self, tab):
        tab._on_start()
        tab.frame.update()
        events = []
        tab._on_stop = lambda discard=False: events.append(discard)
        tab._open_end_session_sheet()
        tab.frame.update()
        sheet = _toplevels(tab.parent_frame)[-1]
        sheet.destroy()
        tab.frame.update()
        assert events == []

    def test_finish_and_analyze_calls_on_stop_without_discard(self, tab):
        tab._on_start()
        tab.frame.update()
        events = []
        tab._on_stop = lambda discard=False: events.append(discard)
        tab._open_end_session_sheet()
        tab.frame.update()
        sheet = _toplevels(tab.parent_frame)[-1]
        finish_btn = next(
            b for b in _find_buttons(sheet) if "analyze" in b.cget("text").lower())
        finish_btn.invoke()
        tab.frame.update()
        assert events == [False]

    def test_discard_calls_on_stop_with_discard_true(self, tab):
        tab._on_start()
        tab.frame.update()
        events = []
        tab._on_stop = lambda discard=False: events.append(discard)
        tab._open_end_session_sheet()
        tab.frame.update()
        sheet = _toplevels(tab.parent_frame)[-1]
        discard_label = next(
            c for c in sheet.winfo_children()
            if isinstance(c, tk.Label) and "discard" in str(c.cget("text")).lower())
        discard_label.event_generate("<Button-1>")
        tab.frame.update()
        assert events == [True]

    def test_discard_finalizes_session_without_analysis(self, tab):
        tab._on_start()
        tab.frame.update()
        tab._handle_event({"type": "transcript", "role": "user",
                           "text": "hello", "turn_index": 0})

        tab._on_stop(discard=True)

        def check():
            from app.db.queries import get_connection
            conn = get_connection()
            row = conn.execute(
                "SELECT raw_claude_response, duration_seconds FROM sessions "
                "ORDER BY id DESC LIMIT 1").fetchone()
            conn.close()
            assert row["raw_claude_response"] is None
            assert row["duration_seconds"] is not None
            tk_root = tab.frame.winfo_toplevel()
            tk_root.quit()

        tab.frame.winfo_toplevel().after(700, check)
        tab.frame.winfo_toplevel().mainloop()


class TestAnalyzingScreen:
    def test_progress_checklist_accumulates_completed_stages(self, tab):
        tab._show_analysis_progress("Step 1/4: Sending session to AI…")
        tab.frame.update()
        assert tab._analysis_status_var.get() == "… Step 1/4: Sending session to AI…"

        tab._show_analysis_progress("Step 2/4: Computing fluency metrics…")
        tab.frame.update()
        text = tab._analysis_status_var.get()
        assert "✓ Step 1/4" in text
        assert "… Step 2/4" in text

    def test_show_progress_sets_running_flag(self, tab):
        assert tab._analysis_running is False
        tab._show_analysis_progress("Step 1/4: …")
        assert tab._analysis_running is True

    def test_hide_progress_clears_running_flag(self, tab):
        tab._show_analysis_progress("Step 1/4: …")
        tab._hide_analysis_progress()
        assert tab._analysis_running is False

    def test_skip_hides_progress_and_sets_skip_flag(self, tab):
        tab._show_analysis_progress("Step 1/4: …")
        tab._skip_analysis()
        assert tab._analysis_skip_requested is True
        assert tab._analysis_running is False
        assert not tab._analysis_progress_frame.winfo_manager()

    def test_skip_flag_suppresses_feedback_popup_when_set_before_completion(self, tab):
        """Reproduces a real (slow API) timing: skip lands before the
        worker's completion callback fires, not racing a near-instant one
        (dev_mode's mock engine is deliberately fast, unlike a live call)."""
        tab._on_start()
        tab.frame.update()
        tab._handle_event({"type": "transcript", "role": "user",
                           "text": "hello", "turn_index": 0})

        opened = []
        tab._open_feedback = lambda *a, **kw: opened.append(True)
        tab._open_fluency_summary = lambda *a, **kw: opened.append("fluency")

        orig_show = tab._show_analysis_progress
        def show_and_skip(text):
            orig_show(text)
            tab._analysis_skip_requested = True
        tab._show_analysis_progress = show_and_skip

        def finish():
            assert opened == []
            tab.frame.winfo_toplevel().quit()

        tab.frame.winfo_toplevel().after(4000, finish)
        tab._on_stop(discard=False)
        tab.frame.winfo_toplevel().mainloop()


class TestQuitGuard:
    def test_quit_confirms_when_a_tab_has_analysis_running(self):
        from app.ui.main_window import MainWindow
        win = MainWindow.__new__(MainWindow)
        win.root = Mock()
        win.root.geometry.return_value = "800x600"
        running_tab = Mock(_analysis_running=True)
        idle_tab = Mock(_analysis_running=False)
        win._all_session_tabs = [idle_tab, running_tab]

        with patch("app.ui.main_window.messagebox.askyesno", return_value=False) as confirm:
            win._on_quit()
        confirm.assert_called_once()
        win.root.destroy.assert_not_called()

    def test_quit_proceeds_without_prompt_when_nothing_is_running(self):
        from app.ui.main_window import MainWindow
        win = MainWindow.__new__(MainWindow)
        win.root = Mock()
        win.root.geometry.return_value = "800x600"
        win._all_session_tabs = [Mock(_analysis_running=False)]

        with patch("app.ui.main_window.messagebox.askyesno") as confirm, \
             patch("app.ui.main_window.set_setting"), \
             patch("app.telemetry.flush"):
            win._on_quit()
        confirm.assert_not_called()
        win.root.destroy.assert_called_once_with()

    def test_quit_proceeds_when_user_confirms_despite_running_analysis(self):
        from app.ui.main_window import MainWindow
        win = MainWindow.__new__(MainWindow)
        win.root = Mock()
        win.root.geometry.return_value = "800x600"
        win._all_session_tabs = [Mock(_analysis_running=True)]

        with patch("app.ui.main_window.messagebox.askyesno", return_value=True), \
             patch("app.ui.main_window.set_setting"), \
             patch("app.telemetry.flush"):
            win._on_quit()
        win.root.destroy.assert_called_once_with()
