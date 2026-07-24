"""Push-to-talk speech-to-text and reply text-to-speech for chat-style windows.

Used by the Debrief-with-Tutor window's voice mode. The debrief deliberately
uses STT + a strong TEXT model + TTS instead of the realtime voice APIs:

  * Socratic tutoring is a reasoning task — the text analysis models
    (Claude Sonnet / GPT-5.x / Gemini Flash) reason better than the current
    realtime voice models, and the debrief has no barge-in latency demands.
  * The chat history stays plain text, so the existing turn-by-turn
    ``debrief_chat`` persistence, resume, and insight extraction all keep
    working identically whether a turn was typed or spoken.
  * A reflective conversation tolerates 1–3 s of STT/TTS latency; it does not
    tolerate a weaker tutor.

STT provider is chosen from the keys the user already has: OpenAI's dedicated
transcription model when available, otherwise Gemini audio understanding.
TTS reuses the same engines as the shadowing tab (Windows/pyttsx3 offline,
Gemini, OpenAI) via the ``tts_backend`` setting.
"""
from __future__ import annotations

import io
import os
import wave
from typing import Optional, Tuple

# Mic capture rate for dictation. 16 kHz mono PCM16 is plenty for speech
# recognition and keeps uploads small.
DICTATION_SAMPLE_RATE = 16000

# Guardrails: ignore sub-word blips, cap uploads (~5 min at 16 kHz PCM16).
MIN_DICTATION_SECONDS = 0.4
MAX_DICTATION_BYTES = 16000 * 2 * 300

_TRANSCRIBE_INSTRUCTION = (
    "Transcribe this audio recording verbatim. The speaker is a non-native "
    "English speaker (a medical professional) and may occasionally mix in "
    "words from their native language — transcribe those words as spoken. "
    "Return ONLY the transcription text with no commentary, no labels, and "
    "no quotation marks. If the audio contains no intelligible speech, "
    "return an empty string."
)


def pcm16_to_wav_bytes(pcm: bytes, sample_rate: int = DICTATION_SAMPLE_RATE) -> bytes:
    """Wrap raw PCM16 mono in an in-memory WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def resolve_stt_backend() -> Optional[str]:
    """Pick a transcription provider from the keys the user has configured.

    OpenAI first: its dedicated transcription models are purpose-built and
    cheap. Gemini second: general audio understanding, one prompt call.
    Claude has no audio input, so an Anthropic-only setup returns None and
    the UI keeps voice input disabled with an explanatory tooltip.
    """
    if os.environ.get("OPENAI_API_KEY", "").strip():
        return "openai"
    if os.environ.get("GEMINI_API_KEY", "").strip():
        return "gemini"
    return None


def transcribe_pcm16(
    pcm: bytes,
    sample_rate: int = DICTATION_SAMPLE_RATE,
    backend: Optional[str] = None,
) -> str:
    """Transcribe raw PCM16 mono speech to text. Raises ValueError when unusable."""
    if not pcm or len(pcm) < int(MIN_DICTATION_SECONDS * sample_rate * 2):
        raise ValueError("Recording too short — hold the mic button and speak.")
    if len(pcm) > MAX_DICTATION_BYTES:
        pcm = pcm[:MAX_DICTATION_BYTES]
    backend = backend or resolve_stt_backend()
    if backend is None:
        raise ValueError(
            "Voice input needs an OpenAI or Gemini API key for speech "
            "recognition. Add one in Preferences."
        )
    wav_bytes = pcm16_to_wav_bytes(pcm, sample_rate)
    if backend == "openai":
        return _transcribe_openai(wav_bytes)
    return _transcribe_gemini(wav_bytes)


def _transcribe_openai(wav_bytes: bytes) -> str:
    from openai import OpenAI

    client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY", ""))
    audio_file = io.BytesIO(wav_bytes)
    audio_file.name = "dictation.wav"  # SDK infers the format from the name
    resp = client.audio.transcriptions.create(
        model="gpt-4o-mini-transcribe",
        file=audio_file,
    )
    return (getattr(resp, "text", "") or "").strip()


def _transcribe_gemini(wav_bytes: bytes) -> str:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY", ""))
    resp = client.models.generate_content(
        model="gemini-3.5-flash",
        contents=[
            types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
            _TRANSCRIBE_INSTRUCTION,
        ],
    )
    try:
        return (resp.text or "").strip()
    except Exception:
        return ""


# ── Reply TTS ─────────────────────────────────────────────────────────────────

# OpenAI tts-1 accepts up to 4096 input characters; debrief replies are 1–2
# paragraphs, so unlike the shadowing tab's 500-char snippet cut we keep the
# whole reply (clamped to the API limit).
_TTS_MAX_CHARS = 4000


def synthesize_reply(text: str) -> Optional[Tuple[bytes, int]]:
    """Synthesize a tutor reply → (PCM16 mono bytes, sample_rate) or None.

    Backend selection mirrors the shadowing tab (``tts_backend`` setting,
    offline Windows voice by default) and reuses its engine functions, except
    OpenAI, where shadowing's 500-char snippet truncation would cut a debrief
    reply mid-sentence.
    """
    text = (text or "").strip()
    if not text:
        return None
    text = text[:_TTS_MAX_CHARS]
    try:
        from app.db.queries import get_setting
        backend = get_setting("tts_backend", "windows")
    except Exception:
        backend = "windows"

    from app.analysis import shadowing_engine

    if backend == "openai":
        result = _synthesize_openai_long(text)
    elif backend == "gemini":
        result = shadowing_engine._synthesize_gemini(text)
    else:
        result = shadowing_engine._synthesize_windows(text)
    if result and result[0]:
        return result[0], result[1]
    return None


def _synthesize_openai_long(text: str) -> Optional[Tuple[Optional[bytes], int]]:
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        return None
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key)
        response = client.audio.speech.create(
            model="tts-1",
            voice="onyx",
            input=text,
            response_format="pcm",
        )
        return response.content, 24000
    except Exception:
        return None
