"""One safe, user-facing summary of any provider failure — ledger LOG-31.

Port of Android ``api/ApiError.kt`` and ``api/LlmUsage.kt``.

Providers commonly put an entire JSON response in their error body. Keeping that
body out of :class:`ApiRequestException`'s message makes it impossible for a UI
caller to render it into a chat bubble, a session status line, or a toast — the
desktop's error dialog offers a "copy the details and report it" button pointed
at a public repo, so a response body that reached the UI could be pasted into an
issue by a learner who had no way to know what was in it.

The classification order in :func:`classify` is load-bearing and matches Kotlin
exactly: a 429 body that also mentions "unauthorized" is a quota failure only if
the authentication test did not already claim it.
"""
from __future__ import annotations

from dataclasses import dataclass

# ── failure kinds ────────────────────────────────────────────────────────────
AUTHENTICATION = "AUTHENTICATION"
QUOTA = "QUOTA"
MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
INVALID_REQUEST = "INVALID_REQUEST"
TEMPORARY_SERVICE = "TEMPORARY_SERVICE"
NETWORK = "NETWORK"
UNKNOWN = "UNKNOWN"

#: Kotlin's ``ApiFailureKind`` entries, in declaration order.
FAILURE_KINDS = (
    AUTHENTICATION,
    QUOTA,
    MODEL_UNAVAILABLE,
    INVALID_REQUEST,
    TEMPORARY_SERVICE,
    NETWORK,
    UNKNOWN,
)

DEFAULT_FALLBACK_MESSAGE = "The AI request couldn't be completed. Please try again."

_TEMPORARY_KINDS = frozenset({QUOTA, TEMPORARY_SERVICE, NETWORK})
_FALLBACK_KINDS = frozenset({MODEL_UNAVAILABLE, QUOTA})

_AUTH_MARKERS = (
    "unauthenticated", "unauthorized", "invalid_api_key",
    "api key not valid", "authentication",
)
_QUOTA_MARKERS = (
    "resource_exhausted", "resourceexhausted", "insufficient_quota",
    "rate limit", "rate_limit", "too many requests", "quota",
)
_MODEL_MARKERS = ("model_not_found", "model not found", "not_found", "no longer available")
_INVALID_MARKERS = ("invalid_request", "invalid argument", "bad request")
_TEMPORARY_MARKERS = (
    "unavailable", "overloaded", "high demand", "internal error", "service unavailable",
)
_NETWORK_MARKERS = ("timeout", "timed out", "connection reset", "connection refused", "unknownhost")
_LOOKS_LIKE_MARKERS = (
    "resource_exhausted", "quota", "rate limit", "invalid_api_key",
    "unauthenticated", "overloaded",
)


@dataclass(frozen=True)
class LlmUsage:
    """Normalized token usage from one analysis call.

    Port of ``api/LlmUsage.kt``, which was itself shaped to match the ``usage``
    dict :func:`app.analysis.analysis_providers.call_analysis` already returned
    here. Keeping the same field set lets the cost math price a call with no
    provider-specific branches.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    model_used: str = ""

    def as_dict(self) -> dict:
        """The ``call_analysis`` shape, for callers already written against it."""
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
            "model_used": self.model_used,
        }


class ApiRequestException(Exception):
    """A provider failure reduced to a kind plus a message that is safe to show.

    ``exhausted_fallback_chain`` is True when the failure already represents an
    *exhausted* provider-side chain — a call that internally tried every model it
    had (see :func:`app.api.gemini_service.evaluate_session_with_usage` walking
    ``GEMINI_FREE_TIER_MODEL_CHAIN``, each model attempted twice). An outer retry
    layer must not re-run such a call: it doubles an already minute-long attempt
    sequence without adding a single new chance of success.
    """

    def __init__(
        self,
        provider: str,
        status_code: int | None,
        kind: str,
        exhausted_fallback_chain: bool = False,
    ) -> None:
        super().__init__(message_for(provider, kind))
        self.provider = provider
        self.status_code = status_code
        self.kind = kind
        self.exhausted_fallback_chain = exhausted_fallback_chain


def from_http_response(provider: str, status_code: int, response_body: str) -> ApiRequestException:
    return ApiRequestException(provider, status_code, classify(status_code, response_body))


def from_provider_message(provider: str, raw_message: str) -> ApiRequestException:
    """For WebSocket events, which carry a provider error object, not a response."""
    return ApiRequestException(provider, None, classify(None, raw_message))


def all_models_unavailable(provider: str = "Gemini") -> ApiRequestException:
    return ApiRequestException(provider, 429, QUOTA, exhausted_fallback_chain=True)


def unexpected_response(provider: str) -> ApiRequestException:
    return ApiRequestException(provider, None, UNKNOWN)


def message_for(provider: str, kind: str) -> str:
    """Safe to show directly in UI. Never contains a response body or raw JSON."""
    if kind == AUTHENTICATION:
        return f"{provider} could not verify the API key. Check it in Preferences."
    if kind == QUOTA:
        return (
            f"{provider} API usage limit has been reached. Try again later, "
            f"use another model/provider, or check your API plan."
        )
    if kind == MODEL_UNAVAILABLE:
        return f"{provider} model is unavailable. Choose another model in Preferences and try again."
    if kind == INVALID_REQUEST:
        return f"{provider} rejected this request. Check the selected model and try again."
    if kind == TEMPORARY_SERVICE:
        return f"{provider} is temporarily unavailable. Please try again shortly."
    if kind == NETWORK:
        return f"Couldn't reach {provider}. Check your internet connection and try again."
    return f"{provider} returned an unexpected error. Please try again."


def classify(status_code: int | None, raw: str) -> str:
    """Reduce a status code plus an error body to one :data:`FAILURE_KINDS` entry.

    Order matters and is Kotlin's. Note the temporary-service test binds as
    ``(status_code is not None and status_code >= 500) or any(...)`` — Kotlin's
    ``&&`` binds tighter than ``||``, so a 200 response whose body says
    "overloaded" still classifies as temporary.
    """
    text = (raw or "").lower()
    if status_code in (401, 403) or any(m in text for m in _AUTH_MARKERS):
        return AUTHENTICATION
    if status_code == 429 or any(m in text for m in _QUOTA_MARKERS):
        return QUOTA
    if status_code == 404 or any(m in text for m in _MODEL_MARKERS):
        return MODEL_UNAVAILABLE
    if status_code == 400 or any(m in text for m in _INVALID_MARKERS):
        return INVALID_REQUEST
    if (status_code is not None and status_code >= 500) or any(m in text for m in _TEMPORARY_MARKERS):
        return TEMPORARY_SERVICE
    if any(m in text for m in _NETWORK_MARKERS):
        return NETWORK
    return UNKNOWN


def looks_like_api_failure(text: str) -> bool:
    """True when an arbitrary exception message reads like a provider response."""
    lower = (text or "").lower()
    return (
        lower.lstrip().startswith("{")
        or "http 4" in lower
        or "http 5" in lower
        or any(m in lower for m in _LOOKS_LIKE_MARKERS)
    )


def infer_provider(text: str) -> str:
    lower = (text or "").lower()
    if "openai" in lower:
        return "OpenAI"
    if "claude" in lower or "anthropic" in lower:
        return "Claude"
    if "azure" in lower:
        return "Azure Speech"
    return "The AI service"


def user_message(error: BaseException, fallback: str = DEFAULT_FALLBACK_MESSAGE) -> str:
    """Safe to show directly in UI. Never returns an API response body or raw JSON."""
    if isinstance(error, ApiRequestException):
        return str(error) or fallback
    if _is_transport_error(error):
        return message_for("The AI service", NETWORK)
    text = _message_of(error)
    if looks_like_api_failure(text):
        return message_for(infer_provider(text), classify(None, text))
    return fallback


def is_quota(error: BaseException) -> bool:
    return isinstance(error, ApiRequestException) and error.kind == QUOTA


def is_temporary(error: BaseException) -> bool:
    if isinstance(error, ApiRequestException):
        return error.kind in _TEMPORARY_KINDS
    if _is_transport_error(error):
        return True
    text = _message_of(error)
    return looks_like_api_failure(text) and classify(None, text) in _TEMPORARY_KINDS


def is_fallback_kind(error: BaseException) -> bool:
    """MODEL_UNAVAILABLE or QUOTA — the two kinds worth trying another model for."""
    return isinstance(error, ApiRequestException) and error.kind in _FALLBACK_KINDS


def _is_transport_error(error: BaseException) -> bool:
    """Python's stand-in for Kotlin's ``UnknownHostException`` / ``SocketTimeoutException`` / ``IOException``.

    ``socket.timeout`` became an alias of :class:`OSError` in Python 3.10, and
    ``urllib.error.URLError`` subclasses it, so one test covers all three Kotlin
    names. :class:`ApiRequestException` is checked first by both callers, so an
    already-classified failure never reaches here.
    """
    return isinstance(error, OSError)


def _message_of(error: BaseException) -> str:
    """Kotlin's ``throwable.message.orEmpty()``.

    A Python exception raised with no argument stringifies to ``""`` already; one
    raised with an explicit ``None`` stringifies to ``"None"``, a message Kotlin
    would never see. Normalize that back to empty so the two languages classify
    the same exception identically.
    """
    if not error.args:
        return ""
    if error.args[0] is None:
        return ""
    return str(error)
