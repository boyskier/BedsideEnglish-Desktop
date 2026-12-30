"""The Korean CPX track (한국 의사국가시험 실기 대비).

Port of Android's `analysis/KmleCpx.kt`.

A Korean medical student interviews a Korean-speaking standardized patient and is
graded on a Korean CPX-style checklist — medical content, not English.

Deliberately free of tkinter so all of it is unit-testable. The content lives in
`data/kmle_cpx/`: `common.json` holds the items every station shares (opening,
the generic history/exam/education steps, PPI, the diagnosis-and-plan judgement)
and one file per presentation under `presentations/` holds the symptom-specific
items plus the ids of the existing English cases that present that way. The
English case supplies the clinical facts; this module turns it into a Korean
session and a Korean scorecard.

Sessions are stored under `SESSION_MODE` with `ANALYSIS_DOMAIN`, so they never
reach the English dashboards, SRS, pronunciation, or correction pipelines.

Conventions of this port: Kotlin `data class` -> frozen dataclass, Kotlin `List`
-> tuple, `Pair<String, String>` turns -> `(role, text)` tuples, `JSONObject` ->
dict. Functions that take case JSON accept either the JSON text or an already
parsed dict; functions that return a case snapshot return JSON text, exactly as
Kotlin stores it. Prompt text is verbatim.
"""
from __future__ import annotations

import copy
import functools
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from app.analysis import org_json as oj
from app.analysis import sp_script

SESSION_MODE = "kmle_cpx"
ANALYSIS_DOMAIN = "kmle"
COMMON_ASSET = "kmle_cpx/common.json"
PRESENTATION_DIR = "kmle_cpx/presentations"

# `data/kmle_cpx/case_index.json`: every encounter case in the library, mapped to
# the station whose checklist fits how that patient presents, with the Korean
# door-card complaint. This is what makes the whole English case library usable
# in Korean, not just the cases a presentation file lists itself.
CASE_INDEX_ASSET = "kmle_cpx/case_index.json"

# The 48 official clinical presentations (names only) and the exam's format facts.
OFFICIAL_ITEMS_ASSET = "kmle_cpx/official_items.json"

# The catch-all station for complaints no symptom station fits (`presentations/general.json`).
GENERAL_PRESENTATION = "general"

# Key of the block embedded in the composed case JSON (see `compose_case_json`).
CASE_KEY = "kmle_cpx"

STATUS_DONE = "done"
STATUS_PARTIAL = "partial"
STATUS_MISSED = "missed"
STATUS_NA = "na"
STATUS_UNSCORED = "unscored"

SECTION_OPENING = "opening"
SECTION_HISTORY = "history"
SECTION_EXAM = "physical_exam"
SECTION_EDUCATION = "education"
SECTION_CONTENT = "clinical_content"
SECTION_PPI = "ppi"

_DEFAULT_SECTION_ORDER = (
    SECTION_OPENING, SECTION_HISTORY, SECTION_EXAM, SECTION_EDUCATION, SECTION_CONTENT, SECTION_PPI,
)
_DEFAULT_SECTION_LABELS = {
    SECTION_OPENING: "면담 시작",
    SECTION_HISTORY: "병력청취",
    SECTION_EXAM: "신체진찰",
    SECTION_EDUCATION: "환자교육·마무리",
    SECTION_CONTENT: "진단·계획 (의학 내용)",
    SECTION_PPI: "환자-의사 관계 (PPI)",
}

# Conditions an item may declare in `applies`; anything else is treated as "always".
APPLIES_VALUES = frozenset(
    {"female", "male", "female_reproductive_age", "female_over_45", "child", "adult"}
)

# ── Station tasks and practice scope ──────────────────────────────────────────
#
# The exam's problem sheet lists up to three tasks: take the history, examine, and
# discuss the likely diagnosis and plan. A station declares which it has (`tasks`;
# a counselling station may have no examination), and the learner picks how far to
# go this time (the scope): a student early in training often practises the
# history alone, whatever the sheet says.

TASK_HISTORY = "history"
TASK_EXAM = "physical_exam"
TASK_EDUCATION = "education"
ALL_TASKS = (TASK_HISTORY, TASK_EXAM, TASK_EDUCATION)

SCOPE_HISTORY = "history"
SCOPE_HISTORY_EXAM = "history_exam"
SCOPE_FULL = "full"
SCOPES = (SCOPE_FULL, SCOPE_HISTORY_EXAM, SCOPE_HISTORY)

# `speaker` value for a case whose history comes from a family member (see `IndexEntry`).
SPEAKER_GUARDIAN = "guardian"

# Estimated pass rule for a practice circuit, modelled on the published rule (total
# at or above the sum of station cut scores — 718/1000 at the 89th exam — and
# enough stations passed, 6 of 10). The real cut scores are set per station by a
# standard-setting panel and are not public, so the app uses one flat line per
# station. Always shown as an estimate.
MOCK_STATION_CUT = 72
MOCK_TOTAL_CUT_PERCENT = 72

Turn = tuple[str, str]


def scope_label(scope: str) -> str:
    if scope == SCOPE_HISTORY:
        return "병력청취만"
    if scope == SCOPE_HISTORY_EXAM:
        return "병력청취 + 신체진찰"
    return "전체 (병력·진찰·설명)"


def normalize_scope(raw: str | None) -> str:
    """A stored scope, or `SCOPE_FULL` for anything unknown."""
    value = raw.strip() if isinstance(raw, str) else None
    return value if value in SCOPES else SCOPE_FULL


def _scope_tasks(scope: str) -> frozenset[str]:
    normalized = normalize_scope(scope)
    if normalized == SCOPE_HISTORY:
        return frozenset({TASK_HISTORY})
    if normalized == SCOPE_HISTORY_EXAM:
        return frozenset({TASK_HISTORY, TASK_EXAM})
    return frozenset(ALL_TASKS)


@dataclass(frozen=True)
class Item:
    id: str
    text: str
    say: str = ""
    tags: tuple[str, ...] = ()
    key: bool = False
    applies: str = ""
    conditional: bool = False
    # PPI and clinical-content items carry a longer description for the grader.
    description: str = ""
    # True for a line taken from the case's own English `teaching.must_ask`. The
    # grader returns a Korean label for it, which the card shows instead of the
    # English objective.
    from_case: bool = False
    # A task (TASK_EXAM, TASK_EDUCATION) this item only makes sense with, e.g. PPI's exam manner.
    requires: str = ""


@dataclass(frozen=True)
class DifferentialGroup:
    key: str
    label: str
    examples: tuple[str, ...]


@dataclass(frozen=True)
class Presentation:
    id: str
    title: str
    english_title: str
    category: str
    door_complaint: str
    groups: tuple[DifferentialGroup, ...]
    history: tuple[Item, ...]
    physical_exam: tuple[Item, ...]
    education: tuple[Item, ...]
    grader_notes: tuple[str, ...]
    case_ids: tuple[str, ...]
    # Score the case's own `teaching.must_ask` lines as history items. Set by the
    # catch-all station, whose generic checklist has nothing symptom-specific;
    # symptom stations already cover those questions and only pass them to the
    # grader as reference.
    score_case_must_ask: bool = False
    # The sheet's tasks for this station (ALL_TASKS unless the file narrows them).
    tasks: tuple[str, ...] = ALL_TASKS
    # Per-task wording that replaces the common sheet stems (a counselling station's own verbs).
    task_stems: Mapping[str, str] = field(default_factory=dict)
    # The official 48-item list entry this station trains (`kmle_item`), blank for a supplementary station.
    kmle_item: str = ""


def effective_tasks(presentation: Presentation, scope: str) -> tuple[str, ...]:
    """The tasks this session asks for, in sheet order: the station's own, narrowed by the scope."""
    allowed = _scope_tasks(scope)
    return tuple(t for t in presentation.tasks if t in allowed) or (TASK_HISTORY,)


def _default_places() -> dict[str, str]:
    return {"outpatient": "외래", "emergency": "응급실", "ward": "병동"}


def _default_task_stems() -> dict[str, str]:
    return {
        TASK_HISTORY: "증상과 관련한 병력을 청취하",
        TASK_EXAM: "증상과 관련한 신체진찰을 시행하",
        TASK_EDUCATION: "추정진단과 향후 계획을 환자와 논의하",
    }


@dataclass(frozen=True)
class DoorCardConfig:
    """The problem sheet's fixed wording (`common.json` -> `door_card`)."""

    title: str = "문제 (제한시간 {minutes}분)"
    places: Mapping[str, str] = field(default_factory=_default_places)
    task_intro: str = "응시자는 이 환자에게"
    task_stems: Mapping[str, str] = field(default_factory=_default_task_stems)
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class NamePools:
    """Korean name pools by sex and age band (`common.json` -> `patient_names`)."""

    surnames: tuple[str, ...] = ()
    given: Mapping[str, Mapping[str, tuple[str, ...]]] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not self.surnames or not self.given


@dataclass(frozen=True)
class Common:
    disclaimer: str
    station_minutes: int
    section_order: tuple[str, ...]
    section_labels: Mapping[str, str]
    weights: Mapping[str, float]
    opening: tuple[Item, ...]
    history_before: tuple[Item, ...]
    history_after: tuple[Item, ...]
    exam_before: tuple[Item, ...]
    exam_after: tuple[Item, ...]
    education: tuple[Item, ...]
    ppi: tuple[Item, ...]
    clinical_content: tuple[Item, ...]
    # Top of the PPI scale: 4 (미흡 … 아주 우수, the exam's own scale) or 5 for sessions stored before it.
    ppi_scale: int = 5
    ppi_levels: tuple[str, ...] = ()
    door_card: DoorCardConfig = field(default_factory=DoorCardConfig)
    names: NamePools = field(default_factory=NamePools)

    def label(self, section: str) -> str:
        if section in self.section_labels:
            return self.section_labels[section]
        return _DEFAULT_SECTION_LABELS.get(section, section)

    def ppi_level_label(self, score: int | None) -> str:
        """"아주 우수" for the top of a 4-level scale; a plain "n점" when the snapshot carries no labels."""
        if score is None:
            return "채점 안 됨"
        if len(self.ppi_levels) == self.ppi_scale and 1 <= score <= self.ppi_scale:
            return self.ppi_levels[score - 1]
        return f"{score}점"


@dataclass(frozen=True)
class ChecklistItem:
    """One graded line of the session's checklist. `key` is unique across the whole checklist."""

    key: str
    section: str
    item: Item


@dataclass(frozen=True)
class ChecklistSection:
    key: str
    label: str
    items: tuple[ChecklistItem, ...]


# ── Parsing ───────────────────────────────────────────────────────────────────

def parse_items(raw: Any) -> tuple[Item, ...]:
    if not isinstance(raw, list):
        return ()
    found: list[Item] = []
    for o in raw:
        if not isinstance(o, dict):
            continue
        item_id = oj.opt_string(o, "id").strip()
        text = oj.opt_string(o, "text").strip()
        if not item_id or not text:
            continue
        found.append(Item(
            id=item_id,
            text=text,
            say=oj.opt_string(o, "say").strip(),
            tags=tuple(oj.strings(oj.opt_array(o, "tags"))),
            key=oj.opt_boolean(o, "key", False),
            applies=oj.opt_string(o, "applies").strip().lower(),
            conditional=oj.opt_boolean(o, "conditional", False),
            description=oj.opt_string(o, "description").strip(),
            requires=oj.opt_string(o, "requires").strip(),
        ))
    return tuple(found)


def parse_presentation(source: Mapping[str, Any] | str | None) -> Presentation | None:
    """One station file (dict or JSON text), or None when it has no id or title."""
    json = oj.parse_object(source)
    if json is None:
        return None
    presentation_id = oj.opt_string(json, "id").strip()
    title = oj.opt_string(json, "title").strip()
    if not presentation_id or not title:
        return None
    groups: list[DifferentialGroup] = []
    for g in oj.objects(oj.opt_array(json, "differential_groups")):
        key = oj.opt_string(g, "key").strip()
        if key:
            groups.append(DifferentialGroup(
                key, oj.opt_string(g, "label").strip(), tuple(oj.strings(oj.opt_array(g, "examples"))),
            ))
    declared = [t for t in oj.strings(oj.opt_array(json, "tasks")) if t in ALL_TASKS] or list(ALL_TASKS)
    return Presentation(
        id=presentation_id,
        title=title,
        english_title=oj.opt_string(json, "english_title").strip(),
        category=oj.opt_string(json, "category").strip() or "기타",
        door_complaint=oj.opt_string(json, "door_complaint").strip(),
        groups=tuple(groups),
        history=parse_items(oj.opt_array(json, "history")),
        physical_exam=parse_items(oj.opt_array(json, "physical_exam")),
        education=parse_items(oj.opt_array(json, "education")),
        grader_notes=tuple(oj.strings(oj.opt_array(json, "grader_notes"))),
        case_ids=tuple(oj.strings(oj.opt_array(json, "case_ids"))),
        score_case_must_ask=oj.opt_boolean(json, "score_case_must_ask", False),
        tasks=tuple(t for t in ALL_TASKS if t in declared),
        task_stems=oj.string_map(oj.opt_object(json, "task_stems")),
        kmle_item=oj.opt_string(json, "kmle_item").strip(),
    )


def parse_common(source: Mapping[str, Any] | str | None) -> Common:
    """The shared rubric (dict or JSON text). Unreadable input parses as an empty rubric."""
    json = oj.parse_object(source) or {}
    labels_obj = oj.opt_object(json, "section_labels")
    labels = {str(k): oj.opt_string(labels_obj, k) for k in labels_obj} if labels_obj is not None else {}
    weights_obj = oj.opt_object(json, "weights")
    weights = {str(k): oj.opt_double(weights_obj, k, 0.0) for k in weights_obj} if weights_obj is not None else {}

    door_obj = oj.opt_object(json, "door_card")
    if door_obj is None:
        door_card = DoorCardConfig()
    else:
        defaults = DoorCardConfig()
        door_card = DoorCardConfig(
            title=oj.opt_string(door_obj, "title").strip() or defaults.title,
            places={**defaults.places, **oj.string_map(oj.opt_object(door_obj, "places"))},
            task_intro=oj.opt_string(door_obj, "task_intro").strip() or defaults.task_intro,
            task_stems={**defaults.task_stems, **oj.string_map(oj.opt_object(door_obj, "task_stems"))},
            notes=tuple(oj.strings(oj.opt_array(door_obj, "notes"))),
        )

    names_obj = oj.opt_object(json, "patient_names")
    if names_obj is None:
        names = NamePools()
    else:
        given: dict[str, dict[str, tuple[str, ...]]] = {}
        for sex in ("female", "male"):
            bands = oj.opt_object(names_obj, sex)
            given[sex] = (
                {str(band): tuple(oj.strings(oj.opt_array(bands, band))) for band in bands}
                if bands is not None else {}
            )
        names = NamePools(tuple(oj.strings(oj.opt_array(names_obj, "surnames"))), given)

    ppi_scale = oj.opt_int(json, "ppi_scale", 5)
    return Common(
        disclaimer=oj.opt_string(json, "disclaimer").strip(),
        station_minutes=max(oj.opt_int(json, "station_minutes", 0), 0),
        section_order=tuple(oj.strings(oj.opt_array(json, "section_order"))) or _DEFAULT_SECTION_ORDER,
        section_labels=labels,
        weights=weights,
        opening=parse_items(oj.opt_array(json, "opening")),
        history_before=parse_items(oj.opt_array(json, "history_before")),
        history_after=parse_items(oj.opt_array(json, "history_after")),
        exam_before=parse_items(oj.opt_array(json, "physical_exam_before")),
        exam_after=parse_items(oj.opt_array(json, "physical_exam_after")),
        education=parse_items(oj.opt_array(json, "education")),
        ppi=parse_items(oj.opt_array(json, "ppi")),
        clinical_content=parse_items(oj.opt_array(json, "clinical_content")),
        ppi_scale=ppi_scale if 2 <= ppi_scale <= 10 else 5,
        ppi_levels=tuple(oj.strings(oj.opt_array(json, "ppi_levels"))),
        door_card=door_card,
        names=names,
    )


@dataclass(frozen=True)
class IndexEntry:
    """One case's row in `case_index.json`.

    `speaker` is "guardian" when the patient cannot give their own history
    (unconscious, acutely confused, in active labour): a family member answers,
    as in a real CPX station of that kind. Children always get a guardian, marked
    or not.
    """

    case_id: str
    presentation_id: str
    door_complaint: str
    speaker: str = ""


def parse_case_index(source: Mapping[str, Any] | str | None) -> dict[str, IndexEntry]:
    """`case_index.json` (dict or JSON text) as case id -> entry, in file order."""
    root = oj.parse_object(source)
    cases = oj.opt_object(root, "cases") if root is not None else None
    if cases is None:
        return {}
    found: dict[str, IndexEntry] = {}
    for case_id in cases:
        row = oj.opt_object(cases, case_id)
        if row is None:
            continue
        presentation = oj.opt_string(row, "presentation").strip() or GENERAL_PRESENTATION
        found[str(case_id)] = IndexEntry(
            str(case_id), presentation,
            oj.opt_string(row, "door_complaint").strip(), oj.opt_string(row, "speaker").strip(),
        )
    return found


def case_pool(presentation: Presentation, index: Mapping[str, IndexEntry]) -> list[str]:
    """Every case that can be played at `presentation`.

    The ones its own file lists, then every case the index files under it. Order
    is stable so tests and the rotation are deterministic.
    """
    indexed = sorted(e.case_id for e in index.values() if e.presentation_id == presentation.id)
    return list(dict.fromkeys(list(presentation.case_ids) + indexed))


def case_must_ask(case: Mapping[str, Any]) -> tuple[Item, ...]:
    """The case's own `teaching.must_ask` objectives, as checklist items (English text)."""
    rows = oj.opt_array(oj.opt_object(case, "teaching"), "must_ask")
    if rows is None:
        return ()
    found: list[Item] = []
    for index, row in enumerate(rows):
        objective = oj.opt_string(row, "objective").strip() if isinstance(row, dict) else ""
        if objective:
            found.append(Item(id=f"case_{index + 1}", text=objective, from_case=True))
    return tuple(found)


# ── Patient facts ─────────────────────────────────────────────────────────────

def gender_of(case: Mapping[str, Any]) -> str:
    """Case `gender` normalised to "female" / "male" / ""."""
    g = oj.opt_string(case, "gender").strip().lower()
    if g.startswith("f") or g in ("woman", "girl"):
        return "female"
    if g.startswith("m") or g in ("man", "boy"):
        return "male"
    return ""


_DIGITS = re.compile(r"[0-9]+")


def age_of(case: Mapping[str, Any]) -> int | None:
    """The case's age in years (0-120), read from a number or the first digits of a string."""
    raw = case.get("age") if isinstance(case, Mapping) else None
    if raw is None:
        return None
    if isinstance(raw, bool):
        age = None
    elif isinstance(raw, int):
        age = raw
    elif isinstance(raw, float):
        age = int(raw) if math.isfinite(raw) else None
    else:
        match = _DIGITS.search(oj.value_to_string(raw))
        # `toIntOrNull` fails past Int.MAX_VALUE; ten digits is already out of range here.
        age = int(match.group()) if match and len(match.group()) < 10 else None
    return age if age is not None and 0 <= age <= 120 else None


def applies(item: Item, age: int | None, gender: str) -> bool:
    """Whether an item's `applies` condition holds for this patient. Unknown facts never exclude."""
    condition = item.applies
    if condition == "female":
        return gender != "male"
    if condition == "male":
        return gender != "female"
    if condition == "female_reproductive_age":
        return gender != "male" and (age is None or 12 <= age <= 55)
    if condition == "female_over_45":
        return gender != "male" and (age is None or age >= 45)
    if condition == "child":
        return age is None or age < 13
    if condition == "adult":
        return age is None or age >= 13
    return True


def is_child(age: int | None) -> bool:
    return age is not None and age < 13


def patient_label(age: int | None, gender: str) -> str:
    """"45세 여자" / "7세 남자아이" / "환자" when the case gives neither."""
    child = is_child(age)
    if gender == "female":
        sex = "여자아이" if child else "여자"
    elif gender == "male":
        sex = "남자아이" if child else "남자"
    else:
        sex = "아이" if child else "환자"
    return f"{age}세 {sex}" if age is not None else sex


def door_note(
    presentation: Presentation,
    age: int | None,
    gender: str,
    door_complaint: str = "",
    guardian: bool | None = None,
) -> str:
    """The door note the learner reads before knocking, in the Korean CPX style.

    `guardian` defaults to `is_child(age)`.
    """
    who = patient_label(age, gender)
    complaint = door_complaint.strip() or presentation.door_complaint or f"'{presentation.title}'라고"
    # Every label patient_label can produce ends in a vowel, so the subject particle is always 가.
    with_guardian = " 보호자와 함께" if (guardian or is_child(age)) else ""
    return f"{who}가{with_guardian} {complaint} 왔다."


# ── Name and problem sheet ────────────────────────────────────────────────────

def has_batchim(word: str) -> bool:
    """True when the last syllable of `word` has a final consonant (받침), which picks 은/이 over 는/가."""
    trimmed = word.strip()
    if not trimmed:
        return False
    last = trimmed[-1]
    if not ("가" <= last <= "힣"):
        return False
    return (ord(last) - ord("가")) % 28 != 0


def _age_band(age: int | None) -> str:
    if age is None:
        return "adult"
    if age < 13:
        return "child"
    if age < 25:
        return "teen"
    if age < 45:
        return "adult"
    if age < 65:
        return "middle"
    return "elder"


def korean_name(case_id: str, age: int | None, gender: str, pools: NamePools) -> str:
    """A Korean name for this case's patient.

    Fixed by the case id so the sheet, the patient and History always agree. The
    given name fits the patient's generation (순자 at 78, 서윤 at 4). The pick
    reproduces Java's `String.hashCode`, so Android and Desktop name a case alike.
    """
    if pools.is_empty:
        return ""
    if gender in ("male", "female"):
        sex = gender
    else:
        sex = "female" if (oj.java_string_hash(case_id) & 1) == 0 else "male"
    bands = pools.given.get(sex) or {}
    given = tuple(bands.get(_age_band(age)) or ()) or tuple(n for names in bands.values() for n in names)
    if not given:
        return ""
    surname = pools.surnames[oj.floor_mod(oj.java_string_hash(f"s:{case_id}"), len(pools.surnames))]
    return surname + given[oj.floor_mod(oj.java_string_hash(f"g:{case_id}"), len(given))]


_EMERGENCY_SETTINGS = frozenset({"emergency_department", "emergency room", "ed"})
_WARD_SETTINGS = frozenset({"inpatient", "ward", "hospital_ward"})


def _place_key(case: Mapping[str, Any]) -> str:
    """Where the sheet says the patient came: 외래 / 응급실 / 병동."""
    authored = oj.opt_string(case, "care_setting").strip().lower()
    system = oj.opt_string(case, "system").strip().lower()
    if authored in _EMERGENCY_SETTINGS or system == "em":
        return "emergency"
    if authored in _WARD_SETTINGS:
        return "ward"
    return "outpatient"


@dataclass(frozen=True)
class SituationCard:
    """The problem sheet the learner reads on entering, in the exam's own layout.

    Age, sex and name, where they came, the four vital signs, and the tasks. The
    chief complaint is not on the sheet (the exam dropped it in July 2026) — the
    patient says it — unless `complaint_hint` is shown for practice.
    """

    title: str
    intro: str
    # "혈압: 118/76 mmHg" … in the sheet's order; empty when the case has no authored vitals.
    vitals: tuple[str, ...]
    task_intro: str
    tasks: tuple[str, ...]
    complaint_hint: str
    notes: tuple[str, ...]
    # Results already in hand before the encounter ("LDL cholesterol: 168 mg/dL (<130)"), chart-style English.
    results: tuple[str, ...] = ()


def sheet_results(case: Mapping[str, Any]) -> tuple[str, ...]:
    """The composed case's pre-encounter results as sheet lines."""
    rows = oj.opt_array(oj.opt_object(case, CASE_KEY), "sheet_results")
    if rows is None:
        return ()
    lines: list[str] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        test = oj.opt_string(r, "test").strip()
        value = oj.opt_string(r, "value").strip()
        if not test or not value:
            continue
        unit = oj.opt_string(r, "unit").strip()
        reference = oj.opt_string(r, "reference_range").strip()
        line = f"{test}: {value}"
        if unit:
            line += f" {unit}"
        if reference:
            line += f" (참고치 {reference})"
        lines.append(line)
    return tuple(lines)


def situation_card(session: "SessionCase", station_minutes: int | None = None) -> SituationCard:
    """The problem sheet for `session`. `station_minutes` defaults to the rubric's station length."""
    if station_minutes is None:
        station_minutes = session.common.station_minutes
    cfg = session.common.door_card
    name = session.patient_name
    label = patient_label(session.age, session.gender)
    place = cfg.places.get(_place_key(session.case)) or "외래"
    child = is_child(session.age)
    if not name:
        who = label
    elif child:
        who = f"{label} {name}"
    else:
        who = f"{label} {name} 씨"
    subject_particle = "이" if has_batchim(who) else "가"
    companion = " 보호자와 함께" if session.uses_guardian else ""
    intro = f"{who}{subject_particle}{companion} {place}에 왔다."

    v = session.script.vitals if session.script is not None else None
    vitals: list[str] = []
    if v is not None and not v.is_empty:
        if v.blood_pressure.strip():
            vitals.append(f"혈압: {v.blood_pressure} mmHg")
        if v.heart_rate is not None:
            vitals.append(f"맥박수: {v.heart_rate}회/분")
        if v.resp_rate is not None:
            vitals.append(f"호흡수: {v.resp_rate}회/분")
        if v.temp_c is not None:
            vitals.append(f"체온: {sp_script.format_temp(v.temp_c)}")
        # The exam sheet shows four signs; a low saturation is worth the fifth line.
        if v.spo2 is not None and v.spo2 < 95:
            vitals.append(f"산소포화도: {v.spo2}%")

    tasks = effective_tasks(session.presentation, session.scope)
    stems = [
        stem for stem in (
            session.presentation.task_stems.get(t) or cfg.task_stems.get(t, "") for t in tasks
        ) if stem.strip()
    ]
    lines = [
        f"{stem}시오." if i == len(stems) - 1 else f"{stem}고,"
        for i, stem in enumerate(stems)
    ]

    complaint = session.door_complaint if session.door_complaint.strip() else session.presentation.door_complaint
    return SituationCard(
        title=cfg.title.replace("{minutes}", str(station_minutes)),
        intro=intro,
        vitals=tuple(vitals),
        task_intro=cfg.task_intro,
        tasks=tuple(lines),
        complaint_hint=complaint.removesuffix("고").strip(),
        notes=tuple(cfg.notes),
        results=sheet_results(session.case),
    )


# ── Mock exam ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class MockVerdict:
    total: int
    max: int
    stations_passed: int
    stations_needed: int
    passed: bool


def mock_verdict(scores: Sequence[int | None]) -> MockVerdict:
    """The estimated verdict for a circuit; an ungraded station (None) counts as 0."""
    maximum = len(scores) * 100
    total = sum(s or 0 for s in scores)
    passed_stations = sum(1 for s in scores if (s or 0) >= MOCK_STATION_CUT)
    # 6 of 10 in the exam; scaled to the circuit length, rounded up.
    needed = math.ceil(len(scores) * 0.6)
    passed = bool(scores) and total * 100 >= maximum * MOCK_TOTAL_CUT_PERCENT and passed_stations >= needed
    return MockVerdict(total, maximum, passed_stations, needed, passed)


def _case_and_block(case_json: Mapping[str, Any] | str | None) -> tuple[dict | None, dict | None]:
    case = oj.parse_object(case_json)
    if case is None:
        return None, None
    if not isinstance(case_json, str):
        case = copy.deepcopy(case)
    return case, oj.opt_object(case, CASE_KEY)


def with_mock_exam(case_json: str, exam_id: str, index: int) -> str:
    """Tag a composed session case as station `index` of mock exam `exam_id`."""
    case, block = _case_and_block(case_json)
    if case is None or block is None:
        return case_json
    block["mock_exam"] = exam_id
    block["mock_index"] = index
    return oj.to_json(case)


def mock_exam_id(case_json: Mapping[str, Any] | str | None) -> str:
    """The mock exam a composed case belongs to, or ""."""
    case = oj.parse_object(case_json)
    block = oj.opt_object(case, CASE_KEY) if case is not None else None
    return oj.opt_string(block, "mock_exam") if block is not None else ""


def with_scope(case_json: str, scope: str) -> str:
    """Rewrite the stored scope of a composed session case (the learner changed it on the sheet)."""
    case, block = _case_and_block(case_json)
    if case is None or block is None:
        return case_json
    block["scope"] = normalize_scope(scope)
    return oj.to_json(case)


@dataclass(frozen=True)
class ExamReviewRow:
    """One scripted finding, and whether the learner performed the examination that reveals it."""

    maneuver: str
    name: str
    finding: str
    painful: bool
    performed: bool


def _is_learner(role: str) -> bool:
    return role in ("doctor", "user")


def performed_maneuvers(session: "SessionCase", turns: Iterable[Turn]) -> list[str]:
    """Maneuvers the learner's turns performed, in the order first performed."""
    vocabulary = list(session.maneuvers.values())
    if not vocabulary:
        return []
    found: list[str] = []
    for role, text in turns:
        if _is_learner(role) and text and text.strip():
            found.extend(sp_script.detect(text, vocabulary, korean=True))
    return list(dict.fromkeys(found))


def exam_review(session: "SessionCase", turns: Iterable[Turn]) -> list[ExamReviewRow]:
    """Every scripted finding with whether the learner examined for it."""
    exam = session.script.exam if session.script is not None else ()
    if not exam:
        return []
    performed = set(performed_maneuvers(session, turns))
    return [
        ExamReviewRow(f.maneuver, session.maneuver_ko(f.maneuver), f.finding, f.painful, f.maneuver in performed)
        for f in exam
    ]


def session_title(presentation: Presentation, age: int | None, gender: str, door_complaint: str = "") -> str:
    # The catch-all station's title says nothing about the patient, so its sessions are named
    # by their own complaint instead ("눈이 빨갛고 아프다고" → "눈이 빨갛고 아프다").
    if presentation.id == GENERAL_PRESENTATION and door_complaint.strip():
        name = door_complaint.strip().removesuffix("고")
    else:
        name = presentation.title
    return f"{name} · {patient_label(age, gender)}"


# ── Checklist assembly ────────────────────────────────────────────────────────

def checklist(
    common: Common,
    presentation: Presentation,
    age: int | None,
    gender: str,
    case_items: Sequence[Item] = (),
    tasks: Sequence[str] | None = None,
) -> tuple[ChecklistSection, ...]:
    """The graded checklist for one patient, in section order.

    Items whose `applies` condition excludes this patient are dropped up front, so
    the grader is never asked about them. `tasks` defaults to the station's own.
    """
    if tasks is None:
        tasks = presentation.tasks
    used_keys: set[str] = set()

    def keyed(section: str, items: Iterable[Item]) -> tuple[ChecklistItem, ...]:
        out: list[ChecklistItem] = []
        for item in items:
            if not applies(item, age, gender) or (item.requires and item.requires not in tasks):
                continue
            key = f"{section}.{item.id}"
            n = 2
            while key in used_keys:
                key = f"{section}.{item.id}_{n}"
                n += 1
            used_keys.add(key)
            out.append(ChecklistItem(key, section, item))
        return tuple(out)

    self_care = next((i for i, it in enumerate(common.education) if it.id == "self_care"), -1)
    if self_care < 0:
        education = common.education + presentation.education
    else:
        education = common.education[: self_care + 1] + presentation.education + common.education[self_care + 1:]
    examined = TASK_EXAM in tasks
    educated = TASK_EDUCATION in tasks
    # Built in this order on purpose: key de-duplication is shared across sections.
    by_section = {
        SECTION_OPENING: keyed(SECTION_OPENING, common.opening),
        SECTION_HISTORY: keyed(
            SECTION_HISTORY,
            common.history_before + presentation.history
            + (tuple(case_items) if presentation.score_case_must_ask else ())
            + common.history_after,
        ),
        SECTION_EXAM: keyed(SECTION_EXAM, common.exam_before + presentation.physical_exam + common.exam_after)
        if examined else (),
        SECTION_EDUCATION: keyed(SECTION_EDUCATION, education) if educated else (),
        SECTION_CONTENT: keyed(SECTION_CONTENT, common.clinical_content) if educated else (),
        SECTION_PPI: keyed(SECTION_PPI, common.ppi),
    }
    order = dict.fromkeys(tuple(common.section_order) + _DEFAULT_SECTION_ORDER)
    return tuple(
        ChecklistSection(key, common.label(key), by_section[key])
        for key in order if by_section.get(key)
    )


# ── Session case ──────────────────────────────────────────────────────────────

_REMOVED_CASE_KEYS = (
    "investigation_events", "available_results", "doorknob_disclosure", "doorknob_probability",
    "kickoff_text", "persona_override", "coaching_mode",
    # English objectives drive the live English coverage checklist, which Korean speech
    # can never tick; the CPX checklist is graded after the session instead.
    "learning_objectives",
)


def _owned_object(source: Mapping[str, Any] | str | None) -> dict | None:
    parsed = oj.parse_object(source)
    if parsed is None:
        return None
    return parsed if isinstance(source, str) else copy.deepcopy(parsed)


def compose_case_json(
    base_case_json: Mapping[str, Any] | str,
    presentation_json: Mapping[str, Any] | str,
    common_json: Mapping[str, Any] | str,
    door_complaint: str = "",
    speaker: str = "",
    scope: str = SCOPE_FULL,
    patient_name: str | None = None,
    maneuvers_json: Mapping[str, Any] | str = "",
) -> str:
    """Turn an English case into a Korean CPX session case (returned as JSON text).

    The presentation and common rubric are embedded verbatim so the session is
    graded against exactly the checklist it started with, even if the data file
    changes in a later release — the same snapshot rule every other mode follows.
    Investigation results and doorknob scripts are removed: a CPX station ends
    with the plan, and the English result-release matching could never fire on
    Korean speech anyway.

    Raises ValueError when `presentation_json` is not a JSON object (Kotlin throws
    there too); an unreadable base case or rubric composes from an empty object.
    """
    case = _owned_object(base_case_json) or {}
    presentation = _owned_object(presentation_json)
    if presentation is None:
        raise ValueError("presentation_json is not a JSON object")
    common = _owned_object(common_json) or {}
    # Results the clinician already has (a biopsy report, the screening labs that brought the
    # patient in) belong on the problem sheet, as the exam prints them there. They leave the
    # top level so the English pre-encounter results table never opens for a CPX session.
    results = oj.opt_array(case, "available_results")
    if results is None:
        results = []
    # The name is fixed here, once, so a later change to the name pools can never rename the
    # patient of a stored session.
    if patient_name is None:
        patient_name = korean_name(
            oj.opt_string(case, "id"), age_of(case), gender_of(case), parse_common(common).names,
        )
    for key in _REMOVED_CASE_KEYS:
        case.pop(key, None)
    case["session_mode"] = SESSION_MODE
    station_minutes = oj.opt_int(common, "station_minutes", 0)
    if station_minutes > 0:
        case["station_minutes"] = station_minutes
    case[CASE_KEY] = {
        "presentation": presentation,
        "common": common,
        "door_complaint": door_complaint.strip(),
        "speaker": speaker.strip(),
        "scope": normalize_scope(scope),
        "patient_name": patient_name,
        "maneuvers": _used_maneuvers(case, maneuvers_json),
        "sheet_results": results,
    }
    return oj.to_json(case)


def _used_maneuvers(case: Mapping[str, Any], maneuvers_json: Mapping[str, Any] | str) -> list:
    """The vocabulary rows this case's script refers to, embedded so the snapshot is self-contained."""
    script = sp_script.parse(case)
    used = {f.maneuver for f in script.exam} if script is not None else set()
    if not used or (isinstance(maneuvers_json, str) and not maneuvers_json.strip()):
        return []
    rows = oj.opt_array(oj.parse_object(maneuvers_json), "maneuvers")
    if rows is None:
        return []
    return [copy.deepcopy(row) for row in rows if isinstance(row, dict) and oj.opt_string(row, "id") in used]


def is_kmle_case(case: Mapping[str, Any] | str | None) -> bool:
    """True for a composed CPX session case (dict or JSON text)."""
    if isinstance(case, str):
        parsed = oj.parse_object(case)
        return parsed is not None and oj.opt_string(parsed, "session_mode") == SESSION_MODE
    if not isinstance(case, Mapping):
        return False
    value = case.get("session_mode")
    return value is not None and oj.value_to_string(value).strip() == SESSION_MODE


def is_kmle_session(mode: str | None, analysis_domain: str | None) -> bool:
    """True for a stored session row that belongs to the Korean CPX track."""
    return mode == SESSION_MODE or analysis_domain == ANALYSIS_DOMAIN


@dataclass(frozen=True)
class SessionCase:
    """What `compose_case_json` embedded, read back (see `session_case`)."""

    case: dict
    presentation: Presentation
    common: Common
    age: int | None
    gender: str
    # This case's own door-card complaint from the index; blank means the station's.
    door_complaint: str = ""
    speaker: str = ""
    # How far this session goes (SCOPES); sessions stored before scopes existed are SCOPE_FULL.
    scope: str = SCOPE_FULL
    # The Korean name on the sheet; blank for sessions stored before names existed.
    patient_name: str = ""

    @property
    def uses_guardian(self) -> bool:
        """A family member answers: every child, and any adult the index marks as unable to."""
        return is_child(self.age) or self.speaker == SPEAKER_GUARDIAN

    @functools.cached_property
    def case_items(self) -> tuple[Item, ...]:
        return case_must_ask(self.case)

    @functools.cached_property
    def tasks(self) -> tuple[str, ...]:
        return effective_tasks(self.presentation, self.scope)

    @functools.cached_property
    def checklist(self) -> tuple[ChecklistSection, ...]:
        return checklist(self.common, self.presentation, self.age, self.gender, self.case_items, self.tasks)

    @property
    def door_note(self) -> str:
        """The one-line complaint summary ("45세 여자가 소변볼 때 아프다고 왔다.") used in titles and the grader."""
        return door_note(self.presentation, self.age, self.gender, self.door_complaint, self.uses_guardian)

    @functools.cached_property
    def script(self) -> sp_script.Script | None:
        """The case's authored standardized-patient script, when it has one."""
        return sp_script.parse(self.case)

    @functools.cached_property
    def situation_card(self) -> SituationCard:
        return situation_card(self)

    @functools.cached_property
    def maneuvers(self) -> dict[str, sp_script.Maneuver]:
        """The maneuver vocabulary rows embedded at compose time (only those the script uses)."""
        rows = oj.opt_array(oj.opt_object(self.case, CASE_KEY), "maneuvers")
        return sp_script.parse_maneuvers({"maneuvers": rows if rows is not None else []})

    def maneuver_ko(self, maneuver_id: str) -> str:
        """Korean name of a maneuver, falling back to its id."""
        known = self.maneuvers.get(maneuver_id)
        return known.ko if known is not None else maneuver_id.replace("_", " ")


def session_case(case_json: Mapping[str, Any] | str | None) -> SessionCase | None:
    """Read back what `compose_case_json` embedded, or None for anything that is not a CPX case."""
    case = oj.parse_object(case_json)
    if case is None:
        return None
    block = oj.opt_object(case, CASE_KEY)
    if block is None:
        return None
    presentation = parse_presentation(oj.opt_object(block, "presentation"))
    if presentation is None:
        return None
    common = parse_common(oj.opt_object(block, "common") or {})
    return SessionCase(
        case, presentation, common, age_of(case), gender_of(case),
        oj.opt_string(block, "door_complaint"), oj.opt_string(block, "speaker"),
        normalize_scope(oj.opt_string(block, "scope")), oj.opt_string(block, "patient_name").strip(),
    )


# ── Live patient ──────────────────────────────────────────────────────────────

def _care_setting_ko(case: Mapping[str, Any]) -> str:
    authored = oj.opt_string(case, "care_setting").strip().lower()
    system = oj.opt_string(case, "system").strip().lower()
    if authored in _EMERGENCY_SETTINGS or system == "em":
        return "응급실"
    if authored in _WARD_SETTINGS:
        return "병동"
    return "외래 진료실"


def _fact_or(case: Mapping[str, Any], key: str, fallback: str) -> str:
    return oj.opt_string(case, key).strip() or fallback


_TOKEN = re.compile(r"@@([a-z_]+)@@")


def _fill(template: str, values: Mapping[str, str]) -> str:
    """Single-pass substitution, so a case fact can never be re-read as a placeholder."""
    return _TOKEN.sub(lambda m: values[m.group(1)], template)


_GUARDIAN_RULES = """

[보호자 역할] 환자가 어린아이이므로, 당신은 아이와 함께 온 엄마 또는 아빠(보호자)로서 대답합니다. 아이의 증상은 보호자가 관찰한 대로 말하고, 보호자 자신의 걱정도 같은 규칙에 따라 물어볼 때만 말합니다."""

_FAMILY_RULES = """

[보호자 역할] 환자가 지금 스스로 병력을 말하기 어려운 상태이므로, 당신은 환자와 함께 온 가족(배우자, 자녀, 부모 중 사례에 맞는 사람)으로서 대답합니다. 환자의 증상과 경과는 가족이 곁에서 보고 들은 만큼만 말하고, 환자 본인만 알 수 있는 느낌은 "본인은 잘 말을 못 해요"처럼 넘깁니다. 가족 자신의 걱정도 같은 규칙에 따라 물어볼 때만 말합니다. 학생이 환자를 직접 진찰하겠다고 하면 협조합니다."""

from app.analysis.patient_rules import KMLE_PATIENT_TEMPLATE as _PATIENT_PROMPT


def speaker_gender(case_json) -> str:
    """Patient or deterministic guardian sex, shared by prompt and actual voice."""
    from app.voice.voice_catalog import _java_string_hash
    session = case_json if isinstance(case_json, SessionCase) else session_case(case_json)
    if session is None:
        return gender_of(oj.parse_object(case_json) or {})
    if not session.uses_guardian:
        return session.gender
    return 'female' if _java_string_hash('v:' + oj.opt_string(session.case,'id')) % 2 == 0 else 'male'


@dataclass(frozen=True)
class AnswerKey:
    diagnosis: str
    one_liner: str
    differentials: tuple[str, ...]
    red_flags: tuple[str, ...]
    assessment: str
    plan: str
    history: tuple[sp_script.Fact, ...]

    @property
    def is_empty(self):
        return not any((self.diagnosis,self.one_liner,self.differentials,self.red_flags,self.assessment,self.plan,self.history))


def answer_key(session: SessionCase) -> AnswerKey:
    teaching = oj.opt_object(session.case,'teaching')
    soap = oj.opt_object(session.case,'reference_soap')
    history = session.script.history if session.script and session.script.history else tuple(
        sp_script.Fact(label,answer) for label,key in [('현병력','hpi_details'),('환자의 생각','ideas'),('걱정','concerns'),
            ('기대','expectations'),('과거력','pmh'),('복용 약','medications'),('사회력','social_hx')]
        if (answer := oj.opt_string(session.case,key).strip()))
    return AnswerKey(oj.opt_string(teaching,'diagnosis').strip(),oj.opt_string(teaching,'one_liner').strip(),
        tuple(oj.strings(oj.opt_array(teaching,'differentials'))),tuple(oj.strings(oj.opt_array(teaching,'red_flags'))),
        oj.opt_string(soap,'assessment').strip(),oj.opt_string(soap,'plan').strip(),history)


def build_patient_prompt(case_json: Mapping[str, Any] | str) -> str:
    """System prompt for the Korean standardized patient.

    The case facts stay in English (that is how the library is authored) and the
    persona is told to live them as a Korean patient, speaking only natural spoken
    Korean and only as much as each question asks for.
    """
    session = session_case(case_json)
    case = session.case if session is not None else (oj.parse_object(case_json) or {})
    age = age_of(case)
    gender = gender_of(case)
    # The door card is the most specific Korean statement of why this patient came; the
    # catch-all station's title ("기타 증상") would tell the patient nothing.
    title = session.door_note if session is not None else ""
    sex_ko = {"female": "여자", "male": "남자"}.get(gender, "알 수 없음")
    objective = oj.opt_string(oj.opt_object(case, "reference_soap"), "objective").strip()
    uses_guardian = session is not None and session.uses_guardian
    female = speaker_gender(session) != 'male' if session is not None else True
    if is_child(age):
        guardian = _GUARDIAN_RULES + f" 이 스테이션에서 당신은 아이의 {'엄마' if female else '아빠'}입니다."
    elif uses_guardian:
        guardian = _FAMILY_RULES + ' 이 스테이션에서 당신은 ' + ('여성 가족(아내, 딸, 어머니' if female else '남성 가족(남편, 아들, 아버지') + ' 중 사례에 맞는 사람)입니다.'
    else:
        guardian = ""
    name = session.patient_name if session is not None else ""
    if not name:
        name_line = "- 이름: 사례의 이름이 한국 이름이 아니면 같은 성별의 흔한 한국 이름을 하나 정해 끝까지 씁니다."
    elif is_child(age):
        name_line = f"- 아이 이름: {name} (학생이 확인하면 이 이름으로 답합니다)"
    elif uses_guardian:
        name_line = f"- 환자 이름: {name} (학생이 확인하면 이 이름으로 답합니다)"
    else:
        name_line = f"- 이름: {name} (학생이 확인하면 이 이름으로 답합니다)"
    if session is not None:
        own = session.door_complaint if session.door_complaint.strip() else session.presentation.door_complaint
        complaint = own.removesuffix("고").strip()
    else:
        complaint = ""
    script = session.script if session is not None else None
    # Rows that only say what is absent are left out: a live model recites a matching row whole,
    # and what it never sees it cannot volunteer. Their content is the default "아니요".
    facts = tuple(
        f for f in (script.history if script is not None else ())
        if sp_script.is_patient_perspective(f.topic) or re.match(r'^\s*opening\b', f.topic, re.I)
        or not sp_script.only_absent_facts(f.answer)
    )
    exam = script.exam if script is not None else ()
    fact_intro = ('[대답 자료] 이 증례의 사실입니다. 영어로 적혀 있지만 당신은 한국에 사는 한국인 환자이고, 이것은 읽어 줄 글이 아니라 당신의 기억입니다. '
                  '학생의 질문에 해당하는 줄에서 물은 한 가지만 골라 자연스러운 한국어로 짧게 말합니다. 한 줄에 여러 사실이 있어도 줄 전체를 말하지 않습니다. '
                  '여기에 없는 사실을 지어내거나 여기와 반대로 말하지 않습니다.')
    absent_tag = '(없는 것은 직접 물을 때만)'
    perspective_tag = '(이 질문을 직접 받을 때만)'
    # Only the script lists leave out rows that merely say what is absent (see `facts` above).
    absent_default = '\n- 여기에 없는 증상·병력·약·습관·노출은 당신에게 없는 것입니다. 학생이 그것을 직접 물으면 물은 그 하나만 "그런 건 없어요", "안 피워요"처럼 질문에 맞는 자연스러운 말로 짧게 답합니다. "피가 나오지는 않나요?"처럼 부정으로 물으면 한국어 대답 방식대로 "네, 안 나와요"라고 답합니다.'
    if facts:
        fact_block = (
            fact_intro + absent_default + '\n'
            + f"- {absent_tag} 표시: 그 줄의 '없다·안 했다'는 학생이 그 항목을 직접 이름 대어 물을 때 그 항목 하나만 답합니다.\n"
            + f'- {perspective_tag} 표시: 환자의 생각·걱정·바라는 것입니다. 학생이 바로 그것을 물을 때만 답합니다.\n'
            + "\n".join(f"- {f.topic}: {f.answer}" + (' '+perspective_tag if sp_script.is_patient_perspective(f.topic) else ' '+absent_tag if sp_script.lists_absent_facts(f.answer) else '') for f in facts)
        )
    else:
        fact_block = fact_intro + '\n' + '\n'.join(f'- {label}: {_fact_or(case,key,fallback)}' for label,key,fallback in
            [('현병력','hpi_details','not provided'),('과거력','pmh','none'),('복용 약','medications','none'),('사회력','social_hx','not provided')])
    if not exam:
        exam_block = (
            "- 진찰 참고(학생이 그 부위를 진찰할 때만 반영, 먼저 말하지 않음): "
            + (objective or "not provided")
        )
    else:
        exam_block = "- 진찰할 때의 반응(여기 적힌 대로만 반응합니다):\n" + "\n".join(
            f"  · {session.maneuver_ko(f.maneuver) if session is not None else f.maneuver}: "
            + (
                "아파합니다. \"아, 거기 아파요\"처럼 짧게 반응하고 어디가 아픈지 말합니다."
                if f.painful else "아프거나 불편하지 않습니다."
            )
            for f in exam
        )
    if complaint:
        reason = f"\"{complaint}\""
    elif title:
        reason = f"\"{title}\""
    else:
        reason = "사례의 주호소"

    return _fill(_PATIENT_PROMPT, {
        "age": f"{age}세" if age is not None else "알 수 없음",
        "sex_ko": sex_ko,
        "name_line": name_line,
        "care_setting": _care_setting_ko(case),
        "reason": reason,
        "chief_complaint": _fact_or(case, "chief_complaint", "not provided"),
        "hpi_details": _fact_or(case, "hpi_details", "not provided"),
        "ideas": _fact_or(case, "ideas", "not provided"),
        "concerns": _fact_or(case, "concerns", "not provided"),
        "expectations": _fact_or(case, "expectations", "not provided"),
        "pmh": _fact_or(case, "pmh", "none"),
        "medications": _fact_or(case, "medications", "none"),
        "social_hx": _fact_or(case, "social_hx", "not provided"),
        "exam_block": exam_block,
        "fact_block": fact_block,
        "guardian": guardian,
    }).strip()


# ── Grading ───────────────────────────────────────────────────────────────────

def ground_truth(case: Mapping[str, Any]) -> dict:
    """The ground-truth slice of the English case the grader needs, kept compact."""
    out: dict[str, Any] = {}
    for key in ("age", "gender", "chief_complaint", "hpi_details", "ideas", "concerns",
                "expectations", "pmh", "medications", "social_hx"):
        if case.get(key) is not None:
            out[key] = case[key]
    teaching_src = oj.opt_object(case, "teaching")
    if teaching_src is not None:
        out["teaching"] = {
            k: teaching_src[k] for k in ("diagnosis", "one_liner", "differentials", "red_flags")
            if k in teaching_src
        }
    soap = oj.opt_object(case, "reference_soap")
    if soap is not None:
        out["reference_soap"] = soap
    knowledge_src = oj.opt_object(case, "clinical_knowledge")
    if knowledge_src is not None:
        out["clinical_knowledge"] = {
            k: knowledge_src[k] for k in ("topic", "dangerous_errors", "management_principles")
            if k in knowledge_src
        }
    # What the patient was scripted to say and the findings the exam would have shown, so the
    # grader can tell a question that was asked from a fact that was merely volunteered.
    script_block = oj.opt_object(case, sp_script.CASE_KEY)
    if script_block is not None:
        out[sp_script.CASE_KEY] = script_block
    results = oj.opt_array(oj.opt_object(case, CASE_KEY), "sheet_results")
    if results:
        out["results_on_problem_sheet"] = results
    return out


def _section_items(session: SessionCase, section_key: str) -> tuple[Item, ...]:
    for section in session.checklist:
        if section.key == section_key:
            return tuple(ci.item for ci in section.items)
    return ()


def scored_ppi(session: SessionCase) -> tuple[Item, ...]:
    """The PPI items this session actually scores (its checklist decides)."""
    return _section_items(session, SECTION_PPI)


def scored_content(session: SessionCase) -> tuple[Item, ...]:
    """The diagnosis-and-plan items this session actually scores (its checklist decides)."""
    return _section_items(session, SECTION_CONTENT)


def format_transcript(turns: Iterable[Turn], guardian: bool = False) -> str:
    other = "보호자" if guardian else "환자"
    spoken = [(role, text) for role, text in turns if text and text.strip()]
    return "\n".join(
        f"[{i + 1}] {'학생의사' if _is_learner(role) else other}: {text.strip()}"
        for i, (role, text) in enumerate(spoken)
    )


GRADER_SYSTEM_PROMPT = """당신은 한국 의과대학에서 CPX(진료수행시험)를 평가하는 임상 교수입니다. 학생의사와 표준화 환자의 대화 기록을 읽고, 주어진 채점표의 항목을 하나씩 판정합니다. 모든 문장은 한국어로 쓰고, 설명 없이 JSON 객체 하나만 출력합니다.

판정 원칙:
- done: 대화에서 그 내용을 분명히 묻거나 수행하거나 설명했다.
- 환자가 먼저 나열한 사실만으로 학생이 그 세부 항목을 물었다고 인정하지 않는다. "소변에 특이한 게 있나요?"라는 포괄적 질문 뒤 환자가 피·거품을 스스로 언급했어도, 각각을 구체적으로 확인하는 학생의 질문이 없으면 혈뇨·거품 여부 질문 항목은 done이 아니다. 학생이 실제로 확인한 범위에 따라 partial 또는 missed로 판정한다.
- partial: 시도했지만 불완전하다(일부만 물음, 핵심 없이 대충 넘어감, 환자가 이해할 수 없게 설명함).
- missed: 대화에 없다.
- na: 이 환자와 상황에 해당하지 않는 항목일 때만 쓴다. "해당 시" 항목에서 해당 상황이 아니면 na.
- 음성 연습이므로, 학생이 무엇을 어떻게 진찰하는지 말로 구체적으로 밝히면 그 진찰을 수행한 것으로 본다. "배 좀 볼게요"처럼 방법과 부위가 불분명하면 partial.
- evidence에는 학생의 말을 짧게 그대로 인용한다. 없으면 무엇이 빠졌는지 쓴다. 인용을 지어내지 않는다.
- 음성 인식 오류로 보이는 어색한 단어는 뜻으로 판단한다.
- 의학 내용은 CASE GROUND TRUTH(실제 진단과 교육 자료)와 채점 참고를 기준으로 판단한다. 학생이 환자에게 실제로 말하지 않은 생각은 짐작하지 않는다.
- safety_flags에는 학생이 환자에게 말한 틀린 의학 정보, 위험한 조언, 놓치면 위험한 상황을 놓친 것만 넣는다. 없으면 빈 배열."""

_CONTENT_BLOCK = """

# 진단·계획 — 각 항목을 good(적절) / partial(부분적) / poor(부적절하거나 틀림) / not_stated(말하지 않음)로 평가하세요
@@content_lines@@"""

_CONTENT_JSON = """
  "clinical_content": [
    {"id": "<진단·계획 id>", "rating": "good | partial | poor | not_stated", "comment": "<한두 문장. 무엇이 맞고 무엇이 빠졌는지>"}
  ],"""

_GRADING_USER_PROMPT = """
# 스테이션
증상: @@title@@
환자 요약: @@door_note@@
이번 연습 범위: @@task_text@@ (범위 밖의 일은 채점하지 않습니다. 학생이 하지 않았다고 감점하지 마세요.)

# 감별 범주 (이 증상에서 생각해야 할 질환)
@@groups@@

# 채점 참고 (검사·치료 계획 판단 기준)
@@notes@@
@@case_must_ask@@
# CASE GROUND TRUTH (학생에게 보이지 않은 실제 증례, 영어)
@@ground_truth@@

# 채점표 — 각 항목을 판정하세요
@@checklist_lines@@

# PPI (환자-의사 관계) — 표준화 환자의 입장에서 각 항목을 1~@@scale@@점으로 평가하세요 (@@scale_text@@)
@@ppi_lines@@@@content_block@@

# 대화 기록
@@transcript@@

# 출력 형식 (JSON 객체 하나만)
{
  "items": [
    {"key": "<채점표 항목 key 그대로>", "status": "done | partial | missed | na", "evidence": "<짧은 인용 또는 빠진 내용>", "label": "<[증례 핵심 질문] 항목만: 한국어 항목명>"}
  ],
  "ppi": [
    {"id": "<PPI id>", "score": <1-@@scale@@ 정수>, "comment": "<한 문장>"}
  ],@@content_json@@
  "student_diagnosis": "<학생이 환자에게 말한 가장 가능성 높은 진단. 없으면 빈 문자열>",
  "actual_diagnosis": "<증례의 실제 진단을 한국어로>",
  "safety_flags": [
    {"issue": "<무엇이 위험했는지>", "severity": "critical | major | minor", "quote": "<학생의 말>"}
  ],
  "summary": "<총평 2~3문장>",
  "strengths": ["<잘한 점, 1~3개>"],
  "improvements": ["<다음에 고칠 점, 가장 중요한 것부터 1~4개>"],
  "model_lines": [
    {"situation": "<어느 순간>", "better": "<이렇게 말하면 더 좋은 한국어 멘트>"}
  ]
}
채점표의 모든 항목을 순서대로 한 번씩 판정하고, PPI@@and_content@@도 모든 id를 채우세요. evidence와 comment는 짧게 쓰세요.
출력은 들여쓰기 없는 간결한 JSON으로 합니다. evidence는 짧은 인용 하나 또는 누락 내용 한 구절만, comment는 짧은 한 문장만 씁니다. 같은 근거를 길게 반복하지 말고 model_lines는 가장 중요한 3개 이내로 제한합니다. 출력 길이를 줄이려고 채점 항목이나 안전 문제를 생략하지 않습니다.
"""


def _checklist_line(ci: ChecklistItem) -> str:
    line = f"- {ci.key}: {ci.item.text}"
    if ci.item.say:
        line += f" (예: \"{ci.item.say}\")"
    if ci.item.key:
        line += " [핵심]"
    if ci.item.conditional:
        line += " [해당 시]"
    if ci.item.from_case:
        line += " [증례 핵심 질문 — label에 한국어 항목명]"
    return line


def _task_ko(task: str) -> str:
    if task == TASK_HISTORY:
        return "병력청취"
    if task == TASK_EXAM:
        return "신체진찰"
    return "추정진단·계획 설명"


def build_grading_prompts(session: SessionCase, turns: Iterable[Turn]) -> tuple[str, str]:
    """`(system, user)` prompts for grading one session.

    `turns` are `(role, text)` pairs; "doctor" and "user" are the learner.
    """
    checklist_lines = "\n\n".join(
        f"## {section.label}\n" + "\n".join(_checklist_line(ci) for ci in section.items)
        for section in session.checklist
        if section.key not in (SECTION_PPI, SECTION_CONTENT)
    )
    ppi_items = scored_ppi(session)
    content_items = scored_content(session)
    ppi_lines = "\n".join(f"- {it.id}: {it.text} — {it.description}" for it in ppi_items)
    content_lines = "\n".join(f"- {it.id}: {it.text} — {it.description}" for it in content_items)
    scale = session.common.ppi_scale
    if len(session.common.ppi_levels) == scale:
        scale_text = ", ".join(f"{i + 1} {label}" for i, label in enumerate(session.common.ppi_levels))
    else:
        scale_text = "1 매우 미흡, 3 보통, 5 매우 우수"
    task_text = ", ".join(_task_ko(t) for t in session.tasks)
    groups = "\n".join(f"- {g.label}: {', '.join(g.examples)}" for g in session.presentation.groups)
    notes = "\n".join(f"- {n}" for n in session.presentation.grader_notes)
    # Symptom stations score their own history lines; the case's must-ask list still tells the
    # grader what this particular patient's history hinges on.
    if session.presentation.score_case_must_ask:
        case_must_ask_text = ""
    else:
        case_must_ask_text = "\n".join(f"- {it.text}" for it in session.case_items)

    content_block = _fill(_CONTENT_BLOCK, {"content_lines": content_lines}) if content_items else ""
    content_json = _CONTENT_JSON if content_items else ""

    user = _fill(_GRADING_USER_PROMPT, {
        "title": session.presentation.title,
        "door_note": session.door_note,
        "task_text": task_text,
        "groups": groups or "- (없음)",
        "notes": notes or "- (없음)",
        "case_must_ask": (
            f"\n# 이 증례에서 특히 물어야 할 것 (영어, 병력청취 판정 참고용)\n{case_must_ask_text}\n"
            if case_must_ask_text else ""
        ),
        "ground_truth": oj.to_json(ground_truth(session.case), 2),
        "checklist_lines": checklist_lines,
        "scale": str(scale),
        "scale_text": scale_text,
        "ppi_lines": ppi_lines,
        "content_block": content_block,
        "transcript": format_transcript(turns, session.uses_guardian),
        "content_json": content_json,
        "and_content": "와 진단·계획" if content_items else "",
    }).strip()
    return GRADER_SYSTEM_PROMPT, user


# ── Content loading (desktop) ─────────────────────────────────────────────────
#
# Android reads these through `repository.loadAssetFile`; here they sit under
# `config.DATA_DIR`, which resolves next to the exe when frozen. Paths use the
# same asset-relative names as Android ("kmle_cpx/common.json").

@functools.lru_cache(maxsize=None)
def _read(path: str, _stamp: float) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def data_path(asset: str) -> str:
    """Absolute path of a `data/`-relative asset name."""
    import config

    return os.path.join(config.DATA_DIR, *asset.split("/"))


def read_asset(asset: str) -> str:
    """The text of a `data/`-relative asset, or "" when it is missing (as Android's loader does)."""
    path = data_path(asset)
    try:
        return _read(path, os.path.getmtime(path))
    except OSError:
        return ""


def clear_content_cache() -> None:
    _read.cache_clear()


def load_common_text() -> str:
    return read_asset(COMMON_ASSET)


def load_common() -> Common:
    """The shared rubric (`data/kmle_cpx/common.json`)."""
    return parse_common(load_common_text())


def presentation_ids() -> list[str]:
    """Ids of every station file shipped in `data/kmle_cpx/presentations/`, sorted."""
    try:
        names = os.listdir(data_path(PRESENTATION_DIR))
    except OSError:
        return []
    return sorted(name[:-len(".json")] for name in names if name.endswith(".json"))


def load_presentation_text(presentation_id: str) -> str:
    return read_asset(f"{PRESENTATION_DIR}/{presentation_id}.json")


def load_presentation(presentation_id: str) -> Presentation | None:
    return parse_presentation(load_presentation_text(presentation_id))


def load_presentations() -> list[Presentation]:
    """Every CPX presentation shipped, by category then title."""
    loaded = [p for p in (load_presentation(pid) for pid in presentation_ids()) if p is not None]
    return sorted(loaded, key=lambda p: (p.category, p.title))


def load_case_index() -> dict[str, IndexEntry]:
    """`data/kmle_cpx/case_index.json` as case id -> entry."""
    return parse_case_index(read_asset(CASE_INDEX_ASSET))


@dataclass(frozen=True)
class OfficialItem:
    """One of the exam's 48 official clinical presentations (`official_items.json`)."""

    no: int
    name: str
    en: str
    kind: str


def parse_official_items(source: Mapping[str, Any] | str | None) -> list[OfficialItem]:
    root = oj.parse_object(source)
    rows = oj.opt_array(root, "items") if root is not None else None
    found: list[OfficialItem] = []
    for row in oj.objects(rows):
        name = oj.opt_string(row, "name").strip()
        if name:
            found.append(OfficialItem(
                oj.opt_int(row, "no", 0), name, oj.opt_string(row, "en").strip(), oj.opt_string(row, "kind").strip(),
            ))
    return found


def load_official_items() -> list[OfficialItem]:
    """The official 48-item list, in file order."""
    return parse_official_items(read_asset(OFFICIAL_ITEMS_ASSET))


def load_exam_format() -> dict:
    """`official_items.json` -> `exam_format` (stations, minutes, pass rule), or {}."""
    root = oj.parse_object(read_asset(OFFICIAL_ITEMS_ASSET))
    return dict(oj.opt_object(root, "exam_format") or {}) if root is not None else {}
