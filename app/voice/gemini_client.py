import asyncio
import array
import os
import queue
import time
import traceback

from app.voice.base_client import VoiceClient

AUDIO_SAMPLE_RATE = 16000
AUDIO_CHANNELS = 1
RECONNECT_ATTEMPTS = 1
SEND_TIMEOUT_SECONDS = 5.0
# A single slow send is often just queueing behind other chunks during a brief
# network stall, not a dead connection. Only declare the transport dead after
# several consecutive timeouts; any successful send resets the count.
MAX_CONSECUTIVE_SEND_TIMEOUTS = 3

# Do not rely on each Live model's changing VAD defaults.  A 600 ms pause is
# long enough to preserve natural thinking pauses while still making the
# patient answer promptly after the learner finishes speaking.  High start/end
# sensitivity also helps quieter laptop microphones and rooms with steady
# background noise, where the level meter can move but the server may otherwise
# never commit a speech turn.
VAD_SILENCE_DURATION_MS = 600
VAD_PREFIX_PADDING_MS = 100
LOCAL_TURN_END_SILENCE_MS = 900


class _AudioStreamEndDetector:
    """Observe local activity for diagnostics without gating provider audio.

    Gemini performs the authoritative VAD. This observer is advisory only: a
    quiet microphone must never cause captured PCM to be discarded.
    """

    def __init__(self, sample_rate: int = AUDIO_SAMPLE_RATE):
        self.sample_rate = sample_rate
        self.noise_floor = 80.0
        self.speech_ms = 0.0
        self.silence_ms = 0.0
        self.armed = False

    @staticmethod
    def _rms(chunk: bytes) -> float:
        usable = chunk[:len(chunk) - (len(chunk) % 2)]
        if not usable:
            return 0.0
        samples = array.array("h")
        samples.frombytes(usable)
        return (sum(sample * sample for sample in samples) / len(samples)) ** 0.5

    def feed(self, chunk: bytes) -> bool:
        sample_count = len(chunk) // 2
        chunk_ms = (sample_count * 1000.0 / self.sample_rate) if sample_count else 0.0
        rms = self._rms(chunk)

        if not self.armed:
            start_threshold = max(300.0, self.noise_floor * 3.0)
            if rms >= start_threshold:
                self.speech_ms += chunk_ms
                if self.speech_ms >= 100.0:
                    self.armed = True
                    self.silence_ms = 0.0
            else:
                self.speech_ms = 0.0
                # Learn the room level only while no speech turn is active.
                self.noise_floor = self.noise_floor * 0.95 + rms * 0.05
            return False

        silence_threshold = max(300.0, self.noise_floor * 2.0)
        if rms <= silence_threshold:
            self.silence_ms += chunk_ms
        else:
            self.silence_ms = 0.0

        if self.silence_ms < LOCAL_TURN_END_SILENCE_MS:
            return False

        self.armed = False
        self.speech_ms = 0.0
        self.silence_ms = 0.0
        return True

    def reset_turn(self) -> None:
        self.armed = False
        self.speech_ms = 0.0
        self.silence_ms = 0.0

# Live models come and go (gemini-2.0-flash-live-001 was retired); try these in
# order. The "-latest" alias is maintained by Google and should track the
# current native-audio live model. GEMINI_LIVE_MODEL in .env overrides.
CANDIDATE_LIVE_MODELS = [
    "gemini-3.1-flash-live-preview",
    "gemini-2.5-flash-native-audio-latest",
    "gemini-2.0-flash-live-001",
]


def _is_model_unavailable_or_exhausted(exc: Exception) -> bool:
    msg = str(exc).lower()
    return ("is not found" in msg or 
            "not supported for bidigeneratecontent" in msg or
            "429" in msg or 
            "resourceexhausted" in msg or 
            "quota" in msg)


def _is_normal_closure(exc: Exception) -> bool:
    """True for a clean websocket close (code 1000), which the genai SDK
    surfaces as an exception even when WE initiated the close."""
    if exc.__class__.__name__ == "ConnectionClosedOK":
        return True
    return str(exc).strip().startswith("1000")


def _build_live_config(types, system_prompt: str, voice_config: dict):
    """Build the setup message separately so VAD behavior is regression-tested."""
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                disabled=False,
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                prefix_padding_ms=VAD_PREFIX_PADDING_MS,
                silence_duration_ms=VAD_SILENCE_DURATION_MS,
            )
        ),
        system_instruction=types.Content(
            parts=[types.Part(text=system_prompt)],
            role="user",
        ),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                    voice_name=voice_config.get("voice_name", "Puck")
                )
            )
        ),
    )


class GeminiLiveClient(VoiceClient):
    # Gemini Live: microphone in at 16 kHz, model speech out at 24 kHz (PCM16 mono).
    INPUT_SAMPLE_RATE = 16000
    OUTPUT_SAMPLE_RATE = 24000

    def __init__(self, ui_queue: queue.Queue):
        super().__init__(ui_queue)
        self._session = None
        self._client = None
        self._turn_index = 0
        self._running = False
        self._stream_end_detector = _AudioStreamEndDetector()
        # PortAudio schedules one coroutine per chunk. Serialize websocket
        # writes so a manual stream-end can never overtake adjacent audio.
        self._send_lock = asyncio.Lock()
        self._transport_failed = False
        self._input_chunks_since_turn = 0
        self._input_bytes_since_turn = 0
        self._input_peak_rms = 0.0
        self._local_activity_seen = False
        self._pending_audio_sends = 0
        self._max_pending_audio_sends = 0
        self._max_send_latency_ms = 0
        self._consecutive_send_timeouts = 0

    async def connect(self, system_prompt: str, voice_config: dict) -> None:
        try:
            from google import genai
            from google.genai import types
        except ImportError:
            self.emit({"type": "error", "message": "google-genai package not installed. Run: pip install google-genai"})
            self.emit({"type": "session_end"})
            return

        api_key = os.environ.get("GEMINI_API_KEY", "")
        if not api_key:
            self.emit({"type": "error", "message": "GEMINI_API_KEY not set. Check .env or Preferences."})
            self.emit({"type": "session_end"})
            return

        self._client = genai.Client(api_key=api_key)

        # Gemini Live allows exactly ONE response modality. We use AUDIO for the
        # spoken patient and request transcription of BOTH directions so the full
        # conversation (student + patient) is captured as text for the DB and the
        # post-session analysis. Without these transcription configs the student's
        # turns would never be recorded.
        config = _build_live_config(types, system_prompt, voice_config)

        self._running = True
        last_exc: Exception | None = None
        for model in self._candidate_models():
            attempt = 0
            while True:
                try:
                    async with self._client.aio.live.connect(model=model, config=config) as session:
                        self._session = session
                        self._transport_failed = False
                        self._stream_end_detector.reset_turn()
                        self._reset_input_observation()
                        self.emit({"type": "status", "text": f"Connected to Gemini Live ({model})"})
                        self.emit({"type": "model_used", "phase": "voice", "model": model})
                        self._emit_diag("connected", model=model)
                        # Optional AI-first kickoff (e.g. the interviewer greets the
                        # candidate). Sent as a text client turn, so it never appears
                        # in the audio input transcription / saved transcript.
                        kickoff = voice_config.get("kickoff_text")
                        if kickoff:
                            await session.send_realtime_input(text=kickoff)
                        await self._receive_loop()
                    return
                except Exception as exc:
                    if _is_model_unavailable_or_exhausted(exc):
                        last_exc = exc
                        break  # this model is gone/unsupported/rate-limited — try the next one
                    if attempt < RECONNECT_ATTEMPTS and self._running:
                        attempt += 1
                        self.emit({"type": "status", "text": f"Reconnecting… ({exc})"})
                        await asyncio.sleep(1.5)
                        continue
                    self.emit({"type": "error", "message": f"Gemini connection failed: {exc}"})
                    self.emit({"type": "session_end"})
                    return

        self.emit({
            "type": "error",
            "message": (
                "No usable Gemini Live model found for this API key. "
                f"Last error: {last_exc}\n"
                "You can pin one with GEMINI_LIVE_MODEL=<model-name> in .env."
            ),
        })
        self.emit({"type": "session_end"})

    def _candidate_models(self) -> list:
        """Live model names to try, best first.

        Order: .env override → known-good candidates → whatever the API says
        currently supports bidiGenerateContent (so a retired model name can
        never permanently brick voice sessions).
        """
        candidates = []
        override = os.environ.get("GEMINI_LIVE_MODEL", "").strip()
        if override:
            candidates.append(override)
        candidates.extend(CANDIDATE_LIVE_MODELS)
        try:
            for m in self._client.models.list():
                actions = getattr(m, "supported_actions", None) or []
                name = (m.name or "").removeprefix("models/")
                if ("bidiGenerateContent" in actions and name not in candidates
                        and "translate" not in name):
                    candidates.append(name)
        except Exception:
            pass  # listing is best-effort; static candidates remain
        return candidates

    async def _receive_loop(self) -> None:
        user_buffer = ""        # student speech (input transcription)
        assistant_buffer = ""   # patient speech (output transcription)
        input_transcription_seen = False
        response_started = False
        try:
            # session.receive() iterates ONE model turn and stops at
            # turn_complete, so it must be re-entered for every turn —
            # otherwise the session dies after the first exchange.
            while self._running:
                async for response in self._session.receive():
                    if not self._running:
                        break

                    sc = response.server_content
                    turn_complete = False
                    interrupted = False
                    if sc is not None:
                        if sc.input_transcription and sc.input_transcription.text:
                            if not input_transcription_seen:
                                input_transcription_seen = True
                                self._emit_diag("server_input_transcription_started")
                            user_buffer += sc.input_transcription.text
                        if sc.output_transcription and sc.output_transcription.text:
                            if not response_started:
                                response_started = True
                                self._emit_diag("server_response_started", source="transcription")
                            assistant_buffer += sc.output_transcription.text

                        turn_complete = bool(sc.turn_complete)
                        interrupted = bool(getattr(sc, "interrupted", False))
                        if interrupted:
                            # Google explicitly requires discarding buffered
                            # model audio as soon as interruption is reported.
                            # A partial output transcript must not leak into the
                            # replacement response either.
                            assistant_buffer = ""
                            self._emit_diag("server_interrupted")
                            self.emit({"type": "audio_interrupted"})

                        if turn_complete:
                            self._emit_diag(
                                "server_turn_complete",
                                has_input=bool(user_buffer.strip()),
                                has_output=bool(assistant_buffer.strip() or response_started),
                                reason=str(getattr(sc, "turn_complete_reason", "") or "")[:40],
                                pending_sends=self._pending_audio_sends,
                                max_pending_sends=self._max_pending_audio_sends,
                                max_send_latency_ms=self._max_send_latency_ms,
                            )
                            # Emit the student's turn first, then the patient's reply,
                            # so transcript ordering matches the real exchange.
                            if user_buffer.strip():
                                self.emit({
                                    "type": "transcript",
                                    "role": "user",
                                    "turn_index": self._turn_index,
                                    "text": user_buffer.strip(),
                                })
                                self._turn_index += 1
                                user_buffer = ""
                            if assistant_buffer.strip():
                                self.emit({
                                    "type": "transcript",
                                    "role": "patient",
                                    "turn_index": self._turn_index,
                                    "text": assistant_buffer.strip(),
                                })
                                self._turn_index += 1
                                assistant_buffer = ""

                    if response.data and not interrupted:
                        if not response_started:
                            response_started = True
                            self._emit_diag("server_response_started", source="audio")
                        self.emit({"type": "audio_out", "data": response.data})
                    if turn_complete:
                        # Emitted after the final audio chunk so the UI can
                        # release one complete buffered turn for gap-free local
                        # time stretching.
                        self.emit({"type": "audio_turn_done"})
                        input_transcription_seen = False
                        response_started = False
                        self._stream_end_detector.reset_turn()
                        self._reset_input_observation()

                    go_away = getattr(response, "go_away", None)
                    if go_away is not None:
                        self._emit_diag(
                            "server_go_away",
                            time_left=str(getattr(go_away, "time_left", "") or "")[:40],
                        )

        except Exception as exc:
            if not self._running or _is_normal_closure(exc):
                # We closed the session (End & Analyze) or the server closed it
                # cleanly — not an error.
                self.emit({"type": "status", "text": "Gemini session closed"})
                self.emit({"type": "session_end"})
                return
            self.emit({"type": "error", "message": f"Gemini receive error: {exc}\n{traceback.format_exc()}"})
            self.emit({"type": "session_end"})

        finally:
            if user_buffer.strip():
                self.emit({
                    "type": "transcript",
                    "role": "user",
                    "turn_index": self._turn_index,
                    "text": user_buffer.strip() + " [interrupted]",
                })
                self._turn_index += 1

    def _emit_diag(self, event: str, **details) -> None:
        self.emit({"type": "voice_diag", "event": event, **details})

    def input_activity_snapshot(self) -> dict:
        """Mic input observed since the last committed server turn.

        Read from the Tk thread when the user presses Send turn, so the UI can
        distinguish "spoke but got no answer" from "nothing was heard at all"
        (plain attribute reads — safe across threads). Advisory only, like the
        local end detector it is based on: it must never gate what is sent.
        """
        return {
            "local_activity": self._local_activity_seen,
            "peak_rms": self._input_peak_rms,
            "chunks": self._input_chunks_since_turn,
        }

    def _reset_input_observation(self) -> None:
        self._input_chunks_since_turn = 0
        self._input_bytes_since_turn = 0
        self._input_peak_rms = 0.0
        self._local_activity_seen = False
        self._max_pending_audio_sends = self._pending_audio_sends
        self._max_send_latency_ms = 0

    def _observe_input_chunk(self, chunk: bytes) -> None:
        rms = self._stream_end_detector._rms(chunk)
        self._input_chunks_since_turn += 1
        self._input_bytes_since_turn += len(chunk)
        self._input_peak_rms = max(self._input_peak_rms, rms)
        was_armed = self._stream_end_detector.armed
        local_end = self._stream_end_detector.feed(chunk)
        if not was_armed and self._stream_end_detector.armed:
            self._local_activity_seen = True
            self._emit_diag(
                "local_activity_started",
                peak_rms=int(self._input_peak_rms),
                chunks=self._input_chunks_since_turn,
            )
        if local_end:
            self._emit_diag(
                "local_activity_ended",
                peak_rms=int(self._input_peak_rms),
                chunks=self._input_chunks_since_turn,
            )

    async def _send_with_timeout(self, **kwargs) -> bool:
        async def _send_locked() -> bool:
            async with self._send_lock:
                if not (self._session and self._running) or self._transport_failed:
                    return False
                await self._session.send_realtime_input(**kwargs)
                return True

        return await asyncio.wait_for(_send_locked(), timeout=SEND_TIMEOUT_SECONDS)

    def _fail_transport(self, operation: str, exc: Exception) -> None:
        if self._transport_failed:
            return
        self._transport_failed = True
        self._running = False
        self._emit_diag(
            "transport_failed",
            operation=operation,
            error_type=exc.__class__.__name__,
        )
        self.emit({
            "type": "error",
            "message": f"Gemini {operation} failed ({exc.__class__.__name__}). The voice session will close.",
        })
        self.emit({"type": "session_end"})

    async def send_audio_chunk(self, chunk: bytes) -> None:
        if not (self._session and self._running) or self._transport_failed:
            return
        self._pending_audio_sends += 1
        self._max_pending_audio_sends = max(
            self._max_pending_audio_sends,
            self._pending_audio_sends,
        )
        started = time.monotonic()
        try:
            from google.genai import types
            self._observe_input_chunk(chunk)
            # Always forward captured PCM. Server VAD is authoritative; the
            # local observer must never suppress quiet speech.
            await self._send_with_timeout(
                audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
            )
            self._consecutive_send_timeouts = 0
        except asyncio.TimeoutError:
            # Likely backpressure (queued behind other chunks during a brief
            # network stall), not a dead socket — drop this one chunk and keep
            # going. Only a run of these in a row means the transport is gone.
            self._consecutive_send_timeouts += 1
            self._emit_diag(
                "audio_send_timeout",
                consecutive=self._consecutive_send_timeouts,
            )
            if self._running and self._consecutive_send_timeouts >= MAX_CONSECUTIVE_SEND_TIMEOUTS:
                self._fail_transport("audio send", asyncio.TimeoutError(
                    f"{MAX_CONSECUTIVE_SEND_TIMEOUTS} consecutive send timeouts"
                ))
        except Exception as exc:
            if self._running and not _is_normal_closure(exc):
                self._fail_transport("audio send", exc)
        finally:
            latency_ms = int((time.monotonic() - started) * 1000)
            self._max_send_latency_ms = max(self._max_send_latency_ms, latency_ms)
            self._pending_audio_sends = max(0, self._pending_audio_sends - 1)

    async def end_input_turn(self) -> bool:
        """Finish the current mic stream immediately (button/Space fallback)."""
        if not (self._session and self._running) or self._transport_failed:
            self._emit_diag("manual_stream_end_rejected", reason="transport_not_running")
            return False
        try:
            self._emit_diag(
                "manual_stream_end_started",
                chunks=self._input_chunks_since_turn,
                bytes=self._input_bytes_since_turn,
                peak_rms=int(self._input_peak_rms),
                local_activity=self._local_activity_seen,
                pending_sends=self._pending_audio_sends,
                max_pending_sends=self._max_pending_audio_sends,
                max_send_latency_ms=self._max_send_latency_ms,
            )
            sent = await self._send_with_timeout(audio_stream_end=True)
            if not sent:
                self._emit_diag("manual_stream_end_rejected", reason="transport_not_running")
                return False
            self._emit_diag("manual_stream_end_sent")
            # Gemini permits the next PCM chunk immediately after
            # audioStreamEnd; never close a client-side audio gate here.
            return True
        except Exception as exc:
            if self._running and not _is_normal_closure(exc):
                self._fail_transport("turn-end send", exc)
            return False

    async def close(self) -> None:
        self._running = False
        if self._session:
            try:
                await self._session.close()
            except Exception:
                pass
        self.emit({"type": "status", "text": "Gemini session closed"})
