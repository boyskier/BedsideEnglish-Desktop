"""Pluggable post-session analysis (feedback) providers.

The post-session analysis — scoring, corrections, Anki cards, SOAP comparison —
is a single text-in / JSON-out LLM call. Unlike the real-time voice step it has
no latency or streaming constraints, so it can run on whichever provider the
user already has an API key for. The user picks the backend in Preferences
(the ``feedback_backend`` setting); this module hides the per-SDK differences
behind one :func:`call_analysis` entry point.

Each backend returns ``(raw_text, usage)`` where ``usage`` is a normalized dict::

    {"input_tokens": int, "output_tokens": int, "cached_tokens": int}

so the cost tracker never needs provider-specific branches at the call site.
"""
import json
import os

from app.api.errors import all_models_unavailable
from app.api.gemini_service import is_gemini_analysis_fallback_error

CLINICAL_ANALYSIS_SYSTEM_PROMPT = (
    "You are a precise medical education evaluator. "
    "Always return valid JSON exactly matching the requested schema."
)

EVERYDAY_ANALYSIS_SYSTEM_PROMPT = (
    "You are a precise everyday spoken-English evaluator for adult language learners. "
    "Use only the supplied non-medical rubric and transcript evidence. "
    "Always return valid JSON exactly matching the requested schema."
)

# Public compatibility alias for callers/tests that imported the original name.
ANALYSIS_SYSTEM_PROMPT = CLINICAL_ANALYSIS_SYSTEM_PROMPT

# Text models used for the analysis call. These are NOT the real-time voice
# models used during the live session. Pinned to current (2026-Q2) models;
# bump these as newer releases ship — they are the only place model IDs live.
ANALYSIS_MODELS = {
    "claude": "claude-sonnet-4-6",     # strong, cost-appropriate JSON evaluator
    "gemini": "gemini-3.5-flash",      # latest GA Flash — fast, cheap, JSON-native
    "openai": "gpt-5.1",               # flagship; reasoning model (see _call_openai)
}

# The fallback order for Gemini analysis when encountering rate limits. The
# free tier tracks requests-per-day PER MODEL, so each entry here is its own
# separate daily allowance — falling through this list on a 429 genuinely buys
# a fresh bucket rather than retrying an already-exhausted one. Spans every
# model family/tier the free tier currently offers (3.6 and 3.5 Flash, 3.1 and
# 2.5 Pro, 3.1/3.5/2.5 Flash-Lite). gemini-2.5-flash is deliberately excluded
# (retired/no longer available) — its Flash-Lite and Pro siblings still are.
# Keep in sync with GEMINI_FREE_TIER_MODEL_CHAIN in the Android app's
# GeminiService.kt.
GEMINI_ANALYSIS_FALLBACKS = [
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.1-pro",
    "gemini-2.5-pro",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
]

# Output token ceilings, per provider. OpenAI/Gemini reasoning models spend
# hidden reasoning tokens against this budget, so they need more headroom than
# Claude (whose analysis call runs without extended thinking).
CLAUDE_MAX_TOKENS = 4096
GEMINI_MAX_OUTPUT_TOKENS = 32768
OPENAI_MAX_COMPLETION_TOKENS = 8192

# GPT-5.x is a reasoning model. A formatting/scoring task does not need deep
# reasoning, so keep effort low to cut latency/cost and leave the token budget
# above for the JSON itself rather than internal reasoning.
OPENAI_REASONING_EFFORT = "low"


def analysis_system_prompt(domain: str = "clinical") -> str:
    return (
        EVERYDAY_ANALYSIS_SYSTEM_PROMPT
        if str(domain or "").lower() in {"everyday", "survival"}
        else CLINICAL_ANALYSIS_SYSTEM_PROMPT
    )


def call_analysis(
    backend: str,
    prompt: str,
    domain: str = "clinical",
    system_prompt: str | None = None,
    max_output_tokens: int | None = None,
) -> tuple[str, dict]:
    """Dispatch the analysis call to the selected backend.

    Returns ``(raw_text, usage)``. Raises ``ValueError`` for a missing API key
    or missing SDK so the UI can show an actionable message; other exceptions
    (network, rate limit) propagate as-is.

    ``system_prompt`` overrides the domain-derived default — used by one-off
    calls (e.g. the misconception deep-review teaching pass, UI-29 #4) whose
    system prompt is not one of the two fixed analysis prompts.

    ``max_output_tokens`` raises Claude's output cap for one call (default
    :data:`CLAUDE_MAX_TOKENS`). As on Android, only Claude takes it: the Gemini
    and OpenAI ceilings above are fixed and already at least as large as any
    caller asks for.
    """
    system_prompt = system_prompt if system_prompt is not None else analysis_system_prompt(domain)
    if backend == "gemini":
        return _call_gemini(prompt, system_prompt=system_prompt)
    if backend == "openai":
        return _call_openai(prompt, system_prompt=system_prompt)
    if max_output_tokens is not None:
        return _call_claude(prompt, system_prompt=system_prompt, max_tokens=max_output_tokens)
    return _call_claude(prompt, system_prompt=system_prompt)


#: Output cap Android's ``AnalysisEngine.evaluatePromptsWithUsage`` defaults to.
CALLER_PROMPTS_MAX_OUTPUT_TOKENS = 8192


def evaluate_prompts_with_usage(
    backend: str,
    system_prompt: str,
    user_prompt: str,
    max_output_tokens: int = CALLER_PROMPTS_MAX_OUTPUT_TOKENS,
) -> tuple[str, dict]:
    """Run an analysis whose prompts the caller built itself; returns ``(raw_text, usage)``.

    Port of Android's ``AnalysisEngine.evaluatePromptsWithUsage`` — the entry
    point for a grader with its own rubric and JSON contract (the Korean CPX
    grader) instead of the English clinical/everyday schemas. Same provider
    selection, keys, models and Gemini fallback chain as :func:`call_analysis`;
    the API key and model come from the environment/settings as for every other
    desktop analysis call, so they are not parameters here. Blocking, and raises
    exactly what :func:`call_analysis` raises.
    """
    return call_analysis(
        backend,
        user_prompt or "",
        system_prompt=system_prompt or "",
        max_output_tokens=max_output_tokens,
    )


def _empty_usage() -> dict:
    return {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0}


def _call_claude(
    prompt: str,
    system_prompt: str = ANALYSIS_SYSTEM_PROMPT,
    max_tokens: int = CLAUDE_MAX_TOKENS,
) -> tuple[str, dict]:
    import anthropic

    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise ValueError("ANTHROPIC_API_KEY not set. Add it to .env or Preferences.")

    client = anthropic.Anthropic(api_key=api_key)
    message = client.messages.create(
        model=ANALYSIS_MODELS["claude"],
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": prompt}],
    )

    if not getattr(message, "content", None):
        raise ValueError("Claude API returned an empty content list (possible safety or billing block).")
    raw_text = message.content[0].text.strip()
    usage = _empty_usage()
    usage["model_used"] = ANALYSIS_MODELS["claude"]
    u = getattr(message, "usage", None)
    if u:
        usage["input_tokens"] = getattr(u, "input_tokens", 0) or 0
        usage["output_tokens"] = getattr(u, "output_tokens", 0) or 0
        usage["cached_tokens"] = getattr(u, "cache_read_input_tokens", 0) or 0
    return raw_text, usage


def _finish_reason_name(finish_reason) -> str:
    """Normalize a candidate finish reason to its bare name ("STOP", …).

    Handles every representation the google-genai SDK has used: the str-mixin
    enum (``.name`` → "STOP"), a plain string ("STOP"), and a str()'d enum
    ("FinishReason.STOP"). Comparing anything else against "STOP" directly has
    already broken twice across SDK versions."""
    if finish_reason is None:
        return ""
    name = getattr(finish_reason, "name", None) or str(finish_reason)
    return name.split(".")[-1].strip().upper()


def _log_analysis_warning(message: str) -> None:
    try:
        from app.db.database import log_event
        log_event("WARNING", message)
    except Exception:
        pass


def _call_gemini(
    prompt: str,
    system_prompt: str = ANALYSIS_SYSTEM_PROMPT,
) -> tuple[str, dict]:
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        raise ValueError("google-genai package not installed. Run: pip install google-genai")

    api_key = os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        raise ValueError("GEMINI_API_KEY not set. Add it to .env or Preferences.")

    client = genai.Client(api_key=api_key)
    last_exc = None
    # Some models intermittently stop mid-JSON with finish_reason=STOP (seen
    # live on gemini-3.5-flash: the text just ends inside a string). Such a
    # response can't be trusted, but it is also not a hard failure: retry the
    # model once, then fall through to the next model. If every model returns
    # broken JSON, hand the longest attempt to the caller, whose tolerant
    # parser can still salvage the complete leading sections.
    best_raw = ""
    best_usage = None

    for model in GEMINI_ANALYSIS_FALLBACKS:
        for retry in range(2):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        max_output_tokens=GEMINI_MAX_OUTPUT_TOKENS,
                        # Force a pure-JSON response so parsing never trips over prose.
                        response_mime_type="application/json",
                    ),
                )
                # resp.text can raise (not just return None) when the candidate was blocked
                # or contains no text parts; treat any such case as an empty response so the
                # caller surfaces a clean "invalid JSON" error rather than an opaque crash.
                try:
                    raw_text = (resp.text or "").strip()
                except Exception:
                    raw_text = ""

                candidates = getattr(resp, "candidates", None) or []
                finish_reason = _finish_reason_name(
                    getattr(candidates[0], "finish_reason", None) if candidates else None
                )

                usage = _empty_usage()
                usage["model_used"] = model
                meta = getattr(resp, "usage_metadata", None)
                if meta:
                    usage["input_tokens"] = getattr(meta, "prompt_token_count", 0) or 0
                    usage["output_tokens"] = getattr(meta, "candidates_token_count", 0) or 0
                    usage["cached_tokens"] = getattr(meta, "cached_content_token_count", 0) or 0

                if finish_reason == "MAX_TOKENS":
                    problem = f"hit the {GEMINI_MAX_OUTPUT_TOKENS}-token output limit"
                elif finish_reason not in ("", "STOP"):
                    # e.g. SAFETY / RECITATION / OTHER, or a mid-response
                    # network hiccup — the candidate is genuinely incomplete.
                    problem = f"stopped early ({finish_reason})"
                else:
                    try:
                        json.loads(raw_text)
                        problem = ""
                    except (TypeError, ValueError):
                        problem = "returned incomplete JSON despite finishing normally"

                if not problem:
                    return raw_text, usage

                if len(raw_text) > len(best_raw):
                    best_raw, best_usage = raw_text, usage
                _log_analysis_warning(
                    f"Gemini analysis: {model} {problem} "
                    f"({len(raw_text)} chars, attempt {retry + 1}/2) — "
                    + ("retrying" if retry == 0 else "trying next fallback model")
                )
                if retry == 0:
                    continue
                break  # two broken responses from this model — try the next one

            except Exception as exc:
                # Quota *and* a withdrawn model both mean "this model is done,
                # try the next one" (ledger LOG-31). Testing only for quota left
                # a retired model id raising out of the loop with six untried
                # models still in the chain.
                if is_gemini_analysis_fallback_error(exc):
                    last_exc = exc
                    break  # don't retry an exhausted model; try the next one
                raise  # Other errors (e.g. invalid key) should propagate immediately

    if best_raw:
        # Every model produced truncated/broken JSON. Return the longest
        # response: the caller's parser repairs or salvages what it can, which
        # beats discarding the session's feedback outright.
        return best_raw, best_usage or _empty_usage()
    if last_exc:
        # The SDK's exception text is a provider response body; interpolating it
        # into a user-facing message is exactly what ApiError exists to prevent.
        raise all_models_unavailable()
    raise ValueError("Gemini fallback list is empty.")


def _call_openai(
    prompt: str,
    system_prompt: str = ANALYSIS_SYSTEM_PROMPT,
) -> tuple[str, dict]:
    try:
        import openai
    except ImportError:
        raise ValueError("openai package not installed. Run: pip install openai")

    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        raise ValueError("OPENAI_API_KEY not set. Add it to .env or Preferences.")

    client = openai.OpenAI(api_key=api_key)
    # GPT-5.x is a reasoning model: it rejects `max_tokens` (use
    # `max_completion_tokens`) and `temperature`, and accepts `reasoning_effort`.
    resp = client.chat.completions.create(
        model=ANALYSIS_MODELS["openai"],
        max_completion_tokens=OPENAI_MAX_COMPLETION_TOKENS,
        reasoning_effort=OPENAI_REASONING_EFFORT,
        # JSON mode requires the word "json" in the prompt — the schema
        # instruction supplies it.
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
    )

    raw_text = (resp.choices[0].message.content or "").strip()
    usage = _empty_usage()
    usage["model_used"] = ANALYSIS_MODELS["openai"]
    u = getattr(resp, "usage", None)
    if u:
        usage["input_tokens"] = getattr(u, "prompt_tokens", 0) or 0
        usage["output_tokens"] = getattr(u, "completion_tokens", 0) or 0
    return raw_text, usage
