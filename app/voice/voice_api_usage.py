"""LOG-22 — billable realtime usage as the provider reports it.

Port of Android ``voice/VoiceApiUsage.kt``.

Counts are already cumulative in the way the provider bills a completed
response. For Gemini Live that means prompt counts include the active
conversation context reprocessed for that turn. Callers must **sum
completed-response records**, not try to reconstruct context from audio
duration — that reconstruction is
:func:`app.analysis.cost_tracker.estimate_gemini_live_cost`, and it exists only
for sessions where the provider reported nothing.

LOG-29d added :func:`parse_gemini_live_usage`, the socket-side parser that
finally fills these in from live frames — until then the type and its pricing
sat here with nothing producing a record.
"""
from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class VoiceApiUsage:
    provider: str = ""
    model: str = ""
    input_text_tokens: int = 0
    input_audio_tokens: int = 0
    output_text_tokens: int = 0
    output_audio_tokens: int = 0
    cached_input_text_tokens: int = 0
    cached_input_audio_tokens: int = 0
    thinking_tokens: int = 0

    @property
    def input_tokens(self) -> int:
        return self.input_text_tokens + self.input_audio_tokens

    @property
    def output_tokens(self) -> int:
        """Thinking tokens bill as output, so they are counted as output here."""
        return self.output_text_tokens + self.output_audio_tokens + self.thinking_tokens

    def __add__(self, other: "VoiceApiUsage") -> "VoiceApiUsage":
        """Accumulate one more completed response.

        Providers must match: adding a Gemini record to an OpenAI one would
        produce a total that no pricing table can price, and silently.
        """
        if self.provider.lower() != other.provider.lower():
            raise ValueError(
                f"cannot add {other.provider!r} usage to {self.provider!r} usage")
        return replace(
            self,
            model=other.model or self.model,
            input_text_tokens=self.input_text_tokens + other.input_text_tokens,
            input_audio_tokens=self.input_audio_tokens + other.input_audio_tokens,
            output_text_tokens=self.output_text_tokens + other.output_text_tokens,
            output_audio_tokens=self.output_audio_tokens + other.output_audio_tokens,
            cached_input_text_tokens=(
                self.cached_input_text_tokens + other.cached_input_text_tokens),
            cached_input_audio_tokens=(
                self.cached_input_audio_tokens + other.cached_input_audio_tokens),
            thinking_tokens=self.thinking_tokens + other.thinking_tokens,
        )


__all__ = ["VoiceApiUsage"]


# ── Gemini Live frame parsing (ledger LOG-29d) ───────────────────────────────
# Port of Android `GeminiLiveClient.parseGeminiLiveUsage`. It lives beside the
# type rather than in `gemini_client.py` because it is pure JSON arithmetic with
# no transport in it, and the client module cannot be imported without the SDK.


def _modality_counts(metadata: dict, array_name: str) -> tuple[int, int]:
    """(text, audio) token counts from one `*TokensDetails` array."""
    text = 0
    audio = 0
    for detail in metadata.get(array_name) or []:
        if not isinstance(detail, dict):
            continue
        count = max(0, int(detail.get("tokenCount") or 0))
        modality = str(detail.get("modality") or "").upper()
        if modality == "AUDIO":
            audio += count
        elif modality == "TEXT":
            text += count
    return text, audio


def _int_or(metadata: dict, key: str, fallback: int) -> int:
    value = metadata.get(key)
    if value is None:
        return max(0, fallback)
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return max(0, fallback)


def parse_gemini_live_usage(metadata: dict, model: str) -> VoiceApiUsage:
    """Provider-reported per-response usage → billable modality buckets.

    Prompt counts intentionally include reprocessed Live context, so summing
    these records preserves Gemini Live's compounding billing model.
    """
    metadata = metadata or {}
    prompt_text, prompt_audio = _modality_counts(metadata, "promptTokensDetails")
    response_text, response_audio = _modality_counts(metadata, "responseTokensDetails")
    cached_text, cached_audio = _modality_counts(metadata, "cacheTokensDetails")
    # Tool-use prompt tokens bill at the ordinary input rates but are reported
    # *separately* from promptTokenCount, so reading only the prompt buckets
    # dropped them entirely. Survival scene transitions declare function tools,
    # so these are real charges on any session with the beta enabled.
    tool_text, tool_audio = _modality_counts(metadata, "toolUsePromptTokensDetails")

    prompt_total = _int_or(metadata, "promptTokenCount", prompt_text + prompt_audio)
    response_total = _int_or(
        metadata, "responseTokenCount",
        _int_or(metadata, "candidatesTokenCount", response_text + response_audio))
    cached_total = _int_or(metadata, "cachedContentTokenCount", cached_text + cached_audio)
    tool_total = _int_or(metadata, "toolUsePromptTokenCount", tool_text + tool_audio)

    # Old or partial server schemas may omit modality details. Preserve the
    # provider total in the text bucket instead of silently dropping billable
    # tokens; current Live responses classify audio precisely.
    input_unclassified = max(0, prompt_total - prompt_text - prompt_audio)
    output_unclassified = max(0, response_total - response_text - response_audio)
    cached_unclassified = max(0, cached_total - cached_text - cached_audio)
    tool_unclassified = max(0, tool_total - tool_text - tool_audio)

    # thoughtsTokenCount is documented as a sibling of the response count, not a
    # subset, so it bills on top at the text-output rate. Guard the case where a
    # server build folds it into responseTokenCount anyway: totalTokenCount, when
    # present, is the authority on what the turn cost, and charging thinking
    # twice would silently inflate every session.
    raw_thinking = _int_or(metadata, "thoughtsTokenCount", 0)
    total_tokens = _int_or(metadata, "totalTokenCount", 0)
    if total_tokens > 0:
        accounted = prompt_total + response_total + tool_total
        thinking = min(raw_thinking, max(0, total_tokens - accounted))
    else:
        thinking = raw_thinking

    return VoiceApiUsage(
        provider="gemini",
        model=model,
        # Tool-use prompt tokens fold into the ordinary input buckets by
        # modality: same rates, and keeping them separate would need a schema
        # and DB migration to persist.
        input_text_tokens=prompt_text + input_unclassified + tool_text + tool_unclassified,
        input_audio_tokens=prompt_audio + tool_audio,
        output_text_tokens=response_text + output_unclassified,
        output_audio_tokens=response_audio,
        cached_input_text_tokens=cached_text + cached_unclassified,
        cached_input_audio_tokens=cached_audio,
        thinking_tokens=thinking,
    )


# ── OpenAI Realtime frame parsing (ledger LOG-29e) ───────────────────────────
# Port of Android `OpenAIRealtimeClient.parseOpenAIRealtimeUsage`. Every field is
# read under both snake_case and camelCase: the Realtime API has shipped both
# spellings, and reading only one silently reports a turn as free.


def _obj(container: dict, *keys: str) -> dict:
    for key in keys:
        value = container.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _num(container: dict, *keys: str, default: int = 0) -> int:
    for key in keys:
        value = container.get(key)
        if value is None:
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return default


def parse_openai_realtime_usage(event: dict, model: str):
    """One `response.done` frame → billable buckets, or None if it carries none.

    Returns None rather than a zeroed record so a frame without usage is not
    mistaken for a turn that genuinely cost nothing.
    """
    event = event or {}
    response = event.get("response")
    usage = None
    if isinstance(response, dict) and isinstance(response.get("usage"), dict):
        usage = response["usage"]
    elif isinstance(event.get("usage"), dict):
        usage = event["usage"]
    if usage is None:
        return None

    input_details = _obj(usage, "input_token_details", "inputTokenDetails")
    output_details = _obj(usage, "output_token_details", "outputTokenDetails")

    input_total = max(0, _num(usage, "input_tokens", "inputTokens"))
    output_total = max(0, _num(usage, "output_tokens", "outputTokens"))
    input_audio = max(0, _num(input_details, "audio_tokens", "audioTokens"))
    output_audio = max(0, _num(output_details, "audio_tokens", "audioTokens"))

    # -1 means "the frame did not say", which is different from "it said zero":
    # an explicit 0 must not be replaced by the total-minus-audio remainder.
    explicit_input_text = _num(input_details, "text_tokens", "textTokens", default=-1)
    input_text = explicit_input_text if explicit_input_text >= 0 else input_total - input_audio
    explicit_output_text = _num(output_details, "text_tokens", "textTokens", default=-1)
    output_text = explicit_output_text if explicit_output_text >= 0 else output_total - output_audio

    cached_total = max(0, _num(input_details, "cached_tokens", "cachedTokens"))
    cached_details = _obj(input_details, "cached_tokens_details", "cachedTokensDetails")
    cached_audio = max(0, _num(cached_details, "audio_tokens", "audioTokens"))
    cached_text = max(0, cached_total - cached_audio)

    # Reasoning tokens are reported *inside* the output total, so they are moved
    # out of the text bucket rather than added on top — the opposite of Gemini's
    # thoughtsTokenCount, which is a sibling of its response count.
    reasoning = max(0, _num(output_details, "reasoning_tokens", "reasoningTokens"))

    return VoiceApiUsage(
        provider="openai",
        model=model,
        input_text_tokens=max(0, input_text),
        input_audio_tokens=input_audio,
        output_text_tokens=max(0, output_text - reasoning),
        output_audio_tokens=output_audio,
        cached_input_text_tokens=cached_text,
        cached_input_audio_tokens=cached_audio,
        thinking_tokens=reasoning,
    )
