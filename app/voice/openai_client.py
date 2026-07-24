import asyncio
import base64
import inspect
import json
import os
import queue
import traceback

from app.voice.base_client import VoiceClient

RECONNECT_ATTEMPTS = 1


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
        return {
            "type": "realtime",
            "model": model,
            "output_modalities": ["audio"],
            "instructions": system_prompt,
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": 24000},
                    "transcription": {"model": "gpt-4o-mini-transcribe"},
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
        for attempt in range(RECONNECT_ATTEMPTS + 1):
            try:
                header_kwargs = self._websocket_header_kwargs(websockets.connect, headers)
                async with websockets.connect(url, **header_kwargs) as ws:
                    self._ws = ws
                    await self._send_event({
                        "type": "session.update",
                        "session": self.build_session_config(system_prompt, voice_config, model),
                    })
                    self.emit({"type": "status", "text": "Connected to OpenAI Realtime"})
                    self.emit({"type": "model_used", "phase": "voice", "model": model})
                    # Optional AI-first kickoff (e.g. the interviewer greets the
                    # candidate): inject a hidden text turn and request a response.
                    kickoff = voice_config.get("kickoff_text")
                    if kickoff:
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
                if attempt < RECONNECT_ATTEMPTS and self._running:
                    self.emit({"type": "status", "text": f"Reconnecting… ({exc})"})
                    await asyncio.sleep(1.5)
                else:
                    self.emit({"type": "error", "message": f"OpenAI connection failed: {exc}"})
                    self.emit({"type": "session_end"})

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
            self.emit({"type": "error", "message": f"OpenAI receive error: {exc}\n{traceback.format_exc()}"})
            self.emit({"type": "session_end"})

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
