"""A case's optional `sp_script`: the standardized-patient script shared by every track.

Port of Android's `analysis/SpScript.kt`.

It is authored once, in English, inside the case JSON (see the Android repo's
`docs/CASE_OPTIONAL_FIELDS.md`): the triage vitals, the facts the patient gives
when asked (pertinent positives and negatives), and the examination findings,
each keyed to a maneuver in `data/exam_maneuvers.json`. The English encounter
patient and the Korean CPX patient both read the same script, so fixing a case
fixes it everywhere.

Nothing here calls a model. Findings are revealed by matching a learner turn
against the maneuver vocabulary's trigger phrases, the same local and
deterministic way investigation results are released
(`investigation_results.py`); the voice model never chooses or invents a finding.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import Any, Iterable, Mapping, Sequence

from app.analysis import org_json as oj

CASE_KEY = "sp_script"
MANEUVER_ASSET = "exam_maneuvers.json"
RESPONSE_PAIN = "pain"


@dataclass(frozen=True)
class Vitals:
    temp_c: float | None = None
    heart_rate: int | None = None
    resp_rate: int | None = None
    blood_pressure: str = ""
    spo2: int | None = None

    @property
    def is_empty(self) -> bool:
        return (
            self.temp_c is None
            and self.heart_rate is None
            and self.resp_rate is None
            and not self.blood_pressure.strip()
            and self.spo2 is None
        )


@dataclass(frozen=True)
class Fact:
    topic: str
    answer: str


@dataclass(frozen=True)
class Finding:
    maneuver: str
    finding: str
    response: str

    @property
    def painful(self) -> bool:
        return self.response == RESPONSE_PAIN


@dataclass(frozen=True)
class Script:
    vitals: Vitals
    history: tuple[Fact, ...]
    exam: tuple[Finding, ...]

    @property
    def is_empty(self) -> bool:
        return self.vitals.is_empty and not self.history and not self.exam


@dataclass(frozen=True)
class Maneuver:
    id: str
    en: str
    ko: str
    triggers_en: tuple[str, ...]
    triggers_ko: tuple[str, ...]


# ── Parsing ───────────────────────────────────────────────────────────────────

def _positive_int(obj: Mapping[str, Any], key: str) -> int | None:
    value = oj.opt_int(obj, key, -1)
    return value if value > 0 else None


def parse(case: Mapping[str, Any] | str | None) -> Script | None:
    """The case's script, or None when it has none (or only an empty block).

    Accepts the case as a dict or as its JSON text (Kotlin's two `parse`
    overloads); unreadable text is None.
    """
    root = oj.parse_object(case)
    if root is None:
        return None
    block = oj.opt_object(root, CASE_KEY)
    if block is None:
        return None
    v = oj.opt_object(block, "vitals")
    if v is None:
        vitals = Vitals()
    else:
        temp = oj.opt_double(v, "temp_c")
        vitals = Vitals(
            temp_c=None if math.isnan(temp) else temp,
            heart_rate=_positive_int(v, "hr"),
            resp_rate=_positive_int(v, "rr"),
            blood_pressure=oj.opt_string(v, "bp").strip(),
            spo2=_positive_int(v, "spo2"),
        )
    history: list[Fact] = []
    for o in oj.objects(oj.opt_array(block, "history")):
        topic = oj.opt_string(o, "topic").strip()
        answer = oj.opt_string(o, "answer").strip()
        if topic and answer:
            history.append(Fact(topic, answer))
    exam: list[Finding] = []
    for o in oj.objects(oj.opt_array(block, "exam")):
        maneuver = oj.opt_string(o, "maneuver").strip()
        finding = oj.opt_string(o, "finding").strip()
        if maneuver and finding:
            exam.append(Finding(maneuver, finding, oj.opt_string(o, "response").strip().lower()))
    script = Script(vitals, tuple(history), tuple(exam))
    return None if script.is_empty else script


def script_of(scenario: Mapping[str, Any] | None) -> Script | None:
    """`PromptBuilder.spScriptOf`: the script of a scenario map.

    The block may be held as a dict or as JSON text (a case round-tripped through
    a string column).
    """
    if not isinstance(scenario, Mapping):
        return None
    raw = scenario.get(CASE_KEY)
    if raw is None:
        return None
    block = oj.parse_object(raw)
    if block is None:
        return None
    return parse({CASE_KEY: block})


def parse_maneuvers(text: Mapping[str, Any] | str | None) -> dict[str, Maneuver]:
    """The maneuver vocabulary (`{"maneuvers": [...]}`) by id, in file order."""
    root = oj.parse_object(text)
    rows = oj.opt_array(root, "maneuvers") if root is not None else None
    if rows is None:
        return {}
    found: dict[str, Maneuver] = {}
    for o in oj.objects(rows):
        maneuver_id = oj.opt_string(o, "id").strip()
        if not maneuver_id:
            continue
        en = oj.opt_string(o, "en").strip()
        found[maneuver_id] = Maneuver(
            id=maneuver_id,
            en=en or maneuver_id,
            ko=oj.opt_string(o, "ko").strip() or en or maneuver_id,
            triggers_en=tuple(oj.strings(oj.opt_array(o, "triggers_en"))),
            triggers_ko=tuple(oj.strings(oj.opt_array(o, "triggers_ko"))),
        )
    return found


def maneuvers_path() -> str:
    """`data/exam_maneuvers.json`, resolved next to the exe when frozen."""
    import config

    return os.path.join(config.DATA_DIR, MANEUVER_ASSET)


def load_maneuvers_text() -> str:
    """The vocabulary file's text, or "" when it is missing."""
    try:
        with open(maneuvers_path(), encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


def load_maneuvers() -> dict[str, Maneuver]:
    """The shipped maneuver vocabulary by id."""
    return parse_maneuvers(load_maneuvers_text())


# ── Detection ─────────────────────────────────────────────────────────────────

# A turn only counts as an examination when it also says the learner is doing
# something: "피부가 가려우세요?" names the skin but examines nothing, "피부를 좀
# 볼게요" does. Matching ignores spaces because Korean speech recognition splits
# and joins words unpredictably.
_KO_INTENT = (
    "진찰", "검사하", "검사를하", "확인하겠", "확인할게", "확인해보", "확인해볼", "볼게요", "볼께요", "보겠습니다",
    "보도록하", "만져", "만지겠", "눌러", "누르겠", "누를게", "두드", "들어보", "들어볼", "청진", "재볼", "재보겠",
    "재겠", "측정", "해보세요", "해주세요", "해보시겠", "해볼게", "보여주", "누워", "누우세요", "앉아", "앉으세요",
    "일어서", "따라해", "따라오", "움직여", "벌려", "감아", "떠보", "뻗어", "쥐어", "밀어", "당겨", "비춰", "비추",
    "쉬어보", "쉬어주", "쉬어볼", "들이마셔", "들이쉬", "내쉬어", "대볼게", "대보겠", "대겠",
)
_EN_INTENT = (
    "examine", "exam", "let me", "i'll", "i will", "i'm going to", "i am going to", "going to", "check", "listen",
    "feel", "press", "look", "take", "measure", "can you", "could you", "please",
)

# Java's `\s` is ASCII whitespace only; Python's would also swallow U+3000 etc.
_JAVA_SPACE = re.compile(r"[ \t\n\x0b\f\r]+")


def _squash(text: str) -> str:
    return _JAVA_SPACE.sub("", text.lower())


# Particles and fillers a learner may put between the words of a multi-word
# trigger ("폐를 청진", "가슴에 청진기", "폐 쪽 소리"). Only these may sit between
# the words, so a trigger still needs its own words in order.
_KO_JOINER = "(?:을|를|이|가|은|는|에|의|도|좀|쪽|에서|쪽에|쪽을|쪽도|부위|부위를|부분|부분을)?"


@lru_cache(maxsize=None)
def _ko_trigger_pattern(trigger: str) -> re.Pattern[str]:
    words = [w for w in _JAVA_SPACE.split(trigger.lower()) if w]
    return re.compile(_KO_JOINER.join(map(re.escape, words)))


def detect(turn: str, maneuvers: Iterable[Maneuver], korean: bool) -> list[str]:
    """Maneuver ids this learner turn performs, in vocabulary order."""
    if not turn or not turn.strip():
        return []
    if korean:
        text = _squash(turn)
        if not any(_squash(intent) in text for intent in _KO_INTENT):
            return []
        return [
            m.id for m in maneuvers
            if any(t.strip() and _ko_trigger_pattern(t).search(text) for t in m.triggers_ko)
        ]
    text = " " + _JAVA_SPACE.sub(" ", turn.lower()) + " "
    if not any(intent in text for intent in _EN_INTENT):
        return []
    return [
        m.id for m in maneuvers
        if any(t.strip() and t.lower() in text for t in m.triggers_en)
    ]


def findings_for(script: Script, maneuver_ids: Sequence[str]) -> list[Finding]:
    """The case's findings for `maneuver_ids`, in the order the learner performed them."""
    return [f for maneuver_id in maneuver_ids for f in script.exam if f.maneuver == maneuver_id]


# ── Prompt blocks ─────────────────────────────────────────────────────────────

_NEGATION = re.compile(r"\b(no|not|never|none|nothing|neither|nor|without|denies|denied)\b|n['’]t\b", re.I)
_LEADING_ANSWER = re.compile(r'^\s*(no|yes|nope|not really)\s*[,.;:!]\s*', re.I)
_LIST_SEPARATOR = re.compile(r',|;|\b(or|nor|and|but)\b', re.I)
_PERSPECTIVE_TOPIC = re.compile(
    r"\b(ideas?|concerns?|expectations?|hopes)\b"
    r"|\b(thoughts?|beliefs?|suspicions?|theor(y|ies))\s+(on|about|of)\s+(the\s+|his\s+|her\s+|my\s+)?(cause|illness|condition|diagnosis|problem|symptoms?)\b"
    r"|\b(main|biggest|patient'?s?|parent'?s?|parental|family'?s?|caregiver'?s?)\s+(worr(y|ies)|fears?)\b"
    r"|\b(patient'?s?|parent'?s?|parental|family'?s?)\s+(thoughts?|beliefs?|suspicions?)\b"
    r"|\bthoughts?\s+on\s+what\b|^(worries|fears)\b", re.I)
_CLINICAL_THOUGHTS = re.compile(r'suicid|self[- ]?harm|homicid', re.I)
EN_ABSENT_TAG = '(say each "no" only when the doctor names that item)'
EN_ABSENT_DEFAULT = (
    "Any symptom, illness, medicine, habit or exposure not listed here is something you do not have. "
    "If the doctor asks about one directly, answer just that one, briefly and naturally (\"No, I haven't.\", \"I don't smoke.\", \"Nothing like that.\"), "
    "never with a list of other things you don't have. If you truly would not know, say \"I'm not sure.\""
)
EN_PERSPECTIVE_TAG = '(only when the doctor asks exactly this)'


def lists_absent_facts(answer):
    return bool(_NEGATION.search(answer) and _LIST_SEPARATOR.search(_LEADING_ANSWER.sub('',answer,count=1)))


_SEGMENT_BREAK = re.compile(r"[.;!?]|\b(?:but|though|although|however|except|yet|while)\b", re.I | re.A)
# "can't / couldn't / won't" describe a symptom ("I can't sleep"), not an absent one.
_OPENING_NEGATION = re.compile(
    r"\b(no|not|never|none|nothing|neither|nor|denies|denied)\b|(?<!ca)(?<!could)(?<!wo)(?<!would)n['’]t\b", re.I | re.A)
# Things whose absence is itself a finding: "didn't help", "haven't eaten", "no vaccines", "can't remember".
_ABSENCE_IS_A_FINDING = re.compile(
    r"\b(help(s|ed|ing)?|work(s|ed|ing)?|improv\w*|better|reliev\w*|relief|able|unable|eat(s|en|ing)?|ate|drink(s|ing)?|drank|drunk|"
    r"sleep(s|ing)?|slept|urinat\w*|pee(d|ing)?|void(s|ed|ing)?|bowel movements?|stools?|poop\w*|pass(ed)? (gas|wind|stool|urine)|"
    r"periods?|menstrua\w*|vaccin\w*|immuni[sz]\w*|shots?|walk\w*|mov(e|ed|es|ing)|remember\w*|recall\w*|know|sure)\b", re.I | re.A)


def only_absent_facts(answer):
    """Whether a script answer only lists things that are absent.

    Deliberately narrow, because a row wrongly judged absent loses a real finding:
    it has to be a list, every sentence and every "but" part has to open with a
    negation, and nothing in it may be something whose absence is itself a finding.
    """
    if not lists_absent_facts(answer) or _ABSENCE_IS_A_FINDING.search(answer):
        return False
    segments = [s.strip() for s in _SEGMENT_BREAK.split(_LEADING_ANSWER.sub('', answer, count=1))]
    return all(
        _OPENING_NEGATION.search(" ".join(segment.split(',', 1)[0].split()[:5]))
        for segment in segments if any(c.isalpha() for c in segment)
    )


def is_patient_perspective(topic):
    return bool(_PERSPECTIVE_TOPIC.search(topic) and not _CLINICAL_THOUGHTS.search(topic))


def opening_statement(script):
    return next((f.answer for f in script.history if re.match(r'^\s*opening\b',f.topic,re.I)), None)


def english_patient_block(script: Script, maneuvers: Mapping[str, Maneuver] | None = None) -> str:
    """The scripted answers for the English standard patient.

    Appended to its hidden-information block; the persona's own brevity rules
    still decide how much of each answer is said.
    """
    maneuvers = maneuvers or {}
    out: list[str] = []
    # Rows that only list what is absent are left out: a live model recites a
    # matching row whole, and what it never sees it cannot volunteer.
    authored = [f for f in script.history if not re.match(r'^\s*opening\b',f.topic,re.I)]
    rows = [f for f in authored if is_patient_perspective(f.topic) or not only_absent_facts(f.answer)]
    if authored:
        out.append('\n\nYOUR ANSWERS — the facts of this case. They are your memories, not lines to read. ')
        out.append('Pick only the one fact the question asks about and say it briefly in your own casual words; a line that holds several facts is never said whole. ')
        out.append('Never contradict these facts or invent symptoms.\n')
        out.append(f'- {EN_ABSENT_DEFAULT}\n')
        out.append(f'- {EN_ABSENT_TAG}: the things this line says you do not have are each said only when the doctor names that item, and only that item.\n')
        out.append(f'- {EN_PERSPECTIVE_TAG}: your own thoughts, worries or hopes. Say it only when the doctor asks exactly that.\n')
        for fact in rows:
            tag = EN_PERSPECTIVE_TAG if is_patient_perspective(fact.topic) else EN_ABSENT_TAG if lists_absent_facts(fact.answer) else ''
            out.append(f"- {fact.topic}: {fact.answer}" + (' '+tag if tag else '') + '\n')
    if script.exam:
        out.append("\nPHYSICAL EXAM — the doctor may describe examining you. React only as below; never state objective findings (sounds, measurements) yourself.\n")
        for f in script.exam:
            known = maneuvers.get(f.maneuver)
            name = known.en if known is not None else f.maneuver.replace("_", " ")
            reaction = "it hurts when this is done (wince, say where it hurts)" if f.painful else "no pain or discomfort"
            out.append(f"- {name}: {reaction}\n")
    return "".join(out).rstrip()


# ── Helpers ───────────────────────────────────────────────────────────────────

def format_temp(temp_c: float | None) -> str:
    """"36.8℃" with one decimal, or "" when unknown.

    Java's `%.1f` rounds the shortest decimal form half-up (37.05 -> "37.1");
    Python's rounds the binary value half-even (37.05 -> "37.0").
    """
    if temp_c is None:
        return ""
    rounded = Decimal(repr(float(temp_c))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{rounded:.1f}℃"
