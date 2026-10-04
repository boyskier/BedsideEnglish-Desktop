"""Regressions for crashes and wrong numbers that only showed up in real use.

Each test pins one bug found by driving the actual app (not the unit seams the
rest of the suite exercises): a segfault, a stuck UI, a double analysis, or a
score read on the wrong scale.
"""
import ast
import pathlib
import threading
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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "regressions.db"))
    from app.db.database import init_db
    init_db()


# ── Crashes ────────────────────────────────────────────────────────────────


class TestHelpSearchWithEmoji:
    def test_search_over_emoji_text_finds_every_match(self, tk_root, tmp_db):
        """Tk 8.6's literal ``nocase`` search segfaulted the whole process as
        soon as the guide held an emoji. The regexp search must survive it and
        still highlight the right span after the emoji."""
        from app.ui.help_window import HelpWikiWindow
        win = HelpWikiWindow(tk_root)
        try:
            win.text_view.config(state=tk.NORMAL)
            win.text_view.delete("1.0", tk.END)
            win.text_view.insert("1.0", "🎯 Hello world\n📌 a HELLO again (hello?)\n")
            win.search_entry.insert(0, "hello?")
            win._run_search()
            assert len(win.search_matches) == 1
            start, end = win.search_matches[0]
            assert win.text_view.get(start, end) == "hello?"

            win.search_entry.delete(0, tk.END)
            win.search_entry.insert(0, "hello")
            win._run_search()
            assert len(win.search_matches) == 3
            for start, end in win.search_matches:
                assert win.text_view.get(start, end).lower() == "hello"
        finally:
            win.win.destroy()


def test_no_deferred_callback_uses_a_deleted_exception_variable():
    """Python deletes ``exc`` when its ``except`` block ends, so a lambda
    queued with ``after(0, lambda: f(exc))`` raises NameError later: the real
    error is lost and the screen stays on "Analyzing…"/"Transcribing…"."""
    root = pathlib.Path(__file__).resolve().parent.parent / "app"
    offenders = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for handler in ast.walk(tree):
            if not (isinstance(handler, ast.ExceptHandler) and handler.name):
                continue
            for node in ast.walk(handler):
                if not isinstance(node, ast.Lambda):
                    continue
                bound = {a.arg for a in node.args.args}
                for name in ast.walk(node.body):
                    if isinstance(name, ast.Name) and name.id == handler.name \
                            and name.id not in bound:
                        offenders.append(f"{path.relative_to(root.parent)}:{node.lineno}")
    assert not offenders, offenders


class TestCallSoon:
    def test_runs_while_the_window_exists(self, tk_root):
        from app.ui.ui_dispatch import call_soon
        seen = []
        call_soon(tk_root, seen.append, "ok")
        tk_root.update()
        assert seen == ["ok"]

    def test_drops_the_result_once_the_window_is_closed(self, tk_root):
        """A key check / TTS result arriving after its window closed used to
        raise "invalid command name" into the error dialog."""
        from app.ui.ui_dispatch import call_soon
        top = tk.Toplevel(tk_root)
        label = tk.Label(top)
        seen = []
        call_soon(label, lambda: (seen.append("ran"), label.config(text="x")))
        top.destroy()
        tk_root.update()
        assert seen == []


def test_attempt_playback_waits_for_the_buffer_to_drain(monkeypatch):
    """``AudioPlayer.buffered_bytes`` is a property; calling it raised
    TypeError, so "▶ My attempt" reported completion (and was stopped)
    immediately."""
    from app.voice import attempt_recorder

    class FakePlayer:
        def __init__(self, _rate):
            self._remaining = 3

        def start(self):
            pass

        def play_complete(self, _pcm):
            pass

        @property
        def buffered_bytes(self):
            self._remaining -= 1
            return max(0, self._remaining) * 100

    monkeypatch.setattr(attempt_recorder, "AudioPlayer", FakePlayer)
    done = threading.Event()
    player = attempt_recorder.play_attempt_pcm(b"\x00\x00" * 10, on_complete=done.set)
    assert player is not None
    assert done.wait(2.0)
    assert player._remaining <= 0


class TestSessionStopIsIdempotent:
    def test_second_stop_does_not_finalize_twice(self, tk_root, tmp_db):
        """A server-side ``session_end`` can stop the session while the End
        sheet is still open; "Finish & analyze" must then be a no-op instead of
        a second finalize + paid analysis."""
        from tkinter import ttk
        from app.ui.encounter_tab import EncounterTab
        nb = ttk.Notebook(tk_root)
        tab = EncounterTab(nb, dev_mode=True)
        nb.add(tab.frame, text="Encounter")
        tk_root.update()

        finishes = []
        tab._finish_session = lambda duration, discard=False: finishes.append(duration)
        tab._running = True
        tab._start_time = None
        tab._on_stop()
        tab._on_stop()
        tk_root.after(700, tk_root.quit)
        tk_root.mainloop()
        assert len(finishes) == 1


class TestStartFailureRollsBack:
    def test_failed_start_restores_a_retryable_screen(self, tk_root, tmp_db, monkeypatch):
        from tkinter import ttk, messagebox
        from app.ui.encounter_tab import EncounterTab
        nb = ttk.Notebook(tk_root)
        tab = EncounterTab(nb, dev_mode=True)
        nb.add(tab.frame, text="Encounter")
        tk_root.update()

        shown = []
        monkeypatch.setattr(messagebox, "showerror", lambda *a, **k: shown.append(a))
        monkeypatch.setattr("app.ui.coach.audio_preflight", lambda *a, **k: True)
        previous_session = 4242
        tab._session_id = previous_session

        def boom():
            raise RuntimeError("prompt builder exploded")
        monkeypatch.setattr(tab, "_build_system_prompt", boom)

        deleted = []
        monkeypatch.setattr("app.db.queries.delete_session", lambda sid: deleted.append(sid))
        tab._on_start()

        assert shown, "the learner must be told the start failed"
        assert tab._running is False
        assert str(tab._start_btn.cget("state")) == tk.NORMAL
        assert str(tab._stop_btn.cget("state")) == tk.DISABLED
        # The rollback must never delete the session that ran before this one.
        assert previous_session not in deleted


# ── Scores on the 0-100 storage scale (LOG-32) ─────────────────────────────


def test_practice_estimate_is_a_real_percentage():
    """0-100 scores were multiplied by 10 again: "Practice estimate: 725.0%"."""
    from app.analysis.scoring_calibration import build_score_reliability
    result = build_score_reliability(
        {"overall_scores": {"grammar": 75, "medical_accuracy": 70}}, [])
    assert result["practice_percent"] == 72.5
    assert result["practice_band"] == "likely pass range"
    legacy = build_score_reliability(
        {"overall_scores": {"grammar": 7.5, "medical_accuracy": 6.5}}, [])
    assert legacy["practice_percent"] == 70.0


def test_post_session_plan_reacts_to_low_0_to_100_scores():
    """``< 7.0`` against a 0-100 score never fired, so a 40/100 fluency never
    got its shadowing drill."""
    from app.analysis.learning_roadmap import build_post_session_practice_plan
    plan = build_post_session_practice_plan(
        {"overall_scores": {"communication_fluency": 40, "clinical_reasoning": 45}})
    titles = [card["title"] for card in plan]
    assert "Shadow one better version" in titles
    assert "Register switching drill" in titles

    strong = build_post_session_practice_plan(
        {"overall_scores": {"communication_fluency": 90, "clinical_reasoning": 92}})
    strong_titles = [card["title"] for card in strong]
    assert "Shadow one better version" not in strong_titles


def test_daily_recommendation_routes_a_weak_0_to_100_metric(tmp_db):
    from app.db.queries import create_session, finalize_session, get_session_recommendation
    sid = create_session(
        mode="encounter", case_name="Chest pain", case_id="cardio_001",
        eval_template=None, voice_backend="mock",
        raw_case_json={"id": "cardio_001", "system": "cardio"}, raw_eval_json=None,
    )
    finalize_session(sid, 300, {"overall_scores": {
        "grammar": 85, "medical_accuracy": 82, "clinical_reasoning": 80,
        "professionalism": 84, "communication_fluency": 45,
    }})
    rec = get_session_recommendation()
    assert rec["priority"] == "weak_metric"
    assert rec["weakest_metric"] == "fluency"
    assert "4.5/10" in rec["reason"]
