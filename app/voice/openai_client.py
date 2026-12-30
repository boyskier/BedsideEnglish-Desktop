import asyncio
import contextlib
import base64
import inspect
import json
import os
import queue
import traceback

from app.voice import reconnect_policy
from app.voice.base_client import VoiceClient
from app.voice.scene_transition import NARRATOR_ROLE

#: Bound on the WebSocket upgrade (ledger LOG-39). Matches Android's
#: SOCKET_UPGRADE_TIMEOUT_MILLIS; there is no separate setup wait here because
#: this client does not block on `session.updated` before streaming.
CONNECT_TIMEOUT_SECONDS = 10.0

# Retry count and backoff now come from app/voice/reconnect_policy.py (LOG-29g).


class OpenAIRealtimeClient(VoiceClient):
    # OpenAI Realtime uses 24 kHz PCM16 mono in both directions.
    INPUT_SAMPLE_RATE = 24000
    OUTPUT_SAMPLE_RATE = 24000

    def __init__(self, ui_queue: queue.Queue):
        super().__init__(ui_queue)
        self._ws = None
        self._turn_index = 0
        self._running = False
        self._assistant_buffer = ""
        self._user_buffer = ""
        self._response_active = False
        self._discard_current_output = False
        self._current_output_speed = 1.0
        self._pending_output_speed = None
        # Which model actually connected — usage records must name it.
        self._active_model = ""
        # The AI-first opener is a one-time event, not a per-connect one.
        self._kickoff_sent = False

    @staticmethod
    def _clamp_output_speed(speed: float) -> float:
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            speed = 1.0
        return min(1.5, max(0.25, speed))

    @classmethod
    def build_session_config(cls, system_prompt: str, voice_config: dict, model: str) -> dict:
        """Current Realtime session schema (nested audio input/output)."""
        speed = cls._clamp_output_speed(voice_config.get("provider_speed", 1.0))
        # ISO-639-1 hint for the learner's speech transcription
        # (`voice_config["transcription_language"]`), or absent/blank to let the
        # model detect it. Only the Korean CPX track sets it ("ko"); every English
        # mode leaves it out, so their session config is byte-for-byte unchanged.
        transcription: dict = {"model": "gpt-4o-mini-transcribe"}
        language = voice_config.get("transcription_language")
        if isinstance(language, str) and language.strip():
            transcription["language"] = language
        return {
            "type": "realtime",
            "model": model,
            "output_modalities": ["audio"],
            "instructions": system_prompt,
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": 24000},
                    "transcription": transcription,
                    "turn_detection": {
                        "type": "server_vad",
                        "threshold": 0.5,
                        "prefix_padding_ms": 300,
                        "silence_duration_ms": 500,
                    },
                },
                "output": {
                    "format": {"type": "audio/pcm", "rate": 24000},
                    "voice": voice_config.get("voice_name", "marin"),
                    "speed": speed,
                },
            },
        }

    @staticmethod
    def _websocket_header_kwargs(connect_fn, headers: dict) -> dict:
        """Support both websockets 12/13 and the newer 14+ client API."""
        try:
            parameters = inspect.signature(connect_fn).parameters
        except (TypeError, ValueError):
            parameters = {}
        key = "additional_headers" if "additional_headers" in parameters else "extra_headers"
        return {key: headers}

    async def connect(self, system_prompt: str, voice_config: dict) -> None:
        import websockets

        api_key = os.environ.get("OPENAI_API_KEY", "")
        if not api_key:
            self.emit({"type": "error", "message": "OPENAI_API_KEY not set. Check .env or Preferences."})
            self.emit({"type": "session_end"})
            return

        model = os.environ.get("OPENAI_REALTIME_MODEL", "gpt-realtime-2.1").strip()
        url = f"wss://api.openai.com/v1/realtime?model={model}"
        headers = {
            "Authorization": f"Bearer {api_key}",
        }

        self._current_output_speed = self._clamp_output_speed(
            voice_config.get("provider_speed", 1.0)
        )

        self._running = True
        attempt = 0
        while True:
            try:
                header_kwargs = self._websocket_header_kwargs(websockets.connect, headers)
                async with contextlib.AsyncExitStack() as stack:
                    # Bound the upgrade only, not the session: a server that
                    # accepts the TCP connection and never completes the
                    # WebSocket handshake would otherwise leave the learner on
                    # "Connecting…" with nothing to cancel (ledger LOG-39).
                    ws = await asyncio.wait_for(
                        stack.enter_async_context(
                            websockets.connect(url, **header_kwargs)),
                        timeout=CONNECT_TIMEOUT_SECONDS,
                    )
                    self._ws = ws
                    await self._send_event({
                        "type": "session.update",
                        "session": self.build_session_config(system_prompt, voice_config, model),
                    })
                    self.emit({"type": "status", "text": "Connected to OpenAI Realtime"})
                    self._active_model = model
                    self.emit({"type": "model_used", "phase": "voice", "model": model})
                    # Optional AI-first kickoff (e.g. the interviewer greets the
                    # candidate): inject a hidden text turn and request a response.
                    # Once per session, never on a reconnect: this is the
                    # one-time "model speaks first" opener, and a dropped socket
                    # mid-interview would otherwise have the interviewer greet
                    # the candidate a second time.
                    kickoff = voice_config.get("kickoff_text")
                    if kickoff and not self._kickoff_sent:
                        self._kickoff_sent = True
                        await self._send_event({
                            "type": "conversation.item.create",
                            "item": {
                                "type": "message",
                                "role": "user",
                                "content": [{"type": "input_text", "text": kickoff}],
                            },
                        })
                        await self._send_event({"type": "response.create"})
                    await self._receive_loop()
                break
            except Exception as exc:
                normal = exc.__class__.__name__ == "ConnectionClosedOK"
                if reconnect_policy.should_retry(attempt, self._running, normal):
                    attempt += 1
                    self.emit({
                        "type": "status",
                        "text": reconnect_policy.attempt_status(attempt),
                    })
                    await asyncio.sleep(
                        reconnect_policy.delay_before_attempt(attempt) / 1000.0)
                    continue
                if normal:
                    self.emit({"type": "status", "text": "OpenAI session closed"})
                else:
                    # The learner-facing line says what survived; the technical
                    # detail goes to the diagnostic channel, which is where the
                    # error tracker and the bug reports read from.
                    self.emit({
                        "type": "voice_diag",
                        "event": "connect_failed",
                        "error_type": exc.__class__.__name__,
                        "attempts": attempt,
                    })
                    self.emit({
                        "type": "error",
                        "message": reconnect_policy.exhausted_status(),
                    })
                self.emit({"type": "session_end"})
                break

    async def _receive_loop(self) -> None:
        try:
            async for raw in self._ws:
                if not self._running:
                    break
                event = json.loads(raw)
                etype = event.get("type", "")

                if etype == "response.created":
                    # The official speed field may only change between model
                    # turns. Mark the response active before its first audio
                    # delta so a slider movement cannot race that boundary.
                    self._response_active = True
                    self._discard_current_output = False
                    self.emit({"type": "audio_turn_started"})

                elif etype in ("response.output_audio_transcript.delta", "response.audio_transcript.delta"):
                    if not self._discard_current_output:
                        self._assistant_buffer += event.get("delta", "")

                elif etype in ("response.output_audio_transcript.done", "response.audio_transcript.done"):
                    text = (
                        "" if self._discard_current_output
                        else event.get("transcript", self._assistant_buffer).strip()
                    )
                    if text:
                        self.emit({
                            "type": "transcript",
                            "role": "patient",
                            "turn_index": self._turn_index,
                            "text": text,
                        })
                        self._turn_index += 1
                    self._assistant_buffer = ""

                elif etype == "conversation.item.input_audio_transcription.completed":
                    text = event.get("transcript", "").strip()
                    if text:
                        self.emit({
                            "type": "transcript",
                            "role": "user",
                            "turn_index": self._turn_index,
                            "text": text,
                        })
                        self._turn_index += 1

                elif etype in ("response.output_audio.delta", "response.audio.delta"):
                    self._response_active = True
                    audio_b64 = event.get("delta", "")
                    if audio_b64 and not self._discard_current_output:
                        self.emit({"type": "audio_out", "data": base64.b64decode(audio_b64)})

                elif etype in ("response.output_audio.done", "response.audio.done"):
                    if not self._discard_current_output:
                        self.emit({"type": "audio_turn_done"})

                elif etype == "input_audio_buffer.speech_started" and self._response_active:
                    # WebSocket clients own their local playback buffer. When
                    # server VAD detects barge-in, stop queued model audio and
                    # ignore any deltas already in flight for the cancelled
                    # response.
                    self._discard_current_output = True
                    self._assistant_buffer = ""
                    self.emit({"type": "audio_interrupted"})

                elif etype == "response.done":
                    self._response_active = False
                    self._discard_current_output = False
                    # The provider's own count for the response it just finished.
                    # Without it the session is priced by reconstruction rather
                    # than by what OpenAI actually billed (ledger LOG-22/29e).
                    self._emit_usage(event)
                    await self._apply_pending_output_speed()

                elif etype == "error":
                    err = event.get("error", {})
                    self.emit({"type": "error", "message": f"OpenAI error: {err.get('message', str(err))}"})

        except Exception as exc:
            if not self._running or exc.__class__.__name__ == "ConnectionClosedOK":
                # We closed the socket (End & Analyze) or it closed cleanly.
                self.emit({"type": "status", "text": "OpenAI session closed"})
                self.emit({"type": "session_end"})
                return
            # A drop the learner did not ask for. Re-raised so connect()'s loop
            # can back off and reconnect rather than ending a conversation the
            # network interrupted (ledger LOG-29g). Unlike Gemini there is no
            # server-side resumption here, so the reconnected session starts
            # with a fresh model context — the transcript on disk is unaffected.
            self.emit({
                "type": "voice_diag",
                "event": "receive_dropped",
                "error_type": exc.__class__.__name__,
            })
            raise

    def _emit_usage(self, event: dict) -> None:
        """Forward one completed response's billable counts, if the frame has any."""
        from app.voice.voice_api_usage import parse_openai_realtime_usage

        try:
            usage = parse_openai_realtime_usage(event, self._active_model or "")
        except Exception:
            # A billing count must never end a session: a missing record costs
            # an estimate, a raised exception costs the learner their words.
            return
        if usage is not None:
            self.emit({"type": "usage", "usage": usage})

    async def send_text(self, text: str) -> None:
        """Send one typed learner turn, then ask the model to answer it.

        Two frames, as in Kotlin's `textTurnFrames`: the conversation item is
        the learner's turn, and `response.create` is what makes the model reply
        now rather than waiting for another VAD boundary.
        """
        message = (text or "").strip()
        if not message or not self._running or self._ws is None:
            return
        await self._send_event({
            "type": "conversation.item.create",
            "item": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": message}],
            },
        })
        await self._send_event({"type": "response.create"})

    async def seed_history(self, turns=None) -> bool:
        """Add turns to the conversation as inert history — no reply is requested.

        Port of Kotlin's `OpenAIRealtimeClient.seedHistory`: one
        `conversation.item.create` per non-blank `(role, text)` turn and,
        deliberately, no `response.create`. The learner and the app's narrator
        ride the user side (`input_text`); everything else is the assistant's
        (`output_text`). Free Talk's brevity guard uses this to slip a stage note
        into context without making the partner answer it.
        """
        history = [(role, text) for role, text in (turns or []) if (text or "").strip()]
        if not history or not self._running or self._ws is None:
            return False
        for role, text in history:
            user_side = role in ("user", "doctor", NARRATOR_ROLE)
            await self._send_event({
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "user" if user_side else "assistant",
                    "content": [{
                        "type": "input_text" if user_side else "output_text",
                        "text": text,
                    }],
                },
            })
        return True

    async def end_input_turn(self) -> bool:
        """Commit the live microphone buffer and ask for an answer now.

        A manual commit is valid even with server VAD configured: the commit
        creates the user audio item and its transcription, and `response.create`
        is the separate request to answer instead of waiting for another VAD
        boundary. This is the escape hatch for noisy rooms and VAD misses, and
        it was previously Gemini-only on the desktop.
        """
        if not self._running or self._ws is None:
            return False
        await self._send_event({"type": "input_audio_buffer.commit"})
        await self._send_event({"type": "response.create"})
        return True

    async def _send_event(self, event: dict) -> None:
        if self._ws:
            await self._ws.send(json.dumps(event))

    async def request_output_speed(self, speed: float) -> None:
        """Apply official server speed at the next legal turn boundary."""
        self._pending_output_speed = self._clamp_output_speed(speed)
        if not self._response_active:
            await self._apply_pending_output_speed()

    async def _apply_pending_output_speed(self) -> None:
        if self._pending_output_speed is None or not self._ws or not self._running:
            return
        speed = self._pending_output_speed
        await self._send_event({
            "type": "session.update",
            "session": {
                "type": "realtime",
                "audio": {"output": {"speed": speed}},
            },
        })
        self._pending_output_speed = None
        self._current_output_speed = speed
        self.emit({
            "type": "status",
            "text": f"OpenAI speed {speed:.2f}× will apply from the next turn",
        })

    async def send_audio_chunk(self, chunk: bytes) -> None:
        if self._ws and self._running:
            try:
                await self._send_event({
                    "type": "input_audio_buffer.append",
                    "audio": base64.b64encode(chunk).decode(),
                })
            except Exception as exc:
                self.emit({"type": "error", "message": f"OpenAI send error: {exc}"})

    async def close(self) -> None:
        self._running = False
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
        self.emit({"type": "status", "text": "OpenAI session closed"})
