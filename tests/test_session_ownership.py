"""UI-26 completion gate (docs/parity/specs/UI-26.md §3 세션 완료 소유권) — the
generation-counter race guard that stops a late-arriving analysis result from
one session from popping its feedback window over a *newer* session's live
screen.

This item is the app shell/state backbone, not a screen: per the spec's own
scope table, everything except this ownership guard is already owned by other
UI items. These tests cover the guard itself (pure functions) and its wiring
into SessionBase's analysis-delivery path."""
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
    yield root
    root.destroy()


@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "session_ownership_test.db"))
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


# ── pure functions (SessionCompletionOwnership port) ────────────────────────

class TestStillOwnsUi:
    def test_same_generation_still_owns_ui(self):
        from app.analysis.session_completion_ownership import still_owns_ui
        assert still_owns_ui(3, 3) is True

    def test_newer_generation_no_longer_owns_ui(self):
        from app.analysis.session_completion_ownership import still_owns_ui
        assert still_owns_ui(3, 4) is False

    def test_generation_can_never_go_backward_in_practice_but_function_is_pure_equality(self):
        from app.analysis.session_completion_ownership import still_owns_ui
        assert still_owns_ui(5, 2) is False


class TestShouldPresentFeedback:
    def test_evaluation_and_no_active_session_presents(self):
        from app.analysis.session_completion_ownership import should_present_feedback
        assert should_present_feedback(has_evaluation=True, has_active_session=False) is True

    def test_no_evaluation_never_presents(self):
        from app.analysis.session_completion_ownership import should_present_feedback
        assert should_present_feedback(has_evaluation=False, has_active_session=False) is False

    def test_active_session_blocks_presentation(self):
        from app.analysis.session_completion_ownership import should_present_feedback
        assert should_present_feedback(has_evaluation=True, has_active_session=True) is False


# ── SessionBase wiring: generation bump + delivery gating ──────────────────

class TestSessionGenerationBump:
    def test_starts_at_zero(self, tab):
        assert tab._session_generation == 0

    def test_set_session_running_true_bumps_generation(self, tab):
        tab._set_session_running(True)
        assert tab._session_generation == 1
        tab._set_session_running(True)
        assert tab._session_generation == 2

    def test_set_session_running_false_does_not_bump(self, tab):
        tab._set_session_running(True)
        gen = tab._session_generation
        tab._set_session_running(False)
        assert tab._session_generation == gen


class TestDeliveryGating:
    """Directly exercises the delivery methods _do_analysis's worker calls,
    with mocked _open_feedback/_open_fluency_summary so no real window is
    needed — the point under test is whether they get called at all."""

    def test_matching_generation_and_no_active_session_delivers_feedback(self, tab, monkeypatch):
        calls = []
        monkeypatch.setattr(tab, "_open_feedback", lambda *a: calls.append(a))
        tab._set_session_running(True)
        finishing_gen = tab._session_generation
        tab._set_session_running(False)  # session A ended before analysis returns

        tab._deliver_feedback({"ok": True}, None, 1, finishing_gen)
        assert len(calls) == 1

    def test_newer_session_started_discards_stale_feedback(self, tab, monkeypatch):
        """The exact race this guard exists for: session A's analysis is
        still in flight when the learner starts session B."""
        calls = []
        monkeypatch.setattr(tab, "_open_feedback", lambda *a: calls.append(a))
        tab._set_session_running(True)          # session A starts
        finishing_gen = tab._session_generation  # A's analysis captures this
        tab._set_session_running(False)          # A ends, "Start" re-enabled
        tab._set_session_running(True)           # learner starts session B

        tab._deliver_feedback({"ok": True}, None, 1, finishing_gen)
        assert calls == []  # A's late result must never reach the screen

    def test_still_active_session_defers_even_at_matching_generation(self, tab, monkeypatch):
        """shouldPresentFeedback's second gate: even same-generation, a
        result must not interrupt a session that is still actively running."""
        calls = []
        monkeypatch.setattr(tab, "_open_feedback", lambda *a: calls.append(a))
        tab._set_session_running(True)
        finishing_gen = tab._session_generation
        # _running is still True here — nothing has ended it.

        tab._deliver_feedback({"ok": True}, None, 1, finishing_gen)
        assert calls == []

    def test_skip_requested_short_circuits_before_ownership_check(self, tab, monkeypatch):
        calls = []
        monkeypatch.setattr(tab, "_open_feedback", lambda *a: calls.append(a))
        tab._set_session_running(True)
        finishing_gen = tab._session_generation
        tab._set_session_running(False)
        tab._analysis_skip_requested = True

        tab._deliver_feedback({"ok": True}, None, 1, finishing_gen)
        assert calls == []

    def test_fluency_summary_path_honors_the_same_guard(self, tab, monkeypatch):
        calls = []
        monkeypatch.setattr(tab, "_open_fluency_summary", lambda *a: calls.append(a))
        tab._set_session_running(True)
        finishing_gen = tab._session_generation
        tab._set_session_running(False)
        tab._set_session_running(True)  # a newer session started

        tab._deliver_fluency_summary({}, 1, finishing_gen)
        assert calls == []

    def test_no_race_normal_flow_still_delivers(self, tab, monkeypatch):
        """Regression guard: the common case (no race at all) must keep
        working exactly as before this guard was added."""
        calls = []
        monkeypatch.setattr(tab, "_open_fluency_summary", lambda *a: calls.append(a))
        tab._set_session_running(True)
        finishing_gen = tab._session_generation
        tab._set_session_running(False)

        tab._deliver_fluency_summary({"words": 12}, 1, finishing_gen)
        assert len(calls) == 1
