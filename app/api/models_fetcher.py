"""Verify an API key and list its models, at zero token cost — ledger LOG-31.

Port of Android ``api/ModelsFetcher.kt``. The desktop had no equivalent: a key
pasted into Preferences was accepted on faith and only failed at the end of the
learner's first session, when the analysis call finally ran. A ``GET`` against
each provider's models endpoint answers "is this key good?" without spending a
token, and the same response supplies the model list the dropdowns show.

The two filters are the reason the raw list is not shown directly: a provider's
model index includes embedding, image, realtime, and speech models that cannot
serve a post-session analysis at all. Each filter starts from a preset list —
the models this app is actually tuned for, which must appear even when the
account's index does not list them — and appends whatever else survives.
"""
from __future__ import annotations

import json

from app.api import errors, transport

# ── verification status ──────────────────────────────────────────────────────
NOT_SET = "NOT_SET"
VERIFYING = "VERIFYING"
VERIFIED = "VERIFIED"
INVALID_KEY = "INVALID_KEY"
ERROR = "ERROR"

#: Kotlin's ``ProviderStatus`` entries, in declaration order.
PROVIDER_STATUSES = (NOT_SET, VERIFYING, VERIFIED, INVALID_KEY, ERROR)

VERIFY_TIMEOUT_S = 8.0

GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
OPENAI_MODELS_URL = "https://api.openai.com/v1/models"
CLAUDE_MODELS_URL = "https://api.anthropic.com/v1/models"

#: Models this app is tuned for. Always offered, whatever the account's index says.
# Android bfbc553f (2026-10-01): newest Flash first; `gemini-3.1-pro-preview`
# replaces the `gemini-3.5-pro` / `gemini-3.1-pro` entries. The analysis
# *fallback chain* (gemini_service.GEMINI_FREE_TIER_MODEL_CHAIN) did not change.
GEMINI_ANALYSIS_PRESETS = [
    "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash",
    "gemini-3.1-pro-preview", "gemini-2.5-pro", "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite", "gemini-2.5-flash-lite",
]
OPENAI_ANALYSIS_PRESETS = ["gpt-5.1", "gpt-5.6-sol", "gpt-5.6-luna"]
CLAUDE_ANALYSIS_PRESETS = ["claude-sonnet-5", "claude-opus-4-8", "claude-haiku-4-5"]

GEMINI_LIVE_PRESETS = [
    "gemini-3.8-live", "gemini-3.8-live-extended-thinking", "gemini-3.1-flash-live-preview",
]
OPENAI_LIVE_PRESETS = ["gpt-realtime-2.1", "gpt-4o-realtime-preview"]

_GEMINI_ANALYSIS_EXCLUDE = (
    "embedding", "aqa", "imagen", "veo", "realtime", "live", "tts", "audio",
    "image", "transcribe", "omni",
)
# The whole 2.0 family is retired; an account's index can still list it.
_GEMINI_RETIRED_PREFIX = "gemini-2.0-"
_GEMINI_ANALYSIS_REQUIRE_ANY = ("gemini", "gemma")

_OPENAI_ANALYSIS_EXCLUDE = (
    "realtime", "audio", "whisper", "dall-e", "embedding", "tts", "babbage", "davinci",
)
_OPENAI_ANALYSIS_PREFIXES = ("gpt-", "o1", "o3", "chatgpt-")

_GEMINI_LIVE_MARKERS = ("live", "native-audio", "bidi", "realtime")
# Live-adjacent models that cannot hold a conversation (translation, STT, TTS).
_GEMINI_LIVE_EXCLUDE = ("translate", "transcribe", "tts")
_OPENAI_LIVE_MARKERS = ("realtime", "voice")


class ProviderVerificationResult:
    """A verification outcome the Preferences screen can render directly."""

    __slots__ = ("status", "message", "available_models")

    def __init__(
        self,
        status: str,
        message: str = "",
        available_models: list[str] | None = None,
    ) -> None:
        self.status = status
        self.message = message
        self.available_models = available_models or []

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "message": self.message,
            "available_models": list(self.available_models),
        }

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ProviderVerificationResult):
            return NotImplemented
        return self.as_dict() == other.as_dict()

    def __repr__(self) -> str:
        return f"ProviderVerificationResult({self.as_dict()!r})"


def verify_and_fetch_models(provider: str, api_key: str) -> ProviderVerificationResult:
    """Verify a key and fetch its model ids with zero token cost."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return ProviderVerificationResult(NOT_SET)

    name = (provider or "").strip().lower()
    try:
        if name == "gemini":
            return _fetch_gemini_models(clean_key)
        if name == "openai":
            return _fetch_openai_models(clean_key)
        if name == "claude":
            return _fetch_claude_models(clean_key)
        # Kotlin interpolates the caller's original string here, untrimmed.
        return ProviderVerificationResult(ERROR, f"Unknown provider: {provider}")
    except Exception as exc:  # noqa: BLE001 - every failure becomes a status
        display_name = _capitalize((provider or "").strip()) or "AI provider"
        failure = errors.from_provider_message(display_name, errors._message_of(exc))
        status = INVALID_KEY if failure.kind == errors.AUTHENTICATION else ERROR
        return ProviderVerificationResult(status, str(failure))


def _fetch_gemini_models(api_key: str) -> ProviderVerificationResult:
    # Credential in a header, not the query string, so it cannot leak through a
    # reproduced URL. Matches what GeminiService does against the same API.
    body = _get(GEMINI_MODELS_URL, {"x-goog-api-key": api_key}, "Gemini")
    models = []
    for item in _array(json.loads(body), "models"):
        raw_name = str(item.get("name") or "")
        clean = raw_name[len("models/"):] if raw_name.startswith("models/") else raw_name
        if clean:
            models.append(clean)
    return _verified(models)


def _fetch_openai_models(api_key: str) -> ProviderVerificationResult:
    body = _get(OPENAI_MODELS_URL, {"Authorization": f"Bearer {api_key}"}, "OpenAI")
    return _verified(_ids(json.loads(body)))


def _fetch_claude_models(api_key: str) -> ProviderVerificationResult:
    body = _get(
        CLAUDE_MODELS_URL,
        {"x-api-key": api_key, "anthropic-version": "2023-06-01"},
        "Claude",
    )
    return _verified(_ids(json.loads(body)))


def verification_failure(provider: str, status_code: int, raw_error: str) -> ProviderVerificationResult:
    """An HTTP failure as a status the Preferences screen can render."""
    failure = errors.from_http_response(provider, status_code, raw_error)
    status = INVALID_KEY if failure.kind == errors.AUTHENTICATION else ERROR
    return ProviderVerificationResult(status, str(failure))


def filter_analysis_models(provider: str, all_models: list[str]) -> list[str]:
    """Narrow a raw model index to candidates for post-session text/multimodal analysis."""
    name = (provider or "").strip().lower()
    if name == "gemini":
        filtered = [
            m for m in all_models
            if not any(bad in m.lower() for bad in _GEMINI_ANALYSIS_EXCLUDE)
            and not m.lower().startswith(_GEMINI_RETIRED_PREFIX)
            and any(good in m.lower() for good in _GEMINI_ANALYSIS_REQUIRE_ANY)
        ]
        return _distinct(GEMINI_ANALYSIS_PRESETS + filtered)
    if name == "openai":
        filtered = [
            m for m in all_models
            if not any(bad in m.lower() for bad in _OPENAI_ANALYSIS_EXCLUDE)
            and any(m.lower().startswith(p) for p in _OPENAI_ANALYSIS_PREFIXES)
        ]
        return _distinct(OPENAI_ANALYSIS_PRESETS + filtered)
    if name == "claude":
        filtered = [m for m in all_models if "claude" in m.lower()]
        return _distinct(CLAUDE_ANALYSIS_PRESETS + filtered)
    return []


def filter_live_voice_models(provider: str, all_models: list[str]) -> list[str]:
    """Narrow a raw model index to candidates for bidirectional / realtime voice.

    Excludes the purely text/chat models — a sonnet or a text-only flash cannot
    hold a live conversation, and offering one produces a session that connects
    and then never speaks.
    """
    name = (provider or "").strip().lower()
    if name == "gemini":
        filtered = [
            m for m in all_models
            if any(marker in m.lower() for marker in _GEMINI_LIVE_MARKERS)
            and not any(bad in m.lower() for bad in _GEMINI_LIVE_EXCLUDE)
            and not m.lower().startswith(_GEMINI_RETIRED_PREFIX)
        ]
        return _distinct(GEMINI_LIVE_PRESETS + filtered)
    if name == "openai":
        filtered = [
            m for m in all_models
            if any(marker in m.lower() for marker in _OPENAI_LIVE_MARKERS)
        ]
        return _distinct(OPENAI_LIVE_PRESETS + filtered)
    return []


# ── internals ────────────────────────────────────────────────────────────────
def _get(url: str, headers: dict, provider: str) -> str:
    return transport.request_text(
        url, provider=provider, method="GET", headers=headers, timeout=VERIFY_TIMEOUT_S
    )


def _array(root: object, key: str) -> list[dict]:
    if not isinstance(root, dict):
        return []
    value = root.get(key)
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _ids(root: object) -> list[str]:
    ids = []
    for item in _array(root, "data"):
        model_id = str(item.get("id") or "")
        if model_id:
            ids.append(model_id)
    return ids


def _verified(models: list[str]) -> ProviderVerificationResult:
    """Kotlin sorts by UTF-16 code unit and Python by code point; model ids are
    ASCII, where the two orders are identical."""
    return ProviderVerificationResult(
        status=VERIFIED,
        message=f"Verified ({len(models)} models found)",
        available_models=sorted(models),
    )


def _capitalize(value: str) -> str:
    """Kotlin's ``replaceFirstChar { it.uppercase() }`` — the rest of the string is left alone."""
    return value[:1].upper() + value[1:]


def _distinct(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result
