"""Evidence grading for the live coverage checklist — ledger LOG-09.

Port of Android's `analysis/CoverageSignals.kt`, a layer sitting on top of the
shared :mod:`app.analysis.interview_rules`.

Two things drove this file. First, the live navigation aids were asymmetrically
wrong: the checklist over-claimed (rows ticked that were never asked) while
"Stuck? Question idea" under-claimed (an opening question suggested deep into an
encounter, because nothing the learner said had matched any rule yet). Second,
only one side of the conversation is noisy — the learner's half is speech
recognition output, but the patient's half is text the model generated, so it is
clean, well-formed, and by far the more reliable place to read "has this
information been obtained?" from.

So this layer promotes patient answers to first-class evidence via
:data:`EXTRA_PATIENT_EVIDENCE`, and grades learner evidence into
:class:`CoverageSource` tiers so the UI can be honest about how it knows.

`interview_rules` keeps its own parity — its golden vectors pin it — and
everything added here is additive.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import IntEnum

from app.analysis.interview_rules import (
    MatchStrength,
    normalize_transcript,
    patient_domain_evidence,
    student_domain_strength,
)


class CoverageSource(IntEnum):
    """Where a coverage tick came from, weakest to strongest.

    Declaration order *is* the precedence order — comparison is what merges a new
    observation into an existing one, so a later weak signal can never downgrade
    an earlier strong one.
    """

    #: Nothing seen yet, or the learner explicitly un-ticked it.
    NONE = 0
    #: Only a bare keyword or a fuzzy ASR-tolerant term matched. "Possibly asked".
    LEARNER_WEAK = 1
    #: The learner never clearly asked, but the patient's answer supplied it.
    PATIENT_VOLUNTEERED = 2
    #: A full question-intent phrase fired: the learner demonstrably asked this.
    LEARNER_STRONG = 3
    #: The learner ticked (or un-ticked) the row themselves. Always wins.
    MANUAL = 4


@dataclass(frozen=True)
class CoverageEvidence:
    """One coverage tick plus the transcript line that justifies it.

    The quote is what lets the UI answer "why is this ticked?" with the actual
    sentence instead of asking the learner to trust the matcher.
    """

    source: CoverageSource = CoverageSource.NONE
    #: Index into the session transcript, or -1 when the quote is not from a turn.
    turn_index: int = -1
    quote: str = ""

    @property
    def is_met(self) -> bool:
        return self.source != CoverageSource.NONE

    @property
    def is_confident(self) -> bool:
        """True when the tick is solid enough to present as a plain "you did this"."""
        return self.source in (CoverageSource.LEARNER_STRONG, CoverageSource.MANUAL)

    def merged_with(self, other: "CoverageEvidence") -> "CoverageEvidence":
        """Keep whichever observation is stronger; ties keep the earlier one."""
        return other if other.source > self.source else self


#: How many learner turns an encounter runs before the opening question is bygone.
#:
#: This is the belt-and-braces for the reported bug: the ordering rules already
#: drop "opening" once any later-phase domain is recognised, but that guard is
#: itself made of matches, so a run of unrecognised turns kept "What brings you in
#: today?" alive as the suggestion. Counting turns needs no match to succeed, so
#: it holds even when every rule misses.
OPENING_STALE_AFTER_LEARNER_TURNS = 3


def _ci(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


#: Additional patient-side evidence, unioned with `interview_rules.PATIENT_EVIDENCE_PATTERNS`.
#:
#: Intentionally looser than the ported set, because a patient stating a fact is
#: much weaker proof of *bad* practice than a learner failing to ask: at worst an
#: over-eager match here marks a domain as "the patient told you this", which is
#: displayed distinctly from "you asked this" and never claimed as the learner's
#: own work.
#:
#: Negation is not filtered — "I don't take any medication" resolves medications
#: just as well as a list of drugs does. The information exists either way.
EXTRA_PATIENT_EVIDENCE: dict[str, re.Pattern[str]] = {
    # The whole point of the opening domain is "did the consultation get started?".
    # A patient narrating why they are here answers that on its own, whatever the
    # ASR made of the learner's greeting.
    "opening": _ci(
        r"\bi(?:'m| am)\s+here\s+(?:because|for|about|to)\b"
        r"|\bi\s+came\s+(?:in|here|to\s+see)\b"
        r"|\bi(?:'ve| have)\s+been\s+(?:having|feeling|getting)\b"
        r"|\bi(?:'ve| have)\s+(?:got|had)\s+(?:a|an|this|some)\b"
        r"|\bi\s+(?:have|feel|felt|keep)\b.{0,30}\b(?:pain|ache|sore|cough|fever|sick|dizzy|tired|trouble|problem|rash|nausea)\b"
        r"|\bmy\s+\w+\s+(?:hurts?|aches?|has\s+been|have\s+been|is\s+killing)\b"
        r"|\bit(?:'s| is)?\s+(?:my|this)\s+\w+\b.{0,20}\b(?:doctor|again)\b"
        r"|\bthanks?\s+for\s+seeing\s+me\b"
        r"|\bwell,?\s+doctor\b"
    ),
    "onset_duration": _ci(
        r"\b(?:a\s+few\s+|a\s+couple\s+of\s+|several\s+|\d+\s+)?"
        r"(?:minutes?|hours?|days?|weeks?|months?|years?)\s+ago\b"
        r"|\b(?:this\s+morning|this\s+afternoon|last\s+night|yesterday|overnight|"
        r"the\s+day\s+before\s+yesterday|last\s+(?:week|month|year))\b"
        r"|\bever\s+since\b"
        r"|\bit\s+(?:came|come)\s+on\b"
    ),
    "location": _ci(
        r"\b(?:over|down|up)\s+here\b"
        r"|\b(?:left|right|lower|upper)\s+(?:side|chest|abdomen|back|arm|leg|belly)\b"
        r"|\ball\s+over\s+my\b"
        r"|\bjust\s+(?:below|above|behind|under)\s+my\b"
    ),
    "character": _ci(
        r"\b(?:aching|cramping|shooting|gnawing|heavy|tingling|numb|stinging|colicky)\b"
        r"|\bit\s+feels\s+like\b"
        r"|\blike\s+(?:a|an)\s+(?:band|weight|elephant|knife|vice)\b"
    ),
    # severity is deliberately absent: a bare "it hurts quite a lot" is not a
    # graded answer, and the ported rule (a number out of ten) is exactly the
    # right strictness.
    "aggravating": _ci(
        r"\b(?:worse|hurts?\s+more|sets?\s+it\s+off|brings?\s+it\s+on)\b"
        r".{0,25}\b(?:when|if|after|during|walking|moving|eating|lying|breathing|coughing|exercise)\b"
        r"|\bif\s+i\s+\w+.{0,20}\b(?:it\s+gets\s+worse|worse)\b"
        r"|\bcan(?:'t|not)\s+\w+\s+without\b"
    ),
    "relieving": _ci(
        r"\bnothing\s+(?:really\s+)?(?:helps?|works?|makes?\s+it\s+better)\b"
        r"|\b(?:resting|lying\s+down|sitting|paracetamol|ibuprofen|antacids?|painkillers?)\b"
        r".{0,20}\b(?:helps?|eases?|better)\b"
        r"|\b(?:helps?|eases?|better)\b.{0,20}\b(?:when\s+i\s+rest|if\s+i\s+rest|lying\s+down)\b"
        r"|\bgoes?\s+away\s+(?:when|if|after)\b"
    ),
    "progression": _ci(
        r"\b(?:on\s+and\s+off|comes?\s+and\s+goes?|all\s+the\s+time|non\s*-?\s*stop)\b"
        r"|\b(?:getting|got|been\s+getting)\s+(?:worse|better)\b"
        r"|\bit\s+(?:hasn't|has\s+not)\s+changed\b"
        r"|\b(?:every|a\s+few\s+times)\s+(?:day|night|hour|week)\b"
    ),
    "associated_symptoms": _ci(
        r"\b(?:also|as\s+well|too|along\s+with\s+that|on\s+top\s+of\s+that)\b.{0,40}"
        r"\b(?:nausea|nauseous|vomit\w*|sweat\w*|dizz\w*|fever|chills?|breathless\w*|"
        r"short\s+of\s+breath|palpitations?|tired\w*|weak\w*|cough\w*|headaches?|rash)\b"
        r"|\bi(?:'ve| have)\s+(?:also\s+)?been\s+(?:feeling\s+)?"
        r"(?:sick|nauseous|dizzy|sweaty|feverish|breathless|short\s+of\s+breath)\b"
        r"|\bno\s+(?:other\s+symptoms|nausea|fever|vomiting)\b"
    ),
    "pmh": _ci(
        r"\b(?:high\s+blood\s+pressure|high\s+cholesterol|heart\s+(?:attack|failure)|"
        r"stroke|kidney\s+disease|thyroid)\b"
        r"|\bi(?:'m| am)\s+(?:otherwise\s+)?(?:healthy|fit|well)\b"
        r"|\bno(?:thing)?\s+(?:medical\s+)?(?:problems?|conditions?|history)\b"
        r"|\bnever\s+been\s+(?:ill|in\s+hospital|to\s+hospital)\b"
        r"|\bmy\s+(?:gp|doctor)\s+(?:said|told\s+me|put\s+me\s+on)\b"
    ),
    "medications": _ci(
        r"\b(?:lisinopril|amlodipine|omeprazole|atorvastatin|simvastatin|ramipril|bisoprolol|"
        r"salbutamol|levothyroxine|warfarin|paracetamol|ibuprofen|antacids?|painkillers?)\b"
        r"|\bi\s+don'?t\s+take\s+(?:any|anything|medication)\b"
        r"|\bno\s+(?:regular\s+)?(?:medications?|medicines?|tablets?|pills?)\b"
        r"|\bjust\s+(?:the\s+)?(?:one\s+)?(?:tablet|pill|inhaler)\b"
        r"|\bover\s+the\s+counter\b"
        r"|\b(?:twice|once|three\s+times)\s+a\s+day\b"
    ),
    "allergies": _ci(
        r"\bno\s+allergies\b"
        r"|\bi(?:'m| am)\s+not\s+allergic\b"
        r"|\bnone\s+that\s+i\s+know\s+of\b"
        r"|\bcomes?\s+out\s+in\s+(?:a\s+)?rash\b"
    ),
    "smoking": _ci(
        r"\b(?:pack|packs|\d+\s+cigarettes?)\s+a\s+day\b"
        r"|\b(?:quit|gave\s+up|stopped)\s+(?:smoking|years\s+ago)\b"
        r"|\bnever\s+smoked\b"
        r"|\bsocial\s+smoker\b"
    ),
    "alcohol": _ci(
        r"\bi\s+(?:drink|have)\b.{0,25}\b(?:beer|wine|pints?|glasses?|drinks?|spirits?)\b"
        r"|\b(?:a\s+couple\s+of|one\s+or\s+two|two\s+or\s+three)\s+"
        r"(?:beers?|wines?|pints?|glasses?|drinks?)\b"
        r"|\bonly\s+(?:socially|at\s+weekends|on\s+weekends)\b"
        r"|\bi\s+don'?t\s+drink\b"
        r"|\bteetotal\b"
    ),
    "substances": _ci(
        r"\bi\s+don'?t\s+(?:use|touch|do)\s+(?:drugs|anything)\b"
        r"|\bnever\s+(?:used|taken)\s+drugs\b"
    ),
    "living_work": _ci(
        r"\bi(?:'m| am)\s+(?:retired|unemployed|a\s+student|self\s*-?\s*employed)\b"
        r"|\bi\s+live\s+(?:alone|with|at)\b"
        r"|\bi\s+work\s+(?:as|in|at|for)\b"
        r"|\bmy\s+(?:children|kids|son|daughter|family)\s+(?:live|help|are)\b"
        r"|\bon\s+my\s+own\b"
    ),
    "family_hx": _ci(
        r"\bruns?\s+in\s+(?:the|my)\s+family\b"
        r"|\bmy\s+(?:mum|mom|dad|mother|father|brother|sister|gran|grandmother|grandfather)\b"
        r".{0,40}\b(?:had|has|died|passed|got|diagnosed)\b"
        r"|\bno(?:body|\s+one)\s+in\s+(?:the|my)\s+family\b"
        r"|\bnothing\s+(?:like\s+that\s+)?in\s+(?:the|my)\s+family\b"
    ),
    "ideas": _ci(
        r"\b(?:maybe|perhaps|could)\s+it(?:'s| is|\s+be)\b"
        r"|\bi\s+(?:reckon|assumed|figured|googled)\b"
        r"|\bi\s+(?:have\s+)?no\s+idea\s+what\b"
        r"|\bmy\s+(?:wife|husband|friend|mum|mom)\s+(?:thinks?|said)\b"
    ),
    "concerns": _ci(
        r"\bis\s+it\s+(?:serious|cancer|my\s+heart|dangerous|something\s+bad)\b"
        r"|\bi\s+keep\s+thinking\b"
        r"|\bit\s+(?:frightens|scares)\s+me\b"
        r"|\bam\s+i\s+(?:going\s+to\s+be\s+)?(?:ok|okay|alright|dying)\b"
    ),
    "expectations": _ci(
        r"\bi\s+(?:just\s+)?(?:wanted|would\s+like|was\s+after)\b"
        r"|\bcan\s+you\s+(?:give|do|check|test|refer|prescribe)\b"
        r"|\bdo\s+i\s+need\s+(?:a|an|any)\b"
        r"|\bi\s+was\s+told\s+to\s+come\b"
    ),
}


def patient_evidence(key: str, text: str) -> bool:
    """True when the patient's turn supplies this domain's information.

    Either the ported evidence rules or the additional ones above will do.
    """
    if patient_domain_evidence(key, text):
        return True
    extra = EXTRA_PATIENT_EVIDENCE.get(key)
    if extra is None:
        return False
    value = normalize_transcript(text)
    return bool(value) and bool(extra.search(value))


def learner_source(
    key: str, text: str, keywords: list[str] | tuple[str, ...] = ()
) -> CoverageSource:
    """Grade one learner turn against one domain."""
    strength = student_domain_strength(key, text, keywords)
    if strength is MatchStrength.STRONG:
        return CoverageSource.LEARNER_STRONG
    if strength is MatchStrength.WEAK:
        return CoverageSource.LEARNER_WEAK
    return CoverageSource.NONE


_WHITESPACE_RE = re.compile(r"\s+")


def short_quote(text: str, limit: int = 90) -> str:
    """Trim a transcript line to one checklist row, cutting at a word boundary."""
    clean = _WHITESPACE_RE.sub(" ", (text or "").strip())
    if len(clean) <= limit:
        return clean
    cut = clean[:limit]
    last_space = cut.rfind(" ")
    trimmed = cut[:last_space] if last_space > limit // 2 else cut
    return trimmed.rstrip() + "…"
