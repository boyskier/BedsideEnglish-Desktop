"""Transcript-only intelligibility coaching.

This module deliberately avoids accent scoring. Coaching is domain-aware: an
everyday exchange must not demand clinical jargon translation, formal
signposting, or patient-understanding checks.
"""
from __future__ import annotations

import re
from typing import Any


_SIGNPOST_PATTERNS = [
    r"\bfirst\b",
    r"\bsecond\b",
    r"\bnext\b",
    r"\bto summarize\b",
    r"\bin summary\b",
    r"\blet me summarize\b",
    r"\bwhat I heard\b",
    r"\bdoes that make sense\b",
    r"\bthe plan is\b",
]

_REPAIR_PATTERNS = [
    r"\bcould you repeat\b",
    r"\bcan you repeat\b",
    r"\bcould you say that again\b",
    r"\blet me rephrase\b",
    r"\bin other words\b",
    r"\bto be clear\b",
    r"\bjust to confirm\b",
    r"\bif I understand correctly\b",
]

_CHECK_UNDERSTANDING_PATTERNS = [
    r"\bdoes that make sense\b",
    r"\bwhat questions do you have\b",
    r"\bcould you tell me in your own words\b",
    r"\bcan you explain back\b",
    r"\bjust to check your understanding\b",
]

_HIGH_RISK_JARGON = {
    "syncope",
    "myocardial",
    "infarction",
    "dyspnea",
    "oedema",
    "edema",
    "hypertension",
    "hypotension",
    "tachycardia",
    "bradycardia",
    "biopsy",
    "prognosis",
    "benign",
    "malignant",
    "contraindication",
    "comorbidity",
    "exacerbation",
    "analgesic",
    "antipyretic",
    "anticoagulant",
    "diuretic",
}


def _user_turns(transcript: list[dict]) -> list[str]:
    return [
        str(t.get("text") or "").strip()
        for t in transcript
        if t.get("role") == "user" and str(t.get("text") or "").strip()
    ]


def _count_patterns(text: str, patterns: list[str]) -> int:
    return sum(len(re.findall(pattern, text, flags=re.IGNORECASE)) for pattern in patterns)


def _word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", text))


def compute_intelligibility_metrics(
    transcript: list[dict],
    mode: str | None = None,
) -> dict[str, Any]:
    """Return practical intelligibility signals and coaching items.

    The score is a coaching heuristic, not an accent or pronunciation grade.
    """
    turns = _user_turns(transcript)
    if not turns:
        return {}

    combined = " ".join(turns)
    words = re.findall(r"\b[\w'-]+\b", combined.lower())
    word_count = len(words)
    if word_count == 0:
        return {}

    turn_lengths = [_word_count(t) for t in turns]
    long_turns = sum(1 for n in turn_lengths if n > 45)
    very_short_turns = sum(1 for n in turn_lengths if n <= 3)
    signposts = _count_patterns(combined, _SIGNPOST_PATTERNS)
    repairs = _count_patterns(combined, _REPAIR_PATTERNS)
    checks = _count_patterns(combined, _CHECK_UNDERSTANDING_PATTERNS)
    jargon_hits = [w for w in words if w in _HIGH_RISK_JARGON]
    jargon_density = round(len(jargon_hits) / word_count * 100, 1)
    normalized_mode = str(mode or "").lower()
    everyday = normalized_mode in {"survival", "everyday", "lounge"}
    explicitly_clinical = normalized_mode in {
        "clinical", "encounter", "exam", "interview", "teachback",
    }
    # Legacy callers do not yet pass a mode. Medical terminology is a safe
    # signal for the old clinical behavior; otherwise default to domain-neutral
    # coaching, which is appropriate for casual sessions too.
    clinical = explicitly_clinical or (not everyday and mode is None and bool(jargon_hits))

    score = 8.0
    if long_turns:
        score -= min(2.0, long_turns * 0.6)
    if clinical and very_short_turns >= max(2, len(turns) // 3):
        score -= 0.8
    if clinical and jargon_density > 4.0:
        score -= 1.2
    elif clinical and jargon_density > 2.0:
        score -= 0.6
    if clinical and signposts == 0 and word_count >= 80:
        score -= 0.8
    if clinical and checks == 0 and word_count >= 80:
        score -= 0.5
    if repairs > 0:
        score += min(0.7, repairs * 0.2)
    if signposts >= 2:
        score += 0.4
    score = round(max(0.0, min(10.0, score)), 1)

    # These labels describe what the heuristic can actually see. Nothing here
    # inspects audio, so calling a transcript "intelligible" claimed a
    # measurement the app never made -- a learner reading "Comfortably
    # intelligible" would reasonably believe their pronunciation had been
    # assessed. Re-synced from the Android wording (ledger LOG-16).
    if score >= 8.0:
        grade = "Strong communication structure"
    elif score >= 6.5:
        grade = "Generally clear structure"
    else:
        grade = "Clarity support needed"

    coaching = []
    if long_turns:
        coaching.append("Break long turns into shorter chunks with one idea per sentence.")
    if clinical and jargon_density > 2.0:
        coaching.append("Translate jargon into patient-friendly words before continuing.")
    if clinical and signposts == 0 and word_count >= 80:
        coaching.append("Use signposts such as 'first', 'next', and 'to summarize'.")
    if clinical and checks == 0 and word_count >= 80:
        coaching.append("Check understanding after explanations instead of assuming clarity.")
    if repairs == 0:
        coaching.append("Use repair phrases when speech is fast or unclear: 'Could you repeat that?'")
    if not coaching:
        coaching.append(
            "Keep this pattern: fitting response length, clear wording, and natural clarification."
            if not clinical else
            "Keep this pattern: clear chunks, useful signposting, and safe clarification."
        )

    return {
        "score": score,
        "grade": grade,
        "word_count": word_count,
        "avg_words_per_turn": round(sum(turn_lengths) / len(turn_lengths), 1),
        "long_turn_count": long_turns,
        "signpost_count": signposts,
        "repair_phrase_count": repairs,
        "check_understanding_count": checks,
        "jargon_density": jargon_density,
        "jargon_examples": sorted(set(jargon_hits))[:8],
        "coaching": coaching[:4],
        # One principle for both domains: the honest caveat does not depend on
        # whether the session was clinical.
        "principle": (
            "Transcript-only estimate of wording and structure; pronunciation and "
            "acoustic intelligibility are not measured here."
        ),
    }
