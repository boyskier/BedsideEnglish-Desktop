"""UI-18 completion gate: turn-state badge, user mute, the Opening Scaffold
card, and the Live Checklist Card, wired into a real EncounterTab session
(dev_mode, no real audio/API calls)."""
import json
import tkinter as tk

import pytest
from tkinter import ttk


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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "practice_screen_test.db"))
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


# ── Turn-state badge + mute ─────────────────────────────────────────────────

class TestTurnBadge:
    def test_badge_shows_connecting_before_session_starts(self, tab):
        assert "Connecting" in tab._turn_badge_label.cget("text")

    def test_badge_shows_your_turn_once_started(self, tab):
        tab._on_start()
        tab.frame.update()
        assert "Your turn" in tab._turn_badge_label.cget("text")
        tab._on_stop()

    def test_mute_toggle_flips_badge_and_button_label(self, tab):
        tab._on_start()
        tab.frame.update()
        tab._toggle_user_mute()
        tab.frame.update()
        assert "Muted" in tab._turn_badge_label.cget("text")
        assert "Unmute" in tab._mute_btn.cget("text")
        tab._toggle_user_mute()
        tab.frame.update()
        assert "Your turn" in tab._turn_badge_label.cget("text")
        tab._on_stop()

    def test_mute_button_disabled_before_session_starts(self, tab):
        assert str(tab._mute_btn.cget("state")) == "disabled"


# ── Opening Scaffold card ────────────────────────────────────────────────────

class TestOpeningScaffold:
    def test_typed_demo_falls_back_to_standalone_dialog_not_the_card(self, tab):
        """dev_mode has no live mic, so the framing goes to the one-time
        standalone dialog (Android: a typed/demo first encounter), not the
        card — matches the spec's mutual-exclusion requirement."""
        tab._on_start()
        tab.frame.update()
        assert tab._opening_scaffold_card is None
        tab._on_stop()

    def test_live_path_shows_card_with_patient_greeting(self, tab):
        tab.dev_mode = False
        tab._typed_demo = False
        tab._transcript = []
        tab._maybe_show_opening_scaffold()
        tab.frame.update()
        assert tab._opening_scaffold_card is not None
        assert bool(tab._opening_scaffold_card.winfo_manager())

    def test_card_is_seen_once_lifetime_not_per_session(self, tab):
        tab.dev_mode = False
        tab._typed_demo = False
        tab._transcript = []
        tab._maybe_show_opening_scaffold()
        tab.frame.update()
        tab._dismiss_opening_scaffold()

        from app.ui.first_run_tutorial import should_show_opening_scaffold
        assert should_show_opening_scaffold() is False

        tab._transcript = []
        tab._maybe_show_opening_scaffold()
        tab.frame.update()
        assert tab._opening_scaffold_card is None

    def test_dismissing_the_card_also_marks_english_first_intro_seen(self, tab):
        """§핵심 판단: the card carries the framing, so it must fold into the
        standalone dialog's own "seen" flag too."""
        tab.dev_mode = False
        tab._typed_demo = False
        tab._transcript = []
        tab._maybe_show_opening_scaffold()
        tab._dismiss_opening_scaffold()

        from app.ui.first_run_tutorial import should_show_english_first_intro
        assert should_show_english_first_intro() is False

    def test_first_real_turn_auto_dismisses_the_card(self, tab):
        tab.dev_mode = False
        tab._typed_demo = False
        tab._transcript = []
        tab._maybe_show_opening_scaffold()
        assert tab._opening_scaffold_card is not None

        tab._handle_event({"type": "transcript", "role": "user",
                           "text": "Hello", "turn_index": 0})
        tab.frame.update()
        assert tab._opening_scaffold_card is None


# ── Live Checklist Card ──────────────────────────────────────────────────────

class TestLiveChecklist:
    def test_checklist_builds_when_case_has_learning_objectives(self, tab):
        assert (tab.current_case or {}).get("learning_objectives")
        tab._on_start()
        tab.frame.update()
        assert len(tab._objective_rules) > 0
        assert tab._checklist_card is not None
        tab._on_stop()

    def test_checklist_has_one_row_per_objective(self, tab):
        tab._on_start()
        tab.frame.update()
        objectives = (tab.current_case or {}).get("learning_objectives") or []
        assert len(tab._checklist_card._rows) == len(objectives)
        tab._on_stop()

    def test_checklist_destroyed_on_session_stop(self, tab):
        tab._on_start()
        tab.frame.update()
        tab._on_stop()
        tab.frame.update()
        assert tab._checklist_card is None
        assert tab._objective_rules == []

    def test_checklist_absent_when_case_has_no_objectives(self, tab):
        tab.current_case = dict(tab.current_case or {})
        tab.current_case["learning_objectives"] = []
        tab._on_start()
        tab.frame.update()
        assert tab._checklist_card is None
        tab._on_stop()

    def test_row_tap_on_multi_domain_objective_is_a_safe_no_op(self, tab):
        """Only single-domain objectives can propagate a manual tap into the
        tracker (ObjectiveRule.propagates_manual_tick) — see UI-18 spec's
        checklist correction note. Tapping any other row must not raise."""
        tab._on_start()
        tab.frame.update()
        objective = tab._objective_rules[0].objective
        tab._on_checklist_row_tap(objective)  # must not raise
        tab._on_stop()

    def test_pack_order_scaffold_above_checklist_above_transcript(self, tab):
        # Real _on_start() would try a live connection once dev_mode/typed_demo
        # are flipped off — call the two post-start hooks directly instead,
        # exactly as SessionBase._on_start itself calls them in sequence.
        tab.dev_mode = False
        tab._typed_demo = False
        tab._transcript = []
        tab._maybe_show_opening_scaffold()
        tab._after_opening_scaffold_resolved()
        tab.frame.update()
        names = [str(w) for w in tab._transcript_container.pack_slaves()]
        scaffold_idx = next(i for i, n in enumerate(names) if "openingscaffoldcard" in n)
        checklist_idx = next(i for i, n in enumerate(names) if "livechecklistcard" in n)
        text_idx = next(i for i, n in enumerate(names) if n.endswith("!text"))
        assert scaffold_idx < checklist_idx < text_idx
