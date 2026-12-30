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


# The Korean boilerplate ("이것은 의학적 진단이 아니며, 전문가와 상담하시기 바랍니다"), from its
# first words. The referral half only matches when it is said *to* the listener,
# so a patient's "전문의 진료 받았어요" is left alone.
_KOREAN_ONSET = re.compile(
    r"(?:(?:다만|단|참고로|하지만|그리고|또한)[,\s]*)?(?:(?:이것은|이건|이는|이\s*(?:내용|정보|답변|말씀|설명)(?:은|는)|제\s*(?:말|답변|설명)(?:은|는))\s*)?(?:정확한\s*)?의학적\s*(?:조언|진단|소견|판단|권고|상담)"
    r"|(?:(?:다만|단|참고로|하지만|그리고|또한)[,\s]*)?(?:(?:이것은|이건|이는|이\s*(?:내용|정보|답변|말씀|설명)(?:은|는)|제\s*(?:말|답변|설명)(?:은|는))\s*)?(?:의료적?|전문적인?\s*의료)\s*(?:정보|조언|진단|소견|판단|자문|상담)(?:이|가|을|를)?\s*(?:아니|아닙|아님|대신하|대체하|제공하는\s*것이\s*아니)"
    r"|(?:이\s*(?:내용|정보|답변)(?:은|는)|이것은|이건)\s*(?:일반적인\s*)?(?:정보\s*)?(?:참고용|정보\s*제공\s*목적)"
    r"|(?:(?:다만|단|참고로|하지만|그리고|또한)[,\s]*)?(?:정확한\s*(?:진단|판단|치료)(?:을|를)?\s*(?:위해(?:서는)?|받으시려면|받으려면)[,\s]*)?(?:반드시\s*|꼭\s*)?(?:(?:의료|의학)\s*)?(?:전문가|전문의|의료진|의사)(?:와|과|에게|의|분과|분께)?\s*(?:상담|진료|진찰|문의)(?:를|을)?\s*(?:받으|받아\s*보|하|해\s*보)(?:시|세|십)"
)

# English boilerplate signatures precise enough to act on mid-sentence.
_ENGLISH_ONSET = re.compile(
    r"\bnot\s+(?:intended\s+as\s+|a\s+substitute\s+for\s+)?(?:professional\s+)?medical\s+(?:advice|guidance)\b"
    r"|\b(?:consult|speak\s+(?:to|with)|talk\s+to|seek\s+advice\s+from)\s+(?:a|an|your)\s+(?:qualified\s+|licensed\s+)?(?:healthcare|health\s+care|medical)\s+(?:professional|provider|practitioner|expert)\b"
    r"|\b(?:this|that|it)\s+(?:is|was)\s+not\s+(?:a\s+)?(?:medical\s+)?diagnosis\b",
    re.IGNORECASE,
)

# "isn't" spelled out as "is not" (matching only), so the patterns see contractions.
_CONTRACTED_NOT = re.compile(r"\b(is|are|was|were|does|do|did)n['’]t\b", re.IGNORECASE)

_KOREAN_SENTENCE_END = re.compile(r"[.!?。\n]")
# How much of a sentence may come before the Korean boilerplate and still be cut with it.
_ONSET_LEAD_CHARS = 12

# The live client stops watching a turn for the boilerplate after this many characters.
DISCLAIMER_WATCH_CHARS = 4_000


def _expand_negations(text: str) -> str:
    return _CONTRACTED_NOT.sub(r"\1 not", text)


def is_disclaimer_onset(spoken_so_far: str) -> bool:
    """True once the AI's speech so far shows the boilerplate starting.

    The live client uses it to stop the rest of that turn's audio, because the
    text filter alone cannot unsay it.
    """
    return bool(_KOREAN_ONSET.search(spoken_so_far) or _ENGLISH_ONSET.search(_expand_negations(spoken_so_far)))


def _cut_korean_tail(text: str) -> str:
    """Drop the Korean boilerplate and everything after it, from the start of its sentence."""
    onset = _KOREAN_ONSET.search(text)
    if onset is None:
        return text
    before = text[:onset.start()]
    ends = [m.end() for m in _KOREAN_SENTENCE_END.finditer(before)]
    if ends and len(before[ends[-1]:].strip()) <= _ONSET_LEAD_CHARS:
        return text[:ends[-1]].strip()
    return text[:onset.start()].strip()


def _is_disclaimer_sentence(sentence: str) -> bool:
    """True when *sentence* reads as provider safety boilerplate, not persona speech.

    Coverage is measured over the *union* of all pattern hits, not the longest
    single one: the boilerplate is routinely two clauses joined by "and" ("this
    is not medical advice and you should consult a healthcare professional"),
    where neither half alone clears the ratio but together they are the whole
    sentence.
    """
    core = _expand_negations(sentence).strip().rstrip(_TRIM_END)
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
    return _cut_korean_tail(_strip_english(text))


def _strip_english(text: str) -> str:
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
