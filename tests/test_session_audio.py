import os
import wave
import pytest
from unittest.mock import MagicMock, patch

from app.ui.session_base import SessionBase

class DummySession(SessionBase):
    def __init__(self):
        # Do not call super().__init__ to avoid Tkinter and complex initialization
        self._transcript = []
        self._pron_audio_buffer = bytearray(b"\x00\x01\x02\x03")
        self._turn_audio_buffer = bytearray(b"\x00\x01\x02\x03")  # one turn
        self._session_id = 999
        # LOG-04 turn wiring: off by default here so these tests keep measuring
        # only the keepsake-clip path they were written for.
        self._pron_capture_enabled = False
        self._pron_turn_files = {}
        self._pron_quality_warnings = {}
        self._voice_client = MagicMock()
        self._voice_client.INPUT_SAMPLE_RATE = 16000

    def _append_transcript_turn(self, role, text, turn_idx, audio_path=""):
        pass

    def _on_user_turn(self, text):
        pass


class ExplodingPhaseTracker:
    def update_from_turn(self, text):
        raise AssertionError("phase tracking should be disabled for this session")


class EncounterPhaseDispatchSession(DummySession):
    SHOW_PHASE_TRACKER = True

    def __init__(self):
        super().__init__()
        self._pron_audio_buffer = bytearray()
        self._turn_audio_buffer = bytearray()
        self._session_id = None

        from app.analysis.phase_tracker import InterviewPhaseTracker
        self.phase_tracker = InterviewPhaseTracker()
        self._current_ui_phase = 0
        self._phase_start_times = {i: None for i in range(5)}
        self._phase_start_times[0] = 0.0
        self.phase_ui_updates = 0
        self.subclass_saw_phase = None

    def _update_phase_tracker_ui(self):
        self.phase_ui_updates += 1

    def _on_user_turn(self, text):
        self.subclass_saw_phase = self.phase_tracker.current_phase


@pytest.fixture
def mock_queries():
    with patch("app.ui.session_base.queries") as q:
        # A bare MagicMock() != "true", which would silently disable every
        # "== 'true'"-gated setting this module checks (e.g. UI-20's
        # learner_audio_saving_enabled) — default to the enabled string so
        # existing tests keep exercising the same code paths they did before
        # any such gate existed.
        q.get_setting.return_value = "true"
        yield q

@pytest.fixture
def dummy_session():
    return DummySession()

def test_handle_event_saves_audio_for_user_turn(dummy_session, mock_queries, tmp_path,
                                                monkeypatch):
    # LOG-30: turn clips moved to the learner-audio root under BASE_DIR, in
    # Android's layout, and the transcript carries Android's key for them.
    import config as app_config
    monkeypatch.setattr(app_config, "BASE_DIR", str(tmp_path))

    event = {"type": "transcript", "role": "user", "text": "Hello doctor", "turn_index": 0}

    # Action
    dummy_session._handle_event(event)

    # Assertions
    assert len(dummy_session._transcript) == 1
    turn = dummy_session._transcript[0]
    assert turn["role"] == "user"
    assert turn["text"] == "Hello doctor"

    expected_audio_file = tmp_path / "learner_audio" / "session_999" / "turn_000.wav"
    assert expected_audio_file.exists(), "WAV file should be created"
    assert turn["learner_audio_path"] == "learner_audio/session_999/turn_000.wav"

    # Per-turn audio is cleared, while session pronunciation evidence stays.
    assert len(dummy_session._turn_audio_buffer) == 0
    assert len(dummy_session._pron_audio_buffer) == 4

    # Queries should be called
    mock_queries.append_turn.assert_called_once_with(999, turn)


def test_silent_user_turn_stores_no_audio_reference(dummy_session, mock_queries, tmp_path,
                                                    monkeypatch):
    # A turn that trims away to nothing must not leave a transcript key pointing
    # at a file that was never written.
    import config as app_config
    monkeypatch.setattr(app_config, "BASE_DIR", str(tmp_path))
    dummy_session._turn_audio_buffer = bytearray(b"\x00" * 640)

    dummy_session._handle_event(
        {"type": "transcript", "role": "user", "text": "…", "turn_index": 0}
    )

    turn = dummy_session._transcript[0]
    assert "learner_audio_path" not in turn
    assert not (tmp_path / "learner_audio").exists()


def test_handle_event_skips_phase_tracking_when_disabled(dummy_session, mock_queries):
    dummy_session._pron_audio_buffer = bytearray()
    dummy_session._turn_audio_buffer = bytearray()
    dummy_session._session_id = None
    dummy_session.phase_tracker = ExplodingPhaseTracker()

    dummy_session._handle_event({
        "type": "transcript",
        "role": "user",
        "text": "Do you smoke?",
        "turn_index": 0,
    })

    assert dummy_session._transcript[0]["text"] == "Do you smoke?"


def test_handle_event_updates_phase_before_subclass_user_hook(mock_queries):
    session = EncounterPhaseDispatchSession()

    session._handle_event({
        "type": "transcript",
        "role": "user",
        "text": "Do you smoke?",
        "turn_index": 0,
    })

    assert session.phase_tracker.current_phase == 4
    assert session.subclass_saw_phase == 4
    assert session.phase_ui_updates == 1


def test_patient_answer_corroborates_phase_when_user_asr_was_garbled(mock_queries):
    session = EncounterPhaseDispatchSession()

    session._handle_event({
        "type": "transcript",
        "role": "patient",
        "text": "I take metformin twice daily.",
        "turn_index": 0,
    })

    assert session.phase_tracker.current_phase == 3
    assert "medications" in session.phase_tracker.coverage.volunteered
    assert session.phase_ui_updates == 1


def test_handle_event_empty_buffer_no_file(dummy_session, mock_queries, tmp_path, monkeypatch):
    import config as app_config
    monkeypatch.setattr(app_config, "BASE_DIR", str(tmp_path))

    # Empty buffer
    dummy_session._pron_audio_buffer = bytearray()
    dummy_session._turn_audio_buffer = bytearray()

    event = {"type": "transcript", "role": "user", "text": "Hello doctor", "turn_index": 1}

    dummy_session._handle_event(event)

    # Assertions
    turn = dummy_session._transcript[0]
    assert "learner_audio_path" not in turn
    assert not (tmp_path / "learner_audio").exists()


def test_handle_event_non_user_turn_ignored(dummy_session, mock_queries, tmp_path, monkeypatch):
    import config as app_config
    monkeypatch.setattr(app_config, "BASE_DIR", str(tmp_path))

    # Buffer has data
    dummy_session._pron_audio_buffer = bytearray(b"\x00\x01\x02\x03")
    dummy_session._turn_audio_buffer = bytearray(b"\x00\x01\x02\x03")

    event = {"type": "transcript", "role": "patient", "text": "How are you?"}

    dummy_session._handle_event(event)

    # Assertions
    turn = dummy_session._transcript[0]
    assert "learner_audio_path" not in turn
    assert not (tmp_path / "learner_audio").exists()

    # Buffer should NOT be cleared since it was not a user turn
    assert len(dummy_session._pron_audio_buffer) == 4
    assert len(dummy_session._turn_audio_buffer) == 4


def test_handle_event_write_error_fallback(dummy_session, mock_queries, tmp_path, monkeypatch):
    import config as app_config
    monkeypatch.setattr(app_config, "BASE_DIR", str(tmp_path))

    # Simulate a write permission or IO error inside the store. Patched at the
    # store rather than at `wave` — session_base no longer writes the file
    # itself, so patching its import would no longer reach the write (LOG-30).
    with patch("app.ui.session_base.learner_audio_store.save_turn",
               side_effect=Exception("Mock IO Error")):
        event = {"type": "transcript", "role": "user", "text": "Test"}

        # The code should catch the exception and proceed
        dummy_session._handle_event(event)

        turn = dummy_session._transcript[0]
        assert "learner_audio_path" not in turn

        # Turn buffer clears even on failure; session analysis still has audio.
        assert len(dummy_session._turn_audio_buffer) == 0
        assert len(dummy_session._pron_audio_buffer) == 4


# ── LOG-04 turn wiring: the spool producer that was missing ──────────────────
def test_handle_event_spools_the_same_pcm_it_keeps(dummy_session, mock_queries,
                                                   tmp_path, monkeypatch):
    """One learner turn feeds both stores from one buffer.

    The keepsake clip and the analyzer's working copy have to be the same audio.
    Re-reading the buffer for the second store — or spooling after the clear —
    is how the two would end up describing different turns.
    """
    import config as app_config
    monkeypatch.setattr(app_config, "BASE_DIR", str(tmp_path))
    dummy_session._pron_capture_enabled = True

    seen = {}
    from app.voice import pronunciation_audio_store

    real_spool = pronunciation_audio_store.spool_turn

    def recording_spool(session_id, transcript_index, raw_pcm):
        seen["pcm"] = bytes(raw_pcm)
        seen["index"] = transcript_index
        return real_spool(session_id, transcript_index, raw_pcm)

    monkeypatch.setattr(pronunciation_audio_store, "spool_turn", recording_spool)

    dummy_session._handle_event(
        {"type": "transcript", "role": "user", "text": "Hello doctor", "turn_index": 0})

    assert seen["pcm"] == b"\x00\x01\x02\x03"
    assert seen["index"] == 0
    assert len(dummy_session._turn_audio_buffer) == 0


def test_handle_event_does_not_spool_a_patient_turn(dummy_session, mock_queries,
                                                    tmp_path, monkeypatch):
    import config as app_config
    monkeypatch.setattr(app_config, "BASE_DIR", str(tmp_path))
    dummy_session._pron_capture_enabled = True

    calls = []
    from app.voice import pronunciation_audio_store
    monkeypatch.setattr(pronunciation_audio_store, "spool_turn",
                        lambda *a: calls.append(a) or {"file": None, "quality": {}})

    dummy_session._handle_event(
        {"type": "transcript", "role": "patient", "text": "It hurts", "turn_index": 0})

    assert calls == []
