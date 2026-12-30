"""Claude REST transport — ledger LOG-31.

Port of Android ``api/ClaudeService.kt``. The desktop's post-session analysis
still goes through the ``anthropic`` SDK in
:mod:`app.analysis.analysis_providers`; this is the REST surface the rest of the
``app.api`` package shares, so a Claude failure classifies and reads exactly like
a Gemini or OpenAI one.
"""
from __future__ import annotations

import json

from app.api import cost_hook, errors, transport
from app.analysis import eval_prompt_builder

MESSAGES_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
#: The long-standing output cap. Korean CPX grading asks for a verdict on ~40
#: checklist lines in Korean, which runs well past it, so that one caller passes
#: a larger ``max_tokens`` explicitly.
DEFAULT_MAX_TOKENS = 4096
MAX_TOKENS = DEFAULT_MAX_TOKENS  # original name, kept for existing importers

CONNECT_TIMEOUT_S = 15.0
READ_TIMEOUT_S = 60.0


def build_payload(
    model: str,
    prompt: str,
    system_prompt: str | None,
    temperature: float | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> dict:
    payload: dict = {"model": model, "max_tokens": max_tokens}
    if temperature is not None:
        payload["temperature"] = min(max(temperature, 0.0), 1.0)
    if system_prompt is not None and system_prompt.strip():
        payload["system"] = system_prompt
    payload["messages"] = [{"role": "user", "content": prompt}]
    return payload


def _headers(api_key: str) -> dict:
    return transport.json_headers({
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
    })


def _require_key(api_key: str) -> None:
    if not (api_key or "").strip():
        raise ValueError("Claude API key is empty.")


def _first_text(response: dict) -> str | None:
    content = response.get("content")
    if not isinstance(content, list) or not content:
        return None
    first = content[0]
    return first.get("text") if isinstance(first, dict) else None


def _usage_of(response: dict, model: str) -> errors.LlmUsage:
    usage = response.get("usage") or {}
    return errors.LlmUsage(
        input_tokens=_opt_int(usage, "input_tokens"),
        output_tokens=_opt_int(usage, "output_tokens"),
        cached_tokens=_opt_int(usage, "cache_read_input_tokens"),
        model_used=model,
    )


def _opt_int(obj: dict, key: str, default: int = 0) -> int:
    value = obj.get(key, default)
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    return default


def generate_content(
    api_key: str,
    model: str,
    prompt: str,
    system_prompt: str | None = None,
) -> str:
    _require_key(api_key)
    response = json.loads(transport.request_text(
        MESSAGES_URL,
        provider="Claude",
        headers=_headers(api_key),
        body=json.dumps(build_payload(model, prompt, system_prompt)).encode("utf-8"),
        timeout=READ_TIMEOUT_S,
    ))
    if response.get("usage"):
        usage = _usage_of(response, model)
        cost_hook.record(
            "claude", model, "generation",
            usage.input_tokens, usage.output_tokens,
            cost_hook.analysis_cost(
                "claude", usage.input_tokens, usage.output_tokens, usage.cached_tokens
            ),
            False,
        )
    text = _first_text(response)
    if text is None:
        raise errors.unexpected_response("Claude")
    return text


def generate_content_with_usage(
    api_key: str,
    model: str,
    prompt: str,
    system_prompt: str | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> tuple[str, errors.LlmUsage]:
    """Same as :func:`generate_content` but also returns normalized token usage.

    Sends ``temperature=0.1`` where :func:`generate_content` sends none — the
    usage-tracked path is the structured-output one, and Kotlin pins it low there
    for the same reason.
    """
    _require_key(api_key)
    response = json.loads(transport.request_text(
        MESSAGES_URL,
        provider="Claude",
        headers=_headers(api_key),
        body=json.dumps(
            build_payload(model, prompt, system_prompt, temperature=0.1, max_tokens=max_tokens)
        ).encode("utf-8"),
        timeout=READ_TIMEOUT_S,
    ))
    usage = _usage_of(response, model)
    text = _first_text(response)
    if text is None:
        raise errors.unexpected_response("Claude")
    return text, usage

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
