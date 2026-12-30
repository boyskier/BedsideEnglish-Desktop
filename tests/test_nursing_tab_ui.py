"""Nursing track UI (Android PracticeScreen/MainActivity nursing parts).

Covers the tab's registration behind the feature flag, the picker (goal and
task chips, filtering, the progress line and per-card progress built from
stored rows), the brief with the demo-blocked start, and a dev-mode session:
stored with ``mode="nursing"``, never time-limited by ``station_minutes``,
labelled with the nursing speaker labels.

`winfo_ismapped()` is useless under ``root.withdraw()``; visibility is checked
with ``winfo_manager()`` throughout.
"""
from __future__ import annotations

import json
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
    monkeypatch.setattr(config, "NURSING_TRACK_ENABLED", True)
    init_db()
    reset_for_tests("en")
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


@pytest.fixture
def nursing_tab(tk_root):
    from app.ui.nursing_tab import NursingTab

    notebook = ttk.Notebook(tk_root)
    notebook.pack()
    tab = NursingTab(notebook, dev_mode=True)
    notebook.add(tab.frame, text="nursing")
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


def _store_attempt(case: dict, eval_data: dict, *, words: int = 80, created_at: str | None = None) -> int:
    """A finished nursing session, analysed by the developer-mode mock (which
    answers the nursing assessment contract)."""
    from app.analysis.feedback_engine import MockAnalysisEngine
    from app.db import queries
    from app.db.database import get_connection

    snapshot = dict(case)
    snapshot["session_mode"] = "nursing"
    session_id = queries.create_session(
        mode="nursing", case_name=snapshot.get("team_brief", {}).get("title", "nursing"),
        case_id=snapshot.get("id"), eval_template=eval_data.get("name"),
        voice_backend="mock", raw_case_json=snapshot, raw_eval_json=eval_data,
    )
    turns = [
        {"role": "user", "text": " ".join(["word"] * words), "turn_index": 1},
        {"role": "patient", "text": "Thank you, nurse.", "turn_index": 2},
    ]
    for turn in turns:
        queries.append_turn(session_id, turn)
    result = MockAnalysisEngine.run(turns, snapshot, eval_data, session_id=session_id,
                                    duration_seconds=120)
    queries.finalize_session(session_id, 120, result)
    if created_at:
        conn = get_connection()
        conn.execute("UPDATE sessions SET created_at=? WHERE id=?", (created_at, session_id))
        conn.commit()
        conn.close()
    return session_id


def _card(tab, predicate):
    return next(card for card in tab._cards if predicate(card))


# ── picker ──────────────────────────────────────────────────────────────────

class TestPicker:
    def test_header_copy_comes_from_the_track_module(self, nursing_tab):
        from app.analysis import nursing_track

        labels = _labels(nursing_tab._picker_frame)
        assert nursing_track.PICKER_TITLE in labels
        assert nursing_track.PICKER_SUBTITLE in labels
        assert "BETA" in labels
        # No finished scenario yet: no progress line at all.
        assert nursing_tab.progress_text() == ""
        assert nursing_tab._progress_label.winfo_manager() == ""

    def test_goal_and_task_chips_follow_the_catalog(self, nursing_tab):
        from app.analysis import nursing_track

        goals = nursing_tab._goal_chips.chip_labels()
        assert goals[0] == nursing_track.ALL_GOALS_LABEL
        assert goals[1:] == [nursing_track.pathway_label(p)
                             for p in nursing_track.ordered_pathways(nursing_tab._cards)]
        tasks = nursing_tab._task_chips.chip_labels()
        assert tasks[0] == nursing_track.ALL_TASKS_LABEL
        assert tasks[1:] == nursing_track.task_families_for(nursing_tab._cards)
        assert nursing_tab._goal_chips.selected_keys() == ["__all__"]
        assert len(nursing_tab._rows) == len(nursing_tab._cards)

    def test_goal_chip_filters_and_clears_the_task_chip(self, nursing_tab):
        from app.analysis import nursing_track

        nursing_tab.select_task(nursing_track.FAMILY_INTERVIEW)
        assert {c.task_family for c in nursing_tab.visible_cards()} == {nursing_track.FAMILY_INTERVIEW}
        assert set(nursing_tab._rows) == {c.id for c in nursing_tab.visible_cards()}

        nursing_tab.select_pathway(nursing_track.PATHWAY_OET)
        assert nursing_tab._selected_task is None, "changing goal must clear the task chip"
        visible = nursing_tab.visible_cards()
        assert visible and all(nursing_track.PATHWAY_OET in c.pathways for c in visible)
        assert visible == nursing_track.filter_cards(
            nursing_tab._cards, pathway=nursing_track.PATHWAY_OET)
        assert set(nursing_tab._rows) == {c.id for c in visible}

    def test_task_row_is_hidden_when_a_goal_has_one_family(self, nursing_tab):
        from app.analysis import nursing_track

        assert nursing_tab._task_chips.winfo_manager() == "pack"
        single = next(
            (p for p in nursing_track.ordered_pathways(nursing_tab._cards)
             if len(nursing_track.task_families_for(nursing_tab._cards, p)) == 1), None)
        if single is None:
            pytest.skip("every pathway currently has more than one task family")
        nursing_tab.select_pathway(single)
        assert nursing_tab._task_chips.winfo_manager() == ""
        nursing_tab.select_pathway(None)
        assert nursing_tab._task_chips.winfo_manager() == "pack"

    def test_chip_click_drives_the_same_selection(self, nursing_tab, tk_root):
        from app.analysis import nursing_track

        tk_root.deiconify()  # a withdrawn toplevel does not deliver synthetic events
        tk_root.update()
        nursing_tab._goal_chips.click(nursing_track.PATHWAY_US)
        tk_root.update()
        assert nursing_tab._selected_pathway == nursing_track.PATHWAY_US
        assert nursing_tab._goal_chips.selected_keys() == [nursing_track.PATHWAY_US]

    def test_row_shows_title_description_context_and_report_button(self, nursing_tab):
        from app.analysis import nursing_track

        card = nursing_tab._cards[0]
        row = nursing_tab._rows[card.id]
        labels = _labels(row)
        assert labels[0] == card.title
        assert nursing_track.card_description(card) in labels
        assert any(card.task_family in label for label in labels)
        assert row.progress_text == ""
        assert str(row.report_button.cget("text")).startswith("⚑")

    def test_report_button_reports_a_nursing_case(self, nursing_tab, monkeypatch):
        import app.ui.report_dialogs as report_dialogs

        calls = []
        monkeypatch.setattr(report_dialogs, "show_content_issue_report_dialog",
                            lambda parent, **kwargs: calls.append(kwargs))
        card = nursing_tab._cards[0]
        nursing_tab._rows[card.id].report_button.invoke()
        assert calls == [{
            "content_type": "nursing_case", "content_id": card.id,
            "content_title": card.title, "surface": "practice_case_list",
        }]

    def test_help_dialog_uses_the_track_copy(self, nursing_tab, tk_root):
        from app.analysis import nursing_track

        win = nursing_tab._show_help()
        tk_root.update_idletasks()
        try:
            labels = _labels(win)
            assert nursing_track.HELP_TITLE in labels
            assert nursing_track.HELP_TEXT in labels
            assert win.title() == nursing_track.HELP_TITLE
            assert nursing_tab._show_help() is win, "a second click must not stack a second dialog"
        finally:
            win.destroy()


class TestProgressFromStoredRows:
    def test_progress_line_and_card_line_come_from_stored_sessions(self, nursing_tab):
        from app.analysis import nursing_scorecard, nursing_track

        oet = _card(nursing_tab, lambda c: c.task_family == nursing_track.FAMILY_OET)
        other = _card(nursing_tab, lambda c: c.task_family == nursing_track.FAMILY_HANDOVER)
        for card, stamp in ((oet, "2026-10-01T10:00:00"), (oet, "2026-10-02T10:00:00"),
                            (other, "2026-10-03T10:00:00")):
            case = nursing_track.load_case(card)
            _store_attempt(case, nursing_track.load_eval_template(case), created_at=stamp)

        nursing_tab.refresh_progress(sync=True)

        total = len(nursing_tab._cards)
        text = nursing_tab.progress_text()
        assert text.startswith(f"Scenarios done: 2/{total}")
        # Two scored OET role-plays are enough for a recent estimate.
        assert "Recent OET estimate:" in text
        assert nursing_tab._progress_label.cget("text") == text
        assert nursing_tab._progress_label.winfo_manager() == "pack"

        progress = nursing_tab._progress[oet.id]
        assert progress.attempts == 2
        expected = "✓ " + nursing_scorecard.progress_label(progress)
        assert expected.startswith("✓ Done ×2 · last: OET ")
        row = nursing_tab._rows[oet.id]
        assert row.progress_text == expected
        labels = _labels(row)
        # On its own line, between the title and the description.
        assert labels.index(expected) == labels.index(oet.title) + 1
        assert labels.index(nursing_track.card_description(oet)) == labels.index(expected) + 1

        untouched = next(c for c in nursing_tab._cards if c.id not in (oet.id, other.id))
        assert nursing_tab._rows[untouched.id].progress_text == ""

    def test_background_refresh_lands_on_the_tk_thread(self, nursing_tab, tk_root):
        from app.analysis import nursing_track

        card = _card(nursing_tab, lambda c: c.task_family == nursing_track.FAMILY_EDUCATION)
        case = nursing_track.load_case(card)
        _store_attempt(case, nursing_track.load_eval_template(case))

        nursing_tab.refresh_progress()  # worker thread
        _pump(tk_root, 3.0, until=lambda: card.id in nursing_tab._progress)
        assert card.id in nursing_tab._progress
        assert nursing_tab._rows[card.id].progress_text.startswith("✓ Done ×1")

    def test_non_nursing_rows_do_not_count(self, nursing_tab):
        from app.db import queries

        session_id = queries.create_session(
            mode="encounter", case_name="x", case_id=nursing_tab._cards[0].id,
            eval_template=None, voice_backend="mock",
            raw_case_json={"id": nursing_tab._cards[0].id}, raw_eval_json=None)
        queries.finalize_session(session_id, 10, {"overall_scores": {"grammar": 70}})
        nursing_tab.refresh_progress(sync=True)
        assert nursing_tab.progress_text() == ""


# ── brief ───────────────────────────────────────────────────────────────────

class TestBrief:
    def test_brief_uses_nursing_headings_and_reopens_once(self, nursing_tab, tk_root):
        from app.analysis import nursing_track

        card = _card(nursing_tab, lambda c: c.task_family == nursing_track.FAMILY_OET)
        case = nursing_track.load_case(card)
        win = nursing_tab.open_brief(card)
        tk_root.update_idletasks()
        try:
            labels = _labels(win)
            assert nursing_track.brief_heading(case) in labels      # "OET role-play card"
            assert nursing_track.brief_subtitle(case) in labels     # exam-format line
            assert nursing_track.must_include_heading(case) in labels
            assert str(win.brief_start_button.cget("state")) == "normal"
            assert win.brief_blocked_label is None
            assert nursing_tab.open_brief(card) is win, "one brief at a time"
        finally:
            win.destroy()

    def test_start_is_blocked_on_the_demo_voice_backend(self, tk_root):
        from app.analysis import nursing_track
        from app.db import queries
        from app.ui.nursing_tab import NursingTab, voice_backend_can_run_nursing

        queries.set_setting("voice_backend", "demo")
        assert voice_backend_can_run_nursing(dev_mode=False) is False
        assert voice_backend_can_run_nursing(dev_mode=True) is True
        queries.set_setting("voice_backend", "gemini")
        assert voice_backend_can_run_nursing(dev_mode=False) is True

        queries.set_setting("voice_backend", "demo")
        notebook = ttk.Notebook(tk_root)
        tab = NursingTab(notebook, dev_mode=False)
        card = tab._cards[0]
        win = tab.open_brief(card)
        tk_root.update_idletasks()
        try:
            assert str(win.brief_start_button.cget("state")) == "disabled"
            assert win.brief_blocked_label is not None
            assert win.brief_blocked_label.cget("text") == nursing_track.DEMO_BLOCKED_REASON
            # Even a forced start does nothing: no session view, no session row.
            tab.start_case(card, nursing_track.load_case(card))
            assert not tab.showing_session()
            assert queries.list_sessions_by_mode("nursing") == []
        finally:
            win.destroy()

    def test_team_communication_brief_is_unchanged(self, tk_root):
        from app.ui.team_communication_brief import show_team_communication_brief

        case = {"team_brief": {"case_type": "patient_case", "title": "Handoff",
                               "must_include": ["Vital signs."]}}
        win = show_team_communication_brief(tk_root, case, on_start=lambda: None)
        tk_root.update_idletasks()
        try:
            labels = _labels(win)
            assert "Team handoff brief" in labels
            assert "Include in your message" in labels
            assert win.title() == "Team Communication Brief"
            assert str(win.brief_start_button.cget("state")) == "normal"
        finally:
            win.destroy()


# ── session ─────────────────────────────────────────────────────────────────

class TestSession:
    def test_station_clock_shows_the_length_without_enforcing_it(self):
        from app.ui.nursing_tab import station_clock_text

        assert station_clock_text(192, 300, "TIME — wrap up") == ("⏱ 03:12 / 05:00", False)
        assert station_clock_text(300, 300, "TIME — wrap up") == (
            "⏱ 05:00 / 05:00 · TIME — wrap up", True)
        assert station_clock_text(75, 0, "TIME — wrap up") == ("⏱ 01:15", False)

    def test_dev_session_runs_in_nursing_mode_and_is_not_time_limited(self, nursing_tab, tk_root):
        from app.analysis import nursing_track
        from app.db import queries

        card = _card(nursing_tab, lambda c: c.station_minutes is not None)
        case = nursing_track.load_case(card)
        assert case["station_minutes"], "fixture card must declare a station length"

        win = nursing_tab.open_brief(card)
        tk_root.update_idletasks()
        win.brief_start_button.invoke()
        tk_root.update()
        try:
            assert nursing_tab._running is True
            assert nursing_tab.showing_session()
            assert nursing_tab._picker_frame.winfo_manager() == ""
            assert nursing_tab._session_title.cget("text") == card.title
            assert str(nursing_tab._back_btn.cget("state")) == "disabled"

            # station_minutes is shown beside the clock, never used as a limit:
            # no "time is up" interruption can ever be scheduled.
            assert nursing_tab._time_limit_secs is None
            station = nursing_track.station_seconds(nursing_tab.current_case)
            assert station == case["station_minutes"] * 60
            clock = str(nursing_tab._timer_label.cget("text"))
            assert clock.endswith(f"/ {case['station_minutes']:02d}:00")
            nursing_tab._start_time -= station + 5   # well past the station length
            nursing_tab._tick_timer()
            assert "TIME — wrap up" in str(nursing_tab._timer_label.cget("text"))
            assert nursing_tab._running is True, "running past the station length must not end the session"
            assert nursing_tab._time_up_notified is False

            row = queries.get_session(nursing_tab._session_id)
            assert row["mode"] == "nursing"
            assert row["analysis_domain"] == "clinical"
            assert row["case_id"] == card.id
            assert row["case_name"] == card.title
            snapshot = json.loads(row["raw_case_json"])
            assert snapshot["session_mode"] == "nursing"
            assert json.loads(row["raw_eval_json"])["name"] == nursing_track.load_eval_template(case)["name"]
            # The live prompt carries the nursing role-play rules.
            assert "NURSING ROLE-PLAY RULES" in nursing_tab._active_prompt_snapshot

            # Speaker labels: nurse and "the other person", for every family.
            assert nursing_tab._transcript_role_label("user") == "NURSE (YOU)"
            assert nursing_tab._transcript_role_label("patient") == "THE OTHER PERSON"
            assert "FINISH & SCORE" in str(nursing_tab._stop_btn.cget("text"))

            # The brief can be reopened mid-session, as a non-modal reference.
            reference = nursing_tab._reopen_brief()
            tk_root.update_idletasks()
            assert reference.brief_start_button is None
            reference.destroy()

            # Leaving for the picker is refused while the conversation is live.
            nursing_tab.show_picker()
            assert nursing_tab.showing_session()
        finally:
            nursing_tab._on_stop(discard=True)
            _pump(tk_root, 1.5, until=lambda: str(nursing_tab._start_btn.cget("state")) == "normal")
        assert str(nursing_tab._back_btn.cget("state")) == "normal"
        nursing_tab.show_picker()
        assert not nursing_tab.showing_session()
        assert nursing_tab._picker_frame.winfo_manager() == "pack"

    def test_start_and_finish_are_counted_per_task_family(self, nursing_tab, tk_root, monkeypatch):
        """Android's `nursing_started` / `nursing_completed` funnel: task family
        only, never scenario content."""
        from app import telemetry
        from app.analysis import nursing_track

        events = []
        monkeypatch.setattr(telemetry, "track", lambda event, **props: events.append((event, props)))
        card = nursing_tab._cards[0]
        nursing_tab.start_case(card, nursing_track.load_case(card))
        tk_root.update()
        try:
            assert ("nursing_started", {"surface": "practice", "task": card.task_family}) in events
            nursing_tab._deliver_feedback({}, None, None, finishing_generation=-1)
            assert ("nursing_completed", {"task": card.task_family, "mode": "nursing"}) in events
        finally:
            nursing_tab._on_stop(discard=True)
            _pump(tk_root, 1.5, until=lambda: str(nursing_tab._start_btn.cget("state")) == "normal")

    def test_turn_badge_says_partner_not_patient(self):
        from app.analysis import turn_state

        assert turn_state.badge_for(turn_state.PATIENT_SPEAKING, "nursing").text_default == "Partner speaking"
        assert turn_state.badge_for(turn_state.PATIENT_SPEAKING, "encounter").text_default == "Patient speaking"


# ── registration behind the feature flag ────────────────────────────────────

def _build_main_window(root, monkeypatch):
    from app.ui.main_window import MainWindow

    win = MainWindow.__new__(MainWindow)
    win.dev_mode = True
    win.root = root
    win._experience_prompt_dismissed = True
    win._build_notebook()
    return win


class TestRegistration:
    def test_tab_is_last_practice_mode_with_a_beta_marker_when_enabled(self, tk_root, monkeypatch):
        win = _build_main_window(tk_root, monkeypatch)
        assert win.nursing_tab is not None
        assert win.nursing_tab.mode == "nursing"
        assert win.nursing_tab in win._all_session_tabs

        frames = [frame for frame, _label, _core in win._tab_specs]
        index = frames.index(win.nursing_tab.frame)
        # Last practice mode: Session History comes straight after it (anything
        # further down belongs to another practice experience's own tab set).
        assert frames[index + 1] is win.history_tab.frame
        assert frames[index - 1] is win.follow_up_tab.frame
        label, core = win._tab_specs[index][1], win._tab_specs[index][2]
        assert label == "Nursing · Beta"
        assert core is False

        practice = next(frames for title, frames in win._nav_sections if title == "PRACTICE")
        assert practice[-1] is win.nursing_tab.frame
        assert str(win.nursing_tab.frame) in win._nav_icons

        win._advanced_unlocked = True
        win._render_tabs()
        assert str(win.nursing_tab.frame) in win.notebook.tabs()
        assert str(win.nursing_tab.frame) in win._nav_items

    def test_tab_follows_the_shared_experience_filter(self, tk_root, monkeypatch):
        """Registered through `_tab_specs`, so whatever decides which tabs a
        practice experience shows also decides for Nursing — the Korean CPX
        track shows only its own tabs."""
        win = _build_main_window(tk_root, monkeypatch)
        if not hasattr(win, "_tab_visible"):
            pytest.skip("this build has no experience-based tab filter")
        win._advanced_unlocked = True
        win._korean_cpx = False
        win._render_tabs()
        assert str(win.nursing_tab.frame) in win.notebook.tabs()
        win._korean_cpx = True
        win._render_tabs()
        assert str(win.nursing_tab.frame) not in win.notebook.tabs()
        assert str(win.nursing_tab.frame) not in win._nav_items

    def test_tab_and_history_chip_are_absent_when_the_flag_is_off(self, tk_root, monkeypatch):
        import config

        monkeypatch.setattr(config, "NURSING_TRACK_ENABLED", False)
        win = _build_main_window(tk_root, monkeypatch)
        assert win.nursing_tab is None
        assert all("Nursing" not in label for _frame, label, _core in win._tab_specs)
        win._advanced_unlocked = True
        win._render_tabs()
        assert all("Nursing" not in str(text.cget("text"))
                   for _item, text, _indicator in win._nav_items.values())
        assert "nursing" not in win.history_tab._mode_label_to_key.values()


class TestHistoryFilter:
    def test_nursing_chip_sits_after_team_communication_and_filters(self, tk_root):
        from app.analysis import nursing_track
        from app.db import queries
        from app.ui.history_tab import HistoryTab

        card = nursing_track.load_cards()[0]
        case = nursing_track.load_case(card)
        nursing_id = _store_attempt(case, nursing_track.load_eval_template(case))
        other_id = queries.create_session(
            mode="encounter", case_name="Encounter", case_id="enc", eval_template=None,
            voice_backend="mock", raw_case_json={"id": "enc"}, raw_eval_json=None)
        queries.finalize_session(other_id, 10, {"overall_scores": {"grammar": 70}})

        tab = HistoryTab(ttk.Notebook(tk_root))
        keys = list(tab._mode_label_to_key.values())
        assert keys[keys.index("team_communication") + 1] == "nursing"
        label = next(l for l, k in tab._mode_label_to_key.items() if k == "nursing")
        assert label == "Nursing"

        tab._mode_var.set(label)
        tab._apply_filter()
        assert [s["id"] for s in tab._displayed_sessions] == [nursing_id]

    def test_chip_is_hidden_when_the_track_is_off(self, tk_root, monkeypatch):
        import config
        from app.ui.history_tab import HistoryTab

        monkeypatch.setattr(config, "NURSING_TRACK_ENABLED", False)
        tab = HistoryTab(ttk.Notebook(tk_root))
        assert "nursing" not in tab._mode_label_to_key.values()
        assert "Nursing" not in tab._mode_label_to_key


class TestLocale:
    def test_korean_labels_render(self, tk_root):
        from app.i18n import reset_for_tests
        from app.ui.nursing_tab import NursingTab, tab_label

        reset_for_tests("ko")
        try:
            assert tab_label() == "간호 트랙 · 베타"
            tab = NursingTab(ttk.Notebook(tk_root), dev_mode=True)
            assert "간호 과제를 하나 선택하세요" in _labels(tab._picker_frame)
            assert tab._goal_chips.chip_labels()[0] == "모든 목표"
            assert tab._transcript_role_label("user") == "간호사 (나)"
        finally:
            reset_for_tests("en")

    def test_every_piece_of_track_copy_has_a_catalog_entry(self):
        import os

        from app.analysis import nursing_scorecard, nursing_track
        from app.ui import nursing_i18n, nursing_scorecard_card

        locales = os.path.join(os.path.dirname(nursing_i18n.__file__), "..", "i18n", "locales")
        with open(os.path.join(locales, "_template.json"), encoding="utf-8") as handle:
            template = json.load(handle)
        with open(os.path.join(locales, "ko.json"), encoding="utf-8") as handle:
            korean = json.load(handle)

        copy = [
            nursing_track.PICKER_TITLE, nursing_track.PICKER_SUBTITLE, nursing_track.HELP_TITLE,
            nursing_track.HELP_TEXT, nursing_track.ALL_GOALS_LABEL, nursing_track.ALL_TASKS_LABEL,
            nursing_track.SCENARIOS_DONE_TEMPLATE, nursing_track.RECENT_OET_TEMPLATE,
            nursing_track.DEMO_BLOCKED_REASON, nursing_track.BETA_LABEL,
            nursing_track.OET_BRIEF_SUBTITLE_TEMPLATE, nursing_track.DEFAULT_BRIEF_SUBTITLE,
            nursing_scorecard_card.OET_DISCLAIMER, nursing_scorecard_card.CHECKS_CAPTION,
            *nursing_track.SESSION_LABELS[:3], *nursing_track.TASK_FAMILIES,
            *(nursing_track.pathway_label(p) for p in nursing_track.PATHWAYS),
            *(label for _key, label in nursing_track.OET_LINGUISTIC + nursing_track.OET_CLINICAL),
            *(heading for heading, _pairs in nursing_scorecard.SCORE_GROUPS[1:]),
        ]
        keys = [nursing_i18n.key_for(text) for text in copy]
        assert len(set(keys)) == len(keys), "two pieces of copy collapsed onto one key"
        for text, key in zip(copy, keys):
            assert template.get(key) == text, f"_template.json lacks {key!r}"
            assert korean.get(key), f"ko.json lacks {key!r}"
