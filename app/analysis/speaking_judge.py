"""Judging one spoken attempt: was it *understood*, not was it native — ledger LOG-05.

Port of Android ``analysis/SpeakingAttemptJudge.kt`` and ``analysis/SpokenReviewJudge.kt``.

The learner reads one target sentence aloud and asks the app whether it landed.
The obvious implementation — show a model the target and the audio, ask "did they
say this clearly?" — is the one thing this file must not do, for the same reason
:mod:`app.analysis.pronunciation_lab` splits its passes: a model that has seen
the script hears the script. So the verdict comes from a **blind** listener that
was never shown the target, compared locally against what the learner meant to
say. A second, coaching-only call may then suggest a fix; it can change the
wording of the advice and never the pass/fail.

Three judges share that contract:

* :func:`judge` / :func:`judge_with_azure` — a single sentence read aloud, for the
  shadowing record-and-check loop and the SRS speaking review. Azure is the
  better of the two: a real recognizer rather than a model asked to imagine being
  one.
* :func:`judge_redo` — the learner re-says a corrected sentence right after the
  session. Unlike pure intelligibility this also checks the correction *landed*:
  reproducing the old error is a retry even if perfectly clear.
* :func:`judge_transfer` — the learner must use the corrected form in one new
  sentence for a fresh situation, proving retrieval rather than recognition.

Every entry point returns ``None`` on any failure and never raises, so the UI
degrades to self-comparison (play your own recording against the TTS target)
rather than showing an error. :data:`last_failure_reason` exists so that
"checking silently did nothing" is still diagnosable.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from typing import Any, Mapping

from app.analysis import intelligibility_assessment as intelligibility
from app.analysis import phrase_blanks, pronunciation_lab
from app.analysis.kotlin_text import trim_indent
from app.api import azure_speech, gemini_service
from app.api.gemini_service import DEFAULT_GEMINI_ANALYSIS_MODEL
from app.voice import audio_effects

#: ~0.25 s of 16 kHz PCM16 mono — anything shorter cannot contain a sentence attempt.
MIN_AUDIO_BYTES = 8_000

#: 60 s cap — a single-sentence attempt never legitimately needs more.
MAX_AUDIO_BYTES = 16_000 * 2 * 60

DEFAULT_SAMPLE_RATE = 16_000

_MAX_HEARD_CHARS = 500
_MAX_UNCERTAIN_WORDS = 8
_MAX_FOCUS_WORDS = 3
_MAX_PROMPT_TARGET_CHARS = 400
_MAX_PROMPT_HEARD_CHARS = 400
_MAX_FOCUS_HINT_CHARS = 500

_AUTOMATIC_FEEDBACK = {
    intelligibility.COMFORTABLE:
        "The blind listener heard the intended message comfortably.",
    intelligibility.EFFORTFUL:
        "The message was partly understood, but some words required listener effort.",
    intelligibility.CRITICAL_MISMATCH:
        "A meaning-critical word sounded different to the blind listener.",
    intelligibility.COULD_NOT_ASSESS:
        "The blind listener could not assess this recording reliably. "
        "Try again closer to the microphone.",
}

#: The Azure path words its could-not-assess line without "blind", because the
#: listener there is a speech recognizer rather than a model playing one.
_AZURE_COULD_NOT_ASSESS = (
    "The listener could not assess this recording reliably. "
    "Try again closer to the microphone."
)


@dataclass(frozen=True)
class SpeakingJudgment:
    pass_: bool
    feedback: str
    focus_words: list[str] = field(default_factory=list)
    outcome: str = ""
    intended_text: str = ""
    heard_transcript: str = ""
    uncertain_words: list[str] = field(default_factory=list)
    critical_differences: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.outcome:
            object.__setattr__(
                self, "outcome",
                intelligibility.COMFORTABLE if self.pass_ else intelligibility.EFFORTFUL,
            )

    def as_dict(self) -> dict:
        return {
            "pass": self.pass_,
            "feedback": self.feedback,
            "focus_words": self.focus_words,
            "outcome": self.outcome,
            "intended_text": self.intended_text,
            "heard_transcript": self.heard_transcript,
            "uncertain_words": self.uncertain_words,
            "critical_differences": self.critical_differences,
        }


@dataclass(frozen=True)
class BlindAttemptObservation:
    heard_transcript: str
    uncertain_words: list[str]
    comprehensibility: int
    critical_items_clear: bool
    confidence: float


# ── failure diagnostics ──────────────────────────────────────────────────────
_failure_lock = threading.Lock()
_last_failure_reason: str | None = None


def last_failure_reason() -> str | None:
    """Why the most recent judge call on this process returned ``None``.

    The judges never raise, so without this the UI cannot tell a missing key from
    a bad model name from a network error — "check with AI does nothing" would be
    a total black box. Last writer wins across overlapping calls; it is a hint for
    one user-initiated tap, not a source of truth. Shared by all three judges, as
    on Android.
    """
    with _failure_lock:
        return _last_failure_reason


def _set_failure_reason(reason: str | None) -> None:
    global _last_failure_reason
    with _failure_lock:
        _last_failure_reason = reason


# ── prompts ──────────────────────────────────────────────────────────────────
def build_blind_prompt() -> str:
    """Deliberately contains no target text.

    This first call *is* the listening test; a target-aware model is too likely
    to "hear" the script it was shown.
    """
    return trim_indent("""
        Act as a careful first-time listener to one short English utterance. You do NOT have a
        reference script. Write only what the audio itself supports; do not repair grammar and do
        not guess a likely sentence from context.

        Judge intelligibility, not accent. A clearly non-native accent is fine when the words are
        comfortable to understand.

        Return ONLY this JSON object:
        {
          "heard_transcript": "<exactly what you believe you heard>",
          "uncertain_words": ["<uncertain or guessed word>", ...],
          "comprehensibility": 1,
          "critical_items_clear": true,
          "confidence": 0.0
        }

        comprehensibility is 1 (not assessable/very hard) through 5 (effortless).
        critical_items_clear is false if a medication, name, number, dose, negation, side, or time
        is hard to hear. You do not know the intended wording, so judge clarity only.
    """)


_COACHING_PROMPT = trim_indent("""
        You are a conservative pronunciation coach. A separate AI listener already transcribed
        the audio WITHOUT seeing the target. Do not change that transcript or decide pass/fail.

        Intended sentence:
        <target>%s</target>

        Blind listener heard:
        <heard>%s</heard>

        Blind listener uncertainty:
        %s

        Learner's native language: %s
        %s

        Give one short actionable tip for the smallest pronunciation, stress, or rhythm change
        likely to make the differing/uncertain words easier to catch. Do not coach accent toward
        native-likeness. Name at most 3 focus words.

        Return ONLY:
        {
          "verdict": "retry",
          "feedback": "<one or two short sentences>",
          "focus_words": ["<word>", ...]
        }
    """)

_REDO_PROMPT = trim_indent("""
        You are a clinical-English coach. The learner (native language: %s) made this mistake in a
        practice session and is now redoing it out loud:

        <old_mistake>
        %s
        </old_mistake>
        <target_sentence>
        %s
        </target_sentence>
        <pronunciation_focus>
        %s
        </pronunciation_focus>

        Listen to the audio and judge whether the learner produced the TARGET sentence — the
        corrected form — clearly enough that a patient or examiner would comfortably understand it.

        Rules:
        - Judge intelligibility and whether the correction landed, NOT accent. A clearly foreign
          accent still passes.
        - Small harmless word swaps that keep the corrected language point intact still pass.
        - If they slipped back into the old mistake (or the specific error the correction fixes),
          return "retry" and say exactly which words to change.
        - When pronunciation_focus is not blank, verify that specific sound/stress issue improved;
          context making the intended word guessable is not enough to pass the same audible error.
        - If the audio is silent, empty, or clearly not an attempt, return "retry" with feedback
          saying no clear attempt was heard.
        - On "pass": one short, encouraging sentence. On "retry": name at most 3 specific words
          with one concrete tip each.

        Return ONLY a valid JSON object, nothing else:
        {
          "verdict": "pass" | "retry",
          "feedback": "<one or two short sentences>",
          "focus_words": ["<word>", ...]
        }
    """)

_TRANSFER_PROMPT = trim_indent("""
        You are a clinical-English coach running a TRANSFER drill: the learner (native language: %s)
        previously made a mistake, learned the corrected form, and must now use it in a NEW
        situation — proving they can retrieve it, not just recognise it.

        <situation>
        %s
        </situation>
        <target_form>
        %s
        </target_form>
        <their_old_mistake>
        %s
        </their_old_mistake>

        Listen to the audio: the learner responds to the situation with one sentence of their own
        that should use the target form (or a natural variant that keeps the same corrected
        language point — e.g. the same fixed grammar, article, or phrasing).

        Rules:
        - Judge two things only: (1) the target language point is used correctly, (2) the sentence
          is an understandable, plausible response to the situation. NOT accent, NOT eloquence.
        - Repeating the old mistake, or a sentence that dodges the target form entirely, is "retry".
        - A short sentence is fine. Creative variation that keeps the correction intact passes.
        - If the audio is silent, empty, or clearly not an attempt, return "retry" with feedback
          saying no clear attempt was heard.
        - On "pass": one short sentence on what worked. On "retry": one concrete tip and, at most,
          3 focus words.

        Return ONLY a valid JSON object, nothing else:
        {
          "verdict": "pass" | "retry",
          "feedback": "<one or two short sentences>",
          "focus_words": ["<word>", ...]
        }
    """)


def build_coaching_prompt(
    target_text: str,
    heard_transcript: str,
    uncertain_words: list[str],
    l1_lang: str,
    focus_block: str,
) -> str:
    return _COACHING_PROMPT % (
        phrase_blanks.described_for_prompt(target_text)[:_MAX_PROMPT_TARGET_CHARS],
        heard_transcript[:_MAX_PROMPT_HEARD_CHARS],
        ", ".join(uncertain_words) or "(none)",
        pronunciation_lab.l1_name(l1_lang),
        focus_block,
    )


def build_redo_prompt(l1_lang: str, original: str, target: str, focus_hint: str = "") -> str:
    return _REDO_PROMPT % (
        pronunciation_lab.l1_name(l1_lang),
        original[:300],
        target[:400],
        focus_hint[:500],
    )


def build_transfer_prompt(l1_lang: str, scenario: str, target: str, original: str) -> str:
    return _TRANSFER_PROMPT % (
        pronunciation_lab.l1_name(l1_lang),
        scenario[:300],
        target[:400],
        original[:300],
    )


def focus_block_for(focus_hint: str) -> str:
    if not focus_hint.strip():
        return "There is no preselected sound target; coach the clearest listening blocker."
    return f"Earlier coaching focus (a hypothesis, not the verdict): {focus_hint[:_MAX_FOCUS_HINT_CHARS]}"


def azure_focus_block(specialist_tip: str, focus_hint: str) -> str:
    """The Azure path leads with the specialist's own evidence when it has any."""
    parts = []
    if specialist_tip.strip():
        parts.append(f"Specialist speech evidence: {specialist_tip[:500]}\n")
    if focus_hint.strip():
        parts.append(f"Earlier coaching hypothesis: {focus_hint[:300]}")
    block = "".join(parts)
    return block if block.strip() else "No additional specialist sound detail was available."


# ── response parsing ─────────────────────────────────────────────────────────
def _strip_code_fence(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        parts = text.split("```")
        text = parts[1] if len(parts) > 1 else text
        if text.startswith("json"):
            text = text[4:]
    return text.strip()


def parse_blind_observation(raw: str) -> BlindAttemptObservation | None:
    """Parse the blind listener's single-object response, or ``None`` if unusable.

    A blank transcript survives only at comprehensibility 1, where "nothing was
    heard" is itself the finding. Note the confidence default is ``-1.0``, so a
    response that omits the field is rejected rather than read as 0.0 — an
    omitted confidence is not a confident zero.
    """
    try:
        obj = json.loads(_strip_code_fence(raw))
    except (TypeError, ValueError):
        return None
    if not isinstance(obj, dict):
        return None
    raw_heard = _opt_str(obj, "heard_transcript").strip()
    comprehensibility = _opt_int(obj, "comprehensibility", 0)
    confidence = _opt_float(obj, "confidence", -1.0)
    if not (1 <= comprehensibility <= 5) or not (0.0 <= confidence <= 1.0):
        return None
    if not raw_heard:
        if comprehensibility != 1:
            return None
        heard = "[No reliable words heard]"
    else:
        heard = raw_heard
    uncertain = _string_list(obj.get("uncertain_words"))[:_MAX_UNCERTAIN_WORDS]
    return BlindAttemptObservation(
        heard_transcript=heard[:_MAX_HEARD_CHARS],
        uncertain_words=uncertain,
        comprehensibility=comprehensibility,
        critical_items_clear=_opt_bool(obj, "critical_items_clear"),
        confidence=confidence,
    )


def parse_judgment(raw: str) -> SpeakingJudgment | None:
    """Parse a coach's pass/retry response. Any other verdict is no verdict."""
    try:
        obj = json.loads(_strip_code_fence(raw))
    except (TypeError, ValueError):
        return None
    if not isinstance(obj, dict):
        return None
    verdict = _opt_str(obj, "verdict").strip().lower()
    if verdict not in ("pass", "retry"):
        return None
    focus = _string_list(obj.get("focus_words"))
    return SpeakingJudgment(
        pass_=verdict == "pass",
        feedback=_opt_str(obj, "feedback").strip(),
        focus_words=focus[:_MAX_FOCUS_WORDS],
    )


def automatic_feedback(outcome: str, azure: bool = False) -> str:
    if azure and outcome == intelligibility.COULD_NOT_ASSESS:
        return _AZURE_COULD_NOT_ASSESS
    return _AUTOMATIC_FEEDBACK.get(outcome, _AUTOMATIC_FEEDBACK[intelligibility.EFFORTFUL])


def merge_focus_words(
    critical_differences: list[dict],
    coaching_words: list[str],
    trailing: list[str],
    filter_blanks_from_differences: bool = False,
) -> list[str]:
    """The at-most-three words the UI highlights.

    Order is the evidence's: what the comparator found differed, then the coach's
    suggestions, then whatever the listener was unsure of. ``(none)`` is the
    comparator's marker for "expected nothing here" and is never a word to
    practise.

    ``filter_blanks_from_differences`` reproduces a real asymmetry between the two
    Kotlin call sites: :func:`judge` filters blanks out of the difference list
    *before* concatenating, while :func:`judge_with_azure` filters the whole
    concatenation. The results differ when a coach or the listener emits a blank.
    """
    from_differences: list[str] = []
    for difference in critical_differences:
        from_differences.append(difference.get("expected") or "")
        from_differences.append(difference.get("heard") or "")
    if filter_blanks_from_differences:
        from_differences = [w for w in from_differences if w.strip() and w != "(none)"]
        merged = from_differences + list(coaching_words) + list(trailing)
    else:
        merged = from_differences + list(coaching_words) + list(trailing)
        merged = [w for w in merged if w.strip() and w != "(none)"]
    return _distinct(merged)[:_MAX_FOCUS_WORDS]


def reference_for(target_text: str) -> tuple[str, bool]:
    """The text the comparator grades, plus whether the phrase is open-ended.

    A cloze phrase ("Hello, my name is ___.") is graded on its fixed frame only:
    the blank is the learner's own words and would otherwise read as a missed
    word *plus* an added meaning-critical item.
    """
    open_ended = phrase_blanks.has_blank(target_text)
    reference = (
        phrase_blanks.comparison_target(target_text) if open_ended else target_text.strip()
    )
    return reference, open_ended


# ── the judges ───────────────────────────────────────────────────────────────
def judge(
    api_key: str,
    model: str,
    audio: bytes,
    target_text: str,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    l1_lang: str = "ko",
    focus_hint: str = "",
    strict: bool = False,
) -> SpeakingJudgment | None:
    """Gemini path: blind listen, compare locally, then coach only if it fell short."""
    if not (api_key or "").strip() or not (target_text or "").strip():
        _set_failure_reason("Gemini API key is not set")
        return None
    if len(audio) < MIN_AUDIO_BYTES:
        _set_failure_reason("Recording was too short to judge")
        return None
    reference_text, open_ended = reference_for(target_text)
    if not reference_text.strip():
        _set_failure_reason("This phrase has no fixed words to grade")
        return None

    bounded = audio[:MAX_AUDIO_BYTES] if len(audio) > MAX_AUDIO_BYTES else audio
    # Strict mode hands the listener the same narrow-band signal a phone order carries.
    prepared = (
        audio_effects.telephone_bandlimit(bounded, sample_rate) if strict else bounded
    )
    try:
        blind_call = gemini_service.with_gemini_audio_fallback_tracked(
            model,
            lambda m: gemini_service.generate_content_with_audio(
                api_key, m, prepared, sample_rate, build_blind_prompt()
            ),
        )
        blind = parse_blind_observation(blind_call.value)
        if blind is None:
            _set_failure_reason("Gemini response wasn't a valid blind transcript")
            return None
        assessment = intelligibility.assess(
            expected=reference_text,
            heard=blind.heard_transcript,
            uncertain_words=blind.uncertain_words,
            comprehensibility=blind.comprehensibility,
            confidence=blind.confidence,
            critical_items_clear=blind.critical_items_clear,
            strict=strict,
            open_ended=open_ended,
        )
        coaching = None
        if assessment["outcome"] != intelligibility.COMFORTABLE:
            try:
                raw = gemini_service.with_gemini_audio_fallback(
                    blind_call.model_used,
                    lambda m: gemini_service.generate_content_with_audio(
                        api_key, m, prepared, sample_rate,
                        build_coaching_prompt(
                            target_text, blind.heard_transcript, blind.uncertain_words,
                            l1_lang, focus_block_for(focus_hint),
                        ),
                    ),
                )
                coaching = parse_judgment(raw)
            except Exception:
                coaching = None
        _set_failure_reason(None)
        return SpeakingJudgment(
            pass_=assessment["outcome"] == intelligibility.COMFORTABLE,
            feedback=(
                coaching.feedback if coaching is not None and coaching.feedback.strip()
                else automatic_feedback(assessment["outcome"])
            ),
            focus_words=merge_focus_words(
                assessment["critical_differences"],
                coaching.focus_words if coaching is not None else [],
                blind.uncertain_words,
                filter_blanks_from_differences=True,
            ),
            outcome=assessment["outcome"],
            intended_text=target_text,
            heard_transcript=blind.heard_transcript,
            uncertain_words=blind.uncertain_words,
            critical_differences=assessment["critical_differences"],
        )
    except Exception as exc:  # noqa: BLE001 - the caller degrades on None
        # Never surfaces as an exception, but the reason is kept so "check with
        # AI silently fails" is diagnosable instead of a black box.
        _set_failure_reason(str(exc) or type(exc).__name__)
        return None


def judge_with_azure(
    azure_key: str,
    azure_region: str,
    gemini_api_key: str,
    gemini_model: str,
    audio: bytes,
    target_text: str,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    l1_lang: str = "ko",
    focus_hint: str = "",
    strict: bool = False,
) -> SpeakingJudgment | None:
    """Specialist path. Pass/fail comes only from target-blind STT plus the local comparator.

    Reference-aware pronunciation assessment runs only after a failed listening
    result, and Gemini — when configured at all — receives text evidence rather
    than audio, so it cannot form its own opinion about what was said.
    """
    if not (azure_key or "").strip() or not (azure_region or "").strip():
        return None
    if not (target_text or "").strip():
        return None
    if len(audio) < MIN_AUDIO_BYTES:
        _set_failure_reason("Recording was too short to judge")
        return None
    reference_text, open_ended = reference_for(target_text)
    if not reference_text.strip():
        _set_failure_reason("This phrase has no fixed words to grade")
        return None

    try:
        capped = audio[:MAX_AUDIO_BYTES] if len(audio) > MAX_AUDIO_BYTES else audio
        bounded = (
            audio_effects.telephone_bandlimit(capped, sample_rate) if strict else capped
        )
        mime_type = f"audio/pcm;rate={sample_rate}"
        blind = azure_speech.transcribe_blind(
            subscription_key=azure_key,
            region=azure_region,
            audio=bounded,
            mime_type=mime_type,
        )
        comprehensibility = pronunciation_lab.azure_comprehensibility(
            blind.confidence, len(blind.uncertain_words)
        )
        critical_items_clear = blind.confidence >= 0.72 and len(blind.uncertain_words) <= 1
        assessment = intelligibility.assess(
            expected=reference_text,
            heard=blind.text,
            uncertain_words=blind.uncertain_words,
            comprehensibility=comprehensibility,
            confidence=blind.confidence,
            critical_items_clear=critical_items_clear,
            strict=strict,
            open_ended=open_ended,
        )

        specialist_tip = ""
        specialist_focus: list[str] = []
        if assessment["outcome"] not in (
            intelligibility.COMFORTABLE, intelligibility.COULD_NOT_ASSESS
        ):
            source = pronunciation_lab.PronunciationAudioSource(
                turn_index=0,
                transcript_text=reference_text,
                byte_size=len(bounded),
                mime_type=mime_type,
                load_audio=lambda: bounded,
            )
            observation = pronunciation_lab.BlindIntelligibilityObservation(
                turn_index=0,
                expected_transcript=reference_text,
                heard_transcript=blind.text,
                uncertain_words=blind.uncertain_words,
                comprehensibility=comprehensibility,
                confidence=blind.confidence,
                critical_items_clear=critical_items_clear,
                word_match_rate=assessment["word_match_rate"],
                critical_differences=assessment["critical_differences"],
                outcome=assessment["outcome"],
            )
            try:
                evidence = azure_speech.assess_pronunciation(
                    subscription_key=azure_key,
                    region=azure_region,
                    audio=bounded,
                    reference_text=reference_text,
                    mime_type=mime_type,
                )
            except Exception:
                evidence = None
            corrections = (
                pronunciation_lab.corrections_from_azure_evidence(source, observation, evidence)
                if evidence is not None else []
            )
            specialist_tip = corrections[0].explanation if corrections else ""
            specialist_focus = [c.corrected for c in corrections]

        coaching = None
        if (
            assessment["outcome"] != intelligibility.COMFORTABLE
            and (gemini_api_key or "").strip()
        ):
            try:
                prompt = build_coaching_prompt(
                    target_text, blind.text, blind.uncertain_words, l1_lang,
                    azure_focus_block(specialist_tip, focus_hint),
                )
                raw = gemini_service.with_gemini_text_fallback_tracked(
                    gemini_model,
                    lambda m: gemini_service.generate_content(gemini_api_key, m, prompt),
                ).value
                coaching = parse_judgment(raw)
            except Exception:
                coaching = None

        _set_failure_reason(None)
        if coaching is not None and coaching.feedback.strip():
            feedback = coaching.feedback
        elif specialist_tip.strip():
            feedback = specialist_tip
        else:
            feedback = automatic_feedback(assessment["outcome"], azure=True)
        return SpeakingJudgment(
            pass_=assessment["outcome"] == intelligibility.COMFORTABLE,
            feedback=feedback,
            focus_words=merge_focus_words(
                assessment["critical_differences"],
                (coaching.focus_words if coaching is not None else []) + specialist_focus,
                blind.uncertain_words,
                filter_blanks_from_differences=False,
            ),
            outcome=assessment["outcome"],
            intended_text=target_text,
            heard_transcript=blind.text,
            uncertain_words=blind.uncertain_words,
            critical_differences=assessment["critical_differences"],
        )
    except Exception as exc:  # noqa: BLE001 - the caller degrades on None
        _set_failure_reason(f"Azure Speech: {str(exc) or type(exc).__name__}")
        return None


def _judge_with_prompt(
    api_key: str,
    model: str,
    audio: bytes,
    sample_rate: int,
    prompt: str,
) -> SpeakingJudgment | None:
    if not (api_key or "").strip():
        _set_failure_reason("Gemini API key is not set")
        return None
    if len(audio) < MIN_AUDIO_BYTES:
        _set_failure_reason("Recording was too short to judge")
        return None
    bounded = audio[:MAX_AUDIO_BYTES] if len(audio) > MAX_AUDIO_BYTES else audio
    try:
        raw = gemini_service.with_gemini_audio_fallback(
            model,
            lambda m: gemini_service.generate_content_with_audio(
                api_key, m, bounded, sample_rate, prompt
            ),
        )
        judgment = parse_judgment(raw)
        _set_failure_reason(None if judgment is not None else "Gemini response wasn't a valid judgment")
        return judgment
    except Exception as exc:  # noqa: BLE001 - the caller degrades on None
        _set_failure_reason(str(exc) or type(exc).__name__)
        return None


def judge_redo(
    api_key: str,
    model: str,
    audio: bytes,
    target_text: str,
    original_text: str,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    l1_lang: str = "ko",
    focus_hint: str = "",
) -> SpeakingJudgment | None:
    """Did the corrected sentence land — clearly, and without the old error?"""
    if not (target_text or "").strip():
        return None
    return _judge_with_prompt(
        api_key, model, audio, sample_rate,
        build_redo_prompt(l1_lang, original_text, target_text, focus_hint),
    )


def judge_transfer(
    api_key: str,
    model: str,
    audio: bytes,
    scenario: str,
    target_text: str,
    original_text: str,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    l1_lang: str = "ko",
) -> SpeakingJudgment | None:
    """Can the learner *retrieve* the corrected form in a situation they have not seen?"""
    if not (target_text or "").strip() or not (scenario or "").strip():
        return None
    return _judge_with_prompt(
        api_key, model, audio, sample_rate,
        build_transfer_prompt(l1_lang, scenario, target_text, original_text),
    )


# ── internals ────────────────────────────────────────────────────────────────
def _distinct(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        text = _coerce_str(item).strip()
        if text:
            out.append(text)
    return out


def _coerce_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _opt_str(obj: Mapping[str, Any], key: str, default: str = "") -> str:
    if key not in obj or obj[key] is None:
        return default
    return _coerce_str(obj[key])


def _opt_int(obj: Mapping[str, Any], key: str, default: int) -> int:
    value = obj.get(key)
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return default
    return default


def _opt_float(obj: Mapping[str, Any], key: str, default: float) -> float:
    value = obj.get(key)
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


def _opt_bool(obj: Mapping[str, Any], key: str, default: bool = False) -> bool:
    value = obj.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.lower() == "true":
            return True
        if value.lower() == "false":
            return False
    return default
