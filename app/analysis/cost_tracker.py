"""
Token counting and API cost tracking for a single session.

Tracks:
  - Claude API (Anthropic) — analysis call
  - Gemini Live (estimated from transcript chars, billed per second of audio)
  - OpenAI Realtime (estimated from transcript tokens, billed per token)

Pricing constants are current as of 2025-Q4. Update if rates change.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional, Sequence


# ── Anthropic Claude pricing (per 1M tokens, USD) ────────────────────────────
# claude-sonnet-4-6 (the analysis model)
CLAUDE_INPUT_PRICE_PER_1M = 3.00
CLAUDE_OUTPUT_PRICE_PER_1M = 15.00

# ── Non-Claude analysis (text) pricing (per 1M tokens, USD) ──────────────────
# Used when the user selects Gemini or OpenAI as the feedback backend.
# These are approximate as of 2026-Q2 — update if rates change. Output tokens
# include any hidden reasoning tokens these models spend.
# gemini-3.5-flash (text analysis call)
GEMINI_ANALYSIS_INPUT_PRICE_PER_1M = 0.50
GEMINI_ANALYSIS_OUTPUT_PRICE_PER_1M = 3.00
# gpt-5.1 (text analysis call)
OPENAI_ANALYSIS_INPUT_PRICE_PER_1M = 1.25
OPENAI_ANALYSIS_OUTPUT_PRICE_PER_1M = 10.00

# Display labels / models for the analysis section of the cost report.
# Keep these model strings in sync with analysis_providers.ANALYSIS_MODELS.
ANALYSIS_PROVIDER_LABELS = {
    "claude": "Claude API",
    "gemini": "Gemini API",
    "openai": "OpenAI API",
}
ANALYSIS_PROVIDER_MODELS = {
    "claude": "claude-sonnet-4-6",
    "gemini": "gemini-3.5-flash",
    "openai": "gpt-5.1",
}

# ── Gemini Live pricing (per 1M tokens, USD) ─────────────────────────────────
# gemini-2.0-flash-live; audio input billed as tokens (~32 tokens/second at 16kHz)
GEMINI_AUDIO_INPUT_PRICE_PER_1M = 0.50   # audio tokens (multimodal input)
GEMINI_TEXT_OUTPUT_PRICE_PER_1M = 1.50   # text output tokens
GEMINI_AUDIO_SECONDS_TO_TOKENS = 32      # ~32 tokens per audio second

# ── OpenAI Realtime pricing (per 1M tokens, USD) ─────────────────────────────
# gpt-4o-realtime-preview. Rates re-synced from the Android upstream, which
# carries the current published prices; the desktop had been quoting the old
# ones and overstating every Realtime session by roughly 3x. Caught by
# tests/golden/vectors/cost_tracker.golden.json (ledger LOG-28).
OPENAI_AUDIO_INPUT_PRICE_PER_1M = 32.00  # audio input tokens
OPENAI_AUDIO_OUTPUT_PRICE_PER_1M = 64.00  # audio output tokens
OPENAI_TEXT_INPUT_PRICE_PER_1M = 4.00
OPENAI_TEXT_OUTPUT_PRICE_PER_1M = 24.00
# Audio tokens: ~32 tokens/second at 16kHz PCM16
OPENAI_AUDIO_SECONDS_TO_TOKENS = 32
# Rough natural speech rate, used to estimate spoken-audio duration from the
# length of the transcribed text (~15 characters per second of speech).
SPEECH_CHARS_PER_SECOND = 15


# ── LOG-22 · per-model pricing and Live's real billing shape ─────────────────
#
# What was here before priced a Gemini Live session as `duration x one rate`.
# That is structurally wrong in two ways, both of which push the number far too
# low, and `tests/golden/provenance.py` has been carrying a note saying so:
# Kotlin keeps the old formula alive only as `computeGeminiVoiceCostPythonParity`,
# whose own comment reads "Do not price anything with this".

#: Audio tokens per second of 16 kHz PCM, by model generation.
#:
#: Google documents 32 tokens/second for the Gemini 3.x audio stack, while the
#: per-minute equivalents published alongside the Live rates ($0.005/min in at
#: $3/1M ≈ 27.8 tok/s, $0.018/min out at $12/1M = 25 tok/s) imply something
#: closer to 25. The 2.x Live/native-audio generation is documented at 25. So the
#: rate is keyed off the model family rather than one constant for everything.
GEMINI_3X_AUDIO_SECONDS_TO_TOKENS = 32
GEMINI_2X_AUDIO_SECONDS_TO_TOKENS = 25

#: Gemini Live pricing for the default Live model, kept in sync with the matching
#: :data:`VOICE_MODEL_PRICING` row (which is what the exact-usage path prices with).
GEMINI_TEXT_INPUT_PRICE_PER_1M = 0.75
GEMINI_AUDIO_OUTPUT_PRICE_PER_1M = 12.00

_GEMINI_2X_MODEL = re.compile(r"gemini-(1\.|2\.|2-|live-2)")


def gemini_audio_tokens_per_second(model: str) -> int:
    """Audio tokens per second for a Live model id, defaulting to 3.x."""
    clean = (model or "").strip()
    if clean.startswith("models/"):
        clean = clean[len("models/"):]
    clean = clean.lower()
    if not clean:
        return GEMINI_3X_AUDIO_SECONDS_TO_TOKENS
    if _GEMINI_2X_MODEL.search(clean):
        return GEMINI_2X_AUDIO_SECONDS_TO_TOKENS
    return GEMINI_3X_AUDIO_SECONDS_TO_TOKENS


@dataclass(frozen=True)
class LlmModelPricing:
    provider: str
    display_name: str
    input_price_per_1m: float
    output_price_per_1m: float
    cache_price_per_1m: float | None = None
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class VoiceModelPricing:
    provider: str
    aliases: tuple[str, ...]
    text_input_price_per_1m: float
    audio_input_price_per_1m: float
    text_output_price_per_1m: float
    audio_output_price_per_1m: float
    cached_text_input_price_per_1m: float = 0.0
    cached_audio_input_price_per_1m: float = 0.0


#: Standard paid-tier list prices, verified against provider pricing on 2026-07-24.
#:
#: Cached input rates are 10% of the matching uncached rate for every Gemini
#: 2.5-and-newer model, which is what Live's implicit caching bills a context hit
#: at. Leaving them at 0.0 makes every cache hit look free — and Live re-sends the
#: whole conversation context every turn, so on a long session the bucket that
#: gets zeroed out is the largest one.
VOICE_MODEL_PRICING = [
    VoiceModelPricing(
        "gemini", ("gemini-3.1-flash-live-preview", "gemini-3.1-flash-live"),
        0.75, 3.00, 4.50, 12.00, 0.075, 0.30,
    ),
    VoiceModelPricing(
        "gemini",
        (
            "gemini-2.5-flash-native-audio-preview-12-2025",
            "gemini-2.5-flash-native-audio",
            "gemini-2.5-flash-live",
            "gemini-live-2.5-flash",
        ),
        0.50, 3.00, 2.00, 12.00, 0.05, 0.30,
    ),
    VoiceModelPricing(
        "openai", ("gpt-realtime-2.1", "gpt-realtime-2"),
        4.00, 32.00, 24.00, 64.00, 0.40, 0.40,
    ),
    VoiceModelPricing(
        "openai", ("gpt-4o-realtime-preview",),
        5.00, 40.00, 20.00, 80.00, 2.50, 2.50,
    ),
]

#: Charges nothing, for backends that genuinely cost nothing (mock) or are unknown.
_FREE_VOICE_PRICING = VoiceModelPricing("none", (), 0.0, 0.0, 0.0, 0.0)

_VOICE_FAMILY = re.compile(r"^([a-z]+)[-.]?(\d+(?:\.\d+)?)")


def _voice_model_family_key(model: str) -> str:
    """"gemini-2.5-flash-native-audio-preview-12-2025" -> "gemini-2.5"."""
    match = _VOICE_FAMILY.match(model)
    return f"{match.group(1)}-{match.group(2)}" if match else model


def lookup_voice_model_pricing(provider: str, model: str) -> VoiceModelPricing:
    """List pricing for a realtime model.

    An id the table does not know still has to price *something*, and taking
    whichever row happens to sit first silently charged 3.x rates for a 2.x
    session (text output 4.50 vs 2.00). Unknown ids resolve by model family
    first, and only then by the provider's newest entry. An unknown *provider*
    returns free pricing rather than raising.
    """
    clean = (model or "").strip()
    if clean.startswith("models/"):
        clean = clean[len("models/"):]
    clean = clean.lower()
    for_provider = [p for p in VOICE_MODEL_PRICING
                    if p.provider.lower() == (provider or "").lower()]
    if not for_provider:
        return _FREE_VOICE_PRICING
    for pricing in for_provider:
        for alias in pricing.aliases:
            if clean == alias or clean.startswith(f"{alias}-"):
                return pricing
    if clean:
        family = _voice_model_family_key(clean)
        for pricing in for_provider:
            if any(_voice_model_family_key(alias) == family for alias in pricing.aliases):
                return pricing
    return for_provider[0]


def compute_voice_cost(usage) -> float:
    """List-price cost from provider-reported realtime token modalities."""
    pricing = lookup_voice_model_pricing(usage.provider, usage.model)
    cached_text = min(max(usage.cached_input_text_tokens, 0),
                      max(usage.input_text_tokens, 0))
    cached_audio = min(max(usage.cached_input_audio_tokens, 0),
                       max(usage.input_audio_tokens, 0))
    per_million = (
        max(usage.input_text_tokens - cached_text, 0) * pricing.text_input_price_per_1m
        + max(usage.input_audio_tokens - cached_audio, 0) * pricing.audio_input_price_per_1m
        + cached_text * pricing.cached_text_input_price_per_1m
        + cached_audio * pricing.cached_audio_input_price_per_1m
        + (usage.output_text_tokens + usage.thinking_tokens) * pricing.text_output_price_per_1m
        + usage.output_audio_tokens * pricing.audio_output_price_per_1m
    )
    return _round6(per_million / 1_000_000)


ALL_MODEL_PRICING = [
    # --- Anthropic Claude (2026 & Legacy) ---
    LlmModelPricing("claude", "Claude Sonnet 5", 3.00, 15.00, 0.30, ("claude-sonnet-5", "claude-5-sonnet", "claude-sonnet-5-20260620")),
    LlmModelPricing("claude", "Claude Opus 4.8", 5.00, 25.00, 0.50, ("claude-opus-4-8", "claude-4-8-opus")),
    LlmModelPricing("claude", "Claude Fable 5", 10.00, 50.00, 1.00, ("claude-fable-5",)),
    LlmModelPricing("claude", "Claude Haiku 4.5", 1.00, 5.00, 0.10, ("claude-haiku-4-5",)),
    LlmModelPricing("claude", "Claude 3.7 Sonnet", 3.00, 15.00, 0.30, ("claude-3-7-sonnet-20250219", "claude-3-7-sonnet-latest")),
    LlmModelPricing("claude", "Claude 3.5 Sonnet", 3.00, 15.00, 0.30, ("claude-3-5-sonnet-20241022", "claude-3-5-sonnet-latest", "claude-sonnet-4-6")),
    LlmModelPricing("claude", "Claude 3.5 Haiku", 0.80, 4.00, 0.08, ("claude-3-5-haiku-20241022", "claude-3-5-haiku-latest")),
    LlmModelPricing("claude", "Claude 3 Opus", 15.00, 75.00, 1.50, ("claude-3-opus-20240229", "claude-3-opus-latest")),

    # --- Google Gemini (2026 & Legacy) ---
    LlmModelPricing("gemini", "Gemini 3.6 Flash", 1.50, 7.50, 0.15, ("gemini-3.6-flash",)),
    LlmModelPricing("gemini", "Gemini 3.5 Flash", 1.50, 9.00, 0.15, ("gemini-3.5-flash",)),
    LlmModelPricing("gemini", "Gemini 3.5 Pro", 2.50, 15.00, 0.25, ("gemini-3.5-pro",)),
    LlmModelPricing("gemini", "Gemini 3.5 Flash-Lite", 0.30, 2.50, 0.03, ("gemini-3.5-flash-lite",)),
    LlmModelPricing("gemini", "Gemini 3.1 Pro", 2.00, 12.00, 0.20, ("gemini-3.1-pro",)),
    LlmModelPricing("gemini", "Gemini 3 Flash", 0.50, 3.00, 0.05, ("gemini-3-flash",)),
    LlmModelPricing("gemini", "Gemini 3.1 Flash-Lite", 0.25, 1.50, 0.025, ("gemini-3.1-flash-lite",)),
    LlmModelPricing("gemini", "Gemini 3.1 Flash TTS", 0.50, 10.00, 0.05, ("gemini-3.1-flash-tts-preview",)),
    LlmModelPricing("gemini", "Gemini 2.5 Pro", 2.50, 15.00, 0.625, ("gemini-2.5-pro",)),
    LlmModelPricing("gemini", "Gemini 2.5 Flash", 1.50, 9.00, 0.375, ("gemini-2.5-flash",)),
    LlmModelPricing("gemini", "Gemini 2.5 Flash-Lite", 0.10, 0.40, 0.025, ("gemini-2.5-flash-lite",)),
    LlmModelPricing("gemini", "Gemini 2.0 Flash", 0.10, 0.40, 0.025, ("gemini-2.0-flash", "gemini-2.0-flash-exp", "gemini-2.0-flash-001")),
    LlmModelPricing("gemini", "Gemini 2.0 Flash-Lite", 0.075, 0.30, 0.01875, ("gemini-2.0-flash-lite", "gemini-2.0-flash-lite-preview-02-05")),
    LlmModelPricing("gemini", "Gemini 1.5 Pro", 1.25, 5.00, 0.3125, ("gemini-1.5-pro", "gemini-1.5-pro-latest")),
    LlmModelPricing("gemini", "Gemini 1.5 Flash", 0.075, 0.30, 0.01875, ("gemini-1.5-flash", "gemini-1.5-flash-latest")),

    # --- OpenAI (2026 & Legacy) ---
    LlmModelPricing("openai", "GPT-5.6 Sol", 5.00, 30.00, 0.50, ("gpt-5.6-sol", "gpt-5.6")),
    LlmModelPricing("openai", "GPT-5.6 Terra", 2.50, 15.00, 0.25, ("gpt-5.6-terra",)),
    LlmModelPricing("openai", "GPT-5.6 Luna", 1.00, 6.00, 0.10, ("gpt-5.6-luna",)),
    LlmModelPricing("openai", "o3 Reasoning", 2.00, 8.00, 1.00, ("o3", "o3-2026")),
    LlmModelPricing("openai", "o3-pro", 20.00, 80.00, 10.00, ("o3-pro",)),
    LlmModelPricing("openai", "GPT-5.1", 1.25, 10.00, 0.125, ("gpt-5.1", "gpt-5")),
    LlmModelPricing("openai", "GPT-4o", 2.50, 10.00, 1.25, ("gpt-4o", "gpt-4o-2024-08-06", "gpt-4o-2024-11-20", "gpt-4o-latest")),
    LlmModelPricing("openai", "GPT-4o mini", 0.15, 0.60, 0.075, ("gpt-4o-mini", "gpt-4o-mini-2024-07-18")),
    LlmModelPricing("openai", "o1 Reasoning", 15.00, 60.00, 7.50, ("o1", "o1-2024-12-17", "o1-preview")),
    LlmModelPricing("openai", "o1-mini", 1.10, 4.40, 0.55, ("o1-mini", "o1-mini-2024-09-12")),
    LlmModelPricing("openai", "o3-mini", 1.10, 4.40, 0.55, ("o3-mini", "o3-mini-2025-01-31")),
    LlmModelPricing("openai", "GPT-4 Turbo", 10.00, 30.00, 5.00, ("gpt-4-turbo", "gpt-4-turbo-2024-04-09")),
]


def lookup_model_pricing(model: str) -> LlmModelPricing | None:
    """Pricing for an analysis model id, or ``None`` when the table has none.

    An exact alias match wins regardless of list order before the prefix
    heuristic (for dated suffixes like "-20260620") — otherwise a bare model name
    and its own "-lite"/"-pro" sibling are ambiguous prefixes of each other, and
    whichever row appears first would silently win for both.
    """
    clean = (model or "").strip()
    if clean.startswith("models/"):
        clean = clean[len("models/"):]
    clean = clean.lower()
    if not clean:
        return None
    for pricing in ALL_MODEL_PRICING:
        if any(alias.lower() == clean for alias in pricing.aliases):
            return pricing
    for pricing in ALL_MODEL_PRICING:
        for alias in pricing.aliases:
            low = alias.lower()
            if clean.startswith(low) or low.startswith(clean):
                return pricing
    return None


# ── Live's actual billing shape ─────────────────────────────────────────────

#: `prompt_builder.build_patient_prompt`'s own instruction text, before the case
#: JSON is appended.
BASE_SYSTEM_PROMPT_CHARS = 1_400

#: Characters of the Live setup message's system instruction — the base plus the
#: case JSON, which averages ~4.6 KB across `data/cases/`. Live re-bills this text
#: on **every turn**.
DEFAULT_SYSTEM_PROMPT_CHARS = BASE_SYSTEM_PROMPT_CHARS + 4_600
PROMPT_CHARS_PER_TOKEN = 4

#: Ceiling on the context Live re-bills each turn. The Live setup enables sliding
#: window context compression, so older turns are compressed away instead of
#: growing the prompt forever; without a cap a long Survival "hangout" would be
#: estimated with unbounded quadratic growth. This is the one number here that is
#: an assumption rather than a documented rate.
GEMINI_LIVE_CONTEXT_WINDOW_TOKENS = 32_000

#: Learner+AI seconds per exchange, for estimating turn count with no transcript.
TYPICAL_EXCHANGE_SECONDS = 20

_AI_TURN_ROLES = frozenset({"patient", "interviewer"})


@dataclass(frozen=True)
class VoiceTurn:
    role: str
    text: str


@dataclass(frozen=True)
class VoiceCostEstimate:
    cost_usd: float
    input_tokens: int
    output_tokens: int


def system_prompt_chars_for(case_json: str | None) -> int:
    """System-instruction size for a session whose case JSON we actually have."""
    # "{}" is the stored default for a session that never carried a case.
    if not case_json or len(case_json) <= 2:
        return DEFAULT_SYSTEM_PROMPT_CHARS
    return BASE_SYSTEM_PROMPT_CHARS + len(case_json)


def _speech_audio_tokens(chars: int, tokens_per_second: int) -> int:
    if chars <= 0:
        return 0
    return max(int((chars / SPEECH_CHARS_PER_SECOND) * tokens_per_second), 1)


def estimate_gemini_live_cost(
    turns: Sequence[VoiceTurn],
    duration_seconds: int,
    model: str = "",
    system_prompt_chars: int = DEFAULT_SYSTEM_PROMPT_CHARS,
) -> VoiceCostEstimate:
    """Estimate a Gemini Live session's bill from its transcript and wall clock.

    Two properties of Live billing that a single ``duration x rate`` pass — what
    this used to be — gets structurally wrong, both pushing the estimate far too
    low:

    1. **Context is re-billed every turn.** Google charges each turn for every
       token in the session context window: the new audio *plus* all accumulated
       prior turns. A session's input bill therefore grows quadratically in turn
       count, until the sliding window caps it.
    2. **The mic streams continuously.** The echo guard replaces audio captured
       while the patient is speaking with silence of the same length but still
       sends it, so billable input audio tracks the whole wall clock, not just
       the learner's speech.

    Text input (the system instruction + case JSON) is also billed every turn and
    used to be dropped entirely.

    Output-audio *transcription* tokens are deliberately not counted: the socket
    enables output transcription, but Google bills the spoken audio rather than
    its transcript.
    """
    duration_seconds = _as_seconds(duration_seconds)
    if duration_seconds <= 0:
        return VoiceCostEstimate(0.0, 0, 0)
    pricing = lookup_voice_model_pricing("gemini", model)
    tokens_per_second = gemini_audio_tokens_per_second(model)

    ai_turn_tokens = [
        _speech_audio_tokens(len(turn.text), tokens_per_second)
        for turn in turns
        if (turn.role or "").lower() in _AI_TURN_ROLES
    ]
    if not ai_turn_tokens:
        # A session with a duration but no AI turns in the transcript still had
        # the model listening and answering, so assume a plausible turn count
        # rather than collapsing the whole session to zero.
        assumed_exchanges = max(1, duration_seconds // TYPICAL_EXCHANGE_SECONDS)
        # Half the wall clock is the model talking, with no transcript to say.
        per_turn_seconds = duration_seconds / 2.0 / assumed_exchanges
        ai_turn_tokens = [max(1, int(per_turn_seconds * tokens_per_second))] * assumed_exchanges

    return _walk_live_context(
        ai_turn_tokens, duration_seconds, tokens_per_second, system_prompt_chars, pricing)


def _walk_live_context(
    ai_turn_audio_tokens: Sequence[int],
    duration_seconds: int,
    tokens_per_second: int,
    system_prompt_chars: int,
    pricing: VoiceModelPricing,
) -> VoiceCostEstimate:
    """The billing walk: for each model response Google charges the system
    instruction plus every audio token accumulated so far (capped by the sliding
    window), then the response's own audio at the output rate — which in turn
    becomes context for the next turn."""
    system_tokens = max(0, system_prompt_chars) // PROMPT_CHARS_PER_TOKEN
    # Every second of the session is streamed, spread evenly over the turns.
    mic_tokens_per_exchange = int(
        duration_seconds * tokens_per_second / len(ai_turn_audio_tokens))

    context_audio = 0
    billed_text_input = 0
    billed_audio_input = 0
    billed_audio_output = 0
    for response_tokens in ai_turn_audio_tokens:
        context_audio += mic_tokens_per_exchange
        billed_text_input += system_tokens
        billed_audio_input += min(context_audio, GEMINI_LIVE_CONTEXT_WINDOW_TOKENS)
        billed_audio_output += response_tokens
        context_audio += response_tokens

    cost = (
        billed_text_input * pricing.text_input_price_per_1m
        + billed_audio_input * pricing.audio_input_price_per_1m
        + billed_audio_output * pricing.audio_output_price_per_1m
    ) / 1_000_000
    return VoiceCostEstimate(
        cost_usd=_round6(cost),
        input_tokens=min(billed_text_input + billed_audio_input, 2_147_483_647),
        output_tokens=min(billed_audio_output, 2_147_483_647),
    )


def _as_seconds(value) -> int:
    """Duration as a non-negative-ish int; unparseable reads as 0, not a crash."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _round6(value: float) -> float:
    """Kotlin `round6`: negative, NaN and infinite all collapse to 0."""
    if value != value or value in (float('inf'), float('-inf')) or value < 0.0:
        return 0.0
    return round(value * 1_000_000) / 1_000_000


def _estimate_openai_output_audio_tokens(output_chars: int) -> int:
    """Estimate spoken audio-output tokens from transcript length.

    The model's reply is billed as *audio* output tokens. We approximate the
    spoken duration from the transcript text, then convert seconds → tokens.
    """
    est_output_seconds = output_chars / SPEECH_CHARS_PER_SECOND
    return max(int(est_output_seconds * OPENAI_AUDIO_SECONDS_TO_TOKENS), 1)


@dataclass
class SessionCostReport:
    session_id: Optional[int] = None
    created_at: str = ""
    mode: str = ""
    case_name: str = ""
    voice_backend: str = ""
    duration_seconds: int = 0

    # Which provider ran the post-session analysis (claude/gemini/openai). The
    # token/cost fields below keep the historical ``claude_*`` names regardless
    # of provider so the DB schema does not need to change.
    analysis_provider: str = "claude"
    analysis_model: str = ""

    # Analysis (feedback) call
    claude_input_tokens: int = 0
    claude_output_tokens: int = 0
    claude_cached_input_tokens: int = 0

    # Voice backend
    voice_audio_seconds: int = 0
    voice_transcript_chars: int = 0
    voice_estimated_input_tokens: int = 0
    voice_estimated_output_tokens: int = 0

    # Computed costs (USD)
    claude_cost_usd: float = 0.0
    voice_cost_usd: float = 0.0
    total_cost_usd: float = 0.0

    notes: list[str] = field(default_factory=list)


def compute_claude_cost(input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float:
    """Compute Claude API cost in USD. Cached tokens billed at 10% of input price.

    Cached tokens are a subset of input tokens, so a reported `cached_tokens`
    above `input_tokens` is bad data, not a bigger discount. Clamping it keeps a
    malformed usage payload from inflating the learner's cost total; without the
    clamp the excess was billed at the cached rate on top of a zeroed non-cached
    count. Matches the Android port (ledger LOG-28).
    """
    clean_input = max(0, input_tokens)
    clean_output = max(0, output_tokens)
    clean_cached = min(max(0, cached_tokens), clean_input)
    non_cached = clean_input - clean_cached
    cost = (non_cached * CLAUDE_INPUT_PRICE_PER_1M / 1_000_000
            + clean_cached * CLAUDE_INPUT_PRICE_PER_1M * 0.1 / 1_000_000
            + clean_output * CLAUDE_OUTPUT_PRICE_PER_1M / 1_000_000)
    return round(cost, 6)


def compute_analysis_cost(
    provider: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
    model: str = "",
) -> float:
    """The post-session analysis cost in USD.

    LOG-22 added the ``model`` argument. A named model prices against its own
    row in :data:`ALL_MODEL_PRICING`; the per-provider rates below are the
    fallback for a model the table has never heard of. Without this, choosing
    Gemini 3.5 Pro and Gemini 3.1 Flash-Lite billed the learner identically
    despite an 8x difference in list price.
    """
    clean_input = max(0, input_tokens)
    clean_output = max(0, output_tokens)
    clean_cached = min(max(0, cached_tokens), clean_input)
    lower = (provider or "claude").lower()
    if ("_local" in lower or "local_" in lower
            or lower == "unsupported" or "unsupported_" in lower):
        raise ValueError(f"Unsupported analysis provider: {provider}")

    if (model or "").strip():
        pricing = lookup_model_pricing(model)
        if pricing is not None:
            non_cached = max(0, clean_input - clean_cached)
            cache_rate = (pricing.cache_price_per_1m
                          if pricing.cache_price_per_1m is not None
                          else pricing.input_price_per_1m * 0.1)
            cost = (non_cached * pricing.input_price_per_1m / 1_000_000
                    + clean_cached * cache_rate / 1_000_000
                    + clean_output * pricing.output_price_per_1m / 1_000_000)
            return _round6(cost)

    if lower == "gemini":
        cost = (clean_input * GEMINI_ANALYSIS_INPUT_PRICE_PER_1M
                + clean_output * GEMINI_ANALYSIS_OUTPUT_PRICE_PER_1M) / 1_000_000
        return _round6(cost)
    if lower == "openai":
        cost = (clean_input * OPENAI_ANALYSIS_INPUT_PRICE_PER_1M
                + clean_output * OPENAI_ANALYSIS_OUTPUT_PRICE_PER_1M) / 1_000_000
        return _round6(cost)
    return compute_claude_cost(clean_input, clean_output, clean_cached)


def compute_gemini_voice_cost(
    duration_seconds: int, output_chars: int, model: str = ""
) -> float:
    """Live cost for a caller that has a duration and a lump total of AI chars.

    The pre-session "what will this cost me" projection. The total is spread over
    the number of turns a session that long plausibly had, so the
    compounding-context walk has something to compound over. Prefer
    :func:`estimate_gemini_live_cost` whenever the real turns are available: a
    lump total cannot tell a 3-turn session from a 30-turn one, and under Live's
    billing those cost very different amounts.
    """
    duration_seconds = _as_seconds(duration_seconds)
    if duration_seconds <= 0:
        return 0.0
    if output_chars < 0:
        raise ValueError(f"output_chars cannot be negative: {output_chars}")
    tokens_per_second = gemini_audio_tokens_per_second(model)
    exchanges = max(1, duration_seconds // TYPICAL_EXCHANGE_SECONDS)
    tokens_per_turn = _speech_audio_tokens(output_chars // exchanges, tokens_per_second)
    return _walk_live_context(
        [tokens_per_turn] * exchanges,
        duration_seconds,
        tokens_per_second,
        DEFAULT_SYSTEM_PROMPT_CHARS,
        lookup_voice_model_pricing("gemini", model),
    ).cost_usd


def compute_gemini_voice_cost_python_parity(
    duration_seconds: int, output_chars: int
) -> float:
    """The pre-LOG-22 single-pass formula, kept **only** for the frozen vector.

    `tests/golden/vectors/cost_tracker.golden.json` records this arithmetic, and
    `tests/golden/provenance.py` records why it is not what either app bills
    with: one linear pass at the 2.x audio rate, nothing charged for text input.
    Kotlin keeps the identical shim for the identical reason.

    **Do not price anything with this.**
    """
    duration_seconds = _as_seconds(duration_seconds)
    if duration_seconds <= 0:
        return 0.0
    if output_chars < 0:
        raise ValueError(f"output_chars cannot be negative: {output_chars}")
    input_tokens = duration_seconds * GEMINI_2X_AUDIO_SECONDS_TO_TOKENS
    output_tokens = _speech_audio_tokens(output_chars, GEMINI_2X_AUDIO_SECONDS_TO_TOKENS)
    cost = (input_tokens * 3.00 / 1_000_000
            + output_tokens * GEMINI_AUDIO_OUTPUT_PRICE_PER_1M / 1_000_000)
    return _round6(cost)


def compute_openai_voice_cost(duration_seconds: int, output_chars: int) -> float:
    """Estimate OpenAI Realtime cost from session duration and output transcript length."""
    duration_seconds = _as_seconds(duration_seconds)
    if duration_seconds <= 0:
        return 0.0
    input_tokens = duration_seconds * OPENAI_AUDIO_SECONDS_TO_TOKENS
    output_tokens = _estimate_openai_output_audio_tokens(output_chars)
    cost = (input_tokens * OPENAI_AUDIO_INPUT_PRICE_PER_1M / 1_000_000
            + output_tokens * OPENAI_AUDIO_OUTPUT_PRICE_PER_1M / 1_000_000)
    return round(cost, 6)


def build_report_from_session(
    session: dict,
    claude_response_obj: Optional[object] = None,
    analysis_provider: str = "claude",
    analysis_usage: Optional[dict] = None,
) -> SessionCostReport:
    """
    Build a SessionCostReport from a DB session dict.

    analysis_provider: which LLM ran the feedback analysis (claude/gemini/openai).
    analysis_usage: normalized token dict {input_tokens, output_tokens, cached_tokens}
        from the provider call. Preferred source of exact counts.
    claude_response_obj: legacy path — a raw anthropic.Message object for exact
        Claude token counts (still supported for backward compatibility).
    """
    try:
        duration_seconds = int(session.get("duration_seconds"))
    except (TypeError, ValueError):
        duration_seconds = 0

    report = SessionCostReport(
        session_id=session.get("id"),
        created_at=session.get("created_at", ""),
        mode=session.get("mode", ""),
        case_name=session.get("case_name", ""),
        voice_backend=session.get("voice_backend", ""),
        duration_seconds=duration_seconds,
        analysis_provider=(analysis_provider or "claude").lower(),
        analysis_model=ANALYSIS_PROVIDER_MODELS.get((analysis_provider or "claude").lower(), ""),
    )

    # ── Analysis token counts ──────────────────────────────────────────────
    if analysis_usage is not None:
        # Preferred: normalized usage dict from the provider call.
        report.claude_input_tokens = analysis_usage.get("input_tokens", 0) or 0
        report.claude_output_tokens = analysis_usage.get("output_tokens", 0) or 0
        report.claude_cached_input_tokens = analysis_usage.get("cached_tokens", 0) or 0
    elif claude_response_obj is not None:
        # Legacy: exact counts from a raw anthropic.Message object.
        usage = getattr(claude_response_obj, "usage", None)
        if usage:
            report.claude_input_tokens = getattr(usage, "input_tokens", 0)
            report.claude_output_tokens = getattr(usage, "output_tokens", 0)
            cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
            report.claude_cached_input_tokens = cache_read
    else:
        # Estimate from stored raw prompt (approximate: 1 token ≈ 4 chars)
        from app.analysis.prompt_builder import build_analysis_prompt
        transcript_str = session.get("raw_transcript", "[]")
        case_str = session.get("raw_case_json", "{}")
        eval_str = session.get("raw_eval_json") or "{}"
        try:
            transcript = json.loads(transcript_str)
            case_data = json.loads(case_str)
            eval_data = json.loads(eval_str)
            prompt = build_analysis_prompt(transcript, case_data, eval_data)
            report.claude_input_tokens = len(prompt) // 4
        except Exception:
            report.claude_input_tokens = 0

        raw_resp = session.get("raw_claude_response")
        if raw_resp:
            report.claude_output_tokens = len(raw_resp) // 4
        report.notes.append("Claude token counts are estimated (API response object not available).")

    # LOG-22: the stored model, when there is one, prices against its own row.
    stored_model = (session.get("analysis_model") or "").strip()
    if stored_model:
        report.analysis_model = stored_model
        priced = lookup_model_pricing(stored_model)
        if priced is not None:
            report.analysis_provider = priced.provider
    report.claude_cost_usd = compute_analysis_cost(
        report.analysis_provider,
        report.claude_input_tokens,
        report.claude_output_tokens,
        report.claude_cached_input_tokens,
        report.analysis_model,
    )

    # ── Voice backend costs ────────────────────────────────────────────────
    transcript_str = session.get("raw_transcript", "[]")
    try:
        turns = json.loads(transcript_str)
        ai_turns = [t for t in turns if t.get("role") in ("patient", "interviewer")]
        report.voice_transcript_chars = sum(len(t.get("text", "")) for t in ai_turns)
    except Exception:
        report.voice_transcript_chars = 0

    report.voice_audio_seconds = report.duration_seconds
    backend = report.voice_backend.lower()

    # LOG-22. The ordered turn list, not just a character total, is what the
    # Gemini estimator needs: Live's bill depends on how many times the
    # accumulated context got re-processed, not only on how much was said.
    voice_turns = _voice_turns_from(transcript_str)
    stored_usage = _stored_voice_usage(session, backend)
    usage_is_exact = bool(session.get("voice_usage_exact"))

    if backend == "gemini":
        if usage_is_exact:
            report.voice_estimated_input_tokens = stored_usage.input_tokens
            report.voice_estimated_output_tokens = stored_usage.output_tokens
            report.voice_cost_usd = compute_voice_cost(stored_usage)
        else:
            estimate = estimate_gemini_live_cost(
                voice_turns,
                report.duration_seconds,
                model=(session.get("voice_model") or ""),
                system_prompt_chars=system_prompt_chars_for(session.get("raw_case_json")),
            )
            report.voice_estimated_input_tokens = estimate.input_tokens
            report.voice_estimated_output_tokens = estimate.output_tokens
            report.voice_cost_usd = estimate.cost_usd
            report.notes.append(
                "Estimated voice cost — the provider reported no usage metadata for this "
                "session, so this models Live's per-turn context re-processing rather than "
                "measuring it. Check Google AI Studio for the billed amount."
            )
    elif backend == "openai":
        if usage_is_exact:
            report.voice_estimated_input_tokens = stored_usage.input_tokens
            report.voice_estimated_output_tokens = stored_usage.output_tokens
            report.voice_cost_usd = compute_voice_cost(stored_usage)
        else:
            report.voice_estimated_input_tokens = (
                report.duration_seconds * OPENAI_AUDIO_SECONDS_TO_TOKENS)
            report.voice_estimated_output_tokens = _estimate_openai_output_audio_tokens(
                report.voice_transcript_chars
            )
            report.voice_cost_usd = compute_openai_voice_cost(
                report.duration_seconds, report.voice_transcript_chars
            )
            report.notes.append(
                "Estimated voice cost — provider usage metadata was not stored for this session.")
    else:
        report.notes.append(f"Voice backend '{backend}' (mock) — no cost.")

    report.total_cost_usd = _round6(report.claude_cost_usd + report.voice_cost_usd)
    return report


def _voice_turns_from(raw_transcript: str) -> list[VoiceTurn]:
    try:
        parsed = json.loads(raw_transcript or "[]")
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    return [
        VoiceTurn(str(turn.get("role") or ""), str(turn.get("text") or ""))
        for turn in parsed if isinstance(turn, dict)
    ]


def _stored_voice_usage(session: dict, backend: str):
    """The exact per-modality counts a session row carries, if any.

    Populated by the live socket, which is LOG-29 — until then `voice_usage_exact`
    is always 0 and this is unused. It is here now so a row written by a newer
    build is priced rather than re-estimated.
    """
    from app.voice.voice_api_usage import VoiceApiUsage

    def count(key: str) -> int:
        try:
            return max(0, int(session.get(key) or 0))
        except (TypeError, ValueError):
            return 0

    return VoiceApiUsage(
        provider=backend,
        model=(session.get("voice_model") or ""),
        input_text_tokens=count("voice_input_text_tokens"),
        input_audio_tokens=count("voice_input_audio_tokens"),
        output_text_tokens=count("voice_output_text_tokens"),
        output_audio_tokens=count("voice_output_audio_tokens"),
        cached_input_text_tokens=count("voice_cached_input_text_tokens"),
        cached_input_audio_tokens=count("voice_cached_input_audio_tokens"),
        thinking_tokens=count("voice_thinking_tokens"),
    )


def format_report_text(report: SessionCostReport) -> str:
    """Render a SessionCostReport as a human-readable text block."""
    lines = [
        "=" * 60,
        "  MedVoiceTrainer — Session API Cost Report",
        "=" * 60,
        f"  Generated : {datetime.now(timezone.utc).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M UTC')}",
        f"  Session ID: {report.session_id}",
        f"  Date      : {report.created_at[:19]}",
        f"  Mode      : {report.mode.capitalize()}",
        f"  Case      : {report.case_name}",
        f"  Backend   : {report.voice_backend}",
        f"  Duration  : {report.duration_seconds // 60}m {report.duration_seconds % 60}s",
        "",
        f"── {ANALYSIS_PROVIDER_LABELS.get(report.analysis_provider, 'Claude API')} (Post-Session Analysis) ──────────────────",
        f"  Model            : {report.analysis_model or ANALYSIS_PROVIDER_MODELS.get(report.analysis_provider, 'claude-sonnet-4-6')}",
        f"  Input tokens     : {report.claude_input_tokens:,}",
        f"  Cached tokens    : {report.claude_cached_input_tokens:,}",
        f"  Output tokens    : {report.claude_output_tokens:,}",
        f"  Cost             : ${report.claude_cost_usd:.6f}",
        "",
    ]

    backend = report.voice_backend.lower()
    if backend == "gemini":
        lines += [
            "── Gemini Live (Voice Session) ─────────────────────────",
            f"  Model            : Gemini Live (flash, native audio)",
            f"  Audio seconds    : {report.voice_audio_seconds}s",
            f"  Est. input tokens: {report.voice_estimated_input_tokens:,}",
            f"  Est. output chars: {report.voice_transcript_chars:,}",
            f"  Cost (estimated) : ${report.voice_cost_usd:.6f}",
            "",
        ]
    elif backend == "openai":
        lines += [
            "── OpenAI Realtime (Voice Session) ─────────────────────",
            f"  Model            : gpt-4o-realtime-preview",
            f"  Audio seconds    : {report.voice_audio_seconds}s",
            f"  Est. input tokens: {report.voice_estimated_input_tokens:,}",
            f"  Est. output tokens: {report.voice_estimated_output_tokens:,}",
            f"  Cost (estimated) : ${report.voice_cost_usd:.6f}",
            "",
        ]
    else:
        lines += [
            f"── Voice Backend: {report.voice_backend} (no cost) ────────────",
            "",
        ]

    lines += [
        "── Total ────────────────────────────────────────────────",
        f"  TOTAL COST (USD) : ${report.total_cost_usd:.6f}",
        "=" * 60,
    ]

    if report.notes:
        lines.append("\nNotes:")
        for note in report.notes:
            lines.append(f"  * {note}")

    return "\n".join(lines)


def save_cost_report(report: SessionCostReport, output_dir: str) -> str:
    """Save the cost report as a .txt file and return the path."""
    os.makedirs(output_dir, exist_ok=True)
    ts = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y%m%d_%H%M%S")
    filename = f"cost_report_{report.session_id or ts}_{ts}.txt"
    path = os.path.join(output_dir, filename)
    with open(path, "w", encoding="utf-8") as f:
        f.write(format_report_text(report))
    return path
