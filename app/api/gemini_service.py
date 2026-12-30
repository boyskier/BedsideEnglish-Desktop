"""Gemini REST transport, model chains, and the free-tier fallback walk — ledger LOG-31.

Port of Android ``api/GeminiService.kt``.

Three things here are not transport and matter on their own:

* **The model chains.** The free tier tracks requests-per-day *per model*, so
  falling through :data:`GEMINI_FREE_TIER_MODEL_CHAIN` on a 429 genuinely buys a
  fresh daily allowance rather than retrying an exhausted one.
* **Retired-model normalization.** ``gemini-2.5-flash`` and the 2.0 family are
  gone; a stored preference naming one of them is silently rewritten to the
  current default instead of failing every call the learner makes.
* **Discarded-usage accounting.** Google bills every attempt, including the ones
  that came back truncated and sent us to the next model. Returning only the
  winning attempt's usage under-charged a chain that may have made six calls.

**Known divergence — JSON leniency.** :func:`is_valid_json` uses Python's strict
parser; Kotlin's ``org.json`` accepts inputs Python rejects (unquoted keys,
trailing commas, single-quoted strings). A model response malformed in exactly
one of those ways is accepted on Android and retried here. Not pinned by a
vector: reproducing ``org.json``'s tokenizer would be a new parser, and the
divergence is strictly in the safe direction — this side retries, it does not
accept something Android rejected.
"""
from __future__ import annotations

import base64
import io
import json
import re
import struct
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Sequence, TypeVar

from app.api import cost_hook, errors, transport
from app.analysis import eval_prompt_builder

DEFAULT_GEMINI_ANALYSIS_MODEL = "gemini-3.5-flash"

NETWORK_CONNECT_TIMEOUT_S = 15.0
NETWORK_READ_TIMEOUT_S = 60.0
AUDIO_READ_TIMEOUT_S = 120.0
#: A whole recorded conversation (the Korean CPX peer mode transcribes up to
#: ~15 minutes) needs far longer to come back than a pronunciation verdict.
LONG_FORM_AUDIO_READ_TIMEOUT_S = 300.0
#: …and far more output: 16,384 tokens instead of the 4,096 a verdict gets.
LONG_FORM_MAX_OUTPUT_TOKENS = 16_384
AUDIO_MAX_OUTPUT_TOKENS = 4096
AUDIO_MIN_READ_TIMEOUT_S = 5.0
AUDIO_CONNECT_TIMEOUT_S = 30.0

GEMINI_MAX_OUTPUT_TOKENS = 32768

#: Models Google has withdrawn. A preference naming one of these is rewritten to
#: :data:`DEFAULT_GEMINI_ANALYSIS_MODEL` rather than failing every call.
RETIRED_GEMINI_ANALYSIS_MODELS = frozenset({
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-2.0-flash-001",
    "gemini-2.0-flash-exp",
    "gemini-2.0-flash-lite",
})

#: Every currently-available model the app falls through to for text and
#: audio-grounded analysis, ordered from "primary" quality down to "most
#: abundant free-tier quota" as a last resort. Deliberately spans every model
#: family/tier the free tier still offers, to maximize total daily headroom.
#: Keep in sync with ``GEMINI_FREE_TIER_MODEL_CHAIN`` in GeminiService.kt and
#: with ``GEMINI_ANALYSIS_FALLBACKS`` in app/analysis/analysis_providers.py.
GEMINI_FREE_TIER_MODEL_CHAIN = [
    DEFAULT_GEMINI_ANALYSIS_MODEL,
    "gemini-3.6-flash",
    "gemini-3.1-pro",
    "gemini-2.5-pro",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
]

#: Same chain, reused for the inline-audio judges (pronunciation, spoken review,
#: per-turn correction) — every entry above is multimodal.
GEMINI_AUDIO_ANALYSIS_FALLBACKS = GEMINI_FREE_TIER_MODEL_CHAIN

#: Chain for low-stakes calls that must never compete with a session's final
#: analysis for quota. Leads with the highest-RPD Flash-Lite models and reaches
#: for a full Flash model only as a last resort; deliberately excludes the Pro
#: tier so a routine check never spends the day's scarce Pro quota.
GEMINI_COVERAGE_MODEL_CHAIN = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-3.6-flash",
    DEFAULT_GEMINI_ANALYSIS_MODEL,
]

#: Audio-output-capable models tried in order by :func:`synthesize_speech`.
#: Leads with the dedicated TTS preview model (its own small free-tier bucket)
#: then falls through general-purpose models known to support
#: ``responseModalities=AUDIO``. Never put a retired model here —
#: ``gemini-2.0-flash`` was hardcoded here once and silently produced no audio
#: after Google withdrew it.
GEMINI_TTS_MODEL_CHAIN = [
    "gemini-3.1-flash-tts-preview",
    DEFAULT_GEMINI_ANALYSIS_MODEL,
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
]

DEFAULT_TTS_INSTRUCTION = (
    "Read this sentence clearly and naturally, as a doctor speaking to a patient."
)

_RATE_IN_MIME = re.compile(r"rate=(\d+)")
_RAW_PCM_PREFIXES = ("audio/pcm", "audio/l16", "audio/x-raw")

_INT_MIN = -(2 ** 31)
_INT_MAX = 2 ** 31 - 1

_FALLBACK_MESSAGE_MARKERS = (
    "http 404", "not_found", "not found", "no longer available",
    "429", "resourceexhausted", "quota",
)
_QUOTA_MESSAGE_MARKERS = (
    "429", "resource_exhausted", "resourceexhausted", "quota",
    "rate limit", "rate-limit",
)

T = TypeVar("T")


# ── model identity ───────────────────────────────────────────────────────────
def normalize_gemini_analysis_model(model: str) -> str:
    """Strip the ``models/`` prefix and replace a retired or blank id."""
    normalized = (model or "").strip()
    if normalized.startswith("models/"):
        normalized = normalized[len("models/"):]
    if not normalized or normalized in RETIRED_GEMINI_ANALYSIS_MODELS:
        return DEFAULT_GEMINI_ANALYSIS_MODEL
    return normalized


def get_base_url(model: str) -> str:
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


# ── inline audio ─────────────────────────────────────────────────────────────
def containerize_inline_audio(audio: bytes, mime_type: str) -> tuple[bytes, str]:
    """Wrap raw PCM in a WAV container so ``generateContent`` can decode it.

    ``generateContent``'s inline audio only decodes container formats (WAV, MP3,
    FLAC). It does **not** decode the raw ``audio/pcm;rate=N`` blobs the Live
    WebSocket API accepts — that MIME type is valid only there. Sending raw PCM
    makes the model "hear" silence, so a pronunciation judge reports "no clear
    attempt was heard" for a perfectly good recording. Anything already in a
    container is passed through untouched.
    """
    mime = (mime_type or "").strip().lower()
    if not any(mime.startswith(prefix) for prefix in _RAW_PCM_PREFIXES):
        return audio, mime_type
    match = _RATE_IN_MIME.search(mime)
    sample_rate = 16000
    if match:
        parsed = int(match.group(1))
        # Kotlin's `toIntOrNull()` yields null past Int range, which falls back
        # to 16000. Python's int() would happily carry the oversized value into
        # a WAV header no decoder could read.
        sample_rate = parsed if _INT_MIN <= parsed <= _INT_MAX else 16000
    return pcm16_to_wav_bytes(audio, sample_rate), "audio/wav"


def pcm16_to_wav_bytes(pcm: bytes, sample_rate: int) -> bytes:
    """Wrap raw PCM16 mono in an in-memory WAV container (44-byte canonical header)."""
    rate = sample_rate if sample_rate > 0 else 16000
    byte_rate = rate * 1 * 16 // 8
    block_align = 1 * 16 // 8
    data_size = len(pcm)
    out = io.BytesIO()

    def le_int(value: int) -> None:
        # Kotlin writes the low four bytes of a 32-bit Int and lets the rest
        # wrap; masking keeps an oversized size field byte-identical.
        out.write(struct.pack("<I", value & 0xFFFFFFFF))

    def le_short(value: int) -> None:
        out.write(struct.pack("<H", value & 0xFFFF))

    out.write(b"RIFF")
    le_int(36 + data_size)
    out.write(b"WAVE")
    out.write(b"fmt ")
    le_int(16)          # PCM header size
    le_short(1)         # PCM format
    le_short(1)         # mono
    le_int(rate)
    le_int(byte_rate)
    le_short(block_align)
    le_short(16)        # bits per sample
    out.write(b"data")
    le_int(data_size)
    out.write(pcm)
    return out.getvalue()


def is_wav(audio: bytes) -> bool:
    return len(audio) > 44 and audio[:4] == b"RIFF"


def unwrap_wav(audio: bytes) -> tuple[bytes, int]:
    """Split a canonical 44-byte-header WAV into (frames, sample rate).

    Assumes no extra chunks before ``data``, as Kotlin does. The sample rate is
    read as a *signed* 32-bit int to match Kotlin's ``Int`` arithmetic — a
    corrupt header reading above 2^31 comes back negative in both languages
    rather than as a plausible-looking huge rate.
    """
    sample_rate = struct.unpack_from("<i", audio, 24)[0]
    frames = audio[44:] if len(audio) > 44 else b""
    return frames, sample_rate


# ── error shape ──────────────────────────────────────────────────────────────
def is_gemini_analysis_fallback_error(error: BaseException | str | None) -> bool:
    """True for the failures worth trying the next model for: missing model or quota."""
    if isinstance(error, BaseException):
        if errors.is_fallback_kind(error):
            return True
        return is_gemini_analysis_fallback_error(errors._message_of(error))
    text = (error or "").lower()
    return any(marker in text for marker in _FALLBACK_MESSAGE_MARKERS)


def is_gemini_quota_error(error: BaseException | str | None) -> bool:
    """True only for quota / rate-limit exhaustion — the free tier's "N per day
    per model" case.

    Narrower than :func:`is_gemini_analysis_fallback_error` (which also covers a
    retired/404 model) so the UI can say "daily free limit reached" instead of a
    generic failure.
    """
    if isinstance(error, BaseException):
        if errors.is_quota(error):
            return True
        return is_gemini_quota_error(errors._message_of(error))
    text = (error or "").lower()
    return any(marker in text for marker in _QUOTA_MESSAGE_MARKERS)


# ── fallback walks ───────────────────────────────────────────────────────────
@dataclass(frozen=True)
class GeminiFallbackResult:
    """A result plus the model that actually produced it, for auditability."""

    value: Any
    model_used: str


def _distinct(values: Iterable[str]) -> list[str]:
    """Kotlin's ``distinct()`` — first occurrence wins, order preserved."""
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def with_gemini_model_fallback(
    start_model: str,
    fallback_chain: Sequence[str],
    block: Callable[[str], T],
) -> T:
    """Run ``block`` against ``start_model``, then fall through ``fallback_chain``.

    A non-fallback error (bad request, network, parse) is re-raised immediately;
    if every model is exhausted the last fallback error is re-raised so the
    caller can surface it. The chain is de-duplicated so a model is never tried
    twice.
    """
    models = _distinct([normalize_gemini_analysis_model(start_model), *fallback_chain])
    last_fallback_error: BaseException | None = None
    for model in models:
        try:
            return block(model)
        except BaseException as exc:  # noqa: BLE001 - classified immediately below
            if is_gemini_analysis_fallback_error(exc):
                last_fallback_error = exc
                continue
            raise
    if last_fallback_error is not None:
        raise last_fallback_error
    raise RuntimeError("No Gemini model in the fallback chain was available.")


def with_gemini_audio_fallback(start_model: str, block: Callable[[str], T]) -> T:
    return with_gemini_model_fallback(start_model, GEMINI_AUDIO_ANALYSIS_FALLBACKS, block)


def with_gemini_audio_fallback_tracked(
    start_model: str, block: Callable[[str], T]
) -> GeminiFallbackResult:
    """Same policy as :func:`with_gemini_audio_fallback`, but names the model used."""
    return with_gemini_model_fallback(
        start_model,
        GEMINI_AUDIO_ANALYSIS_FALLBACKS,
        lambda model: GeminiFallbackResult(block(model), model),
    )


def with_gemini_text_fallback_tracked(
    start_model: str, block: Callable[[str], T]
) -> GeminiFallbackResult:
    """Text-only counterpart, used after a specialist speech engine has already
    produced structured evidence."""
    return with_gemini_model_fallback(
        start_model,
        GEMINI_COVERAGE_MODEL_CHAIN,
        lambda model: GeminiFallbackResult(block(model), model),
    )


# ── response shape ───────────────────────────────────────────────────────────
def parse_usage_metadata(usage_meta: dict | None, model: str) -> errors.LlmUsage:
    """Normalize a ``usageMetadata`` block into :class:`~app.api.errors.LlmUsage`.

    ``thoughtsTokenCount`` is billed at the output rate but reported separately
    from ``candidatesTokenCount``, so an output count that omits it under-reports
    every call to a thinking-enabled model. Each Kotlin call site used to inline
    its own parse and only some added it, which is how the main session-analysis
    path ended up billing no thinking tokens at all.
    """
    meta = usage_meta or {}
    return errors.LlmUsage(
        input_tokens=_opt_int(meta, "promptTokenCount"),
        output_tokens=_opt_int(meta, "candidatesTokenCount") + _opt_int(meta, "thoughtsTokenCount"),
        cached_tokens=_opt_int(meta, "cachedContentTokenCount"),
        model_used=model,
    )


def is_valid_json(text: str) -> bool:
    """Whether a response body parses as a JSON object or array.

    A bare scalar is not accepted: ``org.json`` rejects ``JSONObject("123")`` and
    ``JSONArray("123")`` alike, where Python's parser would accept ``123``. See
    the module docstring for the leniency difference that runs the other way.
    """
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return False
    return isinstance(parsed, (dict, list))


def _opt_int(obj: dict, key: str, default: int = 0) -> int:
    """``org.json``'s ``optInt`` — a missing or non-numeric value is the default."""
    value = obj.get(key, default)
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    return default


def _first_text_part(response: dict) -> str | None:
    candidates = response.get("candidates") or []
    if not candidates:
        return None
    parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
    if not parts:
        return None
    return (parts[0] or {}).get("text")


# ── calls ────────────────────────────────────────────────────────────────────
def _headers(api_key: str) -> dict:
    """Credential in a header, never in the query string.

    A key in ``?key=`` leaks anywhere the request URL is reproduced: exceptions
    whose message *is* the URL, crash reports, and the access log of any
    TLS-inspecting proxy. The desktop error dialog offers a "copy the details and
    report it" button pointed at a public repo — one URL-bearing exception on
    that path and a learner pastes their own key into an issue.
    """
    return transport.json_headers({"x-goog-api-key": (api_key or "").strip()})


def _require_key(api_key: str) -> None:
    if not (api_key or "").strip():
        raise ValueError("Gemini API key is empty. Please configure it in Settings.")


def _text_payload(prompt: str, system_instruction: str | None) -> dict:
    payload: dict = {"contents": [{"parts": [{"text": prompt}]}]}
    if system_instruction is not None:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    generation_config: dict = {}
    if "JSON" in prompt or "json" in prompt:
        generation_config["responseMimeType"] = "application/json"
    payload["generationConfig"] = generation_config
    return payload


def generate_content(
    api_key: str,
    model: str,
    prompt: str,
    system_instruction: str | None = None,
) -> str:
    _require_key(api_key)
    response = json.loads(transport.request_text(
        get_base_url(model),
        provider="Gemini",
        headers=_headers(api_key),
        body=json.dumps(_text_payload(prompt, system_instruction)).encode("utf-8"),
        timeout=NETWORK_READ_TIMEOUT_S,
    ))
    usage_meta = response.get("usageMetadata")
    if usage_meta:
        usage = parse_usage_metadata(usage_meta, model)
        cost_hook.record(
            "gemini", model, "generation",
            usage.input_tokens, usage.output_tokens,
            cost_hook.analysis_cost(
                "gemini", usage.input_tokens, usage.output_tokens, usage.cached_tokens
            ),
            False,
        )
    text = _first_text_part(response)
    if text is None:
        raise errors.unexpected_response("Gemini")
    return text


def generate_content_with_usage(
    api_key: str,
    model: str,
    prompt: str,
    system_instruction: str | None = None,
) -> tuple[str, errors.LlmUsage]:
    """Same as :func:`generate_content` but also returns normalized token usage."""
    _require_key(api_key)
    response = json.loads(transport.request_text(
        get_base_url(model),
        provider="Gemini",
        headers=_headers(api_key),
        body=json.dumps(_text_payload(prompt, system_instruction)).encode("utf-8"),
        timeout=NETWORK_READ_TIMEOUT_S,
    ))
    usage = parse_usage_metadata(response.get("usageMetadata"), model)
    text = _first_text_part(response)
    if text is None:
        raise errors.unexpected_response("Gemini")
    return text, usage


@dataclass(frozen=True)
class InlineAudioPart:
    audio: bytes
    mime_type: str
    label: str = ""


def generate_content_with_audio(
    api_key: str,
    model: str,
    audio: bytes,
    sample_rate: int,
    prompt: str,
    mime_type: str | None = None,
) -> str:
    """One inline audio blob plus a text prompt, for audio-grounded analysis."""
    return generate_content_with_audio_parts(
        api_key=api_key,
        model=model,
        audio_parts=[InlineAudioPart(
            audio=audio,
            mime_type=mime_type if mime_type is not None else f"audio/pcm;rate={sample_rate}",
        )],
        prompt=prompt,
    )


def generate_content_with_audio_parts(
    api_key: str,
    model: str,
    audio_parts: Sequence[InlineAudioPart],
    prompt: str,
    response_schema: dict | None = None,
    read_timeout_s: float | None = None,
    long_form: bool = False,
) -> str:
    """JSON-mode request with ordered, labelled audio parts.

    Labelling each clip lets pronunciation analysis bind a finding to the exact
    learner turn instead of asking the model to guess where a word occurred in
    one long recording.

    ``read_timeout_s`` is the caller's remaining budget. A socket read blocks, so
    an outer deadline cannot cut a slow response short — the socket's own timeout
    is the only thing that can. Callers running under a deadline (pronunciation
    analysis) pass what they have left so one slow round-trip cannot overrun it
    by the full default.

    ``long_form`` is for a whole recorded conversation rather than a clip: the
    read timeout becomes :data:`LONG_FORM_AUDIO_READ_TIMEOUT_S` (``read_timeout_s``
    is then ignored, as in Kotlin) and the output cap
    :data:`LONG_FORM_MAX_OUTPUT_TOKENS`. See :func:`transcribe_long_recording`.
    """
    _require_key(api_key)
    if not audio_parts:
        raise ValueError("At least one audio part is required.")

    normalized_model = normalize_gemini_analysis_model(model)
    if long_form:
        timeout = LONG_FORM_AUDIO_READ_TIMEOUT_S
    elif read_timeout_s is None:
        timeout = AUDIO_READ_TIMEOUT_S
    else:
        timeout = min(max(read_timeout_s, AUDIO_MIN_READ_TIMEOUT_S), AUDIO_READ_TIMEOUT_S)

    # Task first, then label/audio order preserved for exact turn grounding.
    parts: list[dict] = [{"text": prompt}]
    for part in audio_parts:
        if part.label.strip():
            parts.append({"text": part.label})
        send_bytes, send_mime = containerize_inline_audio(part.audio, part.mime_type)
        parts.append({"inlineData": {
            "mimeType": send_mime,
            "data": base64.b64encode(send_bytes).decode("ascii"),
        }})

    generation_config: dict = {
        "responseMimeType": "application/json",
        "maxOutputTokens": LONG_FORM_MAX_OUTPUT_TOKENS if long_form else AUDIO_MAX_OUTPUT_TOKENS,
        "temperature": 0.1,
    }
    if response_schema is not None:
        generation_config["responseSchema"] = response_schema
    payload = {"contents": [{"parts": parts}], "generationConfig": generation_config}

    response = json.loads(transport.request_text(
        get_base_url(normalized_model),
        provider="Gemini",
        headers=_headers(api_key),
        body=json.dumps(payload).encode("utf-8"),
        timeout=timeout,
    ))
    usage_meta = response.get("usageMetadata")
    if usage_meta:
        usage = parse_usage_metadata(usage_meta, normalized_model)
        cost_hook.record(
            "gemini", normalized_model, "audio_analysis",
            usage.input_tokens, usage.output_tokens,
            cost_hook.analysis_cost(
                "gemini", usage.input_tokens, usage.output_tokens, usage.cached_tokens
            ),
            False,
        )
    text = _first_text_part(response)
    if text is None:
        raise errors.unexpected_response("Gemini")
    return text


def transcribe_long_recording(
    api_key: str,
    model: str,
    audio: bytes,
    mime_type: str,
    prompt: str,
    response_schema: dict | None = None,
) -> str:
    """Transcribe one long recording with Gemini and return the model's JSON text.

    The desktop's name for Android's
    ``GeminiService.generateContentWithAudioParts(..., longForm = true)`` as the
    Korean CPX peer mode calls it: a single unlabelled audio part, the caller's
    transcription ``prompt``, an optional structured-output ``response_schema``,
    a 300-second read timeout and a 16,384-token output cap. ``audio`` is the
    recording's bytes and ``mime_type`` its container type (e.g. ``audio/wav``,
    ``audio/mp4``); raw PCM is WAV-wrapped exactly as for every other audio call.

    Blocking — call it off the tkinter thread. Raises ``ValueError`` for a blank
    key and the usual :mod:`app.api.errors` failures otherwise; the model named
    is tried once, with no fallback chain, as on Android.
    """
    return generate_content_with_audio_parts(
        api_key=api_key,
        model=model,
        audio_parts=[InlineAudioPart(audio=audio, mime_type=mime_type)],
        prompt=prompt,
        response_schema=response_schema,
        long_form=True,
    )


# ── text-to-speech ───────────────────────────────────────────────────────────
def synthesize_speech(
    api_key: str,
    text: str,
    voice_name: str | None = None,
    instruction: str = DEFAULT_TTS_INSTRUCTION,
) -> tuple[bytes, int] | None:
    """Synthesize speech via Gemini's audio-output modality.

    Returns ``(audio bytes, sample rate)``, or ``None`` if every model in
    :data:`GEMINI_TTS_MODEL_CHAIN` fails. Detects a WAV container in the response
    and unwraps it; otherwise assumes raw PCM16 at 24 kHz, Gemini's native output
    rate. ``instruction`` replaces the default doctor-to-patient framing (the
    Listening Lab passes accent-narration instructions) while keeping the same
    anti-leak "output only the audio" suffix, so the model never speaks the
    instruction itself.
    """
    if not (api_key or "").strip():
        return None
    for model in GEMINI_TTS_MODEL_CHAIN:
        result = _try_synthesize_speech(api_key, model, text, voice_name, instruction)
        if result is not None:
            return result
    return None


def _try_synthesize_speech(
    api_key: str,
    model: str,
    text: str,
    voice_name: str | None,
    instruction: str,
) -> tuple[bytes, int] | None:
    try:
        generation_config: dict = {"responseModalities": ["AUDIO"]}
        if voice_name and voice_name.strip():
            generation_config["speechConfig"] = {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}
            }
        payload = {
            "contents": [{"parts": [{
                "text": f"{instruction} Output ONLY the audio for this text, "
                        f"absolutely nothing else: {text}",
            }]}],
            "generationConfig": generation_config,
        }
        response = json.loads(transport.request_text(
            get_base_url(model),
            provider="Gemini",
            headers=_headers(api_key),
            body=json.dumps(payload).encode("utf-8"),
            timeout=NETWORK_READ_TIMEOUT_S,
        ))
        usage_meta = response.get("usageMetadata")
        if usage_meta:
            input_tokens = _opt_int(usage_meta, "promptTokenCount")
            output_tokens = _opt_int(usage_meta, "candidatesTokenCount")
            input_rate, output_rate = tts_rates(model)
            cost_hook.record(
                "gemini", model, "tts", input_tokens, output_tokens,
                (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000.0,
                False,
            )
        candidates = response.get("candidates") or []
        if not candidates:
            return None
        parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
        for part in parts:
            inline = (part or {}).get("inlineData")
            if not inline:
                continue
            data = inline.get("data") or ""
            if not data:
                continue
            audio = base64.b64decode(data)
            return unwrap_wav(audio) if is_wav(audio) else (audio, 24000)
        return None
    except Exception:
        return None


def tts_rates(model: str) -> tuple[float, float]:
    """Per-million input/output token prices for the TTS chain."""
    if model == "gemini-3.1-flash-tts-preview":
        return 1.00, 20.00
    return 1.50, 9.00


# ── session analysis ─────────────────────────────────────────────────────────
def call_analysis_once(
    api_key: str,
    model: str,
    prompt: str,
    system_prompt: str,
) -> tuple[str, errors.LlmUsage, str]:
    """One JSON-mode analysis call. Returns ``(text, usage, finish_reason)``. No retry."""
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "generationConfig": {
            "maxOutputTokens": GEMINI_MAX_OUTPUT_TOKENS,
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }
    response = json.loads(transport.request_text(
        get_base_url(model),
        provider="Gemini",
        headers=_headers(api_key),
        body=json.dumps(payload).encode("utf-8"),
        timeout=NETWORK_READ_TIMEOUT_S,
    ))
    usage = parse_usage_metadata(response.get("usageMetadata"), model)
    candidates = response.get("candidates") or []
    if not candidates:
        return "", usage, ""
    first = candidates[0] or {}
    finish_reason = first.get("finishReason") or ""
    parts = (first.get("content") or {}).get("parts") or []
    text = (parts[0] or {}).get("text", "") if parts else ""
    return (text or "").strip(), usage, finish_reason


def describe_analysis_problem(finish_reason: str, raw_text: str) -> str:
    """Why an attempt is unusable, or ``""`` when it is fine.

    Split out of the retry walk so the judgement is testable without a socket:
    it is the whole reason the walk moves on to another model.
    """
    if finish_reason == "MAX_TOKENS":
        return f"hit the {GEMINI_MAX_OUTPUT_TOKENS}-token output limit"
    if finish_reason and finish_reason != "STOP":
        return f"stopped early ({finish_reason})"
    if not is_valid_json(raw_text):
        return "returned incomplete JSON despite finishing normally"
    return ""


def evaluate_prompts_with_usage(
    api_key: str,
    model: str,
    system_prompt: str,
    prompt: str,
    _call: Callable[[str, str, str, str], tuple[str, errors.LlmUsage, str]] | None = None,
) -> tuple[str, errors.LlmUsage]:
    """Walk the free-tier chain for one analysis, accounting for every billed attempt.

    Some models intermittently stop mid-JSON with ``finishReason=STOP``; such a
    response is retried once, then falls through to the next model. If every
    model returns broken JSON the longest attempt is returned, so the caller's
    tolerant parser can still salvage the complete leading sections. A 404 or a
    429 skips to the next model rather than retrying it.

    Google bills every attempt, including the discarded ones, so their usage
    accumulates and is folded into whatever is ultimately returned.

    Kotlin's ``evaluateSessionWithUsage`` takes a transcript and a case and calls
    ``EvalPromptBuilder`` itself; that builder is **LOG-21**. This takes the two
    prompts already built, which is the whole of the Kotlin function apart from
    that one call. ``_call`` is a seam for tests, defaulting to the real request.
    """
    call = _call or call_analysis_once
    normalized_start = normalize_gemini_analysis_model(model)
    models_to_try = _distinct([normalized_start, *GEMINI_FREE_TIER_MODEL_CHAIN])

    best_raw = ""
    best_usage: errors.LlmUsage | None = None
    last_fallback_error: BaseException | None = None
    discarded = [0, 0, 0]  # input, output, cached

    def discard(usage: errors.LlmUsage) -> None:
        discarded[0] += usage.input_tokens
        discarded[1] += usage.output_tokens
        discarded[2] += usage.cached_tokens

    def with_discarded(usage: errors.LlmUsage) -> errors.LlmUsage:
        return errors.LlmUsage(
            input_tokens=usage.input_tokens + discarded[0],
            output_tokens=usage.output_tokens + discarded[1],
            cached_tokens=usage.cached_tokens + discarded[2],
            model_used=usage.model_used,
        )

    for candidate_model in models_to_try:
        broke_out_to_next_model = False
        for retry in range(2):
            try:
                raw_text, usage, finish_reason = call(
                    api_key, candidate_model, prompt, system_prompt
                )
                problem = describe_analysis_problem(finish_reason, raw_text)
                if not problem:
                    # Any earlier salvage candidate was also a billed call.
                    if best_usage is not None:
                        discard(best_usage)
                    return raw_text, with_discarded(usage)
                if len(raw_text) > len(best_raw):
                    # The previous best is now a discarded attempt in its own right.
                    if best_usage is not None:
                        discard(best_usage)
                    best_raw = raw_text
                    best_usage = usage
                else:
                    discard(usage)
                if retry == 0:
                    continue
                broke_out_to_next_model = True
            except BaseException as exc:  # noqa: BLE001 - classified immediately
                if is_gemini_analysis_fallback_error(exc):
                    last_fallback_error = exc
                    broke_out_to_next_model = True
                else:
                    raise
            if broke_out_to_next_model:
                break

    if best_raw:
        return best_raw, with_discarded(best_usage or errors.LlmUsage())
    if last_fallback_error is not None:
        raise errors.all_models_unavailable()
    raise RuntimeError("Gemini fallback list is empty.")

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
    """Gemini walks the free-tier chain, so this bills every attempt, not the last."""
    system_prompt, prompt = eval_prompt_builder.build_eval_prompts(
        transcript, case_json, native_language, analysis_domain, rubric_context)
    return evaluate_prompts_with_usage(api_key, model, system_prompt, prompt)
