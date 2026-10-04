"""Azure Speech: blind transcription and phoneme-level pronunciation evidence — ledger LOG-31.

Port of Android ``api/AzureSpeechService.kt``. The desktop had nothing here.

Two calls, and the distinction between them is the whole point:

* :func:`transcribe_blind` asks a specialist recognizer, with no reference text,
  what it *heard*. That is the app's definition of intelligibility — a real
  listener's transcript, not a similarity score against a native reference.
* :func:`assess_pronunciation` runs only *after* blind STT has already failed,
  to locate the blocker. Its result deliberately drops Azure's overall
  ``PronScore``, ``FluencyScore``, ``CompletenessScore`` and ``ProsodyScore``:
  those reward native-reference similarity, which this app does not grade.
"""
from __future__ import annotations

import base64
import json
import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from app.api import errors, transport

BLIND_MAX_SECONDS = 60
DIAGNOSTIC_MAX_SECONDS = 30

CONNECT_TIMEOUT_S = 20.0
READ_TIMEOUT_S = 45.0

#: Azure region ids: 3–40 chars, lowercase alphanumeric with interior hyphens.
REGION_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$")

#: Below this the recognizer is telling us it was guessing at the word.
UNCERTAIN_WORD_CONFIDENCE = 0.65
MAX_UNCERTAIN_WORDS = 8

#: Azure reports offsets in 100-nanosecond ticks.
TICKS_PER_MS = 10_000

#: 16 kHz, 16-bit, mono.
WAV_BYTES_PER_SECOND = 32_000
WAV_HEADER_BYTES = 44


@dataclass(frozen=True)
class AzureBlindTranscription:
    text: str
    confidence: float
    uncertain_words: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AzurePhonemeEvidence:
    phoneme: str
    accuracy: float | None


@dataclass(frozen=True)
class AzureWordEvidence:
    word: str
    accuracy: float | None
    error_type: str
    start_ms: int | None
    end_ms: int | None
    phonemes: list[AzurePhonemeEvidence] = field(default_factory=list)


@dataclass(frozen=True)
class AzurePronunciationEvidence:
    """Deliberately excludes Azure's overall scores — see the module docstring."""

    recognized_text: str
    words: list[AzureWordEvidence] = field(default_factory=list)


def normalize_region(region: str) -> str:
    normalized = (region or "").strip().lower()
    if not REGION_PATTERN.match(normalized):
        raise ValueError("Azure Speech region is invalid")
    return normalized


def endpoint(region: str, language: str = "en-US") -> str:
    safe_region = normalize_region(region)
    safe_language = _java_url_encode(language)
    return (
        f"https://{safe_region}.stt.speech.microsoft.com/"
        f"speech/recognition/conversation/cognitiveservices/v1"
        f"?language={safe_language}&format=detailed"
    )


def pronunciation_assessment_config(reference_text: str) -> dict:
    """The assessment header's payload, before Base64.

    ``EnableProsodyAssessment`` stays off on purpose: prosody scoring is
    native-similarity grading, which is the thing this app declines to do.
    """
    return {
        "ReferenceText": reference_text[:1000],
        "GradingSystem": "HundredMark",
        "Granularity": "Phoneme",
        "Dimension": "Comprehensive",
        "EnableMiscue": True,
        "EnableProsodyAssessment": False,
        "PhonemeAlphabet": "IPA",
        "NBestPhonemeCount": 3,
    }


def pronunciation_assessment_header(reference_text: str) -> str:
    """Base64 of :func:`pronunciation_assessment_config`.

    The exact string is not pinned by a golden vector: ``org.json``'s
    ``JSONObject`` stores keys in a ``HashMap``, so the byte order of the JSON
    Kotlin encodes is not a property either language controls. The config dict
    is pinned instead, which is the part that has meaning to Azure.
    """
    payload = json.dumps(pronunciation_assessment_config(reference_text), separators=(",", ":"))
    return base64.b64encode(payload.encode("utf-8")).decode("ascii")


def transcribe_blind(
    subscription_key: str,
    region: str,
    audio: bytes,
    mime_type: str = "audio/wav",
    language: str = "en-US",
) -> AzureBlindTranscription:
    if not (subscription_key or "").strip():
        raise ValueError("Azure Speech key is not set")
    wav = _azure_wav_bytes(audio, mime_type)
    if estimated_wav_seconds(wav) > BLIND_MAX_SECONDS:
        raise ValueError("Recording exceeds Azure's 60-second short-audio limit")
    parsed = parse_blind_response(
        _post_audio(subscription_key, region, language, wav, pronunciation_header=None)
    )
    if parsed is None:
        raise RuntimeError("Azure Speech returned no reliable transcript")
    return parsed


def assess_pronunciation(
    subscription_key: str,
    region: str,
    audio: bytes,
    reference_text: str,
    mime_type: str = "audio/wav",
    language: str = "en-US",
) -> AzurePronunciationEvidence:
    if not (subscription_key or "").strip():
        raise ValueError("Azure Speech key is not set")
    if not (reference_text or "").strip():
        raise ValueError("Pronunciation reference text is empty")
    wav = _azure_wav_bytes(audio, mime_type)
    if estimated_wav_seconds(wav) > DIAGNOSTIC_MAX_SECONDS:
        raise ValueError("Recording exceeds Azure's 30-second pronunciation-assessment limit")
    parsed = parse_pronunciation_response(
        _post_audio(
            subscription_key, region, language, wav,
            pronunciation_header=pronunciation_assessment_header(reference_text),
        )
    )
    if parsed is None:
        raise RuntimeError("Azure Speech returned no pronunciation details")
    return parsed


def parse_blind_response(raw: str) -> AzureBlindTranscription | None:
    """Parse a detailed-format recognition response, or ``None`` if unusable."""
    try:
        root = json.loads(raw)
        if not isinstance(root, dict):
            return None
        if _opt_str(root, "RecognitionStatus", "Success") != "Success":
            return None
        n_best = root.get("NBest")
        best: dict | None = None
        if isinstance(n_best, list) and n_best:
            candidates = [item for item in n_best if isinstance(item, dict)]
            if candidates:
                # Kotlin's maxByOrNull keeps the FIRST maximum on a tie.
                best = max(candidates, key=lambda item: _opt_double(item, "Confidence", 0.0))

        text = ""
        if best is not None:
            text = _opt_str(best, "Display")
            if not text.strip():
                text = _opt_str(best, "Lexical")
        if not text.strip():
            text = _opt_str(root, "DisplayText")
        text = text.strip()
        if not text:
            return None

        confidence = 0.0
        if best is not None:
            raw_confidence = _opt_double(best, "Confidence", 0.0)
            if 0.0 <= raw_confidence <= 1.0:
                confidence = raw_confidence

        uncertain: list[str] = []
        words = best.get("Words") if best is not None else None
        if isinstance(words, list):
            for word in words:
                if not isinstance(word, dict):
                    continue
                if _opt_double(word, "Confidence", 1.0) < UNCERTAIN_WORD_CONFIDENCE:
                    label = _opt_str(word, "Word").strip()
                    if label:
                        uncertain.append(label)
        return AzureBlindTranscription(text, confidence, _distinct(uncertain)[:MAX_UNCERTAIN_WORDS])
    except Exception:
        return None


def parse_pronunciation_response(raw: str) -> AzurePronunciationEvidence | None:
    """Parse a pronunciation-assessment response, or ``None`` if unusable."""
    try:
        root = json.loads(raw)
        if not isinstance(root, dict):
            return None
        if _opt_str(root, "RecognitionStatus", "Success") != "Success":
            return None
        n_best = root.get("NBest")
        if not isinstance(n_best, list) or not n_best or not isinstance(n_best[0], dict):
            return None
        best = n_best[0]
        recognized = _opt_str(best, "Display", _opt_str(root, "DisplayText")).strip()

        words: list[AzureWordEvidence] = []
        words_json = best.get("Words")
        if isinstance(words_json, list):
            for word in words_json:
                if not isinstance(word, dict):
                    continue
                assessment = word.get("PronunciationAssessment")
                assessment = assessment if isinstance(assessment, dict) else None
                accuracy = _score_from(word, assessment, "AccuracyScore")
                if assessment is not None:
                    error_type = _opt_str(assessment, "ErrorType", _opt_str(word, "ErrorType", "None"))
                else:
                    error_type = _opt_str(word, "ErrorType", "None")
                offset = _opt_long(word, "Offset", -1)
                duration = _opt_long(word, "Duration", -1)
                start_ms = int(offset // TICKS_PER_MS) if offset >= 0 else None
                end_ms = (
                    int((offset + duration) // TICKS_PER_MS)
                    if offset >= 0 and duration >= 0
                    else None
                )
                phonemes: list[AzurePhonemeEvidence] = []
                phonemes_json = word.get("Phonemes")
                if isinstance(phonemes_json, list):
                    for phoneme in phonemes_json:
                        if not isinstance(phoneme, dict):
                            continue
                        nested = phoneme.get("PronunciationAssessment")
                        nested = nested if isinstance(nested, dict) else None
                        phonemes.append(AzurePhonemeEvidence(
                            phoneme=_opt_str(phoneme, "Phoneme").strip(),
                            accuracy=_score_from(phoneme, nested, "AccuracyScore"),
                        ))
                phonemes = [p for p in phonemes if p.phoneme]
                display_word = _opt_str(word, "Word").strip()
                if display_word:
                    words.append(AzureWordEvidence(
                        word=display_word,
                        accuracy=accuracy,
                        error_type=error_type if error_type.strip() else "None",
                        start_ms=start_ms,
                        end_ms=end_ms,
                        phonemes=phonemes,
                    ))
        return AzurePronunciationEvidence(recognized_text=recognized, words=words)
    except Exception:
        return None


def estimated_wav_seconds(audio: bytes) -> int:
    """Duration rounded *up*, so a clip one byte over the limit is rejected."""
    payload = max(len(audio) - WAV_HEADER_BYTES, 0)
    return (payload + WAV_BYTES_PER_SECOND - 1) // WAV_BYTES_PER_SECOND


# ── internals ────────────────────────────────────────────────────────────────
def _post_audio(
    subscription_key: str,
    region: str,
    language: str,
    wav_bytes: bytes,
    pronunciation_header: str | None,
) -> str:
    headers = {
        "Ocp-Apim-Subscription-Key": subscription_key.strip(),
        "Content-Type": "audio/wav; codecs=audio/pcm; samplerate=16000",
        "Accept": "application/json",
    }
    if pronunciation_header is not None:
        headers["Pronunciation-Assessment"] = pronunciation_header
    # transport raises ApiRequestException on non-2xx, dropping the response body
    # at that boundary so it can never be rendered by a UI caller.
    return transport.request_text(
        endpoint(region, language),
        provider="Azure Speech",
        headers=headers,
        body=wav_bytes,
        timeout=READ_TIMEOUT_S,
    )


def _azure_wav_bytes(audio: bytes, mime_type: str) -> bytes:
    from app.api.gemini_service import containerize_inline_audio

    data, container_mime = containerize_inline_audio(audio, mime_type)
    if not container_mime.lower().startswith("audio/wav"):
        raise ValueError("Azure Speech requires 16 kHz PCM WAV audio")
    return data


def _java_url_encode(value: str) -> str:
    """``java.net.URLEncoder.encode(value, "UTF-8")``.

    Differs from :func:`urllib.parse.quote_plus` at two characters: Java leaves
    ``*`` unescaped and escapes ``~``, Python does the opposite. Language tags
    never contain either, but a divergence that only shows up on unusual input is
    exactly the kind this port exists to remove.
    """
    encoded = urllib.parse.quote_plus(value, safe="*")
    return encoded.replace("~", "%7E")


def _distinct(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _opt_str(obj: dict, key: str, default: str = "") -> str:
    """``org.json``'s ``optString`` — present-but-not-a-string coerces via toString."""
    if key not in obj:
        return default
    value = obj[key]
    if value is None:
        return default
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _opt_double(obj: dict, key: str, default: float) -> float:
    """``org.json``'s ``optDouble`` — a numeric *string* parses, anything else is the default."""
    value = obj.get(key, None)
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _opt_long(obj: dict, key: str, default: int) -> int:
    value = _opt_double(obj, key, float(default))
    try:
        return int(value)
    except (OverflowError, ValueError):
        return default


def _score_from(direct: dict, nested: dict | None, key: str) -> float | None:
    """Nested ``PronunciationAssessment`` wins; a score outside 0–100 is dropped."""
    value: float | None = None
    if nested is not None:
        candidate = _opt_double(nested, key, float("nan"))
        if candidate == candidate:  # not NaN
            value = candidate
    if value is None:
        candidate = _opt_double(direct, key, float("nan"))
        if candidate == candidate:
            value = candidate
    if value is None or not (0.0 <= value <= 100.0):
        return None
    return value
