"""The pronunciation lab's engine: blind listening first, diagnosis second — ledger LOG-04.

Port of Android ``analysis/PronunciationEngine.kt``, replacing the old desktop
``pronunciation_engine.py`` (a single reference-aware LLM prompt).

The shape of this file is its argument. A model that is shown the intended words
and then asked "did the learner say them clearly?" will agree that they did —
expected-text priming manufactures confidence. So the work is split in two:

1. **Blind pass.** A listener gets the audio and no script, and writes what it
   heard. That transcript, compared against what the learner meant to say
   (:mod:`app.analysis.intelligibility_assessment`), is the intelligibility
   evidence. It is the only pass that can say "you were not understood".
2. **Diagnostic pass.** Only then is a second call shown the intended text, and
   only to explain *why* a word the blind listener missed was hard to catch. A
   finding it produces is discarded unless the blind pass already flagged that
   word — see :func:`parse_batch_response`'s blind gate and
   :func:`corrections_from_azure_evidence`'s grounding test.

Neither pass grades accent. A finding must be about a word an ordinary listener
could not catch, never about a word that sounded non-native.

Two providers reach the same shape: Gemini's multimodal judge
(:func:`analyze_pronunciation_segments_detailed`) and Azure Speech's specialist
recognizer (:func:`analyze_pronunciation_segments_with_azure_detailed`). The
Azure path is the more trustworthy of the two — a real recognizer, not a model
asked to imagine being one — and its overall pronunciation scores are
deliberately discarded on the way in (see :mod:`app.api.azure_speech`).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Sequence

from app.analysis import intelligibility_assessment as intelligibility
from app.analysis import l1_interference_catalog
from app.analysis.kotlin_text import trim_indent
from app.api import azure_speech, gemini_service
from app.api.gemini_service import DEFAULT_GEMINI_ANALYSIS_MODEL

# ── caps and gates ───────────────────────────────────────────────────────────
#: Maximum raw audio bytes per request. A request-batch cap, not a session cap:
#: longer sessions are split into as many batches as needed.
MAX_AUDIO_BYTES = 6 * 1024 * 1024
MIN_AUDIO_BYTES = 3_200
MAX_CORRECTIONS = 5
MIN_CONFIDENCE = 0.75

#: Below this there is no realistic chance of a multimodal round-trip returning
#: in time, so the budget refuses to start one.
MIN_PRONUNCIATION_CALL_BUDGET_MS = 5_000

MAX_REPLAY_WINDOW_MS = 8_000
MAX_REPLAY_END_MS = 120_000

PATTERNS = {
    "r_l", "f_p", "th", "final_consonant", "consonant_cluster",
    "word_stress", "sentence_stress", "rhythm", "intonation", "linking_reduction",
    "inserted_vowel", "vowel", "other",
}

#: Kotlin builds this from a `setOf`, whose iteration order is insertion order;
#: the prompt and the response schema both render it, so the order is part of the
#: bytes sent to the provider and cannot come from a Python set.
PATTERNS_ORDERED = (
    "r_l", "f_p", "th", "final_consonant", "consonant_cluster",
    "word_stress", "sentence_stress", "rhythm", "intonation", "linking_reduction",
    "inserted_vowel", "vowel", "other",
)

EVERYDAY_DOMAINS = {"everyday", "survival"}

DEFAULT_L1_FOCUS = "segmental clarity, word stress, and rhythm"

_SEVERITY_RANK = {"major": 2, "moderate": 1}
_VALID_SEVERITIES = {"moderate", "major"}

_NON_WORD_CHARS = re.compile(r"[^a-z0-9']+")
_WHITESPACE = re.compile(r"\s+")

_MAX_TRANSCRIPT_CHARS = 900
_MAX_PROMPT_TRANSCRIPT_CHARS = 700
_MAX_UNCERTAIN_WORDS = 12


# ── value types ──────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class PronunciationCorrection:
    original: str
    corrected: str
    explanation: str
    turn_index: int | None = None
    category: str = "pronunciation"
    severity: str = "moderate"
    confidence: float = 1.0
    pattern: str = "other"
    start_ms: int | None = None
    end_ms: int | None = None

    def as_dict(self) -> dict:
        return {
            "turn_index": self.turn_index,
            "original": self.original,
            "corrected": self.corrected,
            "explanation": self.explanation,
            "category": self.category,
            "severity": self.severity,
            "confidence": self.confidence,
            "pattern": self.pattern,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
        }


@dataclass(frozen=True)
class BlindIntelligibilityObservation:
    turn_index: int
    expected_transcript: str
    heard_transcript: str
    uncertain_words: list[str]
    comprehensibility: int
    confidence: float
    critical_items_clear: bool
    word_match_rate: float
    critical_differences: list[dict]
    outcome: str

    @property
    def understood(self) -> bool:
        return self.outcome == intelligibility.COMFORTABLE


@dataclass(frozen=True)
class PronunciationAudioSource:
    """Lazy source for one learner turn.

    Audio stays on disk until its batch is sent, so a long session does not
    become an equally long in-memory PCM buffer.
    """

    turn_index: int
    transcript_text: str
    byte_size: int
    load_audio: Callable[[], bytes]
    mime_type: str = "audio/wav"


@dataclass(frozen=True)
class PronunciationAnalysisResult:
    corrections: list[PronunciationCorrection] = field(default_factory=list)
    blind_observations: list[BlindIntelligibilityObservation] = field(default_factory=list)
    blind_model_used: str = ""
    diagnostic_model_used: str = ""

    def acoustic_metrics(self) -> dict:
        """The feedback screen's acoustic block, or ``{}`` when nothing was measured.

        The overall outcome is the *worst* per-turn outcome, not an average: one
        turn where a dose was misheard is the finding, and averaging it against
        four clear turns would bury it.
        """
        if not self.blind_observations:
            return {}
        understood = sum(1 for o in self.blind_observations if o.understood)
        outcomes = {o.outcome for o in self.blind_observations}
        if intelligibility.CRITICAL_MISMATCH in outcomes:
            overall = intelligibility.CRITICAL_MISMATCH
        elif intelligibility.COULD_NOT_ASSESS in outcomes:
            overall = intelligibility.COULD_NOT_ASSESS
        elif intelligibility.EFFORTFUL in outcomes:
            overall = intelligibility.EFFORTFUL
        else:
            overall = intelligibility.COMFORTABLE
        grade = {
            intelligibility.COMFORTABLE: "Comfortably understood by the blind AI listener",
            intelligibility.EFFORTFUL: "Understood with some listener effort",
            intelligibility.CRITICAL_MISMATCH: "A meaning-critical word sounded different",
            intelligibility.COULD_NOT_ASSESS: "Some audio could not be assessed reliably",
        }[overall]
        return {
            "acoustic_measured": True,
            "acoustic_outcome": overall,
            "acoustic_grade": grade,
            "blind_understood_turns": understood,
            "blind_total_turns": len(self.blind_observations),
            "blind_attention_turns": len(self.blind_observations) - understood,
            "blind_observations": [
                {
                    "turn_index": observation.turn_index,
                    "intended": observation.expected_transcript,
                    "heard": observation.heard_transcript,
                    "outcome": observation.outcome,
                    "uncertain_words": observation.uncertain_words,
                    "critical_differences": [
                        {
                            "type": difference.get("type"),
                            "expected": difference.get("expected"),
                            "heard": difference.get("heard") or "",
                        }
                        for difference in observation.critical_differences
                    ],
                }
                for observation in sorted(self.blind_observations, key=lambda o: o.turn_index)
            ],
            "blind_model_used": self.blind_model_used,
            "diagnostic_model_used": self.diagnostic_model_used,
            "acoustic_principle": (
                "The first AI listener wrote what it heard without seeing the script. "
                "Only then did the app compare intended meaning and diagnose likely blockers."
            ),
        }


class PronunciationTimeBudget:
    """Wall-clock guard for the audio judges.

    Pronunciation is a supplementary signal on a screen the learner is already
    waiting on, so it runs under a fixed budget. Wrapping the whole analysis in
    one timeout was the wrong shape: a long session is split into batches, and
    cancelling mid-run threw away every batch that had already completed — the
    learner waited the full budget and got nothing. This lets the engines check
    *between* provider calls, stop cleanly, and return the evidence they have.
    A ``None`` budget means no limit (tests, focused speaking checks).
    """

    def __init__(self, budget_ms: int | None, clock: Callable[[], float] = time.monotonic) -> None:
        self._budget_ms = budget_ms
        self._clock = clock
        self._started_at = clock()

    def remaining_ms(self) -> float:
        if self._budget_ms is None:
            return float("inf")
        elapsed_ms = (self._clock() - self._started_at) * 1000.0
        return self._budget_ms - elapsed_ms

    def spent(self, minimum_ms: int = MIN_PRONUNCIATION_CALL_BUDGET_MS) -> bool:
        """True when too little time is left to be worth another round-trip."""
        return self.remaining_ms() < minimum_ms


# ── text helpers ─────────────────────────────────────────────────────────────
def l1_name(l1_lang: str) -> str:
    item = l1_interference_catalog.profile(l1_lang)
    return item.name if item else "unknown"


def normalize_words(value: str) -> str:
    lowered = (value or "").lower()
    spaced = _NON_WORD_CHARS.sub(" ", lowered).strip()
    return _WHITESPACE.sub(" ", spaced)


def transcript_contains_target(transcript: str, target: str) -> bool:
    """Whole-token containment: "art" must not match inside "heart"."""
    haystack = normalize_words(transcript)
    needle = normalize_words(target)
    return bool(needle) and f" {needle} " in f" {haystack} "


def loosely_matches(left: str, right: str) -> bool:
    a = normalize_words(left)
    b = normalize_words(right)
    return bool(a) and bool(b) and (a == b or b in a or a in b)


def build_indexed_user_transcript(transcript: Sequence[Mapping[str, Any]]) -> str:
    return "\n".join(
        f"[turn {index}] {'' if turn.get('text') is None else str(turn.get('text'))}"
        for index, turn in enumerate(transcript)
        if turn.get("role") == "user"
    )


def parse_turn_index(item: Mapping[str, Any], transcript: Sequence[Mapping[str, Any]]) -> int | None:
    """The item's turn index, but only when it names a real *learner* turn."""
    if "turn_index" not in item or item.get("turn_index") is None:
        return None
    index = _opt_int(item, "turn_index", -1)
    if not 0 <= index < len(transcript):
        return None
    return index if transcript[index].get("role") == "user" else None


def azure_comprehensibility(confidence: float, uncertain_count: int) -> int:
    """Azure's confidence, mapped onto the 1–5 scale the blind prompt asks a model for."""
    if confidence >= 0.88 and uncertain_count == 0:
        return 5
    if confidence >= 0.72 and uncertain_count <= 1:
        return 4
    if confidence >= 0.55:
        return 3
    if confidence > 0.0:
        return 2
    return 1


def batch_sources(
    sources: Sequence[PronunciationAudioSource],
    max_bytes: int = MAX_AUDIO_BYTES,
) -> list[list[PronunciationAudioSource]]:
    """Greedy ordered batches: every turn is preserved, each request is bounded.

    A single source larger than ``max_bytes`` still gets its own batch rather
    than being dropped — the cap bounds a request, it does not filter turns.
    """
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")
    batches: list[list[PronunciationAudioSource]] = []
    current: list[PronunciationAudioSource] = []
    current_bytes = 0
    for source in sorted(sources, key=lambda s: s.turn_index):
        if source.byte_size < MIN_AUDIO_BYTES or not source.transcript_text.strip():
            continue
        if current and current_bytes + source.byte_size > max_bytes:
            batches.append(current)
            current = []
            current_bytes = 0
        current.append(source)
        current_bytes += source.byte_size
    if current:
        batches.append(current)
    return batches


# ── response schemas ─────────────────────────────────────────────────────────
def blind_response_schema() -> dict:
    return {
        "type": "ARRAY",
        "maxItems": 12,
        "items": {
            "type": "OBJECT",
            "properties": {
                "turn_index": {"type": "INTEGER"},
                "heard_transcript": {"type": "STRING"},
                "uncertain_words": {"type": "ARRAY", "items": {"type": "STRING"}},
                "comprehensibility": {"type": "INTEGER", "minimum": 1, "maximum": 5},
                "critical_items_clear": {"type": "BOOLEAN"},
                "confidence": {"type": "NUMBER", "minimum": 0, "maximum": 1},
            },
            "required": [
                "turn_index", "heard_transcript", "uncertain_words",
                "comprehensibility", "critical_items_clear", "confidence",
            ],
        },
    }


def response_schema() -> dict:
    return {
        "type": "ARRAY",
        "maxItems": 3,
        "items": {
            "type": "OBJECT",
            "properties": {
                "turn_index": {"type": "INTEGER"},
                "target": {"type": "STRING"},
                "heard_as": {"type": "STRING"},
                "issue": {"type": "STRING"},
                "coaching_tip": {"type": "STRING"},
                "severity": {"type": "STRING", "enum": ["moderate", "major"]},
                "confidence": {"type": "NUMBER", "minimum": 0, "maximum": 1},
                "pattern": {"type": "STRING", "enum": list(PATTERNS_ORDERED)},
                "start_ms": {"type": "INTEGER", "minimum": 0},
                "end_ms": {"type": "INTEGER", "minimum": 0},
            },
            "required": [
                "turn_index", "target", "heard_as", "issue", "coaching_tip",
                "severity", "confidence", "pattern", "start_ms", "end_ms",
            ],
        },
    }


# ── prompts ──────────────────────────────────────────────────────────────────
def coaching_language_note(explanation_language: str) -> str:
    """One line asking for coaching prose — not the target word — in the learner's L1."""
    if not explanation_language.strip():
        return ""
    return (
        "\n- Write the issue and coaching_tip text in the learner's native language "
        f"({explanation_language}). Keep target, heard_as, and pattern in English."
    )


def build_blind_prompt(sources: Sequence[PronunciationAudioSource], domain: str) -> str:
    setting = (
        "everyday conversation"
        if (domain or "").lower() in EVERYDAY_DOMAINS
        else "medical or professional conversation"
    )
    labels = ", ".join(f"[turn {source.turn_index}]" for source in sources)
    return trim_indent(f"""
            Act as a careful first-time listener in {setting}. You do NOT have a reference
            transcript and must not guess from a presumed script. The attached audio clips are
            labelled {labels}.

            For every clip:
            - Write exactly what you believe you heard in heard_transcript.
            - Put uncertain or guessed words in uncertain_words.
            - Rate comprehensibility from 1 (very hard) to 5 (effortless).
            - critical_items_clear is false if any medication, dose, number, negation,
              laterality, time, name, or other meaning-critical item is hard to hear. You do not
              know the intended wording, so judge clarity only; do not claim meaning was preserved.
            - confidence describes your confidence in this blind listening judgment.
            - Do not comment on accent and do not repair grammar.

            Return only the requested JSON array, one item per labelled turn.
        """)


def build_batch_prompt(
    sources: Sequence[PronunciationAudioSource],
    l1_lang: str,
    domain: str,
    blind_observations: Sequence[BlindIntelligibilityObservation] = (),
    explanation_language: str = "",
) -> str:
    everyday = (domain or "").lower() in EVERYDAY_DOMAINS
    setting = "practical everyday English" if everyday else "medical or professional English"
    l1 = l1_name(l1_lang)
    l1_profile = l1_interference_catalog.profile(l1_lang)
    focus = l1_profile.pronunciation_focus if l1_profile else DEFAULT_L1_FOCUS
    blind_by_turn = {o.turn_index: o for o in blind_observations}
    indexed = "\n".join(
        f"[turn {source.turn_index}] expected: "
        f"{source.transcript_text[:_MAX_PROMPT_TRANSCRIPT_CHARS]}\n"
        f"  blind listener heard: "
        f"{(blind_by_turn[source.turn_index].heard_transcript if source.turn_index in blind_by_turn else '')[:_MAX_PROMPT_TRANSCRIPT_CHARS]}\n"
        f"  blind uncertainty: "
        f"{', '.join(blind_by_turn[source.turn_index].uncertain_words) if source.turn_index in blind_by_turn else ''}"
        for source in sources
    )
    patterns = "|".join(PATTERNS_ORDERED)
    return trim_indent(f"""
            You are a conservative pronunciation and intelligibility coach for {setting}.
            The learner's first language is {l1}. Treat L1 patterns only as hypotheses, never as
            evidence by themselves. A separate first-pass listener transcribed each audio clip
            without seeing the expected words. Use that blind evidence before diagnosing cause.

            <transcript>
            {indexed}
            </transcript>

            Listen to every labelled clip and report only acoustically clear issues
            that could impede comfortable understanding. Pay special attention to {focus}, while
            allowing any harmless non-native accent. Do not infer an error from spelling or L1.

            Rules:
            - The target must be an exact word or short phrase present in that turn's transcript.
            - Set turn_index only to one of the supplied labels.
            - confidence is your confidence that the issue is audible, not confidence in the text.
            - Omit confidence below {MIN_CONFIDENCE} and omit minor/accent-only differences.
            - The target must be missing, changed, or explicitly uncertain in the blind transcript,
              OR the blind comprehensibility score must be 3 or lower. Otherwise omit it.
            - heard_as is a short plain-English approximation of what made it confusing.
            - coaching_tip must be actionable: a target-specific mouth cue, stress cue, or rhythm cue.
            - pattern must be one of: {patterns}.
            - start_ms and end_ms bound the shortest useful replay window for the target in this
              clip. Include a little surrounding context; keep the window under 8 seconds.
            - Return at most 3 findings from this batch. Return [] when evidence is insufficient.{coaching_language_note(explanation_language)}

            Return ONLY a JSON array:
            [{{
              "turn_index": 12,
              "target": "metoprolol",
              "heard_as": "met-pro-lol, with the middle syllable swallowed",
              "issue": "The unstressed middle syllable was not audible.",
              "coaching_tip": "Say meh-TOE-pro-lol; keep four syllables and stress TOE.",
              "severity": "moderate|major",
              "confidence": 0.0,
              "pattern": "word_stress",
              "start_ms": 1200,
              "end_ms": 2800
            }}]
        """)


def build_azure_text_coaching_prompt(
    findings: Sequence[PronunciationCorrection],
    observations: Sequence[BlindIntelligibilityObservation],
    l1_lang: str,
    explanation_language: str = "",
) -> str:
    """Text-only rewrite pass: better tips for findings Azure already produced.

    It receives no audio on purpose. Its job is wording, not evidence, and a
    model that cannot hear the clip cannot invent a new finding for it.

    The evidence lines are compact JSON, matching ``org.json``'s
    ``JSONObject.toString()``. Their **key order** differs from Android's, which
    emits ``HashMap`` iteration order — not a property either language controls,
    and not one a model reads meaning from. The golden vectors normalize both
    sides' key order rather than pretend one of them is canonical.
    """
    blind_by_turn = {o.turn_index: o for o in observations}
    evidence = "\n".join(
        json.dumps({
            "turn_index": finding.turn_index,
            "target": finding.corrected,
            "blind_listener_heard": (
                blind_by_turn[finding.turn_index].heard_transcript
                if finding.turn_index in blind_by_turn else ""
            ),
            "blind_outcome": (
                blind_by_turn[finding.turn_index].outcome
                if finding.turn_index in blind_by_turn else ""
            ),
            "specialist_evidence": finding.explanation,
            "start_ms": finding.start_ms if finding.start_ms is not None else 0,
            "end_ms": finding.end_ms if finding.end_ms is not None else 0,
        }, separators=(",", ":"))
        for finding in findings
    )
    return trim_indent(f"""
            You are an intelligibility coach. Audio has already been measured by blind speech
            recognition and a specialist pronunciation engine. You receive TEXT EVIDENCE ONLY.
            Do not decide pass/fail, add targets, or coach toward a native accent.

            Learner L1: {l1_name(l1_lang)}
            Evidence, one JSON object per line:
            {evidence}

            For each supplied target, give one concrete, brief action that can make that word
            easier for an ordinary listener to catch. Preserve turn_index, target, start_ms and
            end_ms exactly. Never mention a numeric pronunciation score. Use confidence 0.80.{coaching_language_note(explanation_language)}
            Return ONLY a JSON array with:
            turn_index, target, heard_as, issue, coaching_tip, severity (moderate|major),
            confidence, pattern, start_ms, end_ms.
        """)


# ── response parsing ─────────────────────────────────────────────────────────
def _strip_code_fence(raw: str) -> str:
    """Kotlin's fence stripper, including its quirks.

    ``split("```")[1]`` keeps the *first* fenced block, and the ``json`` tag is
    removed by a fixed 4-character slice rather than a prefix match.
    """
    text = (raw or "").strip()
    if text.startswith("```"):
        parts = text.split("```")
        text = parts[1] if len(parts) > 1 else text
        if text.startswith("json"):
            text = text[4:]
    return text.strip()


def _json_array(raw: str) -> list | None:
    try:
        parsed = json.loads(_strip_code_fence(raw))
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, list) else None


def parse_blind_response(
    raw: str,
    sources: Sequence[PronunciationAudioSource],
) -> list[BlindIntelligibilityObservation]:
    """Turn the blind listener's JSON into per-turn intelligibility evidence.

    An item is dropped unless it names a supplied turn and carries a confidence
    in 0–1 and a comprehensibility in 1–5. A blank ``heard_transcript`` survives
    only at comprehensibility 1, where "I heard nothing" is itself the finding.
    """
    items = _json_array(raw)
    if items is None:
        return []
    source_by_turn = {source.turn_index: source for source in sources}
    observations: list[BlindIntelligibilityObservation] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        turn_index = _opt_int(item, "turn_index", -1)
        source = source_by_turn.get(turn_index)
        if source is None:
            continue
        raw_heard = _opt_str(item, "heard_transcript").strip()
        confidence = _opt_float(item, "confidence", 0.0)
        comprehensibility = _opt_int(item, "comprehensibility", 0)
        if not (0.0 <= confidence <= 1.0) or not (1 <= comprehensibility <= 5):
            continue
        if not raw_heard:
            if comprehensibility != 1:
                continue
            heard = "[No reliable words heard]"
        else:
            heard = raw_heard
        uncertain = _string_list(item.get("uncertain_words"))[:_MAX_UNCERTAIN_WORDS]
        if "critical_items_clear" in item:
            critical_items_clear = _opt_bool(item, "critical_items_clear")
        else:
            # Backward-compatible read for responses from an in-flight older prompt.
            critical_items_clear = _opt_bool(item, "critical_meaning_preserved")
        assessment = intelligibility.assess(
            expected=source.transcript_text,
            heard=heard,
            uncertain_words=uncertain,
            comprehensibility=comprehensibility,
            confidence=confidence,
            critical_items_clear=critical_items_clear,
        )
        observations.append(BlindIntelligibilityObservation(
            turn_index=turn_index,
            expected_transcript=source.transcript_text[:_MAX_TRANSCRIPT_CHARS],
            heard_transcript=heard[:_MAX_TRANSCRIPT_CHARS],
            uncertain_words=uncertain,
            comprehensibility=comprehensibility,
            confidence=confidence,
            critical_items_clear=critical_items_clear,
            word_match_rate=assessment["word_match_rate"],
            critical_differences=assessment["critical_differences"],
            outcome=assessment["outcome"],
        ))
    return observations


def parse_batch_response(
    raw: str,
    sources: Sequence[PronunciationAudioSource],
    blind_observations: Sequence[BlindIntelligibilityObservation] = (),
) -> list[PronunciationCorrection]:
    """Turn the diagnostic pass's JSON into corrections, dropping the ungrounded ones.

    Four gates, in Kotlin's order: the target must actually appear in that turn's
    transcript; severity, confidence and pattern must be in range; the prose must
    be non-empty; and — the one that matters — a finding is dropped when the
    blind listener heard that word clearly, did not flag it, and was comfortable.
    Without that last gate the diagnostic model's reference-primed opinion would
    stand on its own.
    """
    items = _json_array(raw)
    if items is None:
        return []
    source_by_turn = {source.turn_index: source for source in sources}
    blind_by_turn = {o.turn_index: o for o in blind_observations}
    corrections: list[PronunciationCorrection] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        turn_index = _opt_int(item, "turn_index", -1)
        source = source_by_turn.get(turn_index)
        if source is None:
            continue
        target = (_opt_str(item, "target") or _opt_str(item, "word")).strip()
        heard_as = _opt_str(item, "heard_as").strip()
        issue = _opt_str(item, "issue").strip()
        tip = (_opt_str(item, "coaching_tip") or _opt_str(item, "correction")).strip()
        severity = _opt_str(item, "severity").strip().lower()
        confidence = _opt_float(item, "confidence", 0.0)
        pattern = (_opt_str(item, "pattern", "other") or "other").strip().lower()
        start_ms = _opt_int(item, "start_ms", -1)
        end_ms = _opt_int(item, "end_ms", -1)
        normalized_target = normalize_words(target)

        if not transcript_contains_target(source.transcript_text, target):
            continue
        if severity not in _VALID_SEVERITIES or confidence < MIN_CONFIDENCE:
            continue
        if pattern not in PATTERNS:
            continue
        if not issue or not tip:
            continue

        replay_window = _replay_window(start_ms, end_ms)
        blind = blind_by_turn.get(turn_index)
        if blind is not None:
            target_heard_clearly = transcript_contains_target(blind.heard_transcript, target)
            target_marked_uncertain = any(
                normalize_words(word).find(normalized_target) >= 0
                or normalized_target.find(normalize_words(word)) >= 0
                for word in blind.uncertain_words
            )
            if (
                target_heard_clearly
                and not target_marked_uncertain
                and blind.comprehensibility > 3
                and blind.outcome == intelligibility.COMFORTABLE
            ):
                continue

        if heard_as and normalize_words(heard_as) != normalized_target:
            original = f"{target} (sounded like: {heard_as})"
        else:
            original = f"Unclear pronunciation of: {target}"
        confidence_percent = int(min(max(confidence, 0.0), 1.0) * 100)
        corrections.append(PronunciationCorrection(
            turn_index=turn_index,
            original=original,
            # The practice target stays normal orthography so TTS and SRS ask the
            # learner to say the word, not to read an explanatory phonetic sentence.
            corrected=target,
            explanation=(
                f"[Pronunciation - {severity} - {confidence_percent}% confidence] "
                f"{issue} Tip: {tip}"
            ),
            severity=severity,
            confidence=min(max(confidence, 0.0), 1.0),
            pattern=pattern,
            start_ms=replay_window[0] if replay_window else None,
            end_ms=replay_window[1] if replay_window else None,
        ))
    return corrections


def corrections_from_azure_evidence(
    source: PronunciationAudioSource,
    blind: BlindIntelligibilityObservation,
    evidence: azure_speech.AzurePronunciationEvidence,
) -> list[PronunciationCorrection]:
    """Specialist word scores, but only where the blind listener also struggled.

    A native-reference score is never enough on its own to create a finding — it
    measures similarity to a native speaker, which this app does not grade. Every
    returned item must additionally be a word the blind listener missed, changed,
    or explicitly marked uncertain.
    """
    if blind.outcome == intelligibility.COMFORTABLE:
        return []
    critical_targets = [
        difference.get("expected")
        for difference in blind.critical_differences
        if difference.get("expected") != "(none)"
    ]
    expected_tokens = [
        token for token in normalize_words(source.transcript_text).split(" ") if len(token) >= 3
    ]
    heard_tokens = set(normalize_words(blind.heard_transcript).split(" "))

    results: list[PronunciationCorrection] = []
    for word in evidence.words:
        target = word.word.strip()
        if not transcript_contains_target(source.transcript_text, target):
            continue
        specialist_found_issue = (
            word.error_type.lower() != "none"
            or (word.accuracy is not None and word.accuracy < 65.0)
        )
        if not specialist_found_issue:
            continue
        normalized_target = normalize_words(target)
        grounded_by_blind = (
            any(loosely_matches(w, target) for w in blind.uncertain_words)
            or any(loosely_matches(t or "", target) for t in critical_targets)
            or (
                normalized_target in expected_tokens
                and normalized_target not in heard_tokens
                and len(normalized_target) >= 4
            )
        )
        if not grounded_by_blind:
            continue

        scored = [p for p in word.phonemes if p.accuracy is not None]
        weakest_phoneme = None
        if scored:
            # minByOrNull keeps the first minimum on a tie.
            candidate = min(scored, key=lambda p: p.accuracy if p.accuracy is not None else 100.0)
            if candidate.phoneme.strip():
                weakest_phoneme = candidate.phoneme
        error_type = word.error_type.lower()
        error_description = {
            "omission": "The blind listener missed this word.",
            "insertion": "An extra sound or word may have obscured the message.",
            "mispronunciation": "The blind listener did not reliably identify this word.",
        }.get(error_type, "This word was not reliably caught by the blind listener.")
        if weakest_phoneme is not None:
            tip = (
                f"Keep the /{weakest_phoneme}/ portion distinct, "
                f"then say the whole word once at normal speed."
            )
        else:
            tip = "Say the word once in a short phrase, keeping every syllable audible."
        replay_window = None
        if (
            word.start_ms is not None and word.end_ms is not None
            and word.end_ms > word.start_ms
            and word.end_ms - word.start_ms <= MAX_REPLAY_WINDOW_MS
        ):
            replay_window = (word.start_ms, word.end_ms)
        results.append(PronunciationCorrection(
            turn_index=source.turn_index,
            original=f"Blind listener did not reliably catch: {target}",
            corrected=target,
            explanation=f"{error_description} Tip: {tip}",
            severity=(
                "major"
                if blind.outcome == intelligibility.CRITICAL_MISMATCH
                or word.error_type.lower() == "omission"
                else "moderate"
            ),
            confidence=0.80,
            pattern="other",
            start_ms=replay_window[0] if replay_window else None,
            end_ms=replay_window[1] if replay_window else None,
        ))
    return _distinct_by(results, lambda c: normalize_words(c.corrected))[:3]


def rank_corrections(
    findings: Sequence[PronunciationCorrection],
) -> list[PronunciationCorrection]:
    """One finding per target, worst first, capped at :data:`MAX_CORRECTIONS`.

    Within a target the survivor is the most severe, then the most confident.
    On a *full* tie the **first** occurrence wins: Kotlin's ``maxWithOrNull``
    replaces its running maximum only on a strict improvement
    (``if (comparator.compare(max, e) < 0)``), so an equal later duplicate does
    not displace it. Both the grouping order and the final sort are stable in
    each language, which is what makes that observable at all.
    """
    grouped: dict[str, list[PronunciationCorrection]] = {}
    for finding in findings:
        grouped.setdefault(normalize_words(finding.corrected), []).append(finding)

    def rank(correction: PronunciationCorrection) -> tuple[int, float]:
        return _SEVERITY_RANK.get(correction.severity, 0), correction.confidence

    best: list[PronunciationCorrection] = []
    for values in grouped.values():
        winner = values[0]
        for candidate in values[1:]:
            if rank(candidate) > rank(winner):  # strict: mirrors maxWithOrNull
                winner = candidate
        best.append(winner)
    best.sort(
        key=lambda c: (_SEVERITY_RANK.get(c.severity, 0), c.confidence),
        reverse=True,
    )
    return best[:MAX_CORRECTIONS]


# ── engines ──────────────────────────────────────────────────────────────────
def analyze_pronunciation_segments_detailed(
    api_key: str,
    sources: Sequence[PronunciationAudioSource],
    l1_lang: str = "ko",
    domain: str = "clinical",
    model: str = DEFAULT_GEMINI_ANALYSIS_MODEL,
    explanation_language: str = "",
    budget_ms: int | None = None,
    _budget: PronunciationTimeBudget | None = None,
) -> PronunciationAnalysisResult:
    """Gemini path: one blind call and one diagnostic call per batch.

    Batches already folded into the result survive a spent budget; only the
    unstarted ones are given up. The diagnostic call is skipped entirely when the
    blind pass produced nothing for that batch — a reference-aware judge running
    without blind evidence is the expected-text priming this design exists to
    avoid.
    """
    if not (api_key or "").strip():
        return PronunciationAnalysisResult()
    budget = _budget if _budget is not None else PronunciationTimeBudget(budget_ms)
    findings: list[PronunciationCorrection] = []
    observations: list[BlindIntelligibilityObservation] = []
    blind_model_used = ""
    diagnostic_model_used = ""

    for batch in batch_sources(sources):
        # Each batch costs two multimodal round-trips. Stop before starting one
        # we cannot finish, and keep everything already collected.
        if budget.spent():
            break
        loaded = _load_batch(batch)
        if not loaded:
            continue
        loaded_sources = [source for source, _ in loaded]
        parts = [part for _, part in loaded]

        try:
            blind_call = gemini_service.with_gemini_audio_fallback_tracked(
                model,
                lambda m: gemini_service.generate_content_with_audio_parts(
                    api_key=api_key,
                    model=m,
                    audio_parts=parts,
                    prompt=build_blind_prompt(loaded_sources, domain),
                    response_schema=blind_response_schema(),
                    read_timeout_s=_timeout_seconds(budget),
                ),
            )
        except Exception:
            continue
        blind_model_used = blind_call.model_used
        batch_observations = parse_blind_response(blind_call.value, loaded_sources)
        if not batch_observations:
            continue
        observations.extend(batch_observations)
        # The blind listener already produced usable evidence for this batch. If
        # the budget ran out on it, keep that and skip the diagnostic pass rather
        # than discarding the round-trip we just paid for.
        if budget.spent():
            break

        try:
            diagnostic_call = gemini_service.with_gemini_audio_fallback_tracked(
                blind_call.model_used,
                lambda m: gemini_service.generate_content_with_audio_parts(
                    api_key=api_key,
                    model=m,
                    audio_parts=parts,
                    prompt=build_batch_prompt(
                        loaded_sources, l1_lang, domain,
                        batch_observations, explanation_language,
                    ),
                    response_schema=response_schema(),
                    read_timeout_s=_timeout_seconds(budget),
                ),
            )
        except Exception:
            continue
        diagnostic_model_used = diagnostic_call.model_used
        findings.extend(parse_batch_response(
            diagnostic_call.value, loaded_sources, batch_observations
        ))

    return PronunciationAnalysisResult(
        corrections=rank_corrections(findings),
        blind_observations=_distinct_by(observations, lambda o: o.turn_index),
        blind_model_used=blind_model_used,
        diagnostic_model_used=diagnostic_model_used,
    )


def analyze_pronunciation_segments(
    api_key: str,
    sources: Sequence[PronunciationAudioSource],
    l1_lang: str = "ko",
    domain: str = "clinical",
    model: str = DEFAULT_GEMINI_ANALYSIS_MODEL,
) -> list[PronunciationCorrection]:
    return analyze_pronunciation_segments_detailed(
        api_key=api_key, sources=sources, l1_lang=l1_lang, domain=domain, model=model
    ).corrections


def analyze_pronunciation_segments_with_azure_detailed(
    azure_key: str,
    azure_region: str,
    sources: Sequence[PronunciationAudioSource],
    l1_lang: str = "ko",
    domain: str = "clinical",
    gemini_api_key: str = "",
    gemini_model: str = DEFAULT_GEMINI_ANALYSIS_MODEL,
    explanation_language: str = "",
    budget_ms: int | None = None,
    _budget: PronunciationTimeBudget | None = None,
) -> PronunciationAnalysisResult:
    """Azure path: a real recognizer transcribes blind, then scores only the hard turns.

    The pronunciation-assessment call — the expensive, reference-aware one — runs
    only for turns the blind transcription already found effortful or mismatched.
    A comfortable turn is never re-examined for a score, which is what keeps a
    native-similarity number from becoming a finding on its own.
    """
    if not (azure_key or "").strip() or not (azure_region or "").strip():
        return PronunciationAnalysisResult()
    budget = _budget if _budget is not None else PronunciationTimeBudget(budget_ms)
    observations: list[BlindIntelligibilityObservation] = []
    findings: list[PronunciationCorrection] = []

    for source in sorted(sources, key=lambda s: s.turn_index):
        # Turns already measured stay measured; only the unstarted ones are given up.
        if budget.spent():
            break
        if source.byte_size < MIN_AUDIO_BYTES or not source.transcript_text.strip():
            continue
        audio = _load_audio(source)
        if audio is None:
            continue
        blind_result = azure_speech.transcribe_blind(
            subscription_key=azure_key,
            region=azure_region,
            audio=audio,
            mime_type=source.mime_type,
        )
        comprehensibility = azure_comprehensibility(
            blind_result.confidence, len(blind_result.uncertain_words)
        )
        critical_items_clear = (
            blind_result.confidence >= 0.72 and len(blind_result.uncertain_words) <= 1
        )
        assessment = intelligibility.assess(
            expected=source.transcript_text,
            heard=blind_result.text,
            uncertain_words=blind_result.uncertain_words,
            comprehensibility=comprehensibility,
            confidence=blind_result.confidence,
            critical_items_clear=critical_items_clear,
        )
        observation = BlindIntelligibilityObservation(
            turn_index=source.turn_index,
            expected_transcript=source.transcript_text[:_MAX_TRANSCRIPT_CHARS],
            heard_transcript=blind_result.text[:_MAX_TRANSCRIPT_CHARS],
            uncertain_words=blind_result.uncertain_words,
            comprehensibility=comprehensibility,
            confidence=blind_result.confidence,
            critical_items_clear=critical_items_clear,
            word_match_rate=assessment["word_match_rate"],
            critical_differences=assessment["critical_differences"],
            outcome=assessment["outcome"],
        )
        observations.append(observation)
        if observation.outcome not in (
            intelligibility.COMFORTABLE, intelligibility.COULD_NOT_ASSESS
        ):
            try:
                specialist_evidence = azure_speech.assess_pronunciation(
                    subscription_key=azure_key,
                    region=azure_region,
                    audio=audio,
                    reference_text=source.transcript_text,
                    mime_type=source.mime_type,
                )
            except Exception:
                specialist_evidence = None
            if specialist_evidence is not None:
                findings.extend(
                    corrections_from_azure_evidence(source, observation, specialist_evidence)
                )

    diagnostic_model = "" if not findings else "azure-pronunciation-assessment"
    final_findings = findings
    # The coaching pass only rewrites tips onto findings Azure already produced,
    # so skipping it when the budget is gone costs polish, not evidence.
    if findings and (gemini_api_key or "").strip() and not budget.spent():
        refined: list[PronunciationCorrection] = []
        try:
            call = gemini_service.with_gemini_text_fallback_tracked(
                gemini_model,
                lambda m: gemini_service.generate_content(
                    api_key=gemini_api_key,
                    model=m,
                    prompt=build_azure_text_coaching_prompt(
                        findings, observations, l1_lang, explanation_language
                    ),
                ),
            )
            diagnostic_model += f"+gemini-text:{call.model_used}"
            source_by_turn = {source.turn_index: source for source in sources}
            allowed = {
                f"{finding.turn_index}:{normalize_words(finding.corrected)}": finding
                for finding in findings
            }
            for coached in parse_batch_response(call.value, sources, observations):
                original = allowed.get(
                    f"{coached.turn_index}:{normalize_words(coached.corrected)}"
                )
                if original is None:
                    continue
                # Only the prose is taken from the rewrite; the evidence — which
                # turn, which replay window — stays Azure's.
                rewritten = replace(
                    coached,
                    original=original.original,
                    start_ms=original.start_ms,
                    end_ms=original.end_ms,
                )
                if rewritten.turn_index in source_by_turn:
                    refined.append(rewritten)
        except Exception:
            refined = []
        if refined:
            final_findings = refined

    return PronunciationAnalysisResult(
        corrections=rank_corrections(final_findings),
        blind_observations=_distinct_by(observations, lambda o: o.turn_index),
        blind_model_used="azure-speech-stt",
        diagnostic_model_used=diagnostic_model,
    )


def analyze_pronunciation(
    api_key: str,
    audio: bytes,
    transcript: Sequence[Mapping[str, Any]],
    l1_lang: str = "ko",
    sample_rate: int = 16000,
    domain: str = "clinical",
    model: str = DEFAULT_GEMINI_ANALYSIS_MODEL,
) -> list[PronunciationCorrection]:
    """Single-buffer entry point, kept for focused speaking checks and tests."""
    if len(audio) < MIN_AUDIO_BYTES or not (api_key or "").strip():
        return []
    user_turns = [(i, t) for i, t in enumerate(transcript) if t.get("role") == "user"]
    if not user_turns:
        return []
    bounded = audio[:MAX_AUDIO_BYTES] if len(audio) > MAX_AUDIO_BYTES else audio
    combined_text = " ".join(
        "" if turn.get("text") is None else str(turn.get("text")) for _, turn in user_turns
    )
    first_index = user_turns[0][0]
    return analyze_pronunciation_segments(
        api_key=api_key,
        sources=[PronunciationAudioSource(
            turn_index=first_index,
            transcript_text=combined_text,
            byte_size=len(bounded),
            mime_type=f"audio/pcm;rate={sample_rate}",
            load_audio=lambda: bounded,
        )],
        l1_lang=l1_lang,
        domain=domain,
        model=model,
    )


# ── internals ────────────────────────────────────────────────────────────────
def _load_audio(source: PronunciationAudioSource) -> bytes | None:
    try:
        audio = source.load_audio()
    except Exception:
        return None
    return audio if audio is not None and len(audio) >= MIN_AUDIO_BYTES else None


def _load_batch(
    batch: Sequence[PronunciationAudioSource],
) -> list[tuple[PronunciationAudioSource, gemini_service.InlineAudioPart]]:
    loaded = []
    for source in batch:
        audio = _load_audio(source)
        if audio is None:
            continue
        loaded.append((source, gemini_service.InlineAudioPart(
            audio=audio,
            mime_type=source.mime_type,
            label=f"Unscripted learner audio for [turn {source.turn_index}]",
        )))
    return loaded


def _timeout_seconds(budget: PronunciationTimeBudget) -> float | None:
    remaining = budget.remaining_ms()
    return None if remaining == float("inf") else remaining / 1000.0


def _replay_window(start_ms: int, end_ms: int) -> tuple[int, int] | None:
    """The shortest useful replay window, or None when the model's bounds are unusable."""
    if (
        start_ms >= 0
        and end_ms > start_ms
        and end_ms - start_ms <= MAX_REPLAY_WINDOW_MS
        and end_ms <= MAX_REPLAY_END_MS
    ):
        return start_ms, end_ms
    return None


def _distinct_by(values: Iterable, key: Callable[[Any], Any]) -> list:
    """Kotlin's ``distinctBy`` — first occurrence of each key wins."""
    seen = set()
    result = []
    for value in values:
        marker = key(value)
        if marker not in seen:
            seen.add(marker)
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
    """``org.json``'s ``optString`` coercion for a non-string element."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _opt_str(item: Mapping[str, Any], key: str, default: str = "") -> str:
    if key not in item or item[key] is None:
        return default
    return _coerce_str(item[key])


def _opt_int(item: Mapping[str, Any], key: str, default: int) -> int:
    value = item.get(key)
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


def _opt_float(item: Mapping[str, Any], key: str, default: float) -> float:
    value = item.get(key)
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


def _opt_bool(item: Mapping[str, Any], key: str, default: bool = False) -> bool:
    """``org.json``'s ``optBoolean`` — only a real boolean or "true"/"false" counts."""
    value = item.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.lower() == "true":
            return True
        if value.lower() == "false":
            return False
    return default
