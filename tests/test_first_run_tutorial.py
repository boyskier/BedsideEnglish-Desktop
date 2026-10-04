"""UI-14 completion gate (docs/parity/specs/UI-14.md) — the home tour
(spotlight sequence over adapted desktop nav targets) and the English-first
intro dialog, both one-time-seen devices sharing the same settings pattern.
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
    root.geometry("900x600+50+50")
    root.update_idletasks()
    yield root
    root.destroy()


@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "tutorial_test.db"))
    from app.db.database import init_db
    init_db()


class TestSeenFlags:
    def test_home_tour_defaults_to_shown(self, tmp_db):
        from app.ui import first_run_tutorial as frt
        assert frt.should_show_home_tour(active_session=False) is True

    def test_home_tour_hidden_during_active_session(self, tmp_db):
        from app.ui import first_run_tutorial as frt
        assert frt.should_show_home_tour(active_session=True) is False

    def test_marking_home_tour_seen_persists(self, tmp_db):
        from app.ui import first_run_tutorial as frt
        frt.mark_home_tour_seen()
        assert frt.should_show_home_tour(active_session=False) is False

    def test_home_tour_hidden_for_everyday_english_only(self, tmp_db):
        """UI-15 branch checklist: the tour's nav targets don't exist in the
        Everyday-English-only layout (UI-03)."""
        from app.ui import first_run_tutorial as frt
        from app.practice_experience import set_experience, EVERYDAY_ENGLISH
        set_experience(EVERYDAY_ENGLISH)
        assert frt.should_show_home_tour(active_session=False) is False

    def test_english_first_intro_defaults_to_shown(self, tmp_db):
        from app.ui import first_run_tutorial as frt
        assert frt.should_show_english_first_intro() is True

    def test_marking_english_first_intro_seen_persists(self, tmp_db):
        from app.ui import first_run_tutorial as frt
        frt.mark_english_first_intro_seen()
        assert frt.should_show_english_first_intro() is False

    def test_flags_are_independent(self, tmp_db):
        from app.ui import first_run_tutorial as frt
        frt.mark_home_tour_seen()
        assert frt.should_show_english_first_intro() is True


class TestBuildHomeTourSteps:
    def test_welcome_step_always_first_and_targetless(self, tk_root, tmp_db):
        from app.ui import first_run_tutorial as frt
        steps = frt.build_home_tour_steps(None, None, None, None, None)
        assert steps[0].target is None
        assert len(steps) == 1

    def test_only_available_targets_get_steps(self, tk_root, tmp_db):
        from app.ui import first_run_tutorial as frt
        home = tk.Frame(tk_root)
        history = tk.Frame(tk_root)
        steps = frt.build_home_tour_steps(home, None, None, history, None)
        targets = [s.target for s in steps if s.target is not None]
        assert targets == [home, history]

    def test_all_targets_present_yields_six_steps(self, tk_root, tmp_db):
        from app.ui import first_run_tutorial as frt
        widgets = [tk.Frame(tk_root) for _ in range(5)]
        steps = frt.build_home_tour_steps(*widgets)
        assert len(steps) == 6  # welcome + 5


class TestHomeTourOverlay:
    def test_shows_first_step_on_construction(self, tk_root, tmp_db):
        from app.ui import first_run_tutorial as frt
        target = tk.Frame(tk_root, width=20, height=20, bg="red")
        target.pack()
        tk_root.update_idletasks()
        steps = frt.build_home_tour_steps(target, None, None, None, None)
        tour = frt.HomeTourOverlay(tk_root, steps)
        try:
            assert tour._popup is not None
            assert tour._index == 0
        finally:
            tour._clear_widgets()

    def test_next_and_back_move_index(self, tk_root, tmp_db):
        from app.ui import first_run_tutorial as frt
        widgets = [tk.Frame(tk_root) for _ in range(2)]
        for w in widgets:
            w.pack()
        tk_root.update_idletasks()
        steps = frt.build_home_tour_steps(*widgets, None, None, None)
        tour = frt.HomeTourOverlay(tk_root, steps)
        try:
            tour._next()
            assert tour._index == 1
            tour._back()
            assert tour._index == 0
        finally:
            tour._clear_widgets()

    def test_finish_marks_seen_and_calls_callback(self, tk_root, tmp_db):
        from app.ui import first_run_tutorial as frt
        calls = []
        steps = frt.build_home_tour_steps(None, None, None, None, None)
        tour = frt.HomeTourOverlay(tk_root, steps, on_finish=lambda: calls.append(True))
        tour._finish()
        assert calls == [True]
        assert frt.should_show_home_tour(active_session=False) is False

    def test_skip_and_completing_last_step_both_mark_seen(self, tk_root, tmp_db):
        """Android does not distinguish skip vs. finish for the seen flag."""
        from app.ui import first_run_tutorial as frt
        steps = frt.build_home_tour_steps(None, None, None, None, None)
        tour = frt.HomeTourOverlay(tk_root, steps)
        tour._finish()  # only step, so this is both "skip" and "done"
        assert frt.should_show_home_tour(active_session=False) is False

    def test_empty_steps_does_not_crash(self, tk_root, tmp_db):
        from app.ui import first_run_tutorial as frt
        tour = frt.HomeTourOverlay(tk_root, [])
        assert tour._popup is None


class TestEnglishFirstIntro:
    def test_dialog_renders_and_confirm_marks_seen(self, tk_root, tmp_db):
        from app.ui import first_run_tutorial as frt
        from tkinter import ttk
        frt.show_english_first_intro(tk_root)
        tk_root.update_idletasks()
        dialog = next(w for w in tk_root.winfo_children() if isinstance(w, tk.Toplevel))

        def find_buttons(widget):
            found = []
            for c in widget.winfo_children():
                if isinstance(c, ttk.Button):
                    found.append(c)
                found += find_buttons(c)
            return found

        buttons = find_buttons(dialog)
        assert len(buttons) == 1
        buttons[0].invoke()
        assert frt.should_show_english_first_intro() is False
