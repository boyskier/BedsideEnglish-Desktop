"""Regressions for voice-worker cleanup during a fast session retry."""

import asyncio
import queue
import threading
from unittest.mock import MagicMock, patch

from app.ui.session_base import SessionBase


class _RecordingClient:
    def __init__(self):
        self.connect_calls = []

    async def connect(self, system_prompt, voice_config):
        self.connect_calls.append((system_prompt, voice_config))


class _JoinRecordingThread:
    def __init__(self, on_join=None):
        self.join_timeouts = []
        self._on_join = on_join

    def is_alive(self):
        return True

    def join(self, timeout=None):
        self.join_timeouts.append(timeout)
        if self._on_join:
            self._on_join()


def _recoverable_session(client, loop, thread):
    session = SessionBase.__new__(SessionBase)
    session._running = True
    session._set_session_running = MagicMock()
    session._cancel_turn_wait = MagicMock()
    session._stop_audio_io = MagicMock()
    session._timer_after_id = None
    session.parent_frame = MagicMock()
    session._voice_client = client
    session._voice_loop = loop
    session._voice_thread = thread
    session._session_id = 77
    session._start_time = 1.0
    session._typed_demo = True
    session._ui_queue = queue.Queue()
    session._ui_queue.put({"type": "stale"})
    session._transcript = [{"role": "patient", "text": "stale"}]
    session._clear_transcript_display = MagicMock()
    session._start_btn = MagicMock()
    session._stop_btn = MagicMock()
    session._turn_end_btn = MagicMock()
    session._timer_label = MagicMock()
    session._hide_demo_input = MagicMock()
    session._set_typed_demo_controls = MagicMock()
    session._set_mic_status = MagicMock()
    return session


def test_voice_worker_uses_original_loop_and_client_after_retry_swap():
    """An old worker must never connect through or close the retry transport."""
    session = SessionBase.__new__(SessionBase)
    old_loop = asyncio.new_event_loop()
    retry_loop = asyncio.new_event_loop()
    old_client = _RecordingClient()
    retry_client = _RecordingClient()
    session._voice_loop = retry_loop
    session._voice_client = retry_client

    worker = threading.Thread(
        target=session._run_voice_loop,
        args=(old_loop, old_client, "old prompt", {"voice_name": "old"}),
    )
    try:
        worker.start()
        worker.join(timeout=1.0)

        assert not worker.is_alive()
        assert old_client.connect_calls == [
            ("old prompt", {"voice_name": "old"})
        ]
        assert retry_client.connect_calls == []
        assert old_loop.is_closed()
        assert not retry_loop.is_closed()
    finally:
        if not retry_loop.is_closed():
            retry_loop.close()


def test_recover_failed_start_bounds_join_and_clears_old_transport_refs():
    client = MagicMock()
    loop = MagicMock()
    loop.is_closed.return_value = False
    thread = _JoinRecordingThread()
    session = _recoverable_session(client, loop, thread)

    with patch(
        "app.ui.session_base.asyncio.run_coroutine_threadsafe",
        return_value=MagicMock(),
    ) as submit_close, patch(
        "app.ui.session_base.queries.delete_session"
    ) as delete_session:
        session.recover_failed_start()

    submit_close.assert_called_once()
    assert submit_close.call_args.args[1] is loop
    assert thread.join_timeouts == [0.05]
    assert thread.join_timeouts[0] <= 0.1
    assert session._voice_client is None
    assert session._voice_loop is None
    assert session._voice_thread is None
    delete_session.assert_called_once_with(77)


def test_recovery_does_not_clear_transport_installed_during_bounded_join():
    old_client = MagicMock()
    old_loop = MagicMock()
    old_loop.is_closed.return_value = False
    session = _recoverable_session(old_client, old_loop, None)
    retry_client = object()
    retry_loop = object()
    retry_thread = object()

    def install_retry_transport():
        session._voice_client = retry_client
        session._voice_loop = retry_loop
        session._voice_thread = retry_thread

    old_thread = _JoinRecordingThread(on_join=install_retry_transport)
    session._voice_thread = old_thread

    with patch(
        "app.ui.session_base.asyncio.run_coroutine_threadsafe",
        return_value=MagicMock(),
    ), patch("app.ui.session_base.queries.delete_session"):
        session.recover_failed_start()

    assert session._voice_client is retry_client
    assert session._voice_loop is retry_loop
    assert session._voice_thread is retry_thread

