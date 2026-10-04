"""Focused regressions for the low-friction first Typed Demo session."""

import tkinter as tk

import pytest

from app.ui import coach
from app.ui import encounter_tab as encounter_module
from app.ui import session_base as session_module
from app.ui.encounter_tab import EncounterTab, _case_display_label
from app.ui.session_base import SessionBase


class _PackedWidget:
    def __init__(self, manager="pack"):
        self.manager = manager
        self.last_pack = None

    def pack_forget(self):
        self.manager = ""

    def winfo_manager(self):
        return self.manager

    def pack(self, **kwargs):
        self.manager = "pack"
        self.last_pack = kwargs


class _BoolVar:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class _PhraseText:
    def __init__(self):
        self.inserted = []

    def config(self, **_kwargs):
        pass

    def delete(self, *_args):
        self.inserted.clear()

    def insert(self, _where, text, tag=None):
        self.inserted.append((text, tag))

    def index(self, _where):
        return "1.0"

    def see(self, _where):
        pass

    # UI-13's per-turn "Report" affordance tags the AI's turns — a no-op
    # stand-in is enough since this fake never asserts on tag state.
    def tag_add(self, *_args, **_kwargs):
        pass

    def tag_bind(self, *_args, **_kwargs):
        pass

    def tag_config(self, *_args, **_kwargs):
        pass

    def tag_raise(self, *_args, **_kwargs):
        pass


class _PhraseFrame:
    def __str__(self):
        return ".phrase"


class _Paned:
    def __init__(self):
        self.items = [".phrase"]
        self.weights = {}

    def panes(self):
        return tuple(self.items)

    def add(self, frame, **_kwargs):
        value = str(frame)
        if value not in self.items:
            self.items.append(value)

    def forget(self, frame):
        value = str(frame)
        if value in self.items:
            self.items.remove(value)

    def insert(self, index, frame, **_kwargs):
        value = str(frame)
        if value in self.items:
            self.items.remove(value)
        self.items.insert(index, value)

    def pane(self, frame, **kwargs):
        self.weights[str(frame)] = kwargs.get("weight")


def test_typed_demo_tip_describes_typing_not_microphone(monkeypatch):
    marked = []
    monkeypatch.setattr(coach, "seen", lambda _key: False)
    monkeypatch.setattr(coach, "mark_seen", lambda key: marked.append(key))
    monkeypatch.setattr(coach, "t", lambda _key, default, **_kwargs: default)

    tip = coach.first_session_tip(typed_demo=True)

    assert "type your reply" in tip.lower()
    assert "listening" not in tip.lower()
    assert "speak naturally" not in tip.lower()
    assert marked == [coach.KEY_SESSION_TIP]


def test_live_first_session_tip_keeps_voice_instruction(monkeypatch):
    monkeypatch.setattr(coach, "seen", lambda _key: False)
    monkeypatch.setattr(coach, "mark_seen", lambda _key: None)
    monkeypatch.setattr(coach, "t", lambda _key, default, **_kwargs: default)

    tip = coach.first_session_tip(typed_demo=False)

    assert "listening" in tip.lower()
    assert "speak naturally" in tip.lower()


def test_demo_patient_picker_is_skipped_for_warmup():
    session = SessionBase.__new__(SessionBase)
    session.mode = "encounter"
    session.current_case = {
        "id": "warmup_chat",
        "coaching_mode": True,
        "no_score": True,
    }
    assert session._should_show_demo_case_picker() is False

    session.current_case = {"id": "cardio_001"}
    assert session._should_show_demo_case_picker() is True

    session.mode = "survival"
    assert session._should_show_demo_case_picker() is False


def test_typed_demo_toolbar_hides_voice_only_controls(monkeypatch):
    session = SessionBase.__new__(SessionBase)
    session.dev_mode = False
    session._start_btn = _PackedWidget()
    session._stop_btn = _PackedWidget()
    session._turn_end_btn = _PackedWidget()
    session._speed_frame = _PackedWidget()

    session._set_typed_demo_controls(True)
    assert session._start_btn.winfo_manager() == ""
    assert session._turn_end_btn.winfo_manager() == ""
    assert session._speed_frame.winfo_manager() == ""

    monkeypatch.setattr(session_module.queries, "get_setting", lambda *_args: "demo")
    session._set_typed_demo_controls(False)
    assert session._start_btn.winfo_manager() == "pack"
    assert session._turn_end_btn.winfo_manager() == ""
    assert session._speed_frame.winfo_manager() == ""

    monkeypatch.setattr(session_module.queries, "get_setting", lambda *_args: "gemini")
    session._set_typed_demo_controls(False)
    assert session._turn_end_btn.winfo_manager() == "pack"
    assert session._speed_frame.winfo_manager() == "pack"


def test_warmup_phrase_helper_uses_typed_conversation_copy(monkeypatch):
    session = SessionBase.__new__(SessionBase)
    session.dev_mode = False
    session._ph_text = _PhraseText()
    monkeypatch.setattr(session_module, "t", lambda _key, default, **_kwargs: default)
    monkeypatch.setattr(session_module.queries, "get_setting", lambda *_args: "demo")
    monkeypatch.setattr(
        session,
        "_load_phrase_bank",
        lambda: (_ for _ in ()).throw(AssertionError("clinical bank should stay hidden")),
    )

    session._populate_phrase_helper({
        "id": "warmup_chat",
        "no_score": True,
        "suggested_questions": ["What brought you into medicine?"],
    })
    copy = "".join(text for text, _tag in session._ph_text.inserted)

    assert "Conversation starters" in copy
    assert "patient" not in copy.lower()
    assert "Type one to get started" in copy


def test_warmup_phrase_helper_starts_collapsed(monkeypatch):
    session = SessionBase.__new__(SessionBase)
    session.current_case = {
        "id": "warmup_chat",
        "coaching_mode": True,
        "no_score": True,
        "suggested_questions": ["What brought you into medicine?"],
    }
    session._phrase_frame = _PhraseFrame()
    session._left_aids_paned = _Paned()
    session._phrase_visible = _BoolVar(True)
    monkeypatch.setattr(session, "_populate_phrase_helper", lambda _case: None)

    def toggle():
        session._phrase_visible.set(not session._phrase_visible.get())

    monkeypatch.setattr(session, "_toggle_phrase_helper", toggle)
    session.refresh_phrase_helper()

    assert session._phrase_visible.get() is False


def test_warmup_transcript_calls_ai_a_partner(monkeypatch):
    session = SessionBase.__new__(SessionBase)
    session.current_case = {"id": "warmup_chat", "no_score": True}
    session._transcript_text = _PhraseText()
    session._transcript_autoscroll = False
    monkeypatch.setattr(session_module, "t", lambda _key, default, **_kwargs: default)

    session._append_transcript_turn("patient", "Hello", 0)

    copy = "".join(text for text, _tag in session._transcript_text.inserted)
    assert "PARTNER" in copy
    assert "PATIENT" not in copy


def test_encounter_phase_tracker_excludes_coaching_and_no_score(monkeypatch):
    monkeypatch.setattr(encounter_module, "supports_history_coverage", lambda _case: True)
    monkeypatch.setattr(encounter_module, "_has_chart_material", lambda _case: False)
    tab = EncounterTab.__new__(EncounterTab)

    tab.current_case = {"id": "standard"}
    assert tab._phase_tracker_enabled() is True
    tab.current_case = {"id": "coached", "coaching_mode": True}
    assert tab._phase_tracker_enabled() is False


def test_hidden_root_still_removes_warmup_phase_bar(monkeypatch):
    class _Phase(_PackedWidget):
        def winfo_ismapped(self):
            return False

    monkeypatch.setattr(encounter_module, "supports_history_coverage", lambda _case: True)
    monkeypatch.setattr(encounter_module, "_has_chart_material", lambda _case: False)
    tab = EncounterTab.__new__(EncounterTab)
    tab.current_case = {"id": "warmup_chat", "no_score": True}
    tab._phase_frame = _Phase()
    tab._session_paned = object()

    tab._sync_phase_bar_visibility()

    assert tab._phase_frame.winfo_manager() == ""


def test_warmup_removes_clinical_checklist_and_regular_case_restores_it():
    tab = EncounterTab.__new__(EncounterTab)
    tab._checklist_frame = _PhraseFrame()
    tab._left_aids_paned = _Paned()
    tab.current_case = {"id": "warmup_chat", "no_score": True}

    tab._sync_warmup_aids_visibility()
    assert ".phrase" not in tab._left_aids_paned.panes()

    tab.current_case = {"id": "cardio_001"}
    tab._sync_warmup_aids_visibility()
    assert tab._left_aids_paned.panes()[0] == ".phrase"
    tab.current_case = {"id": "warmup", "no_score": True}
    assert tab._phase_tracker_enabled() is False


def test_case_info_reads_plural_learning_objectives():
    text = EncounterTab._learning_objectives_text({
        "learning_objectives": ["Start comfortably", "Keep the conversation moving"],
        "learning_objective": "legacy value",
    })

    assert text == "Start comfortably • Keep the conversation moving"


def test_case_picker_uses_human_label_without_internal_id(monkeypatch):
    monkeypatch.setattr(encounter_module, "t", lambda _key, default, **_kwargs: default)
    label = _case_display_label({
        "id": "warmup_chat",
        "chief_complaint": "casual warm-up conversation",
        "patient_name": "Alex",
    })

    assert label == "Casual warm-up conversation — Alex"
    assert "warmup_chat" not in label


def test_korean_warmup_picker_localizes_ui_metadata(monkeypatch):
    monkeypatch.setattr(
        encounter_module,
        "t",
        lambda key, default, **_kwargs: (
            "가벼운 워밍업 대화" if key == "enc.warmup_case_title" else default
        ),
    )

    label = _case_display_label({
        "id": "warmup_chat",
        "chief_complaint": "casual warm-up conversation",
        "patient_name": "Alex",
    })

    assert label == "가벼운 워밍업 대화 — Alex"


# ── R2-1 regression: the warm-up summary must fire _on_feedback_close on ──────
# every exit path (X-close, <Escape>, and the primary CTA), not only the CTA.
# A user who declines "meet your first patient" must still get History/the
# dashboard refreshed and (on the very first session) the advanced tabs
# unlocked — see ONBOARDING_POST_DEMO_FLOW.md §7.2 R2-1.

@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    db_path = str(tmp_path / "warmup_summary_test.db")
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", db_path)
    from app.db.database import init_db
    init_db()
    yield db_path


@pytest.fixture()
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


def _make_warmup_session(tk_root, select_case_calls, start_calls, close_calls):
    session = SessionBase.__new__(SessionBase)
    session.parent_frame = tk.Frame(tk_root)
    session.dev_mode = False
    session.mode = "encounter"
    session._on_feedback_close = lambda: close_calls.append(True)
    session._on_start = lambda: start_calls.append(True)
    session.select_case = lambda system, case_id: select_case_calls.append((system, case_id))
    return session


def _find_toplevel(widget):
    for child in widget.winfo_children():
        if isinstance(child, tk.Toplevel):
            return child
    raise AssertionError("no Toplevel dialog was created")


def _find_buttons(widget):
    found = []
    if isinstance(widget, tk.Button):
        found.append(widget)
    for child in widget.winfo_children():
        found.extend(_find_buttons(child))
    return found


def test_warmup_summary_x_close_fires_feedback_callback(tmp_db, tk_root):
    close_calls, start_calls, select_calls = [], [], []
    session = _make_warmup_session(tk_root, select_calls, start_calls, close_calls)

    session._open_fluency_summary({"user_word_count": 12}, session_id=None)
    tk_root.update()
    dialog = _find_toplevel(session.parent_frame)

    close_cmd = dialog.protocol("WM_DELETE_WINDOW")
    assert close_cmd, "no WM_DELETE_WINDOW handler registered (R2-1 regression)"
    dialog.tk.call(close_cmd)
    tk_root.update()

    assert close_calls == [True]
    assert start_calls == []
    assert not dialog.winfo_exists()


def test_warmup_summary_escape_fires_feedback_callback(tmp_db, tk_root):
    close_calls, start_calls, select_calls = [], [], []
    session = _make_warmup_session(tk_root, select_calls, start_calls, close_calls)

    session._open_fluency_summary({"user_word_count": 12}, session_id=None)
    tk_root.update()
    dialog = _find_toplevel(session.parent_frame)

    dialog.event_generate("<Escape>")
    tk_root.update()

    assert close_calls == [True]


def test_warmup_summary_cta_fires_feedback_callback_and_starts_first_case(tmp_db, tk_root):
    close_calls, start_calls, select_calls = [], [], []
    session = _make_warmup_session(tk_root, select_calls, start_calls, close_calls)

    session._open_fluency_summary({"user_word_count": 12}, session_id=None)
    tk_root.update()
    dialog = _find_toplevel(session.parent_frame)

    primary = [b for b in _find_buttons(dialog) if "Mr. Johnson" in b.cget("text")]
    assert primary, "primary CTA button not found"
    primary[0].invoke()
    tk_root.update()

    assert close_calls == [True]
    assert select_calls == [("cardio", "cardio_001")]

    # _on_start is scheduled via .after(100, ...), not called synchronously.
    tk_root.after(150, tk_root.quit)
    tk_root.mainloop()
    assert start_calls == [True]
