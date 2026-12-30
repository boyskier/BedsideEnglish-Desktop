"""Deterministic, transcript-only checks for a nursing session — no LLM involved.

Port of Android's ``analysis/NursingSignals.kt``.

These are the behaviours a nurse is assessed on that can be detected reliably
from the words alone: introducing yourself, teach-back, leading with the reason
for a call, a specific request, read-back, safety language, over-apologising,
unexplained jargon to a patient, first-person answers in an interview. They sit
beside the LLM's rubric scores in the feedback, never replace them: a phrase
match is evidence the behaviour happened, not proof it was done well. That is
also why each check carries a concrete tip, so a miss turns into the next thing
to say.

Which checks apply depends on the task family and on who the counterpart is —
jargon only matters when the listener is a patient or relative; read-back only
when the listener is a clinician. A check that does not apply is simply not
reported.

Regex note: every pattern is compiled with ``re.ASCII``. Kotlin's ``Regex`` on
the JVM keeps ``\\w``/``\\b``/``\\d`` and case-insensitive matching ASCII-only
unless asked otherwise, and the golden vectors were captured there; Python's
``re`` is Unicode-aware by default and would, for instance, treat an accented
letter as a word character where Kotlin sees a boundary.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence

# The task-family names live here rather than being imported from
# `nursing_track`, which imports this module (Kotlin's two objects reference each
# other freely; Python modules cannot). `nursing_track` re-exports them under the
# FAMILY_* names every caller should use.
_FAMILY_OET = "OET role-play"
_FAMILY_HANDOVER = "Handover & escalation"
_FAMILY_SPEAK_UP = "Speak up for safety"
_FAMILY_INTERVIEW = "Job interview"

_FLAGS = re.ASCII


@dataclass(frozen=True)
class Check:
    """One check as shown in the feedback. ``detail`` explains a pass or a miss in plain words."""

    id: str
    label: str
    passed: bool
    detail: str
    tip: str


@dataclass(frozen=True)
class JargonHit:
    """One unexplained jargon term said to a patient or relative, with a plain-English swap."""

    term: str
    plain: str
    count: int


@dataclass(frozen=True)
class Result:
    checks: tuple[Check, ...]
    jargon: tuple[JargonHit, ...]
    #: Apology / hedge words and how often the learner used each (insertion-ordered).
    softeners: dict[str, int]
    learner_words: int
    counterpart_words: int

    @property
    def talk_share(self) -> float | None:
        """Share of the spoken words that were the learner's, 0..1; None when nobody spoke."""
        total = self.learner_words + self.counterpart_words
        return self.learner_words / total if total > 0 else None

    @property
    def passed_count(self) -> int:
        return sum(1 for check in self.checks if check.passed)


#: Counterparts a nurse talks to in lay language.
LAY_COUNTERPARTS = frozenset({"patient", "relative"})

#: Counterparts a nurse talks to as a colleague.
CLINICIAN_COUNTERPARTS = frozenset({"physician", "nurse", "pharmacist"})

#: Transcript roles that are the learner's own speech (app and desktop conventions).
_LEARNER_ROLES = frozenset({"user", "learner", "doctor", "nurse", "candidate", "you"})


def is_learner_role(role: str) -> bool:
    return str(role or "").strip().lower() in _LEARNER_ROLES


# Terms a patient or relative is unlikely to understand, with the plain-English
# phrase a nurse would use instead. Matched as whole words, case-insensitively.
# Deliberately conservative: words most patients do know ("IV", "blood
# pressure", "infection") are not listed, and short abbreviations that
# speech-to-text often produces by accident ("PE", "PO") are left out.
_JARGON_SOURCE: tuple[tuple[str, str], ...] = (
    ("NPO", "nothing to eat or drink"),
    ("PRN", "only when you need it"),
    ("void|voiding|voided", "pass urine (pee)"),
    ("ambulate|ambulating|ambulation", "walk / get up and walk"),
    ("mobili[sz]e|mobili[sz]ing|mobili[sz]ation", "get up and move around"),
    ("hypertension|hypertensive", "high blood pressure"),
    ("hypotension|hypotensive", "low blood pressure"),
    ("hypoglyc(a)?emia|hypoglyc(a)?emic", "low blood sugar"),
    ("hyperglyc(a)?emia|hyperglyc(a)?emic", "high blood sugar"),
    ("subcutaneous(ly)?|sub-q|subcut", "under the skin"),
    ("o?edema|o?edematous", "swelling"),
    ("dyspn(o)?ea", "shortness of breath"),
    ("analgesia|analgesics?", "pain relief / painkillers"),
    ("anticoagulants?|anticoagulation", "blood thinner"),
    ("antiemetics?", "anti-sickness medicine"),
    ("b\\.?i\\.?d\\.?", "twice a day"),
    ("t\\.?i\\.?d\\.?", "three times a day"),
    ("q\\.?i\\.?d\\.?", "four times a day"),
    ("vitals|vital signs", "your checks (blood pressure, pulse, temperature)"),
    ("obs", "your checks (blood pressure, pulse, temperature)"),
    ("sats|oxygen saturation", "the oxygen level in your blood"),
    ("prognosis", "what we expect to happen"),
    ("benign", "not cancer"),
    ("malignant|malignancy", "cancer"),
    ("contraindicated|contraindication", "not safe to use with"),
    ("adverse (effects?|reactions?|events?)", "side effects"),
    ("titrate|titrating|titration", "adjust the dose step by step"),
    ("sputum", "phlegm"),
    ("defecate|defecation", "open your bowels (poo)"),
    ("micturition", "passing urine"),
    ("renal", "kidney"),
    ("hepatic", "liver"),
    ("cardiac", "heart"),
    ("myocardial infarction", "heart attack"),
    ("cerebrovascular accident|CVA", "stroke"),
    ("pyrexia|pyrexial|febrile", "fever / a high temperature"),
    ("tachycardi(a|c)", "a fast heart rate"),
    ("bradycardi(a|c)", "a slow heart rate"),
    ("comorbidit(y|ies)", "other health conditions"),
    ("DVT|deep vein thrombosis", "a blood clot in the leg"),
    ("UTI", "a bladder (urine) infection"),
    ("NSAIDs?", "anti-inflammatory painkillers such as ibuprofen"),
    ("postprandial", "after meals"),
    ("nil by mouth", "nothing to eat or drink"),
    ("idiopathic", "we don't know the cause"),
    ("nosocomial", "caught in hospital"),
    ("emesis", "vomiting (being sick)"),
    ("pruritus", "itching"),
    ("lesion", "sore / patch / spot"),
    ("aspirat(e|ion)", "breathe food or liquid into your lungs"),
    ("hemorrhage|haemorrhage", "bleeding"),
    ("sutures", "stitches"),
    ("incontinen(ce|t)", "leaking urine (or bowel)"),
    ("dysphagia", "difficulty swallowing"),
)

JARGON: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(r"\b(?:" + pattern + r")\b", re.IGNORECASE | _FLAGS), plain)
    for pattern, plain in _JARGON_SOURCE
)

# Words that follow a term when the speaker is already explaining it.
_EXPLAINED_AFTER = re.compile(
    "^\\W{0,3}(,\\s*)?(which means|that means|meaning|in other words|that is|i\\.e\\.|basically|or in plain|— |- )",
    re.IGNORECASE | _FLAGS,
)

_EXPLAINED_BEFORE = re.compile(
    "(we call (it|this|that)|called|the medical (word|term) (for this )?is|doctors call (it|this))\\W{0,3}$",
    re.IGNORECASE | _FLAGS,
)

# Apology and hedge words a nurse overuses when speaking up in a second language.
_SOFTENERS = (
    "sorry", "maybe", "just", "i think", "a little", "a bit", "kind of", "sort of",
    "perhaps", "if it's okay", "if possible", "i guess",
)

_WORD = re.compile("[A-Za-z0-9']+", _FLAGS)

_INTRODUCTION = re.compile(
    "\\b(my name is|my name's|calling from|"
    "(i'?m|i am|this is) [a-z]+,? (the|a|your|one of the) ([a-z]+ )?(nurses?|rn)\\b|"
    "(i'?m|i am) (the|a|your|one of the) ([a-z]+ )?(nurses?|rn)\\b|"
    "(i'?m|i am|this is) (?!a |an |the |it |that |just |really |very |not |so )[a-z]+ (from|on|calling)\\b)",
    _FLAGS,
)
_TEACH_BACK = re.compile(
    "(in your own words|tell me (back )?(what|how) you|show me how|can you show me|walk me through|"
    "explain (it|that|this) back|repeat (it|that|this) back|tell me back|what will you do (if|when)|"
    "what would you do (if|when)|just to (make sure|check) (i|that i) (explained|was clear)|"
    "can you tell me what you('ll| will) (do|watch for|look out for))",
    _FLAGS,
)
_CLOSED_UNDERSTANDING = re.compile(
    "(do you understand|does that make sense|is that (clear|ok|okay)|got it\\?)", _FLAGS
)
_EMPATHY = re.compile(
    "(i (can )?(understand|see|hear) (that |how |why |you|this|it)|that must (be|feel)|"
    "(it'?s|that'?s) (completely |totally |very |perfectly )?(normal|understandable|natural)|"
    "i'?m (so |really |very )?sorry (to hear|that you|you'?re|for)|sounds (really |very |quite )?"
    "(hard|difficult|stressful|frightening|scary|worrying|tough|overwhelming|frustrating)|"
    "you (seem|sound) (worried|upset|anxious|frustrated|scared)|i can imagine|"
    "(it'?s|that'?s) a lot to (take in|deal with|handle))",
    _FLAGS,
)
_INVITE_QUESTIONS = re.compile(
    "(any questions|what questions|anything (else )?you('d| would) like to (ask|know)|anything else i can|"
    "is there anything (else )?(you|that)|questions (for me|about)|feel free to ask|do you have any (other )?(questions|concerns))",
    _FLAGS,
)
_OPEN_PERSPECTIVE = re.compile(
    "(what do you (know|understand|think)|what have you (been told|heard|read)|what (worries|concerns|scares|bothers) you|"
    "how (are|do) you feel(ing)? about|tell me (more )?about|what are you (most )?(worried|concerned)|"
    "what matters (most )?to you|what would you like|how has (this|it) been|what'?s your (biggest )?(worry|concern))",
    _FLAGS,
)
_SIGNPOSTING = re.compile(
    "(first(ly)?,? (i'?d|i would|let me|let'?s|we)|now (i'?d|i would|let me|let'?s)|next,? (i'?d|i would|let me|let'?s|we)|"
    "before we (finish|go|end)|to (sum|summari[sz]e)|let me (just )?summari[sz]e|so,? to recap|"
    "i'?d like to (talk|explain|go over|ask) (about|you)|moving on|let'?s (talk|move) (about|on))",
    _FLAGS,
)
_PURPOSE = re.compile(
    "(calling (about|because|regarding|to)|i'?m (calling|paging|ringing)|the reason (i'?m|for my) (calling|call)|"
    "i'?m (worried|concerned)|my concern is|i have a concern|i need (you|to)|i'?d like to (report|escalate|discuss)|"
    "(he|she|they)'?s? (deteriorating|getting worse)|i'?m not comfortable|urgent)",
    _FLAGS,
)
_REQUEST = re.compile(
    "(can you (please )?(come|see|review|assess|order|check|give|change|hold|stop|clarify|confirm|increase|decrease|call|look)|"
    "could you (please )?(come|see|review|assess|order|check|give|change|hold|stop|clarify|confirm|increase|decrease|call|look)|"
    "i need you to|i'?d like you to|would you (be able to |please )?(come|see|review|assess|order|check|give|change|hold|stop|clarify|confirm)|"
    "i'?m (asking|requesting)|i('d| would) like (an?|to request)|please (come|review|see|reassess|hold)|"
    "i need (an?|the) (order|review|reassignment|change)|can we (hold|stop|change|reassign|get))",
    _FLAGS,
)
_READ_BACK = re.compile(
    "(read (it |that |this )?back|let me repeat|let me confirm|to confirm|just to confirm|confirming|i'?ll repeat|"
    "so that'?s|so you want|so,? to be clear|you'?d like me to|you want me to|is that correct|is that right)",
    _FLAGS,
)
_URGENCY = re.compile(
    "(right now|now\\b|right away|immediately|urgent(ly)?|as soon as possible|asap|stat\\b|within (the next )?\\d+|"
    "within (the next )?(ten|fifteen|five|twenty|thirty) minutes|straight away|can'?t wait)",
    _FLAGS,
)
_SAFETY_LANGUAGE = re.compile(
    "(i'?m (really |very )?concerned|i am (really |very )?concerned|i'?m (really |very )?uncomfortable|"
    "i am (really |very )?uncomfortable|safety (issue|concern|risk)|not safe|unsafe|i (don'?t|do not) feel (comfortable|safe)|"
    "i need (you )?to stop|we need to stop|i can'?t give (this|that|it))",
    _FLAGS,
)
_STAR_RESULT = re.compile(
    "(as a result|the (result|outcome) was|in the end|resulted in|which led to|that led to|i learned|"
    "i learnt|what i learned|the patient (was|recovered|went)|afterwards|since then)",
    _FLAGS,
)
_ASKED_QUESTION = re.compile(
    "(can i ask|could i ask|i('d| would) like to ask|may i ask|what (does|do|is|are|would|kind)|how (does|do|is|are|many|long)|"
    "do you (have|offer)|is there|are there|\\?)",
    _FLAGS,
)


def word_count(text: str) -> int:
    return len(_WORD.findall(text or ""))


def _count_phrase(lower: str, phrase: str) -> int:
    return len(re.findall("\\b" + re.escape(phrase) + "\\b", lower, _FLAGS))


def _count_word(lower: str, word: str) -> int:
    return len(re.findall("(?<![\\w'])" + re.escape(word) + "(?![\\w'])", lower, _FLAGS))


def infer_counterpart(task_family: str) -> str:
    """The counterpart a case omitted, inferred from its family (older cases predate the field)."""
    family = str(task_family or "").strip()
    if family in (_FAMILY_HANDOVER, _FAMILY_SPEAK_UP):
        return "physician"
    if family == _FAMILY_INTERVIEW:
        return "interviewer"
    return "patient"


def find_unexplained_jargon(learner_turns: Iterable[str]) -> list[JargonHit]:
    """Jargon the learner used without explaining it, in first-seen order.

    A term counts as explained when the words right after it gloss it ("NPO,
    which means…") or the words right before it introduce it ("…we call it").
    """
    counts: dict[str, tuple[str, int]] = {}
    for turn in learner_turns:
        for regex, plain_phrase in JARGON:
            for match in regex.finditer(turn):
                # Kotlin: substring(0, first).takeLast(40) / substring(last + 1).take(30).
                before = turn[: match.start()][-40:] if match.start() else ""
                after = turn[match.end():][:30]
                if _EXPLAINED_AFTER.search(after) or _EXPLAINED_BEFORE.search(before):
                    continue
                term = match.group(0).lower()
                plain, seen = counts.get(term, (plain_phrase, 0))
                counts[term] = (plain, seen + 1)
    return [JargonHit(term, plain, count) for term, (plain, count) in counts.items()]


def analyze(
    transcript: Sequence[tuple[str, str]],
    task_family: str,
    counterpart: str,
    urgency: str = "",
) -> Result:
    """Run every applicable check over a transcript of ``(role, text)`` pairs.

    ``task_family`` is the case's ``nursing_task``; ``counterpart`` its
    ``counterpart`` (blank falls back to the family's default listener);
    ``urgency`` the case's ``urgency``, which only switches on the
    "made the urgency explicit" check for an urgent handover.
    """
    pairs = [(str(role or ""), str(text or "")) for role, text in transcript]
    learner_turns = [text.strip() for role, text in pairs if is_learner_role(role)]
    learner_turns = [text for text in learner_turns if text]
    counterpart_turns = [text.strip() for role, text in pairs if not is_learner_role(role)]
    counterpart_turns = [text for text in counterpart_turns if text]
    learner_text = " \n ".join(learner_turns)
    lower = learner_text.lower()
    opening = " ".join(learner_turns[:2]).lower()
    learner_words = word_count(learner_text)
    counterpart_words = sum(word_count(text) for text in counterpart_turns)

    family = str(task_family or "").strip()
    who = str(counterpart or "").strip().lower() or infer_counterpart(family)
    lay = who in LAY_COUNTERPARTS
    clinician = who in CLINICIAN_COUNTERPARTS
    interview = who == "interviewer" or family == _FAMILY_INTERVIEW
    oet = family == _FAMILY_OET

    jargon = find_unexplained_jargon(learner_turns) if lay and not interview else []
    softeners = {
        phrase: count
        for phrase, count in ((phrase, _count_phrase(lower, phrase)) for phrase in _SOFTENERS)
        if count > 0
    }

    checks: list[Check] = []
    if not learner_turns:
        return Result((), (), {}, 0, counterpart_words)

    if not interview:
        introduced = bool(_INTRODUCTION.search(opening))
        checks.append(Check(
            id="introduced_self",
            label="Introduced yourself and your role",
            passed=introduced,
            detail="You said who you are at the start." if introduced
            else "Your first lines did not say who you are.",
            tip="\"Hi, this is Mina, the nurse on 5 West, calling about Mr. Lee in room 12.\"" if clinician
            else "\"Hello, my name is Mina, I'm one of the nurses looking after you today.\"",
        ))

    if lay and not interview:
        teach_back = bool(_TEACH_BACK.search(lower))
        closed_check = bool(_CLOSED_UNDERSTANDING.search(lower))
        if teach_back:
            detail = "You asked them to explain or show it back."
        elif closed_check:
            detail = "You only asked a yes/no check (\"Do you understand?\") — people say yes even when they don't."
        else:
            detail = "You never checked what they understood."
        checks.append(Check(
            id="checked_understanding",
            label="Checked understanding with teach-back",
            passed=teach_back,
            detail=detail,
            tip="\"Just so I know I explained it clearly, can you tell me in your own words what you'll do at home?\"",
        ))
        empathy = bool(_EMPATHY.search(lower))
        checks.append(Check(
            id="acknowledged_feelings",
            label="Acknowledged their feelings",
            passed=empathy,
            detail="You named or validated their worry." if empathy
            else "No explicit acknowledgement of how they feel.",
            tip="\"It sounds like you're really worried about this — that's completely understandable.\"",
        ))
        invited = bool(_INVITE_QUESTIONS.search(lower))
        checks.append(Check(
            id="invited_questions",
            label="Invited their questions",
            passed=invited,
            detail="You gave them room to ask." if invited else "You did not invite questions.",
            tip="\"What questions do you have for me?\" (open) works better than \"Any questions?\"",
        ))
        checks.append(Check(
            id="plain_language",
            label="Used plain language (no unexplained jargon)",
            passed=not jargon,
            detail="No unexplained medical jargon found." if not jargon
            else "Unexplained: " + ", ".join(hit.term for hit in jargon),
            tip=f"Say \"{jargon[0].plain}\" instead of \"{jargon[0].term}\"." if jargon
            else "Keep explaining terms the moment you use them: \"…your blood pressure is low, which means…\"",
        ))

    if oet:
        open_question = bool(_OPEN_PERSPECTIVE.search(lower))
        checks.append(Check(
            id="explored_perspective",
            label="Explored their perspective with an open question",
            passed=open_question,
            detail="You asked what they know, think, or worry about." if open_question
            else "No open question about their own view or worry.",
            tip="\"What have you been told so far?\" / \"What worries you most about this?\"",
        ))
        signposted = bool(_SIGNPOSTING.search(lower))
        checks.append(Check(
            id="signposted",
            label="Signposted the structure",
            passed=signposted,
            detail="You told them where the conversation was going." if signposted
            else "Topic changes came without a signpost.",
            tip="\"First I'd like to find out…, then I'll explain…\" / \"Before we finish, let me summarise.\"",
        ))
        total_words = learner_words + counterpart_words
        if total_words > 0:
            share = learner_words / total_words
            balanced = 0.40 <= share <= 0.75
            if share > 0.75:
                verdict = "That is a lecture — OET rewards letting the patient talk."
            elif share < 0.40:
                verdict = "The patient did most of the talking — lead the conversation more."
            else:
                verdict = "A good balance."
            checks.append(Check(
                id="balanced_talk",
                label="Balanced the conversation",
                passed=balanced,
                # Kotlin `(share * 100).toInt()` truncates; it does not round.
                detail=f"You spoke {int(share * 100)}% of the words. " + verdict,
                tip="Aim for roughly half to two thirds of the talking; pause after each chunk of information.",
            ))

    if clinician and family != _FAMILY_INTERVIEW:
        purpose = bool(_PURPOSE.search(opening))
        checks.append(Check(
            id="purpose_up_front",
            label="Stated why you're calling up front",
            passed=purpose,
            detail="The reason for the call came in your first lines." if purpose
            else "The reason for the call was not in your first two turns.",
            tip="\"I'm calling because I'm worried about his blood pressure — it's dropped over the last two hours.\"",
        ))
        request = bool(_REQUEST.search(lower))
        checks.append(Check(
            id="specific_request",
            label="Made a specific request",
            passed=request,
            detail="You asked for something concrete." if request
            else "You never said exactly what you need them to do.",
            tip="\"I need you to come and see him in the next 15 minutes.\"",
        ))
        read_back = bool(_READ_BACK.search(lower))
        checks.append(Check(
            id="closed_loop",
            label="Closed the loop (read-back / confirm)",
            passed=read_back,
            detail="You confirmed what was agreed." if read_back
            else "You did not read back or confirm the plan.",
            tip="\"Let me read that back: … Is that correct?\"",
        ))
        if family == _FAMILY_HANDOVER and str(urgency or "").strip().lower() == "urgent":
            urgent = bool(_URGENCY.search(lower))
            checks.append(Check(
                id="urgency_explicit",
                label="Made the urgency explicit",
                passed=urgent,
                detail="You said how soon you need them." if urgent
                else "You left the urgency for them to guess.",
                tip="\"I need you now\" / \"within the next 15 minutes\" — not \"when you get a chance\".",
            ))

    if family == _FAMILY_SPEAK_UP:
        cus = bool(_SAFETY_LANGUAGE.search(lower))
        checks.append(Check(
            id="safety_language",
            label="Used clear safety language (CUS)",
            passed=cus,
            detail="You named the concern as a safety issue." if cus
            else "You never named it as a concern or safety issue.",
            tip="\"I'm concerned… I'm uncomfortable… this is a safety issue.\"",
        ))
        total = sum(softeners.values())
        per_hundred = total * 100.0 / learner_words if learner_words > 0 else 0.0
        sorry = softeners.get("sorry", 0)
        calm = per_hundred <= 4.0 and sorry < 3
        if not softeners:
            softener_detail = "No apologising or hedging."
        else:
            # sortedByDescending is stable, as is sorted(): ties keep _SOFTENERS order.
            top = sorted(softeners.items(), key=lambda item: -item[1])[:4]
            softener_detail = ", ".join(f"\"{phrase}\" ×{count}" for phrase, count in top)
        checks.append(Check(
            id="softeners",
            label="Kept apologies and hedges in check",
            passed=calm,
            detail=softener_detail,
            tip="Replace \"Sorry, maybe it's just me, but…\" with \"I'm concerned about this order.\"",
        ))

    if interview:
        i_count = (_count_word(lower, "i") + _count_word(lower, "i'm")
                   + _count_word(lower, "i've") + _count_word(lower, "my"))
        we_count = (_count_word(lower, "we") + _count_word(lower, "we're")
                    + _count_word(lower, "we've") + _count_word(lower, "our"))
        checks.append(Check(
            id="first_person",
            label="Talked about your own actions",
            passed=i_count >= we_count,
            detail=f"\"I\"-words ×{i_count} vs \"we\"-words ×{we_count}.",
            tip="Interviewers score what YOU did: \"I noticed…, I escalated…, I taught…\"",
        ))
        result = bool(_STAR_RESULT.search(lower))
        checks.append(Check(
            id="star_result",
            label="Finished your stories with a result",
            passed=result,
            detail="You closed with an outcome or lesson." if result
            else "Your examples stopped before the outcome.",
            tip="\"As a result, … and what I learned was …\"",
        ))
        asked = bool(_ASKED_QUESTION.search(" ".join(learner_turns[-3:]).lower()))
        checks.append(Check(
            id="asked_question",
            label="Asked the interviewer a question",
            passed=asked,
            detail="You asked about the role or team." if asked else "You did not ask anything back.",
            tip="\"What does orientation look like for internationally educated nurses on this unit?\"",
        ))
        substantive = [turn for turn in learner_turns if word_count(turn) >= 8]
        # Integer division, as in Kotlin (Int / Int).
        average = sum(word_count(turn) for turn in substantive) // len(substantive) if substantive else 0
        if average < 40:
            length_verdict = "Too short to show a real example."
        elif average > 220:
            length_verdict = "Long enough to lose the interviewer — tighten to 1–2 minutes."
        else:
            length_verdict = "About right (roughly 1–2 minutes each)."
        checks.append(Check(
            id="answer_length",
            label="Gave full-length answers",
            passed=40 <= average <= 220,
            detail=f"Your answers averaged {average} words. " + length_verdict,
            tip="A behavioural answer: ~1 sentence Situation/Task, most of it Action, 1–2 sentences Result.",
        ))

    return Result(tuple(checks), tuple(jargon), softeners, learner_words, counterpart_words)
