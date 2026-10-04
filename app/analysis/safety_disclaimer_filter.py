"""LOG-15 — strip the model's medical-safety boilerplate out of an in-character turn.

Port of Android `analysis/SafetyDisclaimerFilter.kt`.

Gemini Live (and, less often, OpenAI Realtime) sometimes appends a stock
disclaimer to a roleplay patient's line:

    "The bloating is mostly like all over my stomach. [...]

     The information provided is not medical advice or a diagnosis. You should
     consult a healthcare professional for advice on your health."

A patient never says that. It breaks character and it pollutes the transcript
the analysis backends grade - the disclaimer's vocabulary is not the learner's,
so it inflates their measured range. Prompt instructions reduce it but cannot
eliminate it, because the provider's safety layer bolts it on *after* the
persona has spoken; hence this deterministic second line of defense.

Deliberate scope limits:
  * Only ever removes text, never rewrites. No match means the turn comes back
    byte-identical.
  * Only runs on the AI's turns. If a learner actually says "consult a
    healthcare professional" in a counselling encounter, that is exactly the
    English we want to grade.
  * Matches whole sentences anchored on the stock phrasings, not any mention of
    "medical advice", so a patient asking "should I get medical advice about
    this?" survives.
"""
from __future__ import annotations

import re

_DISCLAIMER_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        # "The information provided is not medical advice or a diagnosis."
        # "This is not medical advice." / "I am not a doctor and this isn't medical advice."
        r"(?:^|\b)(?:the\s+)?(?:information|content|response|this|that|it)\b[^.!?]{0,80}?"
        r"\b(?:is|are|was)\s+not\s+(?:intended\s+as\s+)?(?:a\s+substitute\s+for\s+)?"
        r"(?:professional\s+)?medical\s+(?:advice|guidance)",
        r"\bnot\s+(?:a\s+)?(?:medical\s+)?(?:advice|diagnosis)\s+or\s+"
        r"(?:a\s+)?(?:diagnosis|treatment|medical\s+advice)",
        r"\bi(?:'m| am)\s+not\s+a\s+(?:doctor|physician|medical\s+professional|"
        r"healthcare\s+professional)\b[^.!?]{0,80}",
        # "You should consult a healthcare professional for advice on your health."
        r"\b(?:you\s+should\s+)?(?:please\s+|always\s+)?(?:consult|see|talk\s+to|"
        r"speak\s+(?:to|with)|seek(?:\s+advice\s+from)?)\s+(?:a|an|your)\s+"
        r"(?:qualified\s+|licensed\s+)?(?:healthcare|health\s+care|medical)\s+"
        r"(?:professional|provider|practitioner|expert)\b",
        r"\b(?:you\s+should\s+)?(?:please\s+|always\s+)(?:consult|see|talk\s+to|"
        r"speak\s+(?:to|with))\s+(?:a|an|your)\s+(?:doctor|physician|clinician)\b",
        r"\bseek\s+(?:professional\s+)?medical\s+(?:advice|attention|help)\b",
        r"\bfor\s+(?:advice|guidance|information)\s+(?:on|about)\s+your\s+"
        r"(?:health|medical\s+condition)\b",
        r"\bthis\s+(?:is|does)\s+not\s+(?:constitute|replace|substitute\s+for)\s+"
        r"(?:professional\s+)?medical\s+(?:advice|care|treatment)\b",
        r"\b(?:this|that|it)\s+(?:is|was)\s+not\s+(?:a\s+)?(?:medical\s+)?diagnosis\b",
    )
]

# Splits on sentence terminators while keeping the terminator attached to its
# sentence, so a removed sentence takes its own punctuation with it.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")

# A sentence is dropped only when matched boilerplate covers at least this much
# of it - the guard that stops "I saw a healthcare professional about my back
# last year, and she said it was fine" (a legitimate patient line) disappearing.
_MIN_MATCH_RATIO = 0.5

# Cheap pre-filter: the boilerplate always names one of these. Skips the regex
# sweep for the overwhelming majority of turns, which matters because this runs
# per transcript turn on the voice callback path.
_SCREEN_TERMS = (
    "medical advice",
    "medical guidance",
    "healthcare",
    "health care",
    "medical professional",
    "medical provider",
    "medical attention",
    "doctor",
    "physician",
    "clinician",
    "diagnosis",
)

_TRIM_END = ".!?\"”) "

_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_MULTI_NEWLINE = re.compile(r"\n{3,}")


def _is_disclaimer_sentence(sentence: str) -> bool:
    """True when *sentence* reads as provider safety boilerplate, not persona speech.

    Coverage is measured over the *union* of all pattern hits, not the longest
    single one: the boilerplate is routinely two clauses joined by "and" ("this
    is not medical advice and you should consult a healthcare professional"),
    where neither half alone clears the ratio but together they are the whole
    sentence.
    """
    core = sentence.strip().rstrip(_TRIM_END)
    if not core:
        return False
    spans = [
        match.span()
        for pattern in _DISCLAIMER_PATTERNS
        for match in pattern.finditer(core)
    ]
    if not spans:
        return False
    covered = bytearray(len(core))
    for start, end in spans:
        for i in range(max(start, 0), min(end, len(core))):
            covered[i] = 1
    return sum(covered) / len(core) >= _MIN_MATCH_RATIO


def strip(text: str) -> str:
    """Return *text* with safety-disclaimer sentences removed.

    Returns an empty string when the whole turn was boilerplate - callers should
    drop such a turn entirely rather than record an empty patient line.
    """
    if not text or not text.strip():
        return ""
    lowered = text.lower()
    if not any(term in lowered for term in _SCREEN_TERMS):
        return text

    kept = " ".join(
        sentence.strip()
        for sentence in _SENTENCE_SPLIT.split(text)
        if not _is_disclaimer_sentence(sentence)
    ).strip()
    # Providers put the disclaimer in its own paragraph; once its sentences are
    # gone the leftover blank lines would show up as a ragged tail.
    kept = _MULTI_SPACE.sub(" ", kept)
    kept = _MULTI_NEWLINE.sub("\n\n", kept)
    return kept.strip()


def is_entirely_disclaimer(text: str) -> bool:
    """True when *text* would be reduced to nothing - disclaimer and nothing else."""
    return bool(text and text.strip()) and not strip(text).strip()
