"""LOG-29a — realtime model-id hygiene and transcript delta assembly.

Port of Android ``voice/RealtimeProtocol.kt``.

Both halves exist because of the same fact: the preferences screen stores text
models next to realtime ones, and a text model on a realtime endpoint does not
fail with a helpful message — it fails at socket setup, mid-session, after the
learner has already pressed Start.
"""
from __future__ import annotations

from typing import Sequence

DEFAULT_OPENAI_REALTIME_MODEL = "gpt-realtime-2.1"
DEFAULT_GEMINI_LIVE_MODEL = "gemini-3.1-flash-live-preview"

#: Longest transcript a single turn may accumulate. A provider that never sends
#: a final marker would otherwise grow this without bound.
MAX_TURN_TRANSCRIPT_CHARS = 50_000

_ALLOWED_MODEL_PUNCTUATION = "-._:/"


def _clean_model_id(model: str) -> str:
    """Strip the `models/` prefix, any query or fragment, and all whitespace."""
    trimmed = (model or "").strip()
    if trimmed.lower().startswith("models/"):
        trimmed = trimmed[7:]
    trimmed = trimmed.split("?", 1)[0].split("#", 1)[0].strip()
    return "".join(char for char in trimmed if not char.isspace())


def _is_safe_model_id(cleaned: str) -> bool:
    return ".." not in cleaned and all(
        char.isalnum() or char in _ALLOWED_MODEL_PUNCTUATION for char in cleaned)


def normalize_openai_realtime_model(model: str) -> str:
    """Keep an explicitly selected realtime model, else fall back to the default.

    A stored text/TTS/embedding model is silently replaced rather than sent: the
    endpoint would reject it after the socket opened, which the learner reads as
    "voice is broken" rather than "that model is not a voice model".
    """
    if not (model or "").strip():
        return DEFAULT_OPENAI_REALTIME_MODEL
    cleaned = _clean_model_id(model)
    if not cleaned:
        return DEFAULT_OPENAI_REALTIME_MODEL
    lower = cleaned.lower()
    keep = (
        "realtime" in lower
        and "whisper" not in lower
        and "tts" not in lower
        and "embedding" not in lower
        and _is_safe_model_id(cleaned)
    )
    return cleaned if keep else DEFAULT_OPENAI_REALTIME_MODEL


def normalize_gemini_live_model(model: str) -> str:
    if not (model or "").strip():
        return DEFAULT_GEMINI_LIVE_MODEL
    cleaned = _clean_model_id(model)
    if not cleaned or "<" in cleaned or ">" in cleaned:
        return DEFAULT_GEMINI_LIVE_MODEL
    lower = cleaned.lower()
    keep = (
        ("live" in lower or "native-audio" in lower or "bidi" in lower)
        and "embedding" not in lower
        and "aqa" not in lower
        and _is_safe_model_id(cleaned)
    )
    return cleaned if keep else DEFAULT_GEMINI_LIVE_MODEL


def ordered_gemini_live_candidates(
    requested: str,
    last_good: str | None,
    static_chain: Sequence[str],
) -> list[str]:
    """Live-model candidates for one connection attempt, in order, deduplicated.

    A model that previously reached setup (`last_good`) is tried first so a
    mid-session reconnect skips the dead candidates; then the learner's choice;
    then the known-good static chain — so a retired or not-yet-enabled preview
    name at the head can never brick voice entirely.
    """
    ordered: list[str] = []
    seen: set[str] = set()

    def add(value: str | None) -> None:
        clean = (value or "").strip().lower()
        if clean and clean not in seen:
            seen.add(clean)
            ordered.append(clean)

    add(last_good)
    add(requested)
    for item in static_chain:
        add(item)
    return ordered


class TurnTranscriptBuffer:
    """Collect provider transcript deltas and emit exactly one final turn."""

    def __init__(self) -> None:
        self._text: list[str] = []
        self._length = 0

    def append(self, delta: str | None) -> None:
        """Add one delta, stripped of control characters and normalized newlines."""
        if not delta:
            return
        clean = "".join(
            char for char in delta if char >= " " or char in "\n\t\r")
        clean = clean.replace("\r\n", "\n").replace("\r", "")
        if not clean:
            return
        if self._length + len(clean) > MAX_TURN_TRANSCRIPT_CHARS:
            if self._length < MAX_TURN_TRANSCRIPT_CHARS:
                clipped = clean[:MAX_TURN_TRANSCRIPT_CHARS - self._length]
                self._text.append(clipped)
                self._length += len(clipped)
        else:
            self._text.append(clean)
            self._length += len(clean)

    def take(self, final_text: str | None = None) -> str:
        """Drain the buffer, reconciled against the provider's own final text.

        Providers disagree about whether the final message repeats the deltas.
        Concatenating blindly duplicates the turn; trusting the final text alone
        loses everything when the provider sends only deltas. So: prefer the
        longer of the two when one is a prefix of the other, and only join with
        a space when they are genuinely different text.
        """
        explicit = (final_text or "").strip()
        buffered = "".join(self._text).strip()
        self.clear()
        if not explicit:
            return buffered
        if not buffered:
            return explicit
        if explicit.lower().startswith(buffered.lower()):
            return buffered + explicit[len(buffered):]
        if buffered.lower().startswith(explicit.lower()):
            return buffered
        return f"{buffered} {explicit}"

    def clear(self) -> None:
        self._text = []
        self._length = 0

    def is_not_empty(self) -> bool:
        return bool("".join(self._text).strip())


__all__ = [
    "DEFAULT_GEMINI_LIVE_MODEL",
    "DEFAULT_OPENAI_REALTIME_MODEL",
    "MAX_TURN_TRANSCRIPT_CHARS",
    "TurnTranscriptBuffer",
    "normalize_gemini_live_model",
    "normalize_openai_realtime_model",
    "ordered_gemini_live_candidates",
]
