"""Ledger UI-30 — the tkinter side of Survival "Advanced Beta" scene transitions.

`app/voice/scene_transition.py` (LOG-13) and the Gemini Live wiring
(`tests/test_gemini_scene_transition.py`) are tested elsewhere; this file is
the UI's own contract: the proposal chip / relay fact card / return bar stack
above the transcript, the `[SCENE CHANGE]` narrator line, and that accept /
decline / timeout / the solo-errand two-tap relay flow / a character switch
all leave `session_base.SessionBase`'s state exactly where the spec card
(`docs/parity/specs/UI-30.md`) says they should.

The voice client itself is never exercised here — `_voice_client` stays
`None` throughout, which routes every `_respond_scene_transition` /
`_send_scene_stage_direction` / `_begin_character_switch` call through its
early-return guard. That is deliberate: those calls are unit-tested against a
real `GeminiLiveClient` in `test_gemini_scene_transition.py`, and
`MockVoiceClient` never emits a `scene_transition_proposal` event in the
first place (ledger LOG-37 is the separate, not-yet-started item for scripted
mock support) — so this file only needs to prove the UI reacts correctly to
an event, not that any particular backend produced it.
"""
from __future__ import annotations

import tkinter as tk

import pytest


@pytest.fixture
def survival_tab(tmp_path, monkeypatch):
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

    from tkinter import ttk
    from app.ui.survival_tab import SurvivalTab

    nb = ttk.Notebook(root)
    tab = SurvivalTab(nb, dev_mode=True)
    tab._surprise_var.set(True)
    tab._on_start()
    root.update()

    yield tab, root
    root.destroy()


def _shown(frame: tk.Frame) -> bool:
    """Pack state, not `winfo_ismapped()` — the fixture's Tk root stays
    withdrawn for a headless test, so nothing in the tree is ever truly
    "mapped" in the windowing sense even after a correct pack() call."""
    return frame.winfo_manager() == "pack"


def _transcript_text(tab) -> str:
    return tab._transcript_text.get("1.0", tk.END)


def _propose(tab, **overrides) -> None:
    event = {
        "type": "scene_transition_proposal",
        "id": "p1",
        "transition_type": "move",
        "title": "Walk to the counter?",
        "description": "You both walk over.",
        "new_character_role": "",
        "place": "",
        "timeout_ms": 5000,
    }
    event.update(overrides)
    tab._handle_event(event)


# ── the chip ───────────────────────────────────────────────────────────────

def test_a_proposal_shows_the_chip_with_the_right_icon_and_text(survival_tab):
    tab, root = survival_tab
    _propose(tab, title="Walk over?", description="Together.", transition_type="move")
    assert tab._scene_transition is not None
    assert _shown(tab._scene_chip_frame)
    assert "📍" in tab._scene_chip_title_var.get()
    assert "Walk over?" in tab._scene_chip_title_var.get()
    assert tab._scene_chip_desc_var.get() == "Together."


def test_ordinary_sessions_never_show_the_chip(survival_tab):
    """No event, no chip — the tkinter equivalent of a null Compose value not
    composing anything at all."""
    tab, root = survival_tab
    assert tab._scene_transition is None
    assert not _shown(tab._scene_chip_frame)


def test_accept_hides_the_chip_and_writes_a_centered_narrator_line(survival_tab):
    tab, root = survival_tab
    _propose(tab, id="p1", transition_type="move", title="Walk over?", description="You both walk over.")
    tab._decide_scene_transition(True)
    assert tab._scene_transition is None
    assert not _shown(tab._scene_chip_frame)
    text = _transcript_text(tab)
    assert "[SCENE CHANGE]" in text
    assert "Moved" in text
    # Rendered through the dedicated "narrator" tag, not a speech-bubble role.
    assert tab._transcript[-1]["role"] == "narrator"


def test_decline_hides_the_chip_without_any_narrator_line(survival_tab):
    tab, root = survival_tab
    _propose(tab, id="p1")
    tab._decide_scene_transition(False)
    assert tab._scene_transition is None
    assert "[SCENE CHANGE]" not in _transcript_text(tab)


def test_timeout_auto_declines_without_a_narrator_line(survival_tab):
    tab, root = survival_tab
    _propose(tab, id="p1", timeout_ms=1)
    tab._on_scene_transition_timeout()
    assert tab._scene_transition is None
    assert "[SCENE CHANGE]" not in _transcript_text(tab)


def test_the_progress_bar_reflects_the_events_own_timeout_never_a_constant(survival_tab):
    """The blocking-tool 8s vs. non-blocking 30s distinction (LOG-29g /
    Android's regression) has to come from the event, not a hardcoded value."""
    tab, root = survival_tab
    _propose(tab, id="p1", timeout_ms=8000)
    assert tab._scene_transition_total_ms == 8000
    tab._decide_scene_transition(False)
    _propose(tab, id="p2", timeout_ms=30000)
    assert tab._scene_transition_total_ms == 30000


# ── the relay fact card (solo errand) ─────────────────────────────────────

def test_solo_errand_accept_opens_the_relay_card_not_the_chip(survival_tab):
    tab, root = survival_tab
    _propose(tab, id="p1", transition_type="solo_errand", title="Check the schedule?",
             description="You go alone.", place="the front desk")
    tab._decide_scene_transition(True)
    assert tab._relay_fact_card is not None
    assert _shown(tab._relay_card_frame)
    assert not _shown(tab._scene_chip_frame)
    assert tab._relay_fact_card["awaiting_return"] is True
    assert tab._relay_fact_card["facts"]


def test_relay_facts_are_persisted_for_post_session_scoring(survival_tab):
    """prompt_builder's RELAY_TASK_SCORING_NOTE reads case_data["relay_facts"]
    from the frozen session snapshot, not the live picker state."""
    tab, root = survival_tab
    _propose(tab, id="p1", transition_type="solo_errand", place="the front desk")
    tab._decide_scene_transition(True)
    entries = tab._active_case_snapshot.get("relay_facts")
    assert entries and entries[0]["facts"]


def test_relay_card_two_tap_flow_report_then_done(survival_tab):
    tab, root = survival_tab
    _propose(tab, id="p1", transition_type="solo_errand", place="the front desk")
    tab._decide_scene_transition(True)
    assert tab._pending_relay_proposal is not None

    tab._on_relay_card_report()  # "I'm back — tell them"
    assert tab._pending_relay_proposal is None
    assert tab._relay_fact_card["awaiting_return"] is False
    assert _shown(tab._relay_card_frame), "the card converts to a reference list, it does not close"

    tab._on_relay_card_done()  # "Done reporting"
    assert tab._relay_fact_card is None
    assert not _shown(tab._relay_card_frame)


def test_relay_card_done_is_defensive_if_report_was_never_tapped(survival_tab):
    """A race with the fallback timer (Android's RELAY_READING_TIMEOUT_MILLIS)
    must not strand the scene — Done alone still releases the deferred
    stage direction."""
    tab, root = survival_tab
    _propose(tab, id="p1", transition_type="solo_errand", place="the front desk")
    tab._decide_scene_transition(True)
    assert tab._pending_relay_proposal is not None

    tab._on_relay_card_done()
    assert tab._pending_relay_proposal is None
    assert tab._relay_fact_card is None


def test_solo_errand_with_no_facts_available_declines_gracefully(survival_tab, monkeypatch):
    """Not a refusal — the app failing to deliver a relay task must not read
    to the model as the learner having turned the idea down."""
    tab, root = survival_tab
    import app.ui.session_base as session_base_module

    class _EmptyCatalog:
        def errand_facts(self, category, place, count=3):
            return []

    monkeypatch.setattr(
        "app.analysis.scene_transition_catalog.load", lambda: _EmptyCatalog())
    _propose(tab, id="p1", transition_type="solo_errand", place="nowhere useful")
    tab._decide_scene_transition(True)
    assert tab._relay_fact_card is None
    assert "[SCENE CHANGE]" not in _transcript_text(tab)


# ── the return bar (character switch) ─────────────────────────────────────

def test_new_character_accept_shows_the_return_bar_with_the_new_role(survival_tab):
    tab, root = survival_tab
    _propose(tab, id="p1", transition_type="new_character", title="Talk to someone else?",
             description="A colleague steps in.", new_character_role="a colleague")
    tab._decide_scene_transition(True)
    assert tab._scene_character_role == "a colleague"
    assert _shown(tab._return_bar_frame)
    assert "a colleague" in tab._return_bar_var.get()
    assert "[SCENE CHANGE]" in _transcript_text(tab)


def test_go_back_clears_the_return_bar(survival_tab):
    tab, root = survival_tab
    _propose(tab, id="p1", transition_type="new_character", new_character_role="a colleague")
    tab._decide_scene_transition(True)
    tab._on_return_to_previous_character()
    assert tab._scene_character_role is None
    assert not _shown(tab._return_bar_frame)


def test_go_back_is_a_no_op_with_no_active_switch(survival_tab):
    tab, root = survival_tab
    tab._on_return_to_previous_character()  # nothing to go back to
    assert tab._scene_character_role is None
    assert not _shown(tab._return_bar_frame)


def test_chip_and_return_bar_can_be_up_at_once(survival_tab):
    """A stand-in may themselves propose a further transition while the
    return bar is still the learner's guaranteed way home."""
    tab, root = survival_tab
    _propose(tab, id="p1", transition_type="new_character", new_character_role="a colleague")
    tab._decide_scene_transition(True)
    _propose(tab, id="p2", transition_type="time_skip", title="Later?")
    assert _shown(tab._return_bar_frame)
    assert _shown(tab._scene_chip_frame)


# ── ear-only exclusion ─────────────────────────────────────────────────────

def test_narrator_lines_are_never_ear_hidden(survival_tab):
    tab, root = survival_tab
    tab._ear_only_var.set(True)
    from app.voice.scene_transition import NARRATOR_ROLE
    assert tab._should_display_transcript_turn(NARRATOR_ROLE, "[SCENE CHANGE] test", 3) is True


# ── session end resets everything ─────────────────────────────────────────

def test_session_end_resets_chip_card_and_character_role(survival_tab):
    tab, root = survival_tab
    _propose(tab, id="p1", transition_type="solo_errand", place="the front desk")
    tab._decide_scene_transition(True)
    _propose(tab, id="p2", transition_type="new_character", new_character_role="a colleague")
    tab._decide_scene_transition(True)

    tab._reset_scene_transition_state()

    assert tab._scene_transition is None
    assert tab._relay_fact_card is None
    assert tab._pending_relay_proposal is None
    assert tab._scene_character_role is None
    assert not _shown(tab._scene_chip_frame)
    assert not _shown(tab._relay_card_frame)
    assert not _shown(tab._return_bar_frame)


def test_narrator_history_survives_the_reset(survival_tab):
    """Unlike the three live StateFlows, the [SCENE CHANGE] line is already a
    saved transcript entry — reopening the session from History must still
    show it."""
    tab, root = survival_tab
    _propose(tab, id="p1", transition_type="move")
    tab._decide_scene_transition(True)
    tab._reset_scene_transition_state()
    assert "[SCENE CHANGE]" in _transcript_text(tab)
