import concurrent.futures
import queue
import time
from unittest.mock import MagicMock, patch

from app.ui.session_base import SessionBase


class FakeParent:
    def __init__(self):
        self.callbacks = {}
        self.cancelled = set()
        self._seq = 0
        self.last_delay_ms = None

    def after(self, delay_ms, callback):
        self._seq += 1
        ident = f"after-{self._seq}"
        self.callbacks[ident] = callback
        self.last_delay_ms = delay_ms
        return ident

    def after_cancel(self, ident):
        self.cancelled.add(ident)
        self.callbacks.pop(ident, None)

    def run(self, ident):
        callback = self.callbacks.pop(ident)
        callback()


def make_session():
    session = SessionBase.__new__(SessionBase)
    session.parent_frame = FakeParent()
    session._running = True
    session._active_voice_backend = "gemini"
    session._mic_state = "listening"
    session._mic_level = 500.0
    session._mic_peak = 500.0
    session._mic_label = MagicMock()
    session._turn_end_btn = MagicMock()
    session._voice_client = MagicMock()
    session._voice_client._running = True
    session._voice_loop = MagicMock()
    session._voice_loop.is_closed.return_value = False
    session._voice_thread = None
    session._ui_queue = queue.Queue()
    session._session_id = 77
    session._start_time = time.time()
    session._turn_request_seq = 0
    session._turn_wait_request_id = None
    session._turn_wait_after_id = None
    session._turn_wait_phase = None
    session._turn_wait_started_at = None
    session._ai_audio_turn_active = False
    session._pending_speed_plan = None
    session._speed_plan = None
    session._audio_player = None
    session._buffered_ai_audio = bytearray()
    session._audio_capture = MagicMock()
    session._mute_while_speaking = True
    session._pron_audio_buffer = bytearray()
    session._turn_audio_buffer = bytearray()
    session._pron_audio_max = 1024 * 1024
    session._log_events = []
    session._log_voice_diag = (
        lambda event, level="INFO", **details:
        session._log_events.append((event, level, details))
    )
    session._errors = []
    session._append_error_message = session._errors.append
    session._track_session_error = MagicMock()
    session._low_mic_warned = False
    return session


def dispatch_manual_turn(session, result_future):
    with patch(
        "app.ui.session_base.asyncio.run_coroutine_threadsafe",
        return_value=result_future,
    ):
        session._on_manual_turn_end()


def deliver_dispatch_result(session):
    event = session._ui_queue.get_nowait()
    assert event["type"] == "turn_end_dispatch_result"
    session._handle_event(event)


def test_manual_turn_wait_is_not_provider_speaking_or_echo_muted():
    session = make_session()
    future = concurrent.futures.Future()

    dispatch_manual_turn(session, future)

    assert session._mic_state == "waiting"
    assert session._ai_audio_turn_active is False

    # Waiting must forward the real PCM. Only actual provider speech is muted.
    session._voice_client.send_audio_chunk.return_value = "real-pcm-coroutine"
    with patch("app.ui.session_base.asyncio.run_coroutine_threadsafe") as submit:
        session._on_mic_chunk(b"\x01\x02" * 100)
    assert submit.call_args.args[0] == "real-pcm-coroutine"


def test_dispatch_ack_then_response_timeout_recovers_listening():
    session = make_session()
    future = concurrent.futures.Future()
    dispatch_manual_turn(session, future)
    future.set_result(True)
    deliver_dispatch_result(session)

    assert session._turn_wait_phase == "response"
    timeout_id = session._turn_wait_after_id
    session.parent_frame.run(timeout_id)

    assert session._turn_wait_request_id is None
    assert session._mic_state == "listening"
    assert session._ai_audio_turn_active is False
    assert len(session._errors) == 1
    assert any(event == "turn_wait_timeout" for event, _, _ in session._log_events)


def test_dispatch_failure_recovers_without_waiting_for_watchdog():
    session = make_session()
    future = concurrent.futures.Future()
    dispatch_manual_turn(session, future)
    future.set_result(False)
    deliver_dispatch_result(session)

    assert session._turn_wait_request_id is None
    assert session._mic_state == "listening"
    assert len(session._errors) == 1


def test_first_audio_cancels_watchdog_even_without_audio_device():
    session = make_session()
    future = concurrent.futures.Future()
    dispatch_manual_turn(session, future)
    future.set_result(True)
    deliver_dispatch_result(session)
    timeout_id = session._turn_wait_after_id

    session._handle_event({"type": "audio_out", "data": b"provider audio"})

    assert session._turn_wait_request_id is None
    assert timeout_id in session.parent_frame.cancelled
    assert session._mic_state == "speaking"
    assert session._ai_audio_turn_active is True


def test_echo_mute_follows_live_playback_not_polled_mic_state():
    """The echo mute must track actual speaker output, not the UI-polled
    _mic_state. The polled state flips back to listening up to a poll tick
    (or a Tk stall) after playback ends, and that lag used to replace the
    first words of a fast reply with silence — the AI then had nothing to
    answer ("No AI response was received")."""
    session = make_session()
    player = MagicMock()
    player.buffered_bytes = 1024
    session._audio_player = player
    session._mic_state = "speaking"

    # AI audio still buffered → the chunk is replaced with silence.
    session._voice_client.send_audio_chunk.return_value = "muted-coroutine"
    with patch("app.ui.session_base.asyncio.run_coroutine_threadsafe"):
        session._on_mic_chunk(b"\x01\x02" * 100)
    assert session._voice_client.send_audio_chunk.call_args.args[0] == bytes(200)

    # Buffer just drained → the short echo tail still mutes (device latency).
    player.buffered_bytes = 0
    session._voice_client.send_audio_chunk.reset_mock()
    with patch("app.ui.session_base.asyncio.run_coroutine_threadsafe"):
        session._on_mic_chunk(b"\x01\x02" * 100)
    assert session._voice_client.send_audio_chunk.call_args.args[0] == bytes(200)

    # Tail elapsed → real PCM flows immediately, even though the polled
    # _mic_state still says "speaking".
    session._ai_output_last_audible = time.monotonic() - 10
    session._voice_client.send_audio_chunk.reset_mock()
    with patch("app.ui.session_base.asyncio.run_coroutine_threadsafe"):
        session._on_mic_chunk(b"\x01\x02" * 100)
    assert session._voice_client.send_audio_chunk.call_args.args[0] == b"\x01\x02" * 100


def test_no_speech_send_turn_times_out_fast_with_targeted_hint():
    """Send turn with no locally observed speech: shorter watchdog and a
    message explaining that nothing was heard (instead of the generic
    'No AI response' warning)."""
    session = make_session()
    session._voice_client.input_activity_snapshot.return_value = {
        "local_activity": False, "peak_rms": 0, "chunks": 12,
    }
    future = concurrent.futures.Future()
    dispatch_manual_turn(session, future)
    assert session._turn_wait_local_activity is False
    future.set_result(True)
    deliver_dispatch_result(session)

    timeout_id = session._turn_wait_after_id
    with patch("app.ui.session_base.t", lambda key, default="", **kw: default):
        session.parent_frame.run(timeout_id)

    assert session._mic_state == "listening"
    assert len(session._errors) == 1
    assert "didn't catch any speech" in session._errors[0]


def test_connection_status_does_not_overwrite_waiting_state():
    session = make_session()
    future = concurrent.futures.Future()
    dispatch_manual_turn(session, future)

    session._handle_event({"type": "status", "text": "Connected"})

    assert session._mic_state == "waiting"


def test_voice_error_clears_pending_wait():
    session = make_session()
    future = concurrent.futures.Future()
    dispatch_manual_turn(session, future)

    session._handle_event({"type": "error", "message": "provider failed"})

    assert session._turn_wait_request_id is None
    assert session._mic_state == "listening"
    assert session._errors == ["provider failed"]


def test_voice_diag_excludes_transcript_prompt_and_audio_fields():
    session = make_session()
    # Restore the real logger for this one privacy regression test.
    session._log_voice_diag = SessionBase._log_voice_diag.__get__(session, SessionBase)
    with patch("app.db.database.log_event") as log_event:
        session._log_voice_diag(
            "test_event",
            request_id=3,
            text="private transcript",
            prompt="private prompt",
            data=b"private audio",
        )

    message = log_event.call_args.args[1]
    assert "test_event" in message
    assert "private transcript" not in message
    assert "private prompt" not in message
    assert "private audio" not in message


def test_listening_bar_flip_waits_for_same_gate_as_echo_mute():
    """The 'Listening…' bar must flip on the exact same real-time signal that
    lifts the echo mute (buffered_bytes + echo tail), not a raw
    buffered_bytes==0 read — otherwise the bar can go green before the mic is
    actually unmuted, or (the original bug) lag behind it."""
    session = make_session()
    player = MagicMock()
    player.buffered_bytes = 1024
    session._audio_player = player
    session._mic_state = "speaking"
    session._ai_audio_turn_active = False

    # Still buffered: stays "speaking".
    session._poll_queue()
    assert session._mic_state == "speaking"

    # Buffer just drained: echo tail still active, so it must not flip yet.
    player.buffered_bytes = 0
    session._ai_output_last_audible = time.monotonic()
    session._poll_queue()
    assert session._mic_state == "speaking"

    # Tail elapsed: now it flips, in lockstep with the mic actually unmuting.
    session._ai_output_last_audible = time.monotonic() - 10
    session._poll_queue()
    assert session._mic_state == "listening"


def test_poll_interval_tightens_while_ai_speaking():
    """While the AI is speaking, poll tighter than the idle cadence so the
    green bar appears within a tick or two of the mic unmuting instead of
    lagging behind by up to a full idle poll period."""
    session = make_session()
    session._mic_state = "speaking"
    session._ai_audio_turn_active = True

    session._poll_queue()

    assert session.parent_frame.last_delay_ms == SessionBase._SPEAKING_POLL_MS

    session._mic_state = "listening"
    session._poll_queue()

    import config
    assert session.parent_frame.last_delay_ms == config.QUEUE_POLL_MS
