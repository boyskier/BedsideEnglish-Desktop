"""Tests for voice client abstraction layer."""
import asyncio
import queue
import unittest
from unittest.mock import AsyncMock, MagicMock, patch


class TestVoiceClientABC(unittest.TestCase):
    def test_cannot_instantiate_directly(self):
        from app.voice.base_client import VoiceClient
        with self.assertRaises(TypeError):
            VoiceClient(queue.Queue())

    def test_emit_puts_to_queue(self):
        """emit() must put exactly the given event onto the queue."""
        from app.voice.base_client import VoiceClient

        class ConcreteClient(VoiceClient):
            async def connect(self, system_prompt, voice_config): pass
            async def send_audio_chunk(self, chunk): pass
            async def close(self): pass

        q = queue.Queue()
        client = ConcreteClient(q)
        event = {"type": "status", "text": "hello"}
        client.emit(event)
        self.assertEqual(q.get_nowait(), event)

    def test_emit_does_not_block(self):
        """emit() must be non-blocking (uses put_nowait)."""
        from app.voice.base_client import VoiceClient

        class ConcreteClient(VoiceClient):
            async def connect(self, system_prompt, voice_config): pass
            async def send_audio_chunk(self, chunk): pass
            async def close(self): pass

        q = queue.Queue()
        client = ConcreteClient(q)
        for i in range(100):
            client.emit({"type": "status", "text": str(i)})
        self.assertEqual(q.qsize(), 100)


class TestMockVoiceClient(unittest.TestCase):
    def setUp(self):
        self.q = queue.Queue()

    def test_instantiates_with_queue(self):
        from app.voice.mock_client import MockVoiceClient
        client = MockVoiceClient(self.q)
        self.assertIsNotNone(client)

    def test_default_mode_is_encounter(self):
        from app.voice.mock_client import MockVoiceClient
        client = MockVoiceClient(self.q)
        self.assertEqual(client.mode, "encounter")

    def test_interview_mode_accepted(self):
        from app.voice.mock_client import MockVoiceClient
        client = MockVoiceClient(self.q, mode="interview")
        self.assertEqual(client.mode, "interview")

    def test_connect_emits_status(self):
        from app.voice.mock_client import MockVoiceClient

        async def run():
            client = MockVoiceClient(self.q)
            await client.connect("system prompt", {})

        asyncio.run(run())
        events = []
        while not self.q.empty():
            events.append(self.q.get_nowait())
        status_events = [e for e in events if e.get("type") == "status"]
        self.assertTrue(len(status_events) >= 1)

    def test_send_audio_chunk_does_not_raise(self):
        from app.voice.mock_client import MockVoiceClient

        async def run():
            client = MockVoiceClient(self.q)
            await client.send_audio_chunk(b"\x00" * 1024)

        asyncio.run(run())  # should not raise

    def test_close_emits_status(self):
        from app.voice.mock_client import MockVoiceClient

        async def run():
            client = MockVoiceClient(self.q)
            client._running = True
            await client.close()

        asyncio.run(run())
        events = []
        while not self.q.empty():
            events.append(self.q.get_nowait())
        status_texts = [e.get("text", "") for e in events if e.get("type") == "status"]
        self.assertTrue(any("closed" in t.lower() for t in status_texts))

    def test_emit_user_turn_emits_transcript(self):
        from app.voice.mock_client import MockVoiceClient
        client = MockVoiceClient(self.q)
        client.emit_user_turn("Hello doctor")
        event = self.q.get_nowait()
        self.assertEqual(event["type"], "transcript")
        self.assertEqual(event["role"], "user")
        self.assertEqual(event["text"], "Hello doctor")

    def test_emit_user_turn_increments_turn_index(self):
        from app.voice.mock_client import MockVoiceClient
        client = MockVoiceClient(self.q)
        client.emit_user_turn("first")
        client.emit_user_turn("second")
        e1 = self.q.get_nowait()
        e2 = self.q.get_nowait()
        self.assertEqual(e2["turn_index"], e1["turn_index"] + 1)


class TestMockAnalysisResult(unittest.TestCase):
    def test_mock_result_has_required_keys(self):
        from app.voice.mock_client import MOCK_ANALYSIS_RESULT
        self.assertIn("overall_scores", MOCK_ANALYSIS_RESULT)
        self.assertIn("summary_feedback", MOCK_ANALYSIS_RESULT)
        self.assertIn("anki_cards", MOCK_ANALYSIS_RESULT)
        self.assertIn("corrections", MOCK_ANALYSIS_RESULT)

    def test_overall_scores_all_floats(self):
        from app.voice.mock_client import MOCK_ANALYSIS_RESULT
        for k, v in MOCK_ANALYSIS_RESULT["overall_scores"].items():
            self.assertIsInstance(v, float, f"{k} is not float")
            self.assertGreater(v, 0)
            self.assertLessEqual(v, 10)

    def test_checklist_results_structure(self):
        from app.voice.mock_client import MOCK_ANALYSIS_RESULT
        for item in MOCK_ANALYSIS_RESULT.get("checklist_results", []):
            self.assertIn("item", item)
            self.assertIn("required", item)
            self.assertIn("passed", item)


class TestVoiceClientFactory(unittest.TestCase):
    def setUp(self):
        self.q = queue.Queue()

    def test_dev_mode_returns_mock_client(self):
        from app.voice.factory import create_voice_client
        from app.voice.mock_client import MockVoiceClient
        client = create_voice_client(self.q, dev_mode=True)
        self.assertIsInstance(client, MockVoiceClient)

    def test_dev_mode_interview_returns_mock_in_interview_mode(self):
        from app.voice.factory import create_voice_client
        from app.voice.mock_client import MockVoiceClient
        client = create_voice_client(self.q, dev_mode=True, mode="interview")
        self.assertIsInstance(client, MockVoiceClient)
        self.assertEqual(client.mode, "interview")

    def test_non_dev_gemini_backend(self):
        from app.voice.factory import create_voice_client
        from app.voice.gemini_client import GeminiLiveClient
        with patch("app.voice.factory.get_setting", return_value="gemini"):
            client = create_voice_client(self.q, dev_mode=False)
        self.assertIsInstance(client, GeminiLiveClient)

    def test_non_dev_openai_backend(self):
        from app.voice.factory import create_voice_client
        from app.voice.openai_client import OpenAIRealtimeClient
        # Patch where get_setting is used inside factory
        with patch("app.voice.factory.get_setting", return_value="openai"):
            client = create_voice_client(self.q, dev_mode=False)
        self.assertIsInstance(client, OpenAIRealtimeClient)

    def test_client_receives_correct_queue(self):
        from app.voice.factory import create_voice_client
        client = create_voice_client(self.q, dev_mode=True)
        self.assertIs(client.ui_queue, self.q)


class TestGeminiClientInit(unittest.TestCase):
    def test_instantiates_without_connecting(self):
        from app.voice.gemini_client import GeminiLiveClient
        q = queue.Queue()
        client = GeminiLiveClient(q)
        self.assertIsNone(client._session)
        self.assertFalse(client._running)

    def test_live_vad_is_tuned_for_prompt_turn_end(self):
        from google.genai import types
        from app.voice.gemini_client import (
            _build_live_config,
        )

        config = _build_live_config(types, "patient prompt", {})
        vad = config.realtime_input_config.automatic_activity_detection

        self.assertFalse(vad.disabled)
        self.assertEqual(vad.prefix_padding_ms, 100)
        self.assertEqual(vad.silence_duration_ms, 600)
        self.assertEqual(
            vad.start_of_speech_sensitivity,
            types.StartSensitivity.START_SENSITIVITY_HIGH,
        )
        self.assertEqual(
            vad.end_of_speech_sensitivity,
            types.EndSensitivity.END_SENSITIVITY_HIGH,
        )

    def test_local_vad_fallback_closes_stream_after_speech_and_silence(self):
        from app.voice.gemini_client import _AudioStreamEndDetector

        detector = _AudioStreamEndDetector(sample_rate=16000)
        speech = (2000).to_bytes(2, "little", signed=True) * 1600  # 100 ms
        silence = b"\x00\x00" * 1600

        self.assertFalse(detector.feed(speech))
        for _ in range(8):
            self.assertFalse(detector.feed(silence))
        self.assertTrue(detector.feed(silence))
        # It must not repeatedly close an already-closed stream.
        self.assertFalse(detector.feed(silence))

    def test_send_audio_never_auto_closes_provider_stream(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        from app.voice.gemini_client import GeminiLiveClient

        client = GeminiLiveClient(queue.Queue())
        client._session = AsyncMock()
        client._running = True
        client._stream_end_detector.feed = lambda chunk: True

        with patch("google.genai.types.Blob") as blob:
            asyncio.run(client.send_audio_chunk(b"audio"))

        self.assertEqual(client._session.send_realtime_input.await_count, 1)
        sent_kwargs = client._session.send_realtime_input.await_args.kwargs
        self.assertIn("audio", sent_kwargs)
        self.assertNotIn("audio_stream_end", sent_kwargs)
        blob.assert_called_once()

    def test_manual_turn_end_allows_immediate_quiet_audio_resume(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        from app.voice.gemini_client import GeminiLiveClient

        client = GeminiLiveClient(queue.Queue())
        client._session = AsyncMock()
        client._running = True
        client._stream_end_detector.armed = True

        sent = asyncio.run(client.end_input_turn())

        self.assertTrue(sent)
        client._session.send_realtime_input.assert_awaited_once_with(
            audio_stream_end=True
        )

        client._session.reset_mock()
        with patch("google.genai.types.Blob") as blob:
            asyncio.run(client.send_audio_chunk(b"\x00\x00" * 1600))
        client._session.send_realtime_input.assert_awaited_once_with(
            audio=blob.return_value
        )

    def test_single_audio_send_timeout_is_not_terminal(self):
        """One slow send is likely backpressure/jitter, not a dead socket — the
        session must keep running so a brief network stall doesn't kill it."""
        import asyncio
        from unittest.mock import AsyncMock, patch
        from app.voice.gemini_client import GeminiLiveClient

        client = GeminiLiveClient(queue.Queue())
        client._session = AsyncMock()
        client._session.send_realtime_input.side_effect = asyncio.TimeoutError()
        client._running = True

        with patch("google.genai.types.Blob"):
            asyncio.run(client.send_audio_chunk(b"audio"))

        events = []
        while not client.ui_queue.empty():
            events.append(client.ui_queue.get_nowait())
        self.assertTrue(client._running)
        self.assertEqual(sum(e.get("type") == "error" for e in events), 0)
        self.assertTrue(any(
            e.get("type") == "voice_diag" and e.get("event") == "audio_send_timeout"
            for e in events
        ))

    def test_audio_send_timeout_is_terminal_after_consecutive_failures(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        from app.voice.gemini_client import GeminiLiveClient, MAX_CONSECUTIVE_SEND_TIMEOUTS

        client = GeminiLiveClient(queue.Queue())
        client._session = AsyncMock()
        client._session.send_realtime_input.side_effect = asyncio.TimeoutError()
        client._running = True

        with patch("google.genai.types.Blob"):
            for _ in range(MAX_CONSECUTIVE_SEND_TIMEOUTS):
                asyncio.run(client.send_audio_chunk(b"audio"))

        events = []
        while not client.ui_queue.empty():
            events.append(client.ui_queue.get_nowait())
        self.assertFalse(client._running)
        self.assertEqual(sum(e.get("type") == "error" for e in events), 1)
        self.assertEqual(sum(e.get("type") == "session_end" for e in events), 1)
        self.assertTrue(any(
            e.get("type") == "voice_diag" and e.get("event") == "transport_failed"
            for e in events
        ))

    def test_successful_send_resets_consecutive_timeout_count(self):
        """A recovered network shouldn't leave a lingering near-failure count."""
        import asyncio
        from unittest.mock import AsyncMock, patch
        from app.voice.gemini_client import GeminiLiveClient, MAX_CONSECUTIVE_SEND_TIMEOUTS

        client = GeminiLiveClient(queue.Queue())
        client._session = AsyncMock()
        client._running = True

        with patch("google.genai.types.Blob"):
            client._session.send_realtime_input.side_effect = asyncio.TimeoutError()
            for _ in range(MAX_CONSECUTIVE_SEND_TIMEOUTS - 1):
                asyncio.run(client.send_audio_chunk(b"audio"))

            client._session.send_realtime_input.side_effect = None
            client._session.send_realtime_input.return_value = None
            asyncio.run(client.send_audio_chunk(b"audio"))

            client._session.send_realtime_input.side_effect = asyncio.TimeoutError()
            for _ in range(MAX_CONSECUTIVE_SEND_TIMEOUTS - 1):
                asyncio.run(client.send_audio_chunk(b"audio"))

        self.assertTrue(client._running)

    def test_connect_emits_error_when_no_api_key(self):
        """Gemini client must emit an error event (not raise) when key is missing."""
        from app.voice.gemini_client import GeminiLiveClient
        q = queue.Queue()
        client = GeminiLiveClient(q)

        async def run():
            import os
            # Remove key from env so client detects missing key
            saved = os.environ.pop("GEMINI_API_KEY", None)
            try:
                await client.connect("prompt", {})
            finally:
                if saved:
                    os.environ["GEMINI_API_KEY"] = saved

        asyncio.run(run())
        events = []
        while not q.empty():
            events.append(q.get_nowait())

        # Either an error event about missing key, OR an ImportError-triggered error
        # (google-genai may not be installed in test env — both are valid "error" outcomes)
        error_events = [e for e in events if e["type"] == "error"]
        self.assertGreaterEqual(len(error_events), 1,
            "Expected at least one error event when GEMINI_API_KEY is not set or google-genai is missing")
        session_end_events = [e for e in events if e["type"] == "session_end"]
        self.assertEqual(len(session_end_events), 1, "Expected a session_end event")


class TestOpenAIClientInit(unittest.TestCase):
    def test_instantiates_without_connecting(self):
        from app.voice.openai_client import OpenAIRealtimeClient
        q = queue.Queue()
        client = OpenAIRealtimeClient(q)
        self.assertIsNone(client._ws)
        self.assertFalse(client._running)

    def test_connect_emits_error_when_no_api_key(self):
        from app.voice.openai_client import OpenAIRealtimeClient
        q = queue.Queue()
        client = OpenAIRealtimeClient(q)

        async def run():
            with patch.dict("os.environ", {}, clear=True):
                import os; os.environ.pop("OPENAI_API_KEY", None)
                await client.connect("prompt", {})

        asyncio.run(run())
        events = []
        while not q.empty():
            events.append(q.get_nowait())
        error_events = [e for e in events if e["type"] == "error"]
        self.assertEqual(len(error_events), 1)
        self.assertIn("OPENAI_API_KEY", error_events[0]["message"])
        session_end_events = [e for e in events if e["type"] == "session_end"]
        self.assertEqual(len(session_end_events), 1, "Expected a session_end event")


class TestVoiceClientEdgeCases(unittest.TestCase):
    def test_send_audio_chunk_after_close(self):
        from app.voice.mock_client import MockVoiceClient
        q = queue.Queue()
        client = MockVoiceClient(q)
        
        async def run():
            client._running = False
            # Should safely ignore or return immediately
            await client.send_audio_chunk(b"\x00\x01")
        
        asyncio.run(run())

    def test_premature_close_during_connect(self):
        from app.voice.mock_client import MockVoiceClient
        q = queue.Queue()
        client = MockVoiceClient(q)
        
        async def run():
            # Trigger close concurrently with connect
            task = asyncio.create_task(client.connect("prompt", {}))
            await asyncio.sleep(0) # let connect start
            await client.close()
            await task
            
        asyncio.run(run())

    def test_openai_connection_timeout(self):
        from app.voice.openai_client import OpenAIRealtimeClient
        q = queue.Queue()
        client = OpenAIRealtimeClient(q)
        
        import contextlib
        @contextlib.asynccontextmanager
        async def mock_connect(*args, **kwargs):
            raise asyncio.TimeoutError("timeout")
            yield

        async def run():
            with patch.dict("os.environ", {"OPENAI_API_KEY": "dummy"}):
                with patch("websockets.connect", new=mock_connect):
                    await client.connect("prompt", {})
                    
        asyncio.run(run())
        
        events = []
        while not q.empty():
            events.append(q.get_nowait())
        error_events = [e for e in events if e["type"] == "error"]
        self.assertGreaterEqual(len(error_events), 1)
        self.assertIn("timeout", error_events[0]["message"].lower())

    def test_openai_connection_dropped_mid_session(self):
        from app.voice.openai_client import OpenAIRealtimeClient
        q = queue.Queue()
        client = OpenAIRealtimeClient(q)
        
        class MockWS:
            async def send(self, data):
                import websockets
                raise websockets.exceptions.ConnectionClosedError(None, None)
            async def recv(self):
                import websockets
                raise websockets.exceptions.ConnectionClosedError(None, None)
            async def close(self):
                pass
                
        import contextlib
        @contextlib.asynccontextmanager
        async def mock_connect(*args, **kwargs):
            yield MockWS()

        async def run():
            with patch.dict("os.environ", {"OPENAI_API_KEY": "dummy"}):
                with patch("websockets.connect", new=mock_connect):
                    await client.connect("prompt", {})
                    await asyncio.sleep(0.1)
                    
        asyncio.run(run())
        
        events = []
        while not q.empty():
            events.append(q.get_nowait())
            
        error_events = [e for e in events if e["type"] == "error"]
        self.assertGreaterEqual(len(error_events), 1)


class TestGeminiClientCandidateModels(unittest.TestCase):
    def setUp(self):
        self.q = queue.Queue()

    def test_candidate_models_env_override(self):
        from app.voice.gemini_client import GeminiLiveClient
        client = GeminiLiveClient(self.q)
        fake_genai = MagicMock()
        client._client = fake_genai
        fake_genai.models.list.return_value = []

        with patch.dict("os.environ", {"GEMINI_LIVE_MODEL": "my-custom-model"}):
            cands = client._candidate_models()
        self.assertIn("my-custom-model", cands)
        self.assertEqual(cands[0], "my-custom-model")

    def test_candidate_models_listing_success(self):
        from app.voice.gemini_client import GeminiLiveClient
        client = GeminiLiveClient(self.q)
        fake_genai = MagicMock()
        client._client = fake_genai

        m1 = MagicMock()
        m1.name = "models/gemini-live-new"
        m1.supported_actions = ["bidiGenerateContent"]

        m2 = MagicMock()
        m2.name = "models/gemini-translate"
        m2.supported_actions = ["bidiGenerateContent"]

        fake_genai.models.list.return_value = [m1, m2]

        cands = client._candidate_models()
        self.assertIn("gemini-live-new", cands)
        self.assertNotIn("gemini-translate", cands)

    def test_candidate_models_listing_throws(self):
        from app.voice.gemini_client import GeminiLiveClient
        client = GeminiLiveClient(self.q)
        fake_genai = MagicMock()
        client._client = fake_genai
        fake_genai.models.list.side_effect = Exception("failed")

        cands = client._candidate_models()
        self.assertGreater(len(cands), 0)


class MockSessionContext:
    def __init__(self, model, side_effects):
        self.model = model
        self.side_effects = side_effects

    async def __aenter__(self):
        if self.model in self.side_effects:
            effect = self.side_effects[self.model]
            if isinstance(effect, Exception):
                raise effect
            return effect
        return MagicMock()

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass


class TestGeminiClientConnectionFallbacks(unittest.TestCase):
    def setUp(self):
        self.q = queue.Queue()

    def test_connect_model_fallback(self):
        from app.voice.gemini_client import GeminiLiveClient
        client = GeminiLiveClient(self.q)
        fake_genai = MagicMock()
        client._client = fake_genai

        side_effects = {
            "gemini-2.5-flash-native-audio-latest": Exception("429 ResourceExhausted: rate limit exceeded"),
            "gemini-3.1-flash-live-preview": MagicMock(),
        }

        fake_genai.aio.live.connect.side_effect = lambda model, config: MockSessionContext(model, side_effects)
        client._candidate_models = lambda: ["gemini-2.5-flash-native-audio-latest", "gemini-3.1-flash-live-preview"]

        async def dummy_receive():
            pass
        client._receive_loop = dummy_receive

        async def run():
            with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
                with patch("google.genai.Client", return_value=fake_genai):
                    await client.connect("prompt", {})

        asyncio.run(run())

        events = []
        while not self.q.empty():
            events.append(self.q.get_nowait())

        status_events = [e for e in events if e.get("type") == "status"]
        self.assertTrue(any("Connected to Gemini Live (gemini-3.1-flash-live-preview)" in e.get("text", "") for e in status_events))

    def test_connect_reconnect_attempts(self):
        from app.voice.gemini_client import GeminiLiveClient
        client = GeminiLiveClient(self.q)
        fake_genai = MagicMock()
        client._client = fake_genai

        connect_calls = []

        class FailingSessionContext:
            async def __aenter__(self):
                connect_calls.append(True)
                raise Exception("arbitrary network error")
            async def __aexit__(self, exc_type, exc_val, exc_tb):
                pass

        fake_genai.aio.live.connect.side_effect = lambda model, config: FailingSessionContext()
        client._candidate_models = lambda: ["only-one-model"]

        async def run():
            with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
                with patch("google.genai.Client", return_value=fake_genai):
                    await client.connect("prompt", {})

        async def mock_sleep(secs):
            pass

        with patch("asyncio.sleep", mock_sleep):
            asyncio.run(run())

        self.assertEqual(len(connect_calls), 2)

        events = []
        while not self.q.empty():
            events.append(self.q.get_nowait())

        error_events = [e for e in events if e.get("type") == "error"]
        self.assertTrue(any("connection failed" in e.get("message", "").lower() for e in error_events))

    def test_receive_loop_normal_flow(self):
        from app.voice.gemini_client import GeminiLiveClient
        client = GeminiLiveClient(self.q)
        client._running = True

        fake_session = MagicMock()
        client._session = fake_session

        async def mock_receive():
            resp1 = MagicMock()
            resp1.server_content.input_transcription.text = "Hello "
            resp1.server_content.output_transcription = None
            resp1.server_content.turn_complete = False
            resp1.data = None
            yield resp1

            resp2 = MagicMock()
            resp2.server_content.input_transcription.text = "doctor"
            resp2.server_content.output_transcription = None
            resp2.server_content.turn_complete = True
            resp2.data = None
            yield resp2
            
            client._running = False

        fake_session.receive = mock_receive

        asyncio.run(client._receive_loop())

        events = []
        while not self.q.empty():
            events.append(self.q.get_nowait())

        transcript_events = [e for e in events if e.get("type") == "transcript"]
        self.assertEqual(len(transcript_events), 1)
        self.assertEqual(transcript_events[0]["text"], "Hello doctor")

    def test_receive_loop_interrupted_finally(self):
        from app.voice.gemini_client import GeminiLiveClient
        client = GeminiLiveClient(self.q)
        client._running = True

        fake_session = MagicMock()
        client._session = fake_session

        async def mock_receive():
            resp1 = MagicMock()
            resp1.server_content.input_transcription.text = "My chest hurts"
            resp1.server_content.output_transcription = None
            resp1.server_content.turn_complete = False
            resp1.data = None
            yield resp1
            
            client._running = False

        fake_session.receive = mock_receive

        asyncio.run(client._receive_loop())

        events = []
        while not self.q.empty():
            events.append(self.q.get_nowait())

        transcript_events = [e for e in events if e.get("type") == "transcript"]
        self.assertEqual(len(transcript_events), 1)
        self.assertEqual(transcript_events[0]["text"], "My chest hurts [interrupted]")

    def test_receive_loop_discards_interrupted_model_audio_and_transcript(self):
        from app.voice.gemini_client import GeminiLiveClient
        client = GeminiLiveClient(self.q)
        client._running = True
        fake_session = MagicMock()
        client._session = fake_session

        async def mock_receive():
            interrupted = MagicMock()
            interrupted.server_content.input_transcription = None
            interrupted.server_content.output_transcription.text = "abandoned words"
            interrupted.server_content.turn_complete = False
            interrupted.server_content.interrupted = True
            interrupted.data = b"stale audio"
            yield interrupted

            replacement = MagicMock()
            replacement.server_content.input_transcription = None
            replacement.server_content.output_transcription.text = "replacement answer"
            replacement.server_content.turn_complete = True
            replacement.server_content.interrupted = False
            replacement.data = b"fresh audio"
            yield replacement
            client._running = False

        fake_session.receive = mock_receive
        asyncio.run(client._receive_loop())

        events = []
        while not self.q.empty():
            events.append(self.q.get_nowait())
        audio = [e["data"] for e in events if e.get("type") == "audio_out"]
        transcripts = [e["text"] for e in events if e.get("type") == "transcript"]
        self.assertEqual(audio, [b"fresh audio"])
        self.assertEqual(transcripts, ["replacement answer"])
        self.assertEqual(sum(e.get("type") == "audio_interrupted" for e in events), 1)

    def test_receive_loop_clean_websocket_close(self):
        from app.voice.gemini_client import GeminiLiveClient
        client = GeminiLiveClient(self.q)
        client._running = True

        fake_session = MagicMock()
        client._session = fake_session

        async def mock_receive():
            class ConnectionClosedOK(Exception):
                pass
            raise ConnectionClosedOK("1000")
            yield None

        fake_session.receive = mock_receive

        asyncio.run(client._receive_loop())

        events = []
        while not self.q.empty():
            events.append(self.q.get_nowait())

        error_events = [e for e in events if e.get("type") == "error"]
        self.assertEqual(len(error_events), 0)

        status_events = [e for e in events if e.get("type") == "status"]
        self.assertTrue(any("closed" in e.get("text", "").lower() for e in status_events))


if __name__ == "__main__":
    unittest.main()
