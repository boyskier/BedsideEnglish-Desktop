"""LOG-31 — the parts of `app/api` the golden vectors cannot reach.

Most of the ported surface is pinned to Kotlin by `tests/golden/vectors/`
(`api_error`, `gemini_service`, `gemini_analysis_walk`, `azure_speech`,
`models_fetcher`, `claude_service`). What is left over falls into two groups,
and both are covered here:

* **Members Kotlin keeps `private`**, so a JVM unit test cannot export them:
  `AzureSpeechService.estimatedWavSeconds`, `OpenAIService.wavDurationSeconds`,
  the JSON-mode condition inlined in `OpenAIService`, the transcription token
  estimate, and the TTS price table inlined in `trySynthesizeSpeech`. The
  expectations below are read directly off the Kotlin source; each names the
  rule it holds.
* **Anything that opens a socket**, which is out of scope for the vectors by
  design. The transport's error mapping is exercised against a stub instead,
  because "a non-2xx never reaches a caller as a response body" is a privacy
  guarantee, not an implementation detail.
"""
from __future__ import annotations

import urllib.error

import pytest

from app.api import azure_speech, claude_service, cost_hook, errors
from app.api import gemini_service as gemini
from app.api import models_fetcher, openai_service, transport


# ── Azure duration gate (AzureSpeechService.estimatedWavSeconds) ─────────────
@pytest.mark.parametrize("payload_bytes, expected", [
    (0, 0),
    (1, 1),
    (32_000, 1),
    (32_001, 2),
    (64_000, 2),
    (32_000 * 60, 60),
])
def test_estimated_wav_seconds_rounds_up(payload_bytes, expected):
    """Rounds up, so a clip one byte over the provider's limit is refused."""
    assert azure_speech.estimated_wav_seconds(b"h" * 44 + b"x" * payload_bytes) == expected


def test_estimated_wav_seconds_ignores_a_short_header():
    """A buffer smaller than the 44-byte header is zero seconds, not negative."""
    assert azure_speech.estimated_wav_seconds(b"") == 0
    assert azure_speech.estimated_wav_seconds(b"x" * 10) == 0


def test_blind_transcription_rejects_over_sixty_seconds():
    over = gemini.pcm16_to_wav_bytes(b"\x00" * (32_000 * 61), 16_000)
    with pytest.raises(ValueError, match="60-second"):
        azure_speech.transcribe_blind("key", "eastus", over)


def test_pronunciation_assessment_rejects_over_thirty_seconds():
    over = gemini.pcm16_to_wav_bytes(b"\x00" * (32_000 * 31), 16_000)
    with pytest.raises(ValueError, match="30-second"):
        azure_speech.assess_pronunciation("key", "eastus", over, "reference")


def test_azure_calls_require_their_inputs():
    wav = gemini.pcm16_to_wav_bytes(b"\x00" * 3200, 16_000)
    with pytest.raises(ValueError, match="key is not set"):
        azure_speech.transcribe_blind("  ", "eastus", wav)
    with pytest.raises(ValueError, match="reference text is empty"):
        azure_speech.assess_pronunciation("key", "eastus", wav, "   ")


def test_azure_rejects_audio_it_cannot_containerize():
    """Only a container format survives; MP3 is not transcoded, it is refused."""
    with pytest.raises(ValueError, match="16 kHz PCM WAV"):
        azure_speech.transcribe_blind("key", "eastus", b"\xff\xfb", mime_type="audio/mpeg")


def test_azure_region_is_validated_before_it_reaches_a_url():
    """The region is interpolated into the host, so a path escape must not survive."""
    for bad in ("eastus/../evil", "east us", "EAST_US", "a", ""):
        with pytest.raises(ValueError, match="region is invalid"):
            azure_speech.endpoint(bad)


# ── OpenAI helpers (private in Kotlin) ───────────────────────────────────────
def test_wav_duration_seconds_reads_the_canonical_header():
    one_second = gemini.pcm16_to_wav_bytes(b"\x00" * 32_000, 16_000)
    assert openai_service.wav_duration_seconds(one_second) == pytest.approx(1.0)
    half = gemini.pcm16_to_wav_bytes(b"\x00" * 16_000, 16_000)
    assert openai_service.wav_duration_seconds(half) == pytest.approx(0.5)


@pytest.mark.parametrize("audio", [b"", b"x" * 43, b"\x00" * 44])
def test_wav_duration_seconds_is_zero_for_unusable_input(audio):
    """Too short to hold a header, or a header whose byte-rate field is zero."""
    assert openai_service.wav_duration_seconds(audio) == 0.0


def test_transcription_token_estimate():
    """10 tokens per audio second in, 4 characters per token out."""
    two_seconds = gemini.pcm16_to_wav_bytes(b"\x00" * 64_000, 16_000)
    assert openai_service.transcription_token_estimate(two_seconds, "abcdefgh") == (20, 2)
    assert openai_service.transcription_token_estimate(b"", "") == (0, 0)
    # Integer division: a partial token is not billed.
    assert openai_service.transcription_token_estimate(b"", "abc")[1] == 0


@pytest.mark.parametrize("prompt, system, expected", [
    ("return JSON", None, True),
    ("return json", None, True),
    ("plain", "reply with JSON", True),
    # Kotlin tests the system prompt for the uppercase spelling only.
    ("plain", "reply with json", False),
    ("plain", None, False),
    ("plain", "be nice", False),
])
def test_wants_json_mode(prompt, system, expected):
    assert openai_service.wants_json_mode(prompt, system) is expected


# ── Gemini TTS price table (inlined in Kotlin's trySynthesizeSpeech) ─────────
def test_tts_rates():
    assert gemini.tts_rates("gemini-3.1-flash-tts-preview") == (1.00, 20.00)
    assert gemini.tts_rates("gemini-3.5-flash") == (1.50, 9.00)
    assert gemini.tts_rates("anything-else") == (1.50, 9.00)


def test_tts_chain_contains_no_retired_model():
    """A retired model here produced silence rather than an error, twice."""
    retired = gemini.RETIRED_GEMINI_ANALYSIS_MODELS
    assert not [m for m in gemini.GEMINI_TTS_MODEL_CHAIN if m in retired]


def test_analysis_chains_contain_no_retired_model():
    retired = gemini.RETIRED_GEMINI_ANALYSIS_MODELS
    for chain in (gemini.GEMINI_FREE_TIER_MODEL_CHAIN, gemini.GEMINI_COVERAGE_MODEL_CHAIN):
        assert not [m for m in chain if m in retired]


def test_desktop_and_ported_gemini_chains_agree():
    """`analysis_providers` keeps its own copy for the SDK path; they must match."""
    from app.analysis.analysis_providers import GEMINI_ANALYSIS_FALLBACKS

    assert GEMINI_ANALYSIS_FALLBACKS == gemini.GEMINI_FREE_TIER_MODEL_CHAIN


# ── transport: a response body must never reach a caller ────────────────────
class _StubHttpError(urllib.error.HTTPError):
    def __init__(self, code: int, body: bytes):
        super().__init__("https://example.test", code, "err", {}, None)
        self._body = body

    def read(self):  # noqa: D102 - matches HTTPError's file-like surface
        return self._body


def test_transport_maps_a_non_2xx_to_a_classified_error(monkeypatch):
    secret_body = b'{"error":{"message":"quota exceeded for project 12345"}}'

    def fake_urlopen(*_args, **_kwargs):
        raise _StubHttpError(429, secret_body)

    monkeypatch.setattr(transport.urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(errors.ApiRequestException) as caught:
        transport.request_text("https://example.test", provider="Gemini")

    assert caught.value.kind == errors.QUOTA
    assert caught.value.status_code == 429
    # The privacy guarantee: the provider's body is dropped at this boundary.
    assert "12345" not in str(caught.value)
    assert "project" not in str(caught.value)


def test_transport_returns_the_body_on_success(monkeypatch):
    class _Response:
        def read(self):
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(transport.urllib.request, "urlopen", lambda *a, **k: _Response())
    assert transport.request_text("https://example.test", provider="Gemini") == '{"ok": true}'


# ── the cost-ledger socket (LOG-22) ─────────────────────────────────────────
def test_cost_hook_is_silent_until_a_sink_is_installed():
    cost_hook.set_sink(None)
    cost_hook.record("gemini", "m", "generation", 1, 2, 0.5)  # must not raise


def test_cost_hook_forwards_to_its_sink():
    seen = []
    cost_hook.set_sink(lambda *args: seen.append(args))
    try:
        cost_hook.record("gemini", "m", "generation", 1, 2, 0.5, True)
    finally:
        cost_hook.set_sink(None)
    assert seen == [("gemini", "m", "generation", 1, 2, 0.5, True)]


def test_cost_hook_never_fails_a_successful_call():
    """A cost-ledger failure must not turn a good provider response into an error."""
    def boom(*_args):
        raise RuntimeError("ledger is down")

    cost_hook.set_sink(boom)
    try:
        cost_hook.record("gemini", "m", "generation", 1, 2, 0.5)
    finally:
        cost_hook.set_sink(None)


# ── key guards ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("call, message", [
    (lambda: gemini.generate_content("  ", "m", "p"), "Gemini API key is empty"),
    (lambda: claude_service.generate_content("", "m", "p"), "Claude API key is empty"),
    (lambda: openai_service.generate_content("   ", "m", "p"), "OpenAI API key is empty"),
])
def test_calls_refuse_a_blank_key_before_opening_a_socket(call, message):
    with pytest.raises(ValueError, match=message):
        call()


def test_gemini_audio_call_requires_at_least_one_part():
    with pytest.raises(ValueError, match="At least one audio part"):
        gemini.generate_content_with_audio_parts("key", "m", [], "prompt")


def test_synthesize_speech_returns_none_without_a_key():
    assert gemini.synthesize_speech("   ", "hello") is None


# ── models fetcher failure mapping ───────────────────────────────────────────
@pytest.mark.parametrize("status, expected", [
    (401, models_fetcher.INVALID_KEY),
    (403, models_fetcher.INVALID_KEY),
    (429, models_fetcher.ERROR),
    (500, models_fetcher.ERROR),
])
def test_verification_failure_only_calls_an_auth_error_a_bad_key(status, expected):
    """A quota failure means the key works — reporting it as invalid sent people
    off to regenerate a perfectly good key."""
    result = models_fetcher.verification_failure("Gemini", status, "")
    assert result.status == expected
    assert result.available_models == []


# ── decisions the vectors cannot discriminate ────────────────────────────────
# Found by the LOG-31 negative-control pass: for each of these, inverting the
# port left every vector passing. They are pinned here instead, and the reason
# each one is invisible to the harness is recorded with it.

def test_message_of_treats_an_explicit_none_as_empty():
    """Kotlin's `throwable.message.orEmpty()` is "" where Python's str() is "None".

    No vector can catch this: the literal "None" matches no marker in any
    classifier, so both spellings currently reach the same verdict. The guard is
    here so that stays true if a future marker list would have matched it.
    """
    assert errors._message_of(RuntimeError(None)) == ""
    assert errors._message_of(RuntimeError()) == ""
    assert errors._message_of(RuntimeError("real")) == "real"


@pytest.mark.parametrize("finish_reason, raw_text, expected", [
    ("MAX_TOKENS", '{"a":1}', "hit the 32768-token output limit"),
    ("SAFETY", '{"a":1}', "stopped early (SAFETY)"),
    ("RECITATION", '{"a":1}', "stopped early (RECITATION)"),
    ("STOP", '{"a":', "returned incomplete JSON despite finishing normally"),
    ("", '{"a":', "returned incomplete JSON despite finishing normally"),
    ("STOP", '{"a":1}', ""),
    ("", '[1]', ""),
])
def test_describe_analysis_problem_texts(finish_reason, raw_text, expected):
    """Kotlin computes the same strings but only ever tests them for emptiness,
    so the vectors pin the decision and not the wording. The desktop's existing
    `_call_gemini` logs its equivalent, which is why the wording is kept exact.
    """
    assert gemini.describe_analysis_problem(finish_reason, raw_text) == expected
