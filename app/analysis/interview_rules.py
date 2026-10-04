"""Shared deterministic text rules for clinical-history navigation.

The live transcript is produced by speech recognition, so exact sentence
matching is intentionally avoided.  These helpers normalise common ASR output,
match flexible clinical intents, and keep student-question matching separate
from patient-answer matching.  No network or model calls are made here.
"""
from __future__ import annotations

from difflib import SequenceMatcher
from enum import IntEnum
import re
import unicodedata


class MatchStrength(IntEnum):
    """How firmly a learner turn matched a domain. Ordered weakest to strongest.

    ``student_domain_hit`` collapses this to a bool and is what the older callers
    use; the coverage signal layer reads the strength itself so the checklist can
    distinguish "you asked this" from "possibly asked".
    """

    NONE = 0
    WEAK = 1
    STRONG = 2


_NEGATION_RE = re.compile(
    r"\b(no|not|never|don'?t|doesn'?t|didn'?t|without|deny|denies|denied)\b"
    r"[^.!?]{0,30}$"
)

_QUESTION_START_RE = re.compile(
    r"(?:^|[.!?]\s*)"
    r"(?:what|when|where|which|who|why|how|any|no|do|does|did|have|has|had|"
    r"are|is|was|were|can|could|would|will|may|tell|describe|show|rate)\b"
)


def normalize_transcript(text: str) -> str:
    """Return stable, case-folded text while preserving sentence boundaries."""
    value = unicodedata.normalize("NFKC", str(text or ""))
    value = value.replace("’", "'").replace("‘", "'").replace("`", "'")
    value = value.replace("–", "-").replace("—", "-")
    value = value.casefold()
    value = re.sub(r"[,;:()\[\]\"]+", " ", value)
    # Conservative, context-bound ASR repairs.  They only fire in phrases that
    # already look like a clinical question, avoiding global word replacement.
    value = re.sub(
        r"\b(take|taking|on|any|regular|regularly)\s+meditations?\b",
        r"\1 medication",
        value,
    )
    value = re.sub(
        r"\b(any|known|drug|medicine|medication)\s+energies\b",
        r"\1 allergies",
        value,
    )
    value = re.sub(r"\s+", " ", value).strip()
    return value


def kw_hit(text: str, keyword: str, *, respect_negation: bool = True) -> bool:
    """Boundary-light substring matching with optional negation filtering.

    Partial medical stems such as ``allerg`` remain supported.  Negation is
    useful for PATIENT follow-up cues ("no pain" should not cue character), but
    student questions use :func:`student_keyword_hit` because "You don't smoke?"
    still covers smoking history.
    """
    if not text or not keyword:
        return False
    for match in re.finditer(re.escape(keyword), text):
        if not respect_negation:
            return True
        preceding = text[max(0, match.start() - 40):match.start()]
        if not _NEGATION_RE.search(preceding):
            return True
    return False


def _looks_like_student_question(text: str) -> bool:
    return bool(
        "?" in text
        or _QUESTION_START_RE.search(text)
        or re.search(r"(?:^|\bso\s+)you\b", text)
        or re.search(r"^your\b", text)
    )


def student_keyword_hit(text: str, keyword: str) -> bool:
    """Match a learner's clinical intent without rejecting negative questions."""
    if not text or not keyword:
        return False
    if _looks_like_student_question(text):
        return kw_hit(text, keyword, respect_negation=False)
    return kw_hit(text, keyword, respect_negation=True)


def _near_term(text: str, terms: tuple[str, ...], threshold: float = 0.82) -> bool:
    """Constrained fuzzy token match for long, distinctive ASR anchors only."""
    tokens = re.findall(r"[a-z]+", text)
    for term in terms:
        if term in text:
            return True
        if len(term) < 6:
            continue
        for token in tokens:
            if len(token) < 5 or token[0] != term[0] or abs(len(token) - len(term)) > 2:
                continue
            if SequenceMatcher(None, token, term).ratio() >= threshold:
                return True
    return False


# Strong intent patterns deliberately require a phrase or a pair of clinical
# anchors.  Generic words such as "today", "help", "when", and "drink" never
# advance a phase on their own.
DOMAIN_PATTERNS: dict[str, re.Pattern] = {
    "opening": re.compile(
        r"\bwhat(?:'s)?(?:\s+\w+){0,3}\s+(?:brings|brought)\s+you\b"
        r"|\bwhat(?:'s|\s+has|\s+is)?\s+brought\s+you\s+(?:in|here)\b"
        r"|\bhow\s+(?:can|may|could)\s+i\s+help\s+you\b"
        r"|\bwhat\s+can\s+i\s+do\s+for\s+you\b"
        r"|\bwhat(?:\s+\w+){0,3}\s+seems\s+to\s+be\s+(?:the\s+)?(?:main\s+)?(?:problem|matter)\b"
        r"|\btell\s+me.{0,25}\b(?:brought\s+you|going\s+on|problem|symptoms?)\b"
        r"|\breason.{0,18}\b(?:visit|came|come|here)\b",
        re.IGNORECASE,
    ),
    "onset_duration": re.compile(
        r"\bhow\s+long\b"
        r"|\bfor\s+how\s+many\s+(?:hours?|days?|weeks?|months?|years?)\b"
        r"|\bwhen\b.{0,30}\b(?:did|has|have|does|was|were|start|begin|began|occur|happen|first|notice)\b"
        r"|\bsince\s+when\b"
        r"|\bfirst.{0,18}\b(?:notice|feel|occur|happen|start|begin|began)\b"
        r"|\b(?:come|came)\s+on\b"
        r"|\b(?:sudden|suddenly|gradual|gradually).{0,18}\b(?:start|begin|onset|come|came)\b"
        r"|\bduration\b",
        re.IGNORECASE,
    ),
    "location": re.compile(
        r"\bwhere(?:\s+exactly)?\b.{0,25}\b(?:pain|hurt|ache|feel|located|discomfort|symptom)\b"
        r"|\b(?:show|point).{0,18}\bwhere\b"
        r"|\bwhich\s+(?:part|side|area)\b",
        re.IGNORECASE,
    ),
    "character": re.compile(
        r"\bdescribe\b.{0,25}\b(?:pain|ache|discomfort|feeling|sensation|it)\b"
        r"|\bwhat.{0,18}\b(?:feel|feels|feeling)\s+like\b"
        r"|\bwhat\s+(?:kind|type|sort|quality).{0,18}\b(?:pain|ache|discomfort|sensation|it)\b"
        r"|\bis\s+it.{0,12}\b(?:sharp|dull|burning|stabbing|throbbing|crushing|squeezing|tight)\b"
        r"|\b(?:is|does).{0,18}\b(?:pain|it).{0,12}\b(?:sharp|dull|burning|stabbing|throbbing|crushing|squeezing|tight|throb)\w*\b"
        r"|\b(?:pain|it).{0,12}\b(?:sharp|dull|burning|stabbing|throbbing|crushing|squeezing|tight|throb)\w*\b"
        r"|\b(?:sharp|dull|burning|stabbing|throbbing|crushing|squeezing|pressure|tightness)\b"
          r".{0,15}\b(?:pain|sensation|feeling|chest|it)\b",
        re.IGNORECASE,
    ),
    "severity": re.compile(
        r"\b(?:scale|rate|score|level).{0,20}\b(?:pain|it|this|discomfort|symptom|severity)\b"
        r"|\b(?:zero|one|1)\s*(?:to|through|-)\s*(?:ten|10)\b"
        r"|\b(?:out\s+of|over)\s+(?:ten|10)\b"
        r"|\bten\s+being\s+(?:the\s+)?worst\b"
        r"|\bhow\s+(?:bad|severe|intense|painful)\b",
        re.IGNORECASE,
    ),
    "radiation": re.compile(
        r"\b(?:radiat\w*|spread|travel|move|go)\b.{0,25}\b(?:anywhere|else|arm|back|jaw|neck|shoulder)\b"
        r"|\b(?:anywhere|arm|back|jaw|neck|shoulder)\b.{0,18}\b(?:spread|travel|move|go)\b",
        re.IGNORECASE,
    ),
    "aggravating": re.compile(
        r"\b(?:make|makes|making).{0,22}\b(?:worse|bad)\b"
        r"|\b(?:worsen|aggravat\w*|trigger|bring\s+it\s+on)\b"
        r"|\bworse\s+(?:when|with|after|during|on)\b"
        r"|\bwhat.{0,18}\bmakes?\s+it\s+worse\b",
        re.IGNORECASE,
    ),
    "relieving": re.compile(
        r"\b(?:make|makes|making).{0,22}\b(?:better|easier)\b"
        r"|\b(?:reliev\w*|ease\w*|improv\w*).{0,18}\b(?:it|pain|symptoms?)?\b"
        r"|\bbetter\s+(?:when|with|after|during|on)\b"
        r"|\b(?:anything|what).{0,18}\bhelp(?:s|ed)?\b"
        r"|\bdoes.{0,22}\bhelp(?:s|ed)?\b"
        r"|\b(?:rest|medicine|medication|tablet|pill).{0,12}\b(?:help|ease|better|reliev)\w*\b",
        re.IGNORECASE,
    ),
    "aggravating_relieving": re.compile(
        r"\b(?:make|makes|making).{0,22}\b(?:better|worse|easier)\b"
        r"|\b(?:worsen|aggravat\w*|trigger|reliev\w*|ease\w*|improv\w*)\b"
        r"|\b(?:anything|what).{0,18}\bhelp(?:s|ed)?\b",
        re.IGNORECASE,
    ),
    "progression": re.compile(
        r"\b(?:getting|becoming).{0,10}\b(?:worse|better|more|less)\b"
        r"|\b(?:constant|intermittent|continuous)\b"
        r"|\b(?:come|comes|coming)\s+and\s+go\b"
        r"|\b(?:on\s+and\s+off|all\s+the\s+time|how\s+often)\b"
        r"|\bchanged?.{0,18}\b(?:since|over\s+time)\b",
        re.IGNORECASE,
    ),
    "associated_symptoms": re.compile(
        r"\bany\s+(?:other|else|additional)\s+(?:symptoms?|problems?|issues?|complaints?|discomforts?)\b"
        r"|\banything\s+else\b"
        r"|\balong\s+with\b"
        r"|\bat\s+the\s+same\s+time\b"
        r"|\balso\s+(?:notice\w*|feel|felt|experience\w*|have|had)\b"
        r"|\b(?:any|have\s+you\s+had|do\s+you\s+have).{0,12}"
          r"\b(?:nausea|vomit\w*|sweat\w*|dizz\w*|fever|breathless\w*|shortness\s+of\s+breath|palpitations?)\b",
        re.IGNORECASE,
    ),
    "pmh": re.compile(
        r"\b(?:past|previous|medical|health).{0,12}\b(?:history|conditions?|problems?|issues?)\b"
        r"|\b(?:have|has|had|were|was|ever|you).{0,20}\bdiagnos\w*\b"
        r"|\botherwise\s+(?:fit|healthy|well)\b"
        r"|\b(?:any|ever\s+had|previous).{0,15}\b(?:operations?|surger\w*|hospital\s+stays?|hospitali[sz]\w*)\b",
        re.IGNORECASE,
    ),
    "medications": re.compile(
        r"\b(?:take|taking|use|using|on|prescribed).{0,18}\b(?:medications?|medicines?|tablets?|pills?|prescriptions?|inhalers?|supplements?)\b"
        r"|\b(?:medications?|medicines?|tablets?|pills?|prescriptions?|inhalers?|supplements?).{0,18}\b(?:take|taking|use|using|regular|currently|daily)\b"
        r"|\btake\s+anything\s+(?:regular|regularly|daily)\b"
        r"|\bon\s+anything\s+(?:regular|regularly|at\s+the\s+moment|currently)\b",
        re.IGNORECASE,
    ),
    "allergies": re.compile(
        r"\ballerg\w*\b"
        r"|\b(?:reactions?|react|sensitive|sensitivity|intoleran\w*).{0,18}\b(?:medicines?|medications?|drugs?|antibiotics?|penicillin)\b"
        r"|\b(?:medicines?|medications?|drugs?|antibiotics?|penicillin).{0,18}\b(?:reactions?|react|sensitive|sensitivity|intoleran\w*)\b",
        re.IGNORECASE,
    ),
    "smoking": re.compile(
        r"\b(?:smoke|smoking|smoker|cigarettes?|tobacco|vape|vaping)\b", re.IGNORECASE
    ),
    "alcohol": re.compile(
        r"\b(?:alcohol|beer|wine|spirits?|units?\s+(?:a|per)\s+week)\b"
        r"|\b(?:drink|drinking).{0,12}\b(?:alcohol|beer|wine|spirits?)\b",
        re.IGNORECASE,
    ),
    "substances": re.compile(
        r"\b(?:recreational|illicit|street).{0,10}\bdrugs?\b"
        r"|\b(?:cannabis|marijuana|cocaine|heroin)\b",
        re.IGNORECASE,
    ),
    "living_work": re.compile(
        r"\bwho\s+do\s+you\s+live\s+with\b"
        r"|\bdo\s+you\s+live\s+(?:alone|with)\b"
        r"|\b(?:what|which).{0,10}\b(?:work|job|occupation|line\s+of\s+work)\b"
        r"|\bwhat\s+do\s+you\s+do\s+for\s+(?:work|a\s+living)\b",
        re.IGNORECASE,
    ),
    "family_hx": re.compile(
        r"\bfamily\s+history\b"
        r"|\brun(?:s)?\s+in\s+(?:your|the)\s+family\b"
        r"|\b(?:mother|father|parent|brother|sister|sibling|relative|family).{0,28}"
          r"\b(?:disease|condition|illness|cancer|diabetes|heart|stroke|died|diagnos\w*)\b"
        r"|\banyone\s+in\s+your\s+family\b",
        re.IGNORECASE,
    ),
    "social_hx": re.compile(
        r"\b(?:smoke|smoking|alcohol|cigarettes?|tobacco|vape)\b"
        r"|\bwho\s+do\s+you\s+live\s+with\b"
        r"|\bwhat\s+do\s+you\s+do\s+for\s+(?:work|a\s+living)\b",
        re.IGNORECASE,
    ),
    "ideas": re.compile(
        r"\bwhat\s+do\s+you\s+think\b.{0,28}\b(?:caus\w*|going\s+on|might\s+be)\b"
        r"|\bany\s+idea.{0,20}\b(?:caus\w*|might\s+be|going\s+on)\b",
        re.IGNORECASE,
    ),
    "concerns": re.compile(
        r"\b(?:anything|what).{0,18}\b(?:worried|worry|concerned|concerns?|afraid|scared)\b"
        r"|\bwhat\s+worries\s+you\b",
        re.IGNORECASE,
    ),
    "expectations": re.compile(
        r"\bwhat\s+(?:were|are)\s+you\s+hoping\b"
        r"|\bwhat\s+would\s+you\s+like\b"
        r"|\bhow\s+can\s+(?:we|i)\s+help\s+today\b",
        re.IGNORECASE,
    ),
    "summary_closing": re.compile(
        r"\b(?:summari[sz]e|to\s+sum\s+up|recap|let\s+me\s+make\s+sure|so\s+far\s+you(?:'ve|\s+have)\s+told\s+me)\b"
        r"|\bbefore\s+we\s+finish\b.{0,25}\banything\s+else\b",
        re.IGNORECASE,
    ),
}


FUZZY_TERMS: dict[str, tuple[str, ...]] = {
    "radiation": ("radiate", "radiating", "radiation"),
    "severity": ("severity", "intensity"),
    "pmh": ("diagnosed", "condition", "operation", "hospitalised", "hospitalized"),
    "medications": ("medication", "medicine", "prescription", "supplement"),
    "allergies": ("allergy", "allergies", "allergic", "sensitivity"),
    "smoking": ("smoking", "cigarette", "tobacco"),
    "family_hx": ("family", "relative"),
}


def student_domain_strength(
    key: str, text: str, keywords: list[str] | tuple[str, ...] = ()
) -> MatchStrength:
    """Grade how firmly a learner turn covers one history domain.

    STRONG means a full question-intent pattern fired — the learner demonstrably
    asked. WEAK means only a bare keyword or an ASR-tolerant fuzzy term matched,
    which is suggestive but not proof of a well-formed question.
    """
    value = normalize_transcript(text)
    if not value:
        return MatchStrength.NONE

    # Collision guards for common everyday uses of clinical anchor words.
    if key == "alcohol" and re.search(r"\b(?:coffee|tea|water|juice)\b", value) \
            and not re.search(r"\b(?:alcohol|beer|wine|spirits?)\b", value):
        return MatchStrength.NONE
    if key == "medications" and re.search(r"\b(?:reactions?|allerg\w*|sensitive|sensitivity)\b", value) \
            and not re.search(r"\b(?:take|taking|use|using|on|regular|current)\b", value):
        return MatchStrength.NONE
    if key == "character" and re.search(r"\bpressure\s+at\s+work\b", value) \
            and not re.search(r"\b(?:pain|chest|symptom|discomfort)\b", value):
        return MatchStrength.NONE
    if key == "pmh" and re.search(r"\b(?:explain|discuss)\s+(?:the\s+)?diagnosis\b", value) \
            and not re.search(r"\b(?:you|your|ever|history)\b", value):
        return MatchStrength.NONE

    pattern = DOMAIN_PATTERNS.get(key)
    if pattern and pattern.search(value):
        # A negative learner confirmation still counts ("You don't smoke?").
        # A declarative role-play statement about self/the patient does not;
        # patient facts are handled separately by patient_domain_evidence().
        if _looks_like_student_question(value) or not _NEGATION_RE.search(value):
            return MatchStrength.STRONG
    if any(student_keyword_hit(value, normalize_transcript(keyword)) for keyword in keywords if keyword):
        return MatchStrength.WEAK
    fuzzy = (
        _looks_like_student_question(value)
        and key in FUZZY_TERMS
        and _near_term(value, FUZZY_TERMS[key])
    )
    return MatchStrength.WEAK if fuzzy else MatchStrength.NONE


def student_domain_hit(key: str, text: str, keywords: list[str] | tuple[str, ...] = ()) -> bool:
    """Return whether a learner turn confidently covers one history domain."""
    return student_domain_strength(key, text, keywords) is not MatchStrength.NONE


# A patient can provide strong evidence even when the learner's ASR transcript
# is corrupt.  These patterns are intentionally narrower than follow-up cues.
PATIENT_EVIDENCE_PATTERNS: dict[str, re.Pattern] = {
    "onset_duration": re.compile(
        r"\b(?:started|began|came\s+on|since|for\s+(?:about\s+)?(?:a|one|two|three|few|several|\d+)\s+"
        r"(?:hours?|days?|weeks?|months?|years?))\b", re.IGNORECASE
    ),
    "location": re.compile(
        r"\b(?:in|on|around)\s+my\s+(?:chest|abdomen|stomach|head|back|arm|leg|side|neck|throat)\b"
        r"|\bright\s+here\b", re.IGNORECASE
    ),
    "character": re.compile(
        r"\b(?:sharp|dull|burning|stabbing|throbbing|crushing|squeezing|tightness|pressure)\b",
        re.IGNORECASE,
    ),
    "severity": re.compile(
        r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s*(?:out\s+of|over)\s*(?:10|ten)\b",
        re.IGNORECASE,
    ),
    "radiation": DOMAIN_PATTERNS["radiation"],
    "aggravating": re.compile(r"\b(?:worse|triggered|brought\s+on)\s+(?:when|with|after|by)\b", re.IGNORECASE),
    "relieving": re.compile(r"\b(?:better|eases?|helps?|relieved)\s+(?:when|with|after|by)\b|\brest\s+helps\b", re.IGNORECASE),
    "progression": DOMAIN_PATTERNS["progression"],
    "pmh": re.compile(
        r"\b(?:diagnosed\s+with|i\s+have|i've\s+got|had\s+(?:an?\s+)?operation|"
        r"never\s+had\s+(?:an?\s+)?operation|hospitali[sz]ed|diabetes|hypertension|asthma|copd)\b",
        re.IGNORECASE,
    ),
    "medications": re.compile(
        r"\b(?:i\s+(?:take|use)|i'm\s+on|i\s+am\s+on|prescribed|metformin|aspirin|insulin|statin|inhaler)\b",
        re.IGNORECASE,
    ),
    "allergies": re.compile(
        r"\b(?:no\s+known\s+(?:drug\s+)?allergies|not\s+allergic|allergic\s+to|allergy\s+to|"
        r"reaction\s+to\s+(?:penicillin|medicine|medication|antibiotic))\b",
        re.IGNORECASE,
    ),
    "smoking": re.compile(
        r"\b(?:i\s+(?:do\s+not|don't|never|used\s+to)?\s*smoke|smoker|cigarettes?\s+(?:a|per)\s+day|vape)\b",
        re.IGNORECASE,
    ),
    "alcohol": re.compile(
        r"\b(?:i\s+(?:do\s+not|don't|never)?\s*drink\s+(?:alcohol|beer|wine)|"
        r"beer|wine|units?\s+(?:a|per)\s+week)\b",
        re.IGNORECASE,
    ),
    "substances": re.compile(r"\b(?:cannabis|marijuana|cocaine|heroin|recreational\s+drugs?)\b", re.IGNORECASE),
    "living_work": re.compile(r"\bi\s+(?:live|work)\b|\bmy\s+(?:job|work|husband|wife|partner)\b", re.IGNORECASE),
    "family_hx": re.compile(
        r"\b(?:my\s+(?:mother|father|parent|brother|sister)|family).{0,30}"
        r"\b(?:disease|condition|cancer|diabetes|heart|stroke|died|diagnos\w*)\b",
        re.IGNORECASE,
    ),
    "ideas": re.compile(r"\bi\s+(?:think|thought)\b|\bi\s+wonder(?:ed|ing)?\b", re.IGNORECASE),
    "concerns": re.compile(r"\b(?:worried|scared|afraid|concerned|anxious)\b", re.IGNORECASE),
    "expectations": re.compile(r"\bi\s+(?:was\s+)?hoping\b|\bi\s+(?:want|need)\b", re.IGNORECASE),
}


def patient_domain_evidence(key: str, text: str) -> bool:
    value = normalize_transcript(text)
    pattern = PATIENT_EVIDENCE_PATTERNS.get(key)
    return bool(value and pattern and pattern.search(value))
