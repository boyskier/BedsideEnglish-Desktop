import json
from types import SimpleNamespace

from app.ui.session_base import SessionBase


def test_analysis_uses_deep_session_snapshot_after_picker_mutation():
    session = SessionBase.__new__(SessionBase)
    session.current_case = {
        "id": "scene_at_start",
        "opener": "Want to grab a beer after class?",
        "nested": {"twist": "wrong order"},
    }
    session.current_eval = {"name": "survival", "metrics": {"repair": {}}}
    session._active_snapshot_session_id = None

    session._capture_session_snapshot("EXACT LIVE PROMPT")

    # Simulate changing the picker (and nested data) while/after the session.
    session.current_case["id"] = "different_scene"
    session.current_case["nested"]["twist"] = "different twist"
    session.current_eval["metrics"]["repair"]["label"] = "changed"

    case, eval_data = session._analysis_session_context(None)
    assert case["id"] == "scene_at_start"
    assert case["nested"]["twist"] == "wrong order"
    assert case["system_prompt_snapshot"] == "EXACT LIVE PROMPT"
    assert eval_data == {"name": "survival", "metrics": {"repair": {}}}
    assert session._active_prompt_snapshot == "EXACT LIVE PROMPT"

    # Callers also receive a copy, so analysis code cannot corrupt a retry.
    case["nested"]["twist"] = "analysis mutation"
    retry_case, _ = session._analysis_session_context(None)
    assert retry_case["nested"]["twist"] == "wrong order"


def test_old_session_retry_falls_back_to_its_persisted_exact_case(monkeypatch):
    session = SessionBase.__new__(SessionBase)
    session._active_snapshot_session_id = 22
    session._active_case_snapshot = {"id": "newer_session"}
    session._active_eval_snapshot = {"name": "newer_eval"}

    monkeypatch.setattr(
        "app.ui.session_base.queries.get_session",
        lambda session_id: {
            "raw_case_json": json.dumps({"id": "original_session", "opener": "Excuse me?"}),
            "raw_eval_json": json.dumps({"name": "survival"}),
        },
    )

    case, eval_data = session._analysis_session_context(11)
    assert case == {"id": "original_session", "opener": "Excuse me?"}
    assert eval_data == {"name": "survival"}


def test_learning_event_updates_analysis_snapshot_and_persisted_case(monkeypatch):
    session = SessionBase.__new__(SessionBase)
    session._session_id = 17
    session._active_case_snapshot = {"id": "mailroom", "survival_mode": True}
    persisted = []
    monkeypatch.setattr(
        "app.ui.session_base.queries.update_session_case_snapshot",
        lambda session_id, case: persisted.append((session_id, json.loads(json.dumps(case)))),
    )

    assert session._record_learning_event(
        "transcript_reveal", turn_index=3, source="survival_ear_only_last_line"
    )

    event = session._active_case_snapshot["learning_events"][0]
    assert event["event_type"] == "transcript_reveal"
    assert event["turn_index"] == 3
    assert isinstance(event["recorded_at_epoch_ms"], int)
    assert persisted[0][0] == 17
    assert persisted[0][1]["learning_events"][0]["source"] == "survival_ear_only_last_line"


def test_settled_live_speed_change_is_recorded_as_learning_evidence(monkeypatch):
    session = SessionBase.__new__(SessionBase)
    session._running = True
    session._speed_save_after_id = 42
    session._transcript = [{"turn_index": 6, "role": "user", "text": "Sorry?"}]
    settings = []
    events = []
    monkeypatch.setattr(
        "app.ui.session_base.queries.set_setting",
        lambda key, value: settings.append((key, value)),
    )
    session._record_learning_event = lambda event_type, **details: events.append(
        (event_type, details)
    )
    plan = SimpleNamespace(
        requested=1.5, provider_speed=1.25, local_speed=1.2, experimental=False,
    )

    session._persist_playback_speed(1.5, plan)

    assert settings == [("playback_speed", "1.50")]
    assert events == [(
        "playback_speed_change",
        {
            "requested_speed": 1.5,
            "provider_speed": 1.25,
            "local_speed": 1.2,
            "experimental": False,
            "after_turn_index": 6,
        },
    )]


class _Widget:
    def __init__(self):
        self.state = None

    def config(self, **kwargs):
        self.state = kwargs.get("state", self.state)


class _BoolVar:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


def test_survival_lifecycle_locks_setup_controls_but_needs_no_speed_control():
    from app.ui.survival_tab import SurvivalTab

    tab = SurvivalTab.__new__(SurvivalTab)
    names = (
        "_category_cb", "_situation_cb", "_random_btn", "_surprise_cb",
        "_accent_cb", "_style_cb", "_pace_cb", "_vary_voice_cb", "_ear_only_cb",
    )
    for name in names:
        setattr(tab, name, _Widget())
    tab._surprise_var = _BoolVar(False)

    # No speed widget is installed: the lifecycle hook must not touch/disable it.
    tab._on_session_running_changed(True)
    assert all(getattr(tab, name).state == "disabled" for name in names)

    tab._on_session_running_changed(False)
    assert tab._category_cb.state == "readonly"
    assert tab._situation_cb.state == "readonly"
    assert tab._accent_cb.state == "readonly"
    assert tab._random_btn.state == "normal"
