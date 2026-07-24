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
        yield q

@pytest.fixture
def dummy_session():
    return DummySession()

def test_handle_event_saves_audio_for_user_turn(dummy_session, mock_queries, tmp_path):
    with patch("app.ui.session_base.config") as mock_config:
        mock_config.DATA_DIR = str(tmp_path)
        
        event = {"type": "transcript", "role": "user", "text": "Hello doctor", "turn_index": 0}
        
        # Action
        dummy_session._handle_event(event)
        
        # Assertions
        assert len(dummy_session._transcript) == 1
        turn = dummy_session._transcript[0]
        assert turn["role"] == "user"
        assert turn["text"] == "Hello doctor"
        
        audio_dir = os.path.join(mock_config.DATA_DIR, "audio")
        expected_audio_file = os.path.join(audio_dir, "session_999_turn_0.wav")
        assert os.path.exists(expected_audio_file), "WAV file should be created"
        assert turn["audio_path"] == os.path.join("audio", "session_999_turn_0.wav")
        
        # Per-turn audio is cleared, while session pronunciation evidence stays.
        assert len(dummy_session._turn_audio_buffer) == 0
        assert len(dummy_session._pron_audio_buffer) == 4

        # Queries should be called
        mock_queries.append_turn.assert_called_once_with(999, turn)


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


def test_handle_event_empty_buffer_no_file(dummy_session, mock_queries, tmp_path):
    # Empty buffer
    dummy_session._pron_audio_buffer = bytearray()
    dummy_session._turn_audio_buffer = bytearray()
    
    with patch("app.ui.session_base.config") as mock_config:
        mock_config.DATA_DIR = str(tmp_path)
        
        event = {"type": "transcript", "role": "user", "text": "Hello doctor", "turn_index": 1}
        
        dummy_session._handle_event(event)
        
        # Assertions
        turn = dummy_session._transcript[0]
        assert "audio_path" not in turn or turn.get("audio_path") == ""
        
        audio_dir = os.path.join(mock_config.DATA_DIR, "audio")
        assert not os.path.exists(audio_dir) or len(os.listdir(audio_dir)) == 0


def test_handle_event_non_user_turn_ignored(dummy_session, mock_queries, tmp_path):
    # Buffer has data
    dummy_session._pron_audio_buffer = bytearray(b"\x00\x01\x02\x03")
    dummy_session._turn_audio_buffer = bytearray(b"\x00\x01\x02\x03")
    
    with patch("app.ui.session_base.config") as mock_config:
        mock_config.DATA_DIR = str(tmp_path)
        
        event = {"type": "transcript", "role": "patient", "text": "How are you?"}
        
        dummy_session._handle_event(event)
        
        # Assertions
        turn = dummy_session._transcript[0]
        assert "audio_path" not in turn or turn.get("audio_path") == ""
        
        # Buffer should NOT be cleared since it was not a user turn
        assert len(dummy_session._pron_audio_buffer) == 4
        assert len(dummy_session._turn_audio_buffer) == 4


def test_handle_event_wave_error_fallback(dummy_session, mock_queries, tmp_path):
    with patch("app.ui.session_base.config") as mock_config:
        mock_config.DATA_DIR = str(tmp_path)
        
        # Simulate a write permission or IO error
        with patch("app.ui.session_base.wave.open", side_effect=Exception("Mock IO Error")):
            event = {"type": "transcript", "role": "user", "text": "Test"}
            
            # The code should catch the exception and proceed
            dummy_session._handle_event(event)
            
            turn = dummy_session._transcript[0]
            assert "audio_path" not in turn or turn.get("audio_path") == ""
            
            # Turn buffer clears even on failure; session analysis still has audio.
            assert len(dummy_session._turn_audio_buffer) == 0
            assert len(dummy_session._pron_audio_buffer) == 4
