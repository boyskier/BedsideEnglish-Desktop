import asyncio
import contextlib
import array
import json
import os
import queue
import time
import traceback

from app.analysis.safety_disclaimer_filter import DISCLAIMER_WATCH_CHARS, is_disclaimer_onset
from app.voice import reconnect_policy
from app.voice import scene_transition
from app.voice.base_client import VoiceClient
from app.voice.scene_transition import NARRATOR_ROLE

AUDIO_SAMPLE_RATE = 16000
AUDIO_CHANNELS = 1
# Retry count and backoff now come from app/voice/reconnect_policy.py, which
# reads the shared schedule in session_safety (ledger LOG-29g).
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
#: How long one candidate model gets to produce a usable session (ledger LOG-39).
#: Android splits this into a 10s socket-upgrade watchdog plus an 8s setup
#: watchdog; the SDK does both inside one call here, so the desktop bounds the
#: pair with their sum and is no more impatient than the phone.
#:
#: The failure this exists for is silence, not refusal: a server that accepts the
#: socket and never answers the setup message leaves the learner on "Connecting…"
#: forever, because the candidate-model fallback only ever fired on exceptions.
CONNECT_TIMEOUT_SECONDS = 18.0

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


def _build_live_config(types, system_prompt: str, voice_config: dict,
                       resumption_handle: str | None = None,
                       scene_transitions_active: bool = False):
    """Build the setup message separately so VAD behavior is regression-tested.

    ``scene_transitions_active`` declares the Survival "Advanced Beta"
    function tool (ledger UI-30 / LOG-13's only live consumer). Every ordinary
    session leaves it False, so the setup message is byte-for-byte what it
    always was.
    """
    tools = scene_transition.tools_declaration(non_blocking=True) if scene_transitions_active else None
    return types.LiveConnectConfig(
        tools=tools,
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
            **({'language_code': voice_config['speech_language']} if voice_config.get('speech_language') else {}),
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                    voice_name=voice_config.get("voice_name", "Puck")
                )
            )
        ),
        # Lets a Live session run well past the default context-bound duration
        # cap: the server compresses older turns instead of dropping the
        # connection. This is the actual fix for long Survival "hangout"
        # conversations (10-20+ minutes), which otherwise end mid-sentence with
        # a server close the learner reads as the app crashing.
        context_window_compression=types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow(),
        ),
        # Restores the prior turn history server-side on a mid-session
        # reconnect instead of handing the model a blank context. An empty
        # config (no handle) still opts into receiving update events, so the
        # very first connect of a session earns a handle for a later one —
        # without it a reconnect gives the learner a patient who has forgotten
        # the whole conversation, which is worse than ending the session.
        session_resumption=types.SessionResumptionConfig(
            handle=resumption_handle or None,
        ),
    )



def _usage_metadata_to_dict(usage_metadata) -> dict:
    """SDK usage object → the wire-shaped dict `parse_gemini_live_usage` reads.

    The Python SDK exposes snake_case attributes over the same JSON Android
    parses directly, so this is a rename, not a reinterpretation. Written by
    hand rather than through `model_dump(by_alias=True)` because only these
    fields are billable and a schema addition should not silently change what
    gets counted.
    """
    def detail_list(attr: str) -> list:
        out = []
        for detail in getattr(usage_metadata, attr, None) or []:
            modality = getattr(detail, "modality", None)
            out.append({
                "modality": getattr(modality, "name", None) or str(modality or ""),
                "tokenCount": getattr(detail, "token_count", 0) or 0,
            })
        return out

    def count(attr: str):
        return getattr(usage_metadata, attr, None)

    metadata = {
        "promptTokensDetails": detail_list("prompt_tokens_details"),
        "responseTokensDetails": detail_list("response_tokens_details"),
        "cacheTokensDetails": detail_list("cache_tokens_details"),
        "toolUsePromptTokensDetails": detail_list("tool_use_prompt_tokens_details"),
    }
    for wire, attr in (
        ("promptTokenCount", "prompt_token_count"),
        ("responseTokenCount", "response_token_count"),
        ("candidatesTokenCount", "candidates_token_count"),
        ("cachedContentTokenCount", "cached_content_token_count"),
        ("toolUsePromptTokenCount", "tool_use_prompt_token_count"),
        ("thoughtsTokenCount", "thoughts_token_count"),
        ("totalTokenCount", "total_token_count"),
    ):
        value = count(attr)
        if value is not None:
            metadata[wire] = value
    return metadata


def _tool_call_to_dict(tool_call) -> dict:
    """SDK ``LiveServerToolCall`` -> the wire-shaped dict `scene_transition.parse_tool_call` reads.

    Same rename-not-reinterpretation move as `_usage_metadata_to_dict`: the
    typed SDK object already carries `id`/`name`/`args` (args is already a
    plain dict), this just wraps them in the JSON shape the provider-agnostic
    parser (golden-tested against Kotlin) expects.
    """
    if tool_call is None:
        return {}
    calls = []
    for fc in (getattr(tool_call, "function_calls", None) or []):
        calls.append({
            "id": getattr(fc, "id", "") or "",
            "name": getattr(fc, "name", "") or "",
            "args": getattr(fc, "args", None) or {},
        })
    return {"toolCall": {"functionCalls": calls}}


def _tool_call_cancellation_to_dict(cancellation) -> dict:
    if cancellation is None:
        return {}
    ids = list(getattr(cancellation, "ids", None) or [])
    return {"toolCallCancellation": {"ids": ids}}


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
        # Which candidate actually connected — usage records must name it, not
        # the one that was requested and refused.
        self._active_model = ""
        # The AI-first opener is a one-time event, not a per-connect one.
        self._kickoff_sent = False
        # Server-issued handle that lets a reconnect resume the same
        # conversation instead of starting the model with a blank context.
        self._resumption_handle = ""
        # This client's own transcript, replayed when a reconnect lands on a
        # session the server did not resume.
        self._recent_turns: list[tuple[str, str]] = []

        # Survival "Advanced Beta" scene transitions (ledger UI-30 / LOG-13).
        # Every ordinary session leaves these at their initial values forever:
        # nothing outside connect()/_receive_loop's scene-transition branches
        # writes them.
        self._scene_transitions_active = False
        self._scene_gate: scene_transition.SceneTransitionGate | None = None
        # id -> the proposal that id belongs to, so a decline/timeout/tool
        # response can be built without the UI round-tripping the whole object.
        self._scene_proposals: dict[str, scene_transition.SceneTransitionProposal] = {}
        # Set by switch_character() and consumed once by connect()'s retry loop:
        # (new_system_prompt, seed_turns, stage_direction, returning). Its mere
        # presence is what tells the exception handlers "this close was
        # deliberate, reconnect; don't end the session" — see the comment at
        # the except block in _receive_loop.
        self._character_switch: tuple[str, list[tuple[str, str]], str, bool] | None = None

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

        self._scene_transitions_active = bool(voice_config.get("scene_transition_enabled"))
        if self._scene_transitions_active and self._scene_gate is None:
            self._scene_gate = scene_transition.SceneTransitionGate()
            self._scene_gate.mark_session_start(int(time.monotonic() * 1000))

        # Gemini Live allows exactly ONE response modality. We use AUDIO for the
        # spoken patient and request transcription of BOTH directions so the full
        # conversation (student + patient) is captured as text for the DB and the
        # post-session analysis. Without these transcription configs the student's
        # turns would never be recorded.
        # Rebuilt per attempt: a reconnect carries the handle the server last
        # gave us, a first connect carries none.

        self._running = True
        last_exc: Exception | None = None
        for model in self._candidate_models():
            attempt = 0
            while True:
                try:
                    # A reconnect is any attempt after the first turn has been
                    # spoken; `resumed` is whether we had a handle to offer, which
                    # is the only signal the SDK gives that context could survive.
                    reconnecting = bool(self._recent_turns)
                    resumed = bool(self._resumption_handle)
                    config = _build_live_config(
                        types, system_prompt, voice_config, self._resumption_handle,
                        scene_transitions_active=self._scene_transitions_active)
                    async with contextlib.AsyncExitStack() as stack:
                        # Only the handshake is bounded, not the conversation:
                        # wrapping the whole `async with` would cut a healthy
                        # session off after eighteen seconds.
                        session = await asyncio.wait_for(
                            stack.enter_async_context(
                                self._client.aio.live.connect(model=model, config=config)),
                            timeout=CONNECT_TIMEOUT_SECONDS,
                        )
                        self._session = session
                        self._transport_failed = False
                        self._stream_end_detector.reset_turn()
                        self._reset_input_observation()
                        self.emit({"type": "status", "text": f"Connected to Gemini Live ({model})"})
                        self._active_model = model
                        self.emit({"type": "model_used", "phase": "voice", "model": model})
                        self._emit_diag("connected", model=model)
                        # Optional AI-first kickoff (e.g. the interviewer greets the
                        # candidate). Sent as a text client turn, so it never appears
                        # in the audio input transcription / saved transcript.
                        #
                        # Once per session, never on a reconnect: this is the
                        # one-time "model speaks first" opener, and a dropped
                        # socket mid-interview would otherwise have the
                        # interviewer greet the candidate a second time.
                        kickoff = voice_config.get("kickoff_text")
                        if kickoff and not self._kickoff_sent:
                            self._kickoff_sent = True
                            await session.send_realtime_input(text=kickoff)
                        elif reconnecting and not resumed:
                            if self._character_switch is not None:
                                # A deliberate scene-transition reconnect (ledger
                                # UI-30), not a network drop: seed the new/returning
                                # character with a digest of the scene, then hand
                                # them the stage direction that tells them to start
                                # talking about it. Order matters — see
                                # switch_character()'s docstring.
                                _, seed_turns, stage_direction, returning = self._character_switch
                                self._character_switch = None
                                if seed_turns:
                                    await self.seed_history(turns=seed_turns)
                                if stage_direction:
                                    await self.send_text(stage_direction)
                                self.emit({
                                    "type": "status",
                                    "text": "You're back — keep talking" if returning
                                    else "New person — keep talking",
                                })
                            else:
                                # A reconnect the server did not resume: the model is
                                # sitting in a brand-new context and would otherwise
                                # meet the learner mid-conversation with no idea what
                                # was said (ledger LOG-40).
                                await self.seed_history()
                        await self._receive_loop()
                    return
                except asyncio.TimeoutError:
                    # Silence, not refusal. Same response as a refusal: this
                    # candidate is not going to work, so move to the next one
                    # rather than waiting on it (LOG-39).
                    last_exc = TimeoutError(
                        f"{model} did not become usable within "
                        f"{CONNECT_TIMEOUT_SECONDS:.0f}s"
                    )
                    self._emit_diag("connect_timeout", model=model)
                    break
                except Exception as exc:
                    if self._character_switch is not None:
                        # switch_character() closed this session on purpose (ledger
                        # UI-30) — reconnect immediately with the new prompt rather
                        # than treating it as a dropped connection: no backoff, no
                        # attempt-budget charge, and never `_is_normal_closure`'s
                        # "end the session" path below.
                        system_prompt = self._character_switch[0]
                        attempt = 0
                        continue
                    if _is_model_unavailable_or_exhausted(exc):
                        last_exc = exc
                        break  # this model is gone/unsupported/rate-limited — try the next one
                    if reconnect_policy.should_retry(
                            attempt, self._running, _is_normal_closure(exc)):
                        attempt += 1
                        self.emit({
                            "type": "status",
                            "text": reconnect_policy.attempt_status(attempt),
                        })
                        self._emit_diag(
                            "reconnecting", attempt=attempt,
                            error_type=exc.__class__.__name__,
                        )
                        await asyncio.sleep(
                            reconnect_policy.delay_before_attempt(attempt) / 1000.0)
                        continue
                    if _is_normal_closure(exc):
                        self.emit({"type": "status", "text": "Gemini session closed"})
                        self.emit({"type": "session_end"})
                        return
                    self.emit({
                        "type": "error",
                        "message": reconnect_policy.exhausted_status(),
                    })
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
        spoken_this_turn = ""     # watched for a safety notice starting
        disclaimer_muted = False  # drop the rest of this turn's audio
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
                            if not disclaimer_muted and len(spoken_this_turn) < DISCLAIMER_WATCH_CHARS:
                                spoken_this_turn += sc.output_transcription.text
                                if is_disclaimer_onset(spoken_this_turn):
                                    disclaimer_muted = True
                                    self.emit({"type": "audio_interrupted"})
                                    self.emit({"type": "status", "text": "Gemini safety notice muted"})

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
                                self._remember_turn("user", user_buffer.strip())
                                self._turn_index += 1
                                user_buffer = ""
                            if assistant_buffer.strip():
                                self.emit({
                                    "type": "transcript",
                                    "role": "patient",
                                    "turn_index": self._turn_index,
                                    "text": assistant_buffer.strip(),
                                })
                                self._remember_turn("patient", assistant_buffer.strip())
                                self._turn_index += 1
                                assistant_buffer = ""

                    # The provider's own count for the response it just finished.
                    # Without this the session is priced by reconstructing context
                    # from audio duration (cost_tracker.estimate_gemini_live_cost),
                    # which exists only for sessions that report nothing.
                    self._emit_usage(getattr(response, "usage_metadata", None))

                    if response.data and not interrupted and not disclaimer_muted:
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
                        spoken_this_turn = ""
                        disclaimer_muted = False
                        self._stream_end_detector.reset_turn()
                        self._reset_input_observation()

                    resumption = getattr(response, "session_resumption_update", None)
                    if resumption is not None and getattr(resumption, "resumable", False):
                        handle = getattr(resumption, "new_handle", "") or ""
                        if handle:
                            self._resumption_handle = handle

                    go_away = getattr(response, "go_away", None)
                    if go_away is not None:
                        self._emit_diag(
                            "server_go_away",
                            time_left=str(getattr(go_away, "time_left", "") or "")[:40],
                        )

                    if self._scene_transitions_active:
                        tool_call = getattr(response, "tool_call", None)
                        if tool_call is not None:
                            await self._handle_scene_tool_call(tool_call)
                        cancellation = getattr(response, "tool_call_cancellation", None)
                        if cancellation is not None:
                            self._handle_scene_tool_call_cancellation(cancellation)

        except Exception as exc:
            if self._character_switch is not None:
                # switch_character() closed this session on purpose (ledger
                # UI-30). Re-raise so connect()'s retry loop reconnects with the
                # new character's prompt instead of reading a self-initiated
                # close as "end the session" below.
                raise
            if not self._running or _is_normal_closure(exc):
                # We closed the session (End & Analyze) or the server closed it
                # cleanly — not an error.
                self.emit({"type": "status", "text": "Gemini session closed"})
                self.emit({"type": "session_end"})
                return
            # A drop the learner did not ask for. Re-raised so connect()'s loop
            # can back off and reconnect with the resumption handle, instead of
            # ending a conversation the network interrupted. The transcript is
            # already safe — every turn is persisted as it arrives, and the
            # reconnect status line is what tells the learner so (LOG-29g).
            self._emit_diag("receive_dropped", error_type=exc.__class__.__name__)
            raise

        finally:
            if user_buffer.strip():
                self.emit({
                    "type": "transcript",
                    "role": "user",
                    "turn_index": self._turn_index,
                    "text": user_buffer.strip() + " [interrupted]",
                })
                self._turn_index += 1

    async def _handle_scene_tool_call(self, tool_call) -> None:
        """A `propose_scene_transition` call arrived (ledger UI-30 / LOG-13's only live caller).

        Each proposal is gated the same way the beta prompt already asks the
        model to behave, so a model that ignores the prompt's own limits is
        still bounded app-side. An admitted proposal reaches the UI; a bounced
        one is answered immediately and never shown, exactly mirroring
        Android's VoiceManager.
        """
        proposals = scene_transition.parse_tool_call(_tool_call_to_dict(tool_call))
        for proposal in proposals:
            self._scene_proposals[proposal.id] = proposal
            if self._scene_gate is not None:
                admission = self._scene_gate.admit(
                    proposal.type, int(time.monotonic() * 1000), proposal.requested_by_user,
                )
            else:
                admission = scene_transition.SceneTransitionAdmission.ADMITTED
            if not admission.is_admitted:
                await self.respond_to_scene_transition(
                    proposal.id, proposal.name, admission.refusal_outcome)
                continue
            self.emit({
                "type": "scene_transition_proposal",
                "id": proposal.id,
                "transition_type": proposal.type.wire,
                "title": proposal.title,
                "description": proposal.description,
                "new_character_role": proposal.new_character_role,
                "place": proposal.place,
                "timeout_ms": scene_transition.PROPOSAL_TIMEOUT_MILLIS,
            })

    def _handle_scene_tool_call_cancellation(self, cancellation) -> None:
        """The provider withdrew a proposal before the learner answered it (ledger UI-30)."""
        ids = scene_transition.parse_tool_call_cancellation(
            _tool_call_cancellation_to_dict(cancellation))
        for call_id in ids:
            if self._scene_proposals.pop(call_id, None) is not None:
                self.emit({"type": "scene_transition_dismissed", "id": call_id})

    async def respond_to_scene_transition(
        self,
        proposal_id: str,
        name: str,
        outcome: "scene_transition.SceneTransitionOutcome",
        note: str | None = None,
    ) -> None:
        """Answer one outstanding `propose_scene_transition` call (ledger UI-30).

        Every resolution funnels through here — accept, explicit decline,
        timeout, and a gate bounce — so the model always gets exactly one
        answer per call id, which Gemini Live requires to keep talking.
        """
        self._scene_proposals.pop(proposal_id, None)
        if not self._session:
            return
        frame = json.loads(scene_transition.build_tool_response(
            proposal_id, name, outcome, non_blocking=True, note=note))
        function_responses = frame["toolResponse"]["functionResponses"]
        try:
            async with self._send_lock:
                await self._session.send_tool_response(function_responses=function_responses)
        except Exception as exc:
            self._emit_diag(
                "scene_transition_response_failed", error_type=exc.__class__.__name__)

    #: Recent turns replayed as inert history to whoever the learner switches
    #: to, capped because Gemini Live re-bills the whole replayed prefix on
    #: every subsequent turn. Matches Android's VoiceManager constants.
    SCENE_SWITCH_SEED_TURNS = 14
    SCENE_SWITCH_VERBATIM_TURNS = 6
    SCENE_SWITCH_DIGEST_MAX_CHARS = 700

    async def switch_character(
        self,
        new_system_prompt: str,
        stage_direction: str,
        returning: bool = False,
    ) -> None:
        """Reconnect as a different character (ledger UI-30's NEW_CHARACTER / RETURN_TO_PREVIOUS).

        A Live session has one voice and one system prompt for its whole
        socket, so a character switch means tearing the socket down and
        bringing it back up as someone else — this closes the running session
        deliberately; connect()'s retry loop and _receive_loop's exception
        handler (both keyed on ``self._character_switch is not None``)
        recognize the resulting close as *this*, not a dropped connection, and
        reconnect with ``new_system_prompt`` instead of ending the session.
        The resumption handle is cleared first so a resume can never restore
        the *previous* character's server-side conversation onto the new one.

        The seed history is computed here, from this client's own
        ``_recent_turns`` (the same source ``seed_history()`` uses for an
        ordinary drop) — "the other person" framing because whoever is joining
        was not in the scene for any of it. ``stage_direction`` is sent only
        once the new socket is up and ready (see the
        ``elif reconnecting and not resumed`` branch in connect()) — the new
        character must have the scene's history before being told to start
        talking about it.
        """
        seed_turns = scene_transition.compress_seed_turns(
            turns=self._recent_turns[-self.SCENE_SWITCH_SEED_TURNS:],
            verbatim_turns=self.SCENE_SWITCH_VERBATIM_TURNS,
            max_digest_chars=self.SCENE_SWITCH_DIGEST_MAX_CHARS,
            model_speaker_label="The other person",
        )
        self._resumption_handle = ""
        self._character_switch = (new_system_prompt, seed_turns, stage_direction, returning)
        self.emit({
            "type": "status",
            "text": "Heading back…" if returning else "Walking over…",
        })
        if self._session:
            try:
                await self._session.close()
            except Exception:
                pass

    def _emit_diag(self, event: str, **details) -> None:
        self.emit({"type": "voice_diag", "event": event, **details})

    def _emit_usage(self, usage_metadata) -> None:
        """Forward one completed response's billable counts, if reported."""
        if usage_metadata is None:
            return
        from app.voice.voice_api_usage import parse_gemini_live_usage

        try:
            metadata = _usage_metadata_to_dict(usage_metadata)
            if not metadata:
                return
            usage = parse_gemini_live_usage(metadata, self._active_model or "")
        except Exception:
            # Never let a billing count end a session. A missing record costs an
            # estimate; a raised exception costs the learner their conversation.
            return
        self.emit({"type": "usage", "usage": usage})

    async def send_text(self, text: str) -> None:
        """Send one typed learner turn into the live session (Kotlin `sendText`).

        Sent as realtime input rather than as conversation history: the model
        should answer it as the learner's turn, not treat it as prior context.
        """
        if not (self._session and self._running) or self._transport_failed:
            return
        message = (text or "").strip()
        if not message:
            return
        try:
            async with self._send_lock:
                await self._session.send_realtime_input(text=message)
        except Exception as exc:
            self._fail_transport("send_text", exc)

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

    #: How many turns a reconnect replays. Enough for the model to pick the
    #: thread back up, short enough that a long session does not re-send its
    #: whole history — which would be paid for again as input tokens.
    SEED_HISTORY_TURNS = 20

    def _remember_turn(self, role: str, text: str) -> None:
        """Keep this client's own transcript, so a reconnect can replay it.

        Held here rather than passed down from the UI because this client is
        already the thing that produces every turn — routing them back through
        the session would add a hand-off that can only ever go wrong.
        """
        self._recent_turns.append((role, text))
        if len(self._recent_turns) > self.SEED_HISTORY_TURNS:
            del self._recent_turns[:-self.SEED_HISTORY_TURNS]

    async def seed_history(self, turns=None) -> bool:
        """Replay recent turns as inert history after a context-less reconnect.

        Sent as client content with ``turn_complete=False``. That flag is the
        whole point: this must make the history *available*, not ask the model
        to respond to it. With ``True`` the patient would answer the learner's
        last question a second time, immediately, unprompted.

        Roles map to Gemini's two-sided channel the same way Kotlin maps them:
        the learner and the narrator both ride the user side. The narrator
        carries the app's own stage directions — instructions handed to the
        actor, not lines the character spoke — so a "model" turn there would
        have the character reading its own stage directions aloud as dialogue.
        """
        session = self._session
        history = list(self._recent_turns if turns is None else turns)
        history = [(role, text) for role, text in history if (text or "").strip()]
        if session is None or not history:
            return False
        payload = [
            {
                "role": "user" if role in ("user", "doctor", NARRATOR_ROLE) else "model",
                "parts": [{"text": text}],
            }
            for role, text in history[-self.SEED_HISTORY_TURNS:]
        ]
        try:
            await session.send_client_content(turns=payload, turn_complete=False)
        except Exception:
            # A reconnect that cannot re-seed is still a reconnect. The learner
            # keeps talking to a model with less context, which is worse than
            # full history and much better than a dead session.
            self._emit_diag("seed_history_failed", turns=len(payload))
            return False
        self._emit_diag("seed_history", turns=len(payload))
        return True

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
