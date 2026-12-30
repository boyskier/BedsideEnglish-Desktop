"""LOG-01 — "Open Book", the answer sheet for a learner who cannot name the disease.

Port of Android ``analysis/OpenBookEngine.kt``.

A preclinical student who hears "substernal chest pain radiating to the left arm"
has no idea what to ask next, so an open microphone in an encounter is not a
speaking exercise for them — it is a wall. Open Book removes the *clinical* load
so the *language* load is the only one left: it names the diagnosis and lists
what that diagnosis obliges you to ask about.

The reveal is staged rather than dumped, because a whole answer sheet on screen
turns the encounter into reading practice. Each step is a separate deliberate
tap, and the highest one reached is reported to the post-session analysis via
``practice_aids`` — which LOG-21 taught the evaluator to read.

Pure logic: no Tk, no network, no LLM. A card is derived from the case JSON, so
it costs nothing and works offline.

:class:`~app.analysis.open_book.OpenBookMicPolicy` lives in :mod:`app.analysis.open_book`
— LOG-02 needed it first (see that module's header).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence

from app.analysis import coverage_engine
from app.analysis.open_book import OpenBookMicPolicy

#: The blank a derived frame line leaves for the learner to fill.
BLANK = "___"

#: Longest chart note worth showing; past this it stops being a glance and
#: becomes reading.
CHART_NOTE_MAX = 180


class OpenBookLevel(Enum):
    """How far the *diagnosis* half of the answer sheet is open."""

    HIDDEN = 0
    #: A few candidate diagnoses, the real one among them.
    SHORTLIST = 1
    #: The answer, plus a one-line explanation.
    DIAGNOSIS = 2
    #: What this diagnosis obliges you to ask about.
    CHECKLIST = 3
    #: The English sentence for each of those, ready to say aloud.
    SCRIPT = 4

    @property
    def step(self) -> int:
        return self.value

    @classmethod
    def of(cls, step: int) -> "OpenBookLevel":
        best = cls.HIDDEN
        for entry in cls:
            if entry.value <= step:
                best = entry
        return best


class ClosingLevel(Enum):
    """How far the *closing* half is open.

    Deliberately a second, independent ladder rather than levels 5 and 6 of
    :class:`OpenBookLevel`. A learner who worked the whole history out unaided
    and then froze on "so what do I do now, doctor?" would otherwise have to tap
    through the diagnosis, the checklist and the model questions — help they
    neither wanted nor received — to reach the one thing they were stuck on, and
    the session would then report itself as maximally scaffolded.
    """

    HIDDEN = 0
    #: The four moves a closing has to make, and what each one has to achieve.
    FRAME = 1
    #: The English sentence for each move, ready to say aloud.
    SCRIPT = 2

    @property
    def step(self) -> int:
        return self.value

    @classmethod
    def of(cls, step: int) -> "ClosingLevel":
        best = cls.HIDDEN
        for entry in cls:
            if entry.value <= step:
                best = entry
        return best


class ClosingMove(Enum):
    """The four moves every consultation closing makes, in the order made.

    The sequence is fixed on purpose. Across the whole case library the
    *content* of a closing changes completely while the *shape* does not, which
    makes the shape the part worth teaching: a learner who owns these four moves
    can close any encounter, including one whose medicine they only half
    understand.
    """

    #: Name the problem, then say what it means in words the patient uses.
    EXPLAIN = "explain"
    #: One concrete next step, and what it will tell you.
    PLAN = "plan"
    #: What would make this urgent, and exactly what to do about it.
    SAFETY_NET = "safety_net"
    #: Hand the explaining back to the patient to check it landed.
    TEACH_BACK = "teach_back"

    @property
    def key(self) -> str:
        return self.value

    @classmethod
    def of(cls, key: str) -> "ClosingMove | None":
        target = (key or "").strip().lower()
        for entry in cls:
            if entry.value == target:
                return entry
        return None


@dataclass(frozen=True)
class ClosingLine:
    """One line of the closing script.

    ``say`` is what the learner says. ``point`` is a short coaching note on what
    the line has to achieve, so the FRAME step is usable on its own — the learner
    tries their own wording first and only then reveals the model sentence.

    ``chart_note`` is the case's own clinical text for this move, shown *as a
    contrast, never as a script*. Case plans are written in chart register
    ("Aggressive IV hydration with Normal Saline, check CK and urine pH");
    repeating that at a patient is the single most common register mistake this
    app's learners make, and the gap between the two columns is the lesson. The
    UI must always label it as something not to say aloud.
    """

    move: ClosingMove
    say: str
    point: str | None = None
    chart_note: str | None = None

    @property
    def has_blank(self) -> bool:
        return BLANK in self.say


@dataclass(frozen=True)
class OpenBookClosing:
    lines: list[ClosingLine] = field(default_factory=list)
    #: True when a ``teaching.closing`` block supplied the content.
    authored: bool = False

    def lines_for(self, move: ClosingMove) -> list[ClosingLine]:
        return [line for line in self.lines if line.move == move]

    @property
    def moves(self) -> list[ClosingMove]:
        return [move for move in ClosingMove
                if any(line.move == move for line in self.lines)]


@dataclass(frozen=True)
class OpenBookAidsUsed:
    """How much help a finished session actually had, for the feedback badge.

    Three numbers rather than one because they mean three different things, and
    a learner reading their own history months later deserves to see which.
    """

    level: int = 0
    closing_level: int = 0
    briefed: bool = False

    @property
    def any(self) -> bool:
        return self.level > 0 or self.closing_level > 0 or self.briefed


@dataclass(frozen=True)
class OpenBookAsk:
    """One thing this diagnosis obliges the learner to ask about.

    Deliberately the same ``{objective, say}`` core shape as a case's
    ``objective_cues``, so authored cue lists feed Open Book without conversion
    and the guided-cue engine keeps working unchanged.
    """

    objective: str
    say: str | None = None
    #: History domains that satisfy this row, from ``history_domains.json``.
    domains: list[str] = field(default_factory=list)
    #: Words that count as having asked this, when no domain covers it. Without
    #: them a row like "Exertional trigger" would only tick if the learner said
    #: "exertional" — exactly the word a beginner will not use.
    keywords: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class OpenBookCard:
    """Everything Open Book can show for one case, built once per session."""

    case_id: str
    diagnosis: str
    one_liner: str | None
    shortlist: list[str]
    must_ask: list[OpenBookAsk]
    red_flags: list[str]
    closing: OpenBookClosing | None
    authored: bool

    @property
    def has_shortlist(self) -> bool:
        """A one-item shortlist would just be the answer."""
        return len(self.shortlist) >= 2

    @property
    def has_closing(self) -> bool:
        return self.closing is not None and bool(self.closing.lines)

    @property
    def max_level(self) -> OpenBookLevel:
        """The deepest level this particular case can actually serve."""
        if any(ask.say and ask.say.strip() for ask in self.must_ask):
            return OpenBookLevel.SCRIPT
        if self.must_ask:
            return OpenBookLevel.CHECKLIST
        return OpenBookLevel.DIAGNOSIS

    @property
    def first_level(self) -> OpenBookLevel:
        return OpenBookLevel.SHORTLIST if self.has_shortlist else OpenBookLevel.DIAGNOSIS

    def next_level(self, current: OpenBookLevel) -> OpenBookLevel | None:
        if current == OpenBookLevel.HIDDEN:
            return self.first_level
        ceiling = self.max_level.step
        for entry in OpenBookLevel:
            if current.step < entry.step <= ceiling:
                return entry
        return None

    def next_closing_level(self, current: ClosingLevel) -> ClosingLevel | None:
        if not self.has_closing:
            return None
        for entry in ClosingLevel:
            if entry.step > current.step:
                return entry
        return None


# ── case-library text shapes ────────────────────────────────────────────────

#: Lead-ins the generated case library wraps its diagnoses in. Stripped so the
#: card shows "Primary Hypothyroidism" rather than "Clinical presentation highly
#: suggestive of Primary Hypothyroidism." — the sentence form is written for an
#: examiner, not for a stuck student.
_ASSESSMENT_LEAD_INS = [
    re.compile(r"^clinical\s+presentation\s+(?:is\s+)?highly\s+suggestive\s+of\s+", re.I),
    re.compile(r"^clinical\s+presentation\s+(?:is\s+)?(?:suggestive|consistent)\s+(?:of|with)\s+", re.I),
    re.compile(r"^condition\s+highly\s+suspicious\s+for\s+", re.I),
    re.compile(r"^(?:presentation|findings|picture)\s+(?:is\s+|are\s+)?(?:most\s+)?consistent\s+with\s+", re.I),
    re.compile(r"^(?:highly\s+)?suspicious\s+for\s+", re.I),
    re.compile(r"^(?:most\s+)?likely\s+diagnosis\s*:\s*", re.I),
    re.compile(r"^(?:impression|assessment)\s*:\s*", re.I),
]

#: Library cases whose assessment is a placeholder ("Condition within cardiology
#: scope.") name no disease at all, so they get no card rather than a card that
#: says nothing.
_PLACEHOLDER_ASSESSMENT = re.compile(r"^condition\s+within\s+.*\s+scope\.?$", re.I)

#: Hand-written cases append their differential as "… DDx: STEMI, NSTEMI, …".
_DDX_MARKER = re.compile(r"\bDD?x\b\s*:\s*", re.I)

_PLAN_LEAD_IN = re.compile(
    r"^[^:.]{0,120}?\b(?:plan|protocol|management|approach|regimen)\b[^:]{0,120}?:\s*", re.I)

_PLAN_HEADER_SENTENCE = re.compile(
    r"^(?:evidence-based\s+)?[^.:]{0,120}?\b(?:plan|protocol|management|approach|regimen)\b"
    r"[^.:]{0,40}?\bfor\b[^.:]{0,160}$", re.I)

#: A numbered-step marker left dangling when the first sentence is cut before
#: "1. Do the thing".
_TRAILING_ENUMERATOR = re.compile(r"[\s:.-]*\b\d{1,2}$")

#: Splits on a period that genuinely ends a sentence — not "2.0 g/dL", "q6h." or
#: "S. aureus".
_SENTENCE_END = re.compile(r"\.(?=\s+[A-Z(0-9]|\s*$)")

_DIAGNOSIS_SENTENCE_END = re.compile(r"\.(?=\s+[A-Z(]|\s*$)")

#: Generated-library boilerplate carrying no case-specific instruction.
_PLAN_BOILERPLATE = [
    re.compile(r"\bConsult specialist if symptoms worsen\.?", re.I),
    re.compile(r"\bRefer to specialty team and provide comprehensive patient counseling\.?", re.I),
    re.compile(r"\bCounsel patient\.?", re.I),
]

#: Part of the library was generated by a model that stuttered "right now" into
#: almost every clause. Left in, a chart note reads as broken English to a
#: learner being asked to study the register.
_PLAN_FILLER = re.compile(r"\s+right now\b", re.I)

#: Trailing qualifiers a case appends to a red flag to explain it to the
#: *reader*. The reason belongs in the learner's head, not in the sentence they
#: say to the patient.
_RED_FLAG_RATIONALE = re.compile(r"\s*[—–-]{1,2}\s*[^—–]*$")

#: Hedges an examiner writes and a doctor does not say ("ACS until proven
#: otherwise", "Suspected Biliary Colic"). Removed only from the spoken sentence.
_EXAMINER_HEDGE = re.compile(
    r"^suspected\s+|\s*,?\s*until proven otherwise\.?$", re.I)


def is_supported_mode(mode: str) -> bool:
    """Open Book answers "what is wrong with this patient, and what does that
    make me ask?", which only means anything in a clinical encounter."""
    return mode == "encounter"


def card_for(case_json: str | Mapping[str, Any]) -> OpenBookCard | None:
    """The card for a case, or ``None`` when it has no diagnosis to reveal.

    A null card hides the entry point entirely — better than a button that opens
    onto nothing.
    """
    root = _as_dict(case_json)
    if root is None:
        return None
    teaching = root.get("teaching") if isinstance(root.get("teaching"), Mapping) else None
    reference_soap = root.get("reference_soap")
    assessment = ""
    plan = ""
    if isinstance(reference_soap, Mapping):
        assessment = _opt_str(reference_soap, "assessment")
        plan = _opt_str(reference_soap, "plan")

    diagnosis = (_opt_str(teaching or {}, "diagnosis").strip()
                 or (extract_diagnosis(assessment) or ""))
    if not diagnosis:
        return None

    differentials = _string_list(teaching or {}, "differentials") or extract_differentials(assessment)
    must_ask = _asks_from((teaching or {}).get("must_ask")) or _asks_from(root.get("objective_cues"))
    one_liner = _opt_str(teaching or {}, "one_liner").strip() or None
    red_flags = _string_list(teaching or {}, "red_flags")
    case_id = _opt_str(root, "id")

    authored_closing = (teaching or {}).get("closing")
    return OpenBookCard(
        case_id=case_id,
        diagnosis=diagnosis,
        one_liner=one_liner,
        shortlist=shortlist_for(case_id, diagnosis, differentials),
        must_ask=must_ask,
        red_flags=red_flags,
        closing=closing_from(
            authored_closing if isinstance(authored_closing, Mapping) else None,
            diagnosis=diagnosis,
            one_liner=one_liner,
            red_flags=red_flags,
            plan=plan,
        ),
        authored=teaching is not None,
    )


def closing_from(
    authored_closing: Mapping[str, Any] | None,
    diagnosis: str,
    one_liner: str | None,
    red_flags: Sequence[str],
    plan: str,
) -> OpenBookClosing:
    """The authored ``teaching.closing`` block when the case ships one, else derived.

    The derivation is deliberately conservative about *content*. A case's
    ``reference_soap.plan`` is written for a chart — "Implement Permissive
    Hypotension (maintain systolic BP 80-90)" — and mechanically rewriting that
    into a sentence aimed at a patient would produce both bad English and, far
    worse, a preclinical learner reciting management they do not understand to
    someone playing a frightened patient.

    So the derived script supplies the part that is always safe and always the
    same — the four moves and the English that carries them — and leaves the
    case-specific clinical content as a blank the learner fills. The chart text
    rides along on ``chart_note`` as the thing *not* to say.
    """
    if authored_closing is not None:
        lines = [line for move in ClosingMove
                 for line in _closing_lines_from(authored_closing, move)]
        if lines:
            return OpenBookClosing(lines=lines, authored=True)

    spoken_diagnosis = _EXAMINER_HEDGE.sub("", diagnosis.strip()).strip() or diagnosis
    lines = [
        ClosingLine(
            move=ClosingMove.EXPLAIN,
            say=f"Based on what you've told me, I think this is {spoken_diagnosis}.",
        ),
        ClosingLine(
            move=ClosingMove.EXPLAIN,
            say=f"In plain words, that means {BLANK}.",
            point="Explain what the diagnosis means in everyday, patient-friendly English.",
            chart_note=one_liner,
        ),
        ClosingLine(
            move=ClosingMove.PLAN,
            say=f"The next step is {BLANK}, and that will tell us more.",
            chart_note=chart_plan_note(plan),
        ),
        ClosingLine(move=ClosingMove.PLAN, say="Does that sound alright to you?"),
    ]

    flag = next((spoken for spoken in (spoken_red_flag(f) for f in red_flags) if spoken), None)
    lines.append(ClosingLine(
        move=ClosingMove.SAFETY_NET,
        say=(f"If you get {flag}, don't wait — come back, or go straight to the "
             "emergency department.") if flag else
            ("If it gets worse, or anything worries you, come back, or go straight to the "
             "emergency department."),
    ))
    lines.append(ClosingLine(
        move=ClosingMove.TEACH_BACK,
        say=("Just so I know I've explained it clearly — how would you tell your family what "
             "we found today?"),
    ))
    return OpenBookClosing(lines=lines, authored=False)


def chart_plan_note(plan: str) -> str | None:
    """Cut a ``reference_soap.plan`` down to a chart note worth glancing at.

    Lead-in dropped, generated boilerplate and "right now" filler removed, first
    sentence only, length capped. ``None`` when nothing usable survives.
    """
    text = _PLAN_LEAD_IN.sub("", (plan or "").strip(), count=1)
    for boilerplate in _PLAN_BOILERPLATE:
        text = boilerplate.sub("", text)
    text = _PLAN_FILLER.sub("", text).strip()
    if not text:
        return None

    # Walk past any leading sentence that only restates the case back at itself,
    # so a plan starting "Evidence-based … protocol for Bell's Palsy." yields the
    # instruction after it rather than a heading the learner already knows.
    while True:
        end = _SENTENCE_END.search(text)
        first = (text if end is None else text[:end.start()]).strip()
        if end is None or not _PLAN_HEADER_SENTENCE.fullmatch(first):
            text = first
            break
        text = text[end.end():].strip()
        if not text:
            return None

    text = _TRAILING_ENUMERATOR.sub("", text).strip().rstrip(".,;:").strip()
    if len(text) < 8:
        return None
    if len(text) <= CHART_NOTE_MAX:
        return text
    clipped = text[:CHART_NOTE_MAX]
    head, sep, _ = clipped.rpartition(" ")
    return (head if sep else clipped).rstrip(",;") + "…"


def spoken_red_flag(red_flag: str) -> str | None:
    """An authored red flag made sayable mid-sentence.

    The reader-facing rationale is dropped and the first letter lowercased so it
    reads as a clause — but only for an ordinary word: "ECG changes" and "BP over
    180" must keep their caps.
    """
    text = _RED_FLAG_RATIONALE.sub("", (red_flag or "").strip()).strip().rstrip(".,;")
    if len(text) < 3:
        text = (red_flag or "").strip().rstrip(".,;")
    if len(text) < 3:
        return None
    if len(text) > 1 and text[0].isupper() and text[1].islower():
        text = text[0].lower() + text[1:]
    return text


def should_hold_mic(
    policy: OpenBookMicPolicy,
    level: OpenBookLevel,
    closing_level: ClosingLevel,
) -> bool:
    """Whether the sheet should be holding the microphone muted right now.

    Pure so the UI can simply re-apply it whenever a level changes, rather than
    deciding once at open time and leaving the learner muted through the half of
    the sheet they are supposed to be reading out loud.
    """
    if policy == OpenBookMicPolicy.NEVER:
        return False
    if policy == OpenBookMicPolicy.ALWAYS:
        return True
    return (level.step < OpenBookLevel.CHECKLIST.step
            and closing_level == ClosingLevel.HIDDEN)


def displayed_level(level: OpenBookLevel, briefed: bool) -> OpenBookLevel:
    """The level the sheet actually shows.

    A pre-visit briefing already revealed the checklist, so a briefed session
    reads at least at ``OpenBookLevel.CHECKLIST`` — and the mic hold must be
    judged on that, not on the in-visit reveal level, or a briefed learner is
    muted while reading aloud. (Android 2c391462.)
    """
    if briefed and level.step < OpenBookLevel.CHECKLIST.step:
        return OpenBookLevel.CHECKLIST
    return level


def should_gate_briefing(
    card_available: bool,
    already_briefed: bool,
    has_seed_transcript: bool,
    uses_live_microphone: bool,
) -> bool:
    """Whether setup must pause for the practice-focus choice before going live."""
    return (card_available and not already_briefed
            and not has_seed_transcript and uses_live_microphone)


def should_leave_mic_unmanaged(mic_muted: bool, held_by_open_book: bool) -> bool:
    """A pre-existing manual mute means Open Book must not claim the mic."""
    return mic_muted and not held_by_open_book


def remembered_level_after_reveal(previous: int, revealed: int) -> int:
    """Per-specialty memory describes the latest reveal, not the deepest ever."""
    return OpenBookLevel.of(revealed).step


def extract_diagnosis(assessment: str) -> str | None:
    """Pull the disease name out of a ``reference_soap.assessment``.

    The library writes assessments three ways — a templated lead-in, a bare
    diagnosis, and a hand-written "X until proven otherwise. DDx: …" — so this
    strips the lead-in, drops anything from the differential marker onward, and
    keeps the first sentence.
    """
    text = (assessment or "").strip()
    if not text or _PLACEHOLDER_ASSESSMENT.fullmatch(text):
        return None
    for lead in _ASSESSMENT_LEAD_INS:
        stripped = lead.sub("", text, count=1)
        if stripped != text:
            text = stripped.strip()
            break
    match = _DDX_MARKER.search(text)
    if match:
        text = text[:match.start()]
    end = _DIAGNOSIS_SENTENCE_END.search(text)
    if end:
        text = text[:end.start()]
    text = text.strip().rstrip(".,;:").strip()
    if len(text) < 3:
        return None
    return None if _PLACEHOLDER_ASSESSMENT.fullmatch(text) else text


def extract_differentials(assessment: str) -> list[str]:
    """The differential a hand-written assessment lists after "DDx:".

    Capped at four so level 1 stays a decision rather than a reading task.
    """
    match = _DDX_MARKER.search(assessment or "")
    if not match:
        return []
    tail = (assessment[match.end():]).split("\n")[0]
    out: list[str] = []
    for part in re.split(r"[,;]", tail):
        item = part.strip().rstrip(".").strip()
        if 3 <= len(item) <= 60 and item not in out:
            out.append(item)
        if len(out) >= 4:
            break
    return out


def shortlist_for(case_id: str, diagnosis: str, differentials: Sequence[str]) -> list[str]:
    """The level-1 candidate list, ordered by a stable hash of the case id.

    Ordering matters more than it looks. Appending the answer to the
    differentials would put it last every time and sorting alphabetically would
    leak it just as reliably; a per-case stable order means the learner has to
    actually reason about which one fits, and still sees the same list on every
    redraw and after a restart.
    """
    candidates: list[str] = []
    seen: set[str] = set()
    for raw in [diagnosis, *differentials]:
        item = (raw or "").strip()
        if not item:
            continue
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        candidates.append(item)
        if len(candidates) >= 4:
            break
    if len(candidates) < 2:
        return candidates
    return sorted(candidates, key=lambda item: _stable_order_key(case_id, item))


def must_ask_objectives(card: OpenBookCard) -> list[str]:
    """The level-3 checklist keys, in card order — how live ticks are stored."""
    return [ask.objective for ask in card.must_ask]


def rules_for(card: OpenBookCard) -> list[coverage_engine.ObjectiveRule]:
    """Compile the checklist into coverage rules so rows tick themselves off.

    Authored ``domains``/``keywords`` go through the coverage engine's authored
    path, which is what makes a row like "Exertional trigger" tick when the
    learner says "does it come on when you walk uphill". Rows that author neither
    fall back to content-word overlap with their own objective text — weaker, but
    never wrong in a way that matters here, since these ticks are a reading aid
    and are never graded.
    """
    rules: list[coverage_engine.ObjectiveRule] = []
    for ask in card.must_ask:
        if not ask.domains and not ask.keywords:
            rules.append(coverage_engine.rule_for(ask.objective))
            continue
        authored: dict[str, Any] = {
            "domains": list(ask.domains),
            "keywords": list(ask.keywords),
        }
        # Any one of the listed domains is enough: a row names the places an
        # answer could come from, not a set the learner must exhaust.
        if ask.domains:
            authored["min_domains"] = 1
        # Likewise one recognisable word is the signal — a beginner will say
        # "walking", not the whole authored vocabulary.
        if ask.keywords:
            authored["min_keywords"] = 1
        rules.append(coverage_engine.rule_for(ask.objective, authored))
    return rules


def aids_used(level: int, closing_level: int, briefed: bool) -> OpenBookAidsUsed:
    """The `practice_aids` numbers LOG-21's prompt block reads."""
    return OpenBookAidsUsed(
        level=max(0, int(level or 0)),
        closing_level=max(0, int(closing_level or 0)),
        briefed=bool(briefed),
    )


def practice_aids_payload(used: OpenBookAidsUsed) -> dict[str, Any]:
    """``practice_aids`` entries for the analysis prompt, or ``{}`` when unaided.

    Written in the keys `prompt_builder` already reads, so an Open Book session
    reports itself without either side learning a new vocabulary.
    """
    if not used.any:
        return {}
    payload: dict[str, Any] = {}
    if used.briefed:
        payload["briefed"] = True
    if used.level > 0:
        payload["sections_revealed"] = used.level
    if used.closing_level > 0:
        payload["closing_revealed"] = used.closing_level
    return payload


# ── internals ────────────────────────────────────────────────────────────────
def _closing_lines_from(root: Mapping[str, Any], move: ClosingMove) -> list[ClosingLine]:
    """One move's authored lines, accepting either a single object or an array."""
    raw = root.get(move.key)
    if isinstance(raw, Mapping):
        entries: list[Any] = [raw]
    elif isinstance(raw, list):
        entries = [item for item in raw if isinstance(item, Mapping)]
    else:
        entries = []
    lines: list[ClosingLine] = []
    for entry in entries:
        say = _opt_str(entry, "say").strip()
        if not say:
            continue
        lines.append(ClosingLine(
            move=move,
            say=say,
            point=_opt_str(entry, "point").strip() or None,
            chart_note=_opt_str(entry, "chart_note").strip() or None,
        ))
    return lines


def _stable_order_key(seed: str, item: str) -> int:
    """Deterministic, platform-independent ordering key.

    Kotlin's own `hashCode` would do, but pinning the arithmetic keeps the
    expectations stable if that ever changes — and the 32-bit wrap has to be
    reproduced, or a long case id orders differently in Python than in Kotlin.
    """
    hash_value = 17
    for char in f"{seed}|{item.lower()}":
        hash_value = (hash_value * 31 + ord(char)) & 0xFFFFFFFF
    if hash_value >= 0x80000000:
        hash_value -= 0x100000000
    return hash_value


def _asks_from(array: Any) -> list[OpenBookAsk]:
    if not isinstance(array, list):
        return []
    asks: list[OpenBookAsk] = []
    for entry in array:
        if not isinstance(entry, Mapping):
            continue
        objective = _opt_str(entry, "objective").strip()
        if not objective:
            continue
        asks.append(OpenBookAsk(
            objective=objective,
            say=_opt_str(entry, "say").strip() or None,
            domains=_string_list(entry, "domains"),
            keywords=_string_list(entry, "keywords"),
        ))
    return asks


def _string_list(root: Mapping[str, Any], key: str) -> list[str]:
    raw = root.get(key)
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
    return out


def _opt_str(root: Mapping[str, Any], key: str) -> str:
    value = root.get(key)
    return value if isinstance(value, str) else ""


def _as_dict(case_json: str | Mapping[str, Any]) -> dict[str, Any] | None:
    if isinstance(case_json, Mapping):
        return dict(case_json)
    try:
        parsed = json.loads(case_json or "{}")
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


__all__ = [
    "BLANK",
    "CHART_NOTE_MAX",
    "ClosingLevel",
    "ClosingLine",
    "ClosingMove",
    "OpenBookAidsUsed",
    "OpenBookAsk",
    "OpenBookCard",
    "OpenBookClosing",
    "OpenBookLevel",
    "OpenBookMicPolicy",
    "aids_used",
    "card_for",
    "chart_plan_note",
    "closing_from",
    "displayed_level",
    "extract_differentials",
    "extract_diagnosis",
    "is_supported_mode",
    "must_ask_objectives",
    "practice_aids_payload",
    "remembered_level_after_reveal",
    "rules_for",
    "shortlist_for",
    "should_gate_briefing",
    "should_hold_mic",
    "should_leave_mic_unmanaged",
    "spoken_red_flag",
]
