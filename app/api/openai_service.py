"""OpenAI REST transport, including dictation STT and TTS — ledger LOG-31.

Port of Android ``api/OpenAIService.kt``.

The desktop already has its own dictation path in ``app/voice/dictation.py``;
this is the shared REST surface, so error classification, cost recording, and
the transcription/TTS pricing estimates match Android's exactly.
"""
from __future__ import annotations

import json
import struct
import time

from app.api import cost_hook, errors, transport
from app.analysis import eval_prompt_builder

CHAT_URL = "https://api.openai.com/v1/chat/completions"
TRANSCRIPTIONS_URL = "https://api.openai.com/v1/audio/transcriptions"
SPEECH_URL = "https://api.openai.com/v1/audio/speech"

TRANSCRIBE_MODEL = "gpt-4o-mini-transcribe"
TTS_MODEL = "tts-1"
DEFAULT_TTS_VOICE = "onyx"

CONNECT_TIMEOUT_S = 15.0
READ_TIMEOUT_S = 60.0

#: Per-million-token prices used for the transcription estimate.
TRANSCRIBE_INPUT_PRICE_PER_1M = 1.25
TRANSCRIBE_OUTPUT_PRICE_PER_1M = 5.00
#: tts-1 is billed per character, not per token.
TTS_PRICE_PER_1M_CHARS = 15.00

#: The audio-token estimate the transcription endpoint does not report.
TRANSCRIBE_TOKENS_PER_SECOND = 10.0
TRANSCRIBE_CHARS_PER_TOKEN = 4


def _headers(api_key: str) -> dict:
    return transport.json_headers({"Authorization": f"Bearer {api_key}"})


def _require_key(api_key: str) -> None:
    if not (api_key or "").strip():
        raise ValueError("OpenAI API key is empty.")


def wants_json_mode(prompt: str, system_prompt: str | None) -> bool:
    """OpenAI's JSON mode requires the word "json" somewhere in the request."""
    return "JSON" in prompt or "json" in prompt or (
        system_prompt is not None and "JSON" in system_prompt
    )


def _chat_payload(model: str, prompt: str, system_prompt: str | None) -> dict:
    payload: dict = {"model": model}
    if wants_json_mode(prompt, system_prompt):
        payload["response_format"] = {"type": "json_object"}
    messages: list[dict] = []
    if system_prompt is not None:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    payload["messages"] = messages
    return payload


def _message_content(response: dict) -> str:
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        raise errors.unexpected_response("OpenAI")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(message, dict) or "content" not in message:
        raise RuntimeError("Empty content in response")
    return message["content"]


def generate_content(
    api_key: str,
    model: str,
    prompt: str,
    system_prompt: str | None = None,
) -> str:
    _require_key(api_key)
    response = json.loads(transport.request_text(
        CHAT_URL,
        provider="OpenAI",
        headers=_headers(api_key),
        body=json.dumps(_chat_payload(model, prompt, system_prompt)).encode("utf-8"),
        timeout=READ_TIMEOUT_S,
    ))
    usage_json = response.get("usage")
    if usage_json:
        input_tokens = _opt_int(usage_json, "prompt_tokens")
        output_tokens = _opt_int(usage_json, "completion_tokens")
        details = usage_json.get("prompt_tokens_details")
        cached = _opt_int(details, "cached_tokens") if isinstance(details, dict) else 0
        cost_hook.record(
            "openai", model, "generation", input_tokens, output_tokens,
            cost_hook.analysis_cost("openai", input_tokens, output_tokens, cached),
            False,
        )
    return _message_content(response)


def generate_content_with_usage(
    api_key: str,
    model: str,
    prompt: str,
    system_prompt: str | None = None,
) -> tuple[str, errors.LlmUsage]:
    """Same as :func:`generate_content` but also returns normalized token usage.

    ``cached_tokens`` is reported as 0 here even though :func:`generate_content`
    reads ``prompt_tokens_details.cached_tokens`` for its cost record. That
    asymmetry is Kotlin's and is kept: changing it would silently move the
    numbers this path feeds without a vector saying it should.
    """
    _require_key(api_key)
    response = json.loads(transport.request_text(
        CHAT_URL,
        provider="OpenAI",
        headers=_headers(api_key),
        body=json.dumps(_chat_payload(model, prompt, system_prompt)).encode("utf-8"),
        timeout=READ_TIMEOUT_S,
    ))
    usage_json = response.get("usage") or {}
    usage = errors.LlmUsage(
        input_tokens=_opt_int(usage_json, "prompt_tokens"),
        output_tokens=_opt_int(usage_json, "completion_tokens"),
        cached_tokens=0,
        model_used=model,
    )
    return _message_content(response), usage


def transcribe_audio(api_key: str, wav_bytes: bytes) -> str:
    """Transcribe a WAV clip. Used by the debrief's push-to-talk voice mode."""
    _require_key(api_key)
    boundary = f"----MedVoiceTrainerBoundary{int(time.time() * 1000)}"
    body = _multipart_body(boundary, {"model": TRANSCRIBE_MODEL}, wav_bytes)
    response = json.loads(transport.request_text(
        TRANSCRIPTIONS_URL,
        provider="OpenAI",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        body=body,
        timeout=READ_TIMEOUT_S,
    ))
    transcript = str(response.get("text") or "").strip()
    input_tokens, output_tokens = transcription_token_estimate(wav_bytes, transcript)
    cost_hook.record(
        "openai", TRANSCRIBE_MODEL, "transcription", input_tokens, output_tokens,
        (input_tokens * TRANSCRIBE_INPUT_PRICE_PER_1M
         + output_tokens * TRANSCRIBE_OUTPUT_PRICE_PER_1M) / 1_000_000.0,
        # This endpoint returns no usage metadata, so the figure is an estimate.
        True,
    )
    return transcript


def transcription_token_estimate(wav_bytes: bytes, transcript: str) -> tuple[int, int]:
    """The billed-token estimate for a transcription, since the endpoint reports none."""
    seconds = wav_duration_seconds(wav_bytes)
    input_tokens = max(int(seconds * TRANSCRIBE_TOKENS_PER_SECOND), 0)
    output_tokens = max(len(transcript) // TRANSCRIBE_CHARS_PER_TOKEN, 0)
    return input_tokens, output_tokens


def synthesize_speech(api_key: str, text: str, voice: str = DEFAULT_TTS_VOICE) -> bytes:
    """Synthesize speech via tts-1, returning raw PCM16 mono bytes at 24 kHz."""
    _require_key(api_key)
    audio = transport.request_bytes(
        SPEECH_URL,
        provider="OpenAI",
        headers=_headers(api_key),
        body=json.dumps({
            "model": TTS_MODEL,
            "voice": voice,
            "input": text,
            "response_format": "pcm",
        }).encode("utf-8"),
        timeout=READ_TIMEOUT_S,
    )
    cost_hook.record(
        "openai", TTS_MODEL, "tts", 0, 0,
        len(text) * TTS_PRICE_PER_1M_CHARS / 1_000_000.0,
        # tts-1 is billed per character; the request text is the exact metric.
        False,
    )
    return audio


def wav_duration_seconds(audio: bytes) -> float:
    """Duration from a canonical WAV header's byte-rate and data-size fields."""
    if len(audio) < 44:
        return 0.0

    def little_endian_int(offset: int) -> int:
        if offset + 3 >= len(audio):
            return 0
        return struct.unpack_from("<i", audio, offset)[0]

    byte_rate = little_endian_int(28)
    data_bytes = little_endian_int(40)
    if byte_rate > 0 and data_bytes > 0:
        return data_bytes / byte_rate
    return 0.0


def _multipart_body(boundary: str, fields: dict, wav_bytes: bytes) -> bytes:
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        chunks.append(f"{value}\r\n".encode())
    chunks.append(f"--{boundary}\r\n".encode())
    chunks.append(b'Content-Disposition: form-data; name="file"; filename="dictation.wav"\r\n')
    chunks.append(b"Content-Type: audio/wav\r\n\r\n")
    chunks.append(wav_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(chunks)


def _opt_int(obj: dict, key: str, default: int = 0) -> int:
    value = obj.get(key, default)
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    return default

# ── LOG-34 · session evaluation ──────────────────────────────────────
# Two-line wrappers, and that is the whole point: every provider must build the
# analysis prompt through the same builder. A service that assembled its own
# would score the same session against a different contract depending on which
# backend the learner happened to have a key for.


def evaluate_session(
    api_key: str,
    model: str,
    transcript: str,
    case_json: str,
    native_language: str,
    analysis_domain: str = eval_prompt_builder.DOMAIN_CLINICAL,
    rubric_context: str = "",
) -> str:
    system_prompt, prompt = eval_prompt_builder.build_eval_prompts(
        transcript, case_json, native_language, analysis_domain, rubric_context)
    return generate_content(api_key, model, prompt, system_prompt)


def evaluate_session_with_usage(
    api_key: str,
    model: str,
    transcript: str,
    case_json: str,
    native_language: str,
    analysis_domain: str = eval_prompt_builder.DOMAIN_CLINICAL,
    rubric_context: str = "",
) -> tuple[str, errors.LlmUsage]:
    system_prompt, prompt = eval_prompt_builder.build_eval_prompts(
        transcript, case_json, native_language, analysis_domain, rubric_context)
    return generate_content_with_usage(api_key, model, prompt, system_prompt)
