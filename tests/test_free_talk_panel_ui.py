"""Free Talk on the desktop (Android PracticeScreen FreeTalkPanel, the Free Talk
tile and the Everyday-home card): the panel, its place in the Lounge tab, the
Everyday home entry, and the fields of a started session."""
from __future__ import annotations

import json
import random
import time
import tkinter as tk
from tkinter import ttk

import pytest


@pytest.fixture
def tk_root(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()

    import config
    from app.db.database import init_db
    from app.i18n import reset_for_tests

    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    init_db()
    reset_for_tests("en")
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


@pytest.fixture
def lounge_tab(tk_root):
    from app.ui.lounge_tab import LoungeTab

    notebook = ttk.Notebook(tk_root)
    notebook.pack()
    tab = LoungeTab(notebook, dev_mode=True)
    notebook.add(tab.frame, text="lounge")
    tk_root.update()
    return tab


def _labels(widget) -> list[str]:
    found = []
    if isinstance(widget, tk.Label):
        text = widget.cget("text")
        if text:
            found.append(str(text))
    for child in widget.winfo_children():
        found.extend(_labels(child))
    return found


def _pump(root, seconds: float, until=None) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        root.update()
        if until is not None and until():
            return
        time.sleep(0.01)


class TestPanel:
    def _panel(self, root, on_start=None, rng=None):
        from app.analysis import free_talk
        from app.ui.free_talk_panel import FreeTalkPanel

        panel = FreeTalkPanel(root, free_talk.load_scenario(), on_start=on_start, rng=rng)
        panel.pack(fill=tk.X)
        root.update_idletasks()
        return panel

    def test_copy_and_suggestion_chips(self, tk_root):
        from app.analysis import free_talk

        panel = self._panel(tk_root)
        labels = _labels(panel)
        for text in (free_talk.TILE_LABEL, free_talk.PANEL_INTRO, free_talk.TOPIC_FIELD_LABEL,
                     free_talk.TOPIC_PICK_LABEL, free_talk.SCORING_HINT):
            assert text in labels
        assert str(panel._start_btn.cget("text")) == free_talk.START_LABEL
        chips = panel.chips.chip_labels()
        assert free_talk.SURPRISE_LABEL in chips[0]
        assert chips[1:] == free_talk.topic_suggestions(free_talk.load_scenario())
        # Empty box shows the placeholder but reports no topic.
        assert panel._topic_var.get() == free_talk.TOPIC_FIELD_PLACEHOLDER
        assert panel.topic == ""

    def test_chip_toggles_the_topic(self, tk_root):
        from app.analysis import free_talk

        panel = self._panel(tk_root)
        suggestion = free_talk.topic_suggestions(panel.scenario)[2]
        panel._on_chip(suggestion)
        assert panel.topic == suggestion
        assert panel.chips.selected_keys() == [suggestion]
        panel._on_chip(suggestion)  # tapping the selected chip clears it
        assert panel.topic == ""
        assert panel.chips.selected_keys() == []

    def test_surprise_picks_a_different_suggestion(self, tk_root):
        from app.analysis import free_talk

        panel = self._panel(tk_root, rng=random.Random(7))
        suggestions = free_talk.topic_suggestions(panel.scenario)
        panel.set_topic(suggestions[0])
        for _ in range(5):
            before = panel.topic
            panel._on_chip("__surprise__")
            assert panel.topic in suggestions and panel.topic != before

    def test_topic_box_is_clamped(self, tk_root):
        from app.analysis import free_talk

        panel = self._panel(tk_root)
        panel._hide_placeholder()
        panel._topic_var.set("x" * (free_talk.TOPIC_MAX_CHARS + 50))
        assert len(panel._topic_var.get()) == free_talk.TOPIC_MAX_CHARS
        assert panel.topic == "x" * free_talk.TOPIC_MAX_CHARS

    def test_scene_phrases_preview_records_that_it_was_opened(self, tk_root):
        panel = self._panel(tk_root)
        assert panel.scene_phrases_card is not None, "free_talk.json authors key_expressions"
        assert panel.preview_opened is False
        panel.scene_phrases_card._toggle()
        assert panel.preview_opened is True

    def test_start_is_disabled_without_content_and_while_locked(self, tk_root):
        from app.ui.free_talk_panel import FreeTalkPanel

        started = []
        panel = self._panel(tk_root, on_start=lambda: started.append(1))
        panel._start_btn.invoke()
        assert started == [1]
        panel.set_enabled(False)
        assert str(panel._start_btn.cget("state")) == "disabled"
        panel._start()
        assert started == [1]

        empty = FreeTalkPanel(tk_root, None)
        assert str(empty._start_btn.cget("state")) == "disabled"
        assert empty.chips.chip_labels() == []


class TestLoungeTabEntry:
    def test_free_talk_is_not_an_ordinary_lounge_scenario(self, lounge_tab):
        assert "Free Talk" not in lounge_tab._scenarios
        assert "Free Talk" not in lounge_tab._scenario_cb.cget("values")
        assert len(lounge_tab._scenarios) >= 3
        # It has its own, clearly labelled entry instead.
        assert [seg.cget("text") for seg in lounge_tab._segment._segments] == [
            "Lounge scenarios", "Free Talk"]
        assert lounge_tab._free_talk_panel.winfo_manager() == ""
        assert lounge_tab._scenario_ctrl_frame.winfo_manager() == "pack"

    def test_switching_shows_the_panel_and_back(self, lounge_tab):
        from app.analysis import free_talk

        lounge_tab.show_free_talk()
        assert lounge_tab._free_talk_panel.winfo_manager() == "pack"
        assert lounge_tab._scenario_ctrl_frame.winfo_manager() == ""
        assert free_talk.is_free_talk(lounge_tab.current_case)
        assert lounge_tab.current_eval["name"]
        assert set(lounge_tab.current_eval["metrics"]) == {
            "naturalness", "interaction", "comprehension_repair", "fluency"}

        lounge_tab.show_scenarios()
        assert lounge_tab._free_talk_panel.winfo_manager() == ""
        assert lounge_tab._scenario_ctrl_frame.winfo_manager() == "pack"
        assert not free_talk.is_free_talk(lounge_tab.current_case)

    def test_started_session_fields(self, lounge_tab, tk_root):
        from app.analysis import free_talk
        from app.db import queries

        topic = "A trip I want to take, and why I keep putting it off until next year"
        lounge_tab.show_free_talk()
        panel = lounge_tab._free_talk_panel
        panel.set_topic("  " + topic + "  ")
        panel.scene_phrases_card._toggle()
        panel._start_btn.invoke()
        tk_root.update()
        try:
            assert lounge_tab._running is True
            row = queries.get_session(lounge_tab._session_id)
            assert row["mode"] == "lounge"
            assert row["analysis_domain"] == "everyday"
            assert row["case_id"] == free_talk.CASE_ID
            assert row["case_name"] == free_talk.session_case_name(panel.scenario, topic)
            assert row["case_name"].startswith("Free Talk: ") and row["case_name"].endswith("…")
            assert json.loads(row["raw_eval_json"])["name"] == lounge_tab.current_eval["name"]
            assert row["eval_template"] == lounge_tab.current_eval["name"]

            snapshot = json.loads(row["raw_case_json"])
            assert snapshot[free_talk.TOPIC_FIELD] == topic
            assert snapshot["scenario_type"] == free_talk.SCENARIO_TYPE
            assert snapshot["session_mode"] == "lounge"
            assert snapshot["persona_override"] == free_talk.build_prompt(panel.scenario, topic)
            # The live prompt is the composed one: the topic plus the brevity rules.
            prompt = lounge_tab._active_prompt_snapshot
            assert topic in prompt and free_talk.PARTNER_RULES_MARKER in prompt
            # The opened preview is recorded on the snapshot for the phrasebook recap.
            from app.analysis import everyday_phrasebook
            assert snapshot == json.loads(everyday_phrasebook.mark_previewed(json.dumps(snapshot)))
            assert lounge_tab._brevity_guard is not None

            # Setup is locked while the conversation is live.
            assert str(panel._start_btn.cget("state")) == "disabled"
            lounge_tab.show_scenarios()
            assert lounge_tab._free_talk_active is True
            assert lounge_tab._free_talk_panel.winfo_manager() == "pack"
        finally:
            lounge_tab._on_stop(discard=True)
            _pump(tk_root, 1.5, until=lambda: str(lounge_tab._start_btn.cget("state")) == "normal")
        assert str(panel._start_btn.cget("state")) == "normal"

    def test_no_topic_starts_with_the_plain_title(self, lounge_tab, tk_root):
        from app.analysis import free_talk
        from app.db import queries

        lounge_tab.show_free_talk()
        lounge_tab._on_start()  # the shared ● Start works the same as the panel button
        tk_root.update()
        try:
            row = queries.get_session(lounge_tab._session_id)
            assert row["case_name"] == "Free Talk"
            snapshot = json.loads(row["raw_case_json"])
            assert snapshot[free_talk.TOPIC_FIELD] == ""
            assert "No topic was chosen" in lounge_tab._active_prompt_snapshot
        finally:
            lounge_tab._on_stop(discard=True)
            _pump(tk_root, 1.5, until=lambda: str(lounge_tab._start_btn.cget("state")) == "normal")

    def test_ordinary_lounge_scenario_is_untouched(self, lounge_tab, tk_root):
        from app.db import queries

        lounge_tab._on_start()
        tk_root.update()
        try:
            row = queries.get_session(lounge_tab._session_id)
            assert row["mode"] == "lounge"
            assert row["case_id"] != "lounge_free_talk"
            assert lounge_tab._brevity_guard is None
        finally:
            lounge_tab._on_stop(discard=True)
            _pump(tk_root, 1.5, until=lambda: str(lounge_tab._start_btn.cget("state")) == "normal")


class TestEverydayHomeCard:
    def test_card_sits_between_listening_lab_and_the_lounge(self, tk_root):
        from app.ui import everyday_dashboard_tab as module

        modes = [card[0] for card in module._FEATURE_CARDS]
        assert modes[modes.index("free_talk") - 1] == "listening"
        assert modes[modes.index("free_talk") + 1] == "lounge"

        opened = []
        tab = module.EverydayDashboardTab(ttk.Notebook(tk_root),
                                          on_open_practice_mode=opened.append)
        labels = _labels(tab.frame)
        assert "Free Talk" in labels
        from app.analysis import free_talk
        assert free_talk.PANEL_INTRO in labels

    def test_main_window_routes_the_card_to_the_free_talk_panel(self):
        from app.ui.main_window import MainWindow

        class _Lounge:
            frame = object()
            calls: list = []

            def show_free_talk(self):
                self.calls.append("free_talk")

            def show_scenarios(self):
                self.calls.append("scenarios")

        win = MainWindow.__new__(MainWindow)
        win.lounge_tab = _Lounge()
        selected = []
        win._select_tab = selected.append
        win._open_everyday_practice_mode("free_talk")
        win._open_everyday_practice_mode("lounge")
        assert win.lounge_tab.calls == ["free_talk", "scenarios"]
        assert selected == [win.lounge_tab, win.lounge_tab]


def test_korean_panel_copy(tk_root):
    from app.analysis import free_talk
    from app.i18n import reset_for_tests
    from app.ui.free_talk_panel import FreeTalkPanel

    reset_for_tests("ko")
    try:
        panel = FreeTalkPanel(tk_root, free_talk.load_scenario())
        labels = _labels(panel)
        assert "자유 대화" in labels
        assert str(panel._start_btn.cget("text")) == "자유 대화 시작"
    finally:
        reset_for_tests("en")
