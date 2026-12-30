"""LOG-29f — the contract every voice backend implements.

Port of Android ``voice/VoiceClient.kt``'s interface half.

**Why this file matters more than its size suggests.** Android declares optional
capabilities as interface methods with default bodies, so a caller can just call
them. The desktop had the same capabilities scattered as ``hasattr()`` probes at
the call site, which is the exact anti-pattern ``app/voice/capabilities.py``
warns against in its own docstring — inferring what a backend can do instead of
asking. A probe that goes stale fails silently: the guard is false, the branch is
skipped, and nothing is logged.

**The listener/queue difference is deliberate.** Android hands the client a
``VoiceClientListener`` with typed callbacks. Tkinter forbids touching widgets
off the main thread, so the desktop's clients push dicts onto ``ui_queue`` and
the UI drains them from ``root.after``. The event *names* are the desktop's
mirror of that listener; see :data:`VOICE_EVENTS`.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
import queue

# The queue-side mirror of Android's `VoiceClientListener`. Kept here rather than
# as literals at each emit site so that the set is greppable and a typo in one
# client cannot invent a private event no consumer reads.
VOICE_EVENTS = (
    "status",            # onStatus
    "error",             # onError
    "transcript",        # onTranscript(role, text, isFinal)
    "audio_out",         # onAudioReceived
    "audio_turn_started",  # desktop-only: playback began (Android derives it in VoiceManager)
    "audio_turn_done",   # onTurnComplete
    "audio_interrupted",  # onAudioInterrupted
    "usage",             # onUsage(VoiceApiUsage)
    "session_end",       # desktop-only: the scripted mock ran to completion
    "model_used",        # desktop-only: which model the fallback chain settled on
    "voice_diag",        # desktop-only: input-activity diagnostics
    "scene_transition_proposal",   # ledger UI-30: an admitted propose_scene_transition call
    "scene_transition_dismissed",  # ledger UI-30: the provider withdrew a call before it was answered
)


class VoiceClient(ABC):
    def __init__(self, ui_queue: queue.Queue):
        self.ui_queue = ui_queue

    @abstractmethod
    async def connect(self, system_prompt: str, voice_config: dict) -> None:
        """Open WebSocket/session and send system prompt."""

    @abstractmethod
    async def send_audio_chunk(self, chunk: bytes) -> None:
        """Stream one audio chunk from the microphone."""

    @abstractmethod
    async def close(self) -> None:
        """Gracefully close the session."""

    async def end_input_turn(self) -> bool:
        """Finish the current user turn and report whether it was dispatched.

        False for transports with no live audio turn to finish (the mock).
        """
        return False

    async def send_text(self, text: str) -> None:
        """Send one typed learner turn into the live session.

        Deliberately **not** a silent no-op. A backend that cannot accept typed
        input has no correct way to swallow a turn the learner actually typed —
        the words would vanish with nothing on screen to explain it. Raising
        names the backend and the ledger item that owes the implementation.
        """
        raise NotImplementedError(
            f"{type(self).__name__} has no typed-input path yet "
            "(ledger LOG-29d / LOG-29e)"
        )

    async def seed_history(self, turns=None) -> bool:
        """Make ``(role, text)`` turns available to the model as inert history.

        Must never trigger a reply. Default no-op (returns False), exactly as in
        Kotlin's ``VoiceClient.seedHistory``: the mock has no model context to
        seed. Gemini and OpenAI override it. Callers: a context-less reconnect
        (Gemini) and Free Talk's brevity guard (``app.analysis.free_talk``).
        """
        return False

    async def request_output_speed(self, speed: float) -> None:
        """Ask the backend to change its own audio output speed, server-side.

        Default no-op, exactly as in Kotlin: Gemini has no documented native
        speed field and the mock has no audio, so those backends rely entirely
        on the local WSOLA stretcher. See ``capabilities.plan_playback_speed``,
        which decides how much of the requested speed each side supplies.
        """

    def emit(self, event: dict) -> None:
        self.ui_queue.put_nowait(event)
