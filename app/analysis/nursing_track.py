"""Everything the Nursing track knows about itself, free of tkinter.

Port of Android's ``analysis/NursingTrack.kt``, plus the pure helper logic that
Android keeps inside its Compose screens (``PracticeScreen.kt``'s nursing
picker, ``TeamCommunicationBrief.kt``'s nursing brief, ``MainActivity.kt``'s
session labels) so a tkinter screen only has to call functions here.

The track's design promise is that extending it is content-only: a new scenario
is a JSON file in ``data/cases/nursing/`` and nothing else. This module is where
that promise is kept — a picker only renders what :func:`cards` returns, the
analysis prompt only scopes what :func:`scoring_note` and
:func:`assessment_contract` say, and the feedback card is built by
:mod:`app.analysis.nursing_scorecard` from the case and transcript. Adding a
case touches none of them.

Module map
----------
* Constants: ``SESSION_MODE``, ``CATALOG_GROUP``, ``FAMILY_*``, ``TASK_FAMILIES``,
  ``PATHWAY_*``, ``PATHWAYS``, ``COUNTERPARTS``, ``FRAMEWORK_*``.
* Picker: :class:`Card`, :func:`card_from`, :func:`cards`, :func:`catalog_row`,
  :func:`load_catalog`, :func:`load_cards`, :func:`filter_cards`,
  :func:`ordered_pathways`, :func:`ordered_task_families`,
  :func:`task_families_for`, :func:`card_meta`, :func:`card_description`,
  :func:`counterpart_phrase`, :func:`pathway_label`, :func:`progress_summary`.
* Brief: :func:`brief_heading`, :func:`brief_subtitle`,
  :func:`must_include_heading`, :func:`station_seconds`.
* Case reading: :func:`is_nursing_case`, :func:`counterpart_of`,
  :func:`framework_of`, :func:`must_include`.
* Live session: :func:`live_role_play_rules`, ``SESSION_LABELS``.
* Scoring prompt: :func:`scoring_note`, :func:`assessment_contract`.
* Feature flag: :func:`is_enabled`, ``BETA``.
"""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Sequence

from app.analysis import nursing_signals
from app.analysis.kotlin_text import trim_indent

#: ``session_mode`` in the case JSON, and the ``mode`` a finished session is stored under.
SESSION_MODE = "nursing"

#: ``data/cases/<group>/`` — the folder nursing cases live in.
CATALOG_GROUP = "nursing"

FAMILY_OET = "OET role-play"
FAMILY_HANDOVER = "Handover & escalation"
FAMILY_EDUCATION = "Patient education"
FAMILY_BEDSIDE = "Bedside care"
FAMILY_SPEAK_UP = "Speak up for safety"
FAMILY_INTERVIEW = "Job interview"

#: The task families a nursing case can file under, in curriculum order — which
#: is the order the picker's filter chips appear in. OET leads because it is the
#: gate most internationally educated nurses must pass first; handover follows
#: because it is the workplace skill a nurse is most often judged on; the job
#: interview closes the list because it is the last step before the job itself.
#:
#: A new *family* is the one change that is not content-only: add it here (and,
#: upstream, to ``nursingTaskFamilies`` in Android's ``app/build.gradle.kts``).
TASK_FAMILIES = (
    FAMILY_OET,
    FAMILY_HANDOVER,
    FAMILY_EDUCATION,
    FAMILY_BEDSIDE,
    FAMILY_SPEAK_UP,
    FAMILY_INTERVIEW,
)

# Destinations a case prepares the learner for (`nursing_pathways` in the case
# JSON), in the order the picker's goal chips appear. A case can serve several:
# a patient-teaching scenario written in neutral terms is as useful in Texas as
# in Sydney.
PATHWAY_OET = "oet"
PATHWAY_US = "us"
PATHWAY_UK_AU = "uk_au"
PATHWAYS = (PATHWAY_OET, PATHWAY_US, PATHWAY_UK_AU)

#: Who the learner is talking to (``counterpart`` in the case JSON).
COUNTERPARTS = frozenset({"patient", "relative", "physician", "nurse", "pharmacist", "interviewer"})

#: How a session is scored: OET's nine criteria, or the case rubric's own metrics.
FRAMEWORK_OET = "oet"
FRAMEWORK_RUBRIC = "rubric"

_INT_MAX = 2 ** 31 - 1
_INT_MIN = -(2 ** 31)

# The OET criterion keys, in the order the assessment contract names them. Held
# here because `nursing_scorecard` imports this module; the scorecard re-exports
# them with their display labels as OET_LINGUISTIC / OET_CLINICAL.
OET_LINGUISTIC = (
    ("intelligibility", "Intelligibility"),
    ("fluency", "Fluency"),
    ("appropriateness", "Appropriateness of language"),
    ("grammar_expression", "Resources of grammar & expression"),
)
OET_CLINICAL = (
    ("relationship_building", "Relationship-building"),
    ("patient_perspective", "Understanding the patient's perspective"),
    ("providing_structure", "Providing structure"),
    ("information_gathering", "Information-gathering"),
    ("information_giving", "Information-giving"),
)


# ── Feature flag ────────────────────────────────────────────────────────────

#: The tile is labelled Beta wherever it is shown (Android ``BETA_PRACTICE_MODES``).
BETA = True
BETA_LABEL = "Beta"


def is_enabled() -> bool:
    """Whether the Nursing track is offered at all (tile, History filter).

    Reads ``config.NURSING_TRACK_ENABLED`` at call time so a test — or a
    maintainer's ``MVT_NURSING_TRACK=false`` — can switch it without re-importing.
    """
    import config

    return bool(getattr(config, "NURSING_TRACK_ENABLED", True))


# ── Picker copy (English; translate at the UI edge like every other label) ───

TILE_LABEL = "Nursing"
TILE_DESCRIPTION = "OET Nursing role-plays, US & UK/AU ward English, job interviews"
PICKER_TITLE = "Choose one nursing task"
PICKER_SUBTITLE = (
    "OET role-plays, handover, patient teaching, bedside care, speaking up, and job interviews."
)
ALL_GOALS_LABEL = "All goals"
ALL_TASKS_LABEL = "All nursing tasks"
SCENARIOS_DONE_TEMPLATE = "Scenarios done: {done}/{total}"
RECENT_OET_TEMPLATE = "Recent OET estimate: {grade} ≈{score}"
HELP_TITLE = "What is the Nursing track?"
HELP_TEXT = (
    "Spoken English for nurses heading abroad. OET role-plays are scored on the nine OET Speaking "
    "criteria with a practice grade estimate. Ward scenarios (US, UK, Australia) cover handover and "
    "escalation, patient teaching, bedside care and speaking up, each scored on a nursing rubric with "
    "your brief's tasks ticked off one by one. Job interviews practise the recruiter, manager and "
    "panel conversations that come before the job. Pick your goal at the top to see the scenarios for it."
)
#: Shown on the brief instead of a working Start button when the voice backend is
#: the keyless demo, which only knows its three scripted patients and cannot voice
#: a nursing counterpart.
DEMO_BLOCKED_REASON = "Connect a voice backend in Settings to run this scenario."
#: History filter chip: ``(label, stored mode)``. Hide it when :func:`is_enabled` is False.
HISTORY_FILTER = ("Nursing", SESSION_MODE)
#: Content-report type for a nursing scenario (encounter cases use "patient_case").
CONTENT_REPORT_TYPE = "nursing_case"

#: Live-session labels: (learner, counterpart, input hint, finish button). One
#: counterpart label for every task family — across them the other voice may be a
#: doctor, a nurse, a patient, or a relative, so a role-specific label would be
#: wrong three times out of four.
SESSION_LABELS = ("NURSE (YOU)", "THE OTHER PERSON", "Speak as the nurse…", "FINISH & SCORE")


def pathway_label(pathway: str) -> str:
    """English chip label for a pathway id."""
    return {
        PATHWAY_OET: "OET Nursing",
        PATHWAY_US: "US hospital (NCLEX-RN)",
        PATHWAY_UK_AU: "UK · Australia · NZ",
    }.get(pathway, pathway)


@dataclass(frozen=True)
class Card:
    """One nursing scenario as the picker renders it, resolved from a catalog row alone."""

    id: str
    title: str
    description: str
    task_family: str
    difficulty: str
    asset_path: str
    pathways: tuple[str, ...] = ()
    counterpart: str = ""
    station_minutes: int | None = None


# ── org.json-style readers ──────────────────────────────────────────────────

def _opt_string(source: Any, key: str) -> str:
    """``JSONObject.optString(key)``: absent/null is "", anything else its string form."""
    if not isinstance(source, Mapping):
        return ""
    return _to_string(source.get(key))


def _to_string(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


_DOUBLE = re.compile(
    r"[+-]?(?:NaN|Infinity|(?:\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)[fFdD]?)\Z"
)


def _to_double_or_none(text: str) -> float | None:
    """Kotlin ``String.toDoubleOrNull()`` for the decimal forms a catalog can hold."""
    if not _DOUBLE.match(text):
        return None
    body = text.rstrip("fFdD") if text[-1:] in "fFdD" and "N" not in text and "y" not in text else text
    try:
        return float(body.replace("Infinity", "inf").replace("NaN", "nan"))
    except ValueError:
        return None


def _double_to_int(value: float) -> int:
    """Kotlin ``Double.toInt()``: truncates toward zero, saturates, and maps NaN to 0."""
    if math.isnan(value):
        return 0
    if value >= _INT_MAX:
        return _INT_MAX
    if value <= _INT_MIN:
        return _INT_MIN
    return int(value)


def _station_minutes(raw: Any) -> int | None:
    parsed = _to_double_or_none(_to_string(raw).strip())
    if parsed is None:
        return None
    minutes = _double_to_int(parsed)
    return minutes if minutes > 0 else None


# ── Ordering and filtering ──────────────────────────────────────────────────

def task_family_rank(task_family: str) -> int:
    """Sort rank for a task family.

    An unrecognized family sorts last rather than vanishing: a case that somehow
    shipped with a typo'd family should still be reachable, just demoted.
    """
    try:
        return TASK_FAMILIES.index(task_family)
    except ValueError:
        return _INT_MAX


def ordered_task_families(present: Iterable[str]) -> list[str]:
    """The families to show as filter chips, given what the catalog actually holds.

    Known families keep curriculum order; anything unrecognized is appended
    alphabetically so it is still filterable. A family with no cases never
    renders an empty chip.
    """
    found = {family for family in present if str(family or "").strip()}
    known = [family for family in TASK_FAMILIES if family in found]
    return known + sorted(family for family in found if family not in TASK_FAMILIES)


def ordered_pathways(card_list: Iterable[Card]) -> list[str]:
    """The pathway chips to show, in :data:`PATHWAYS` order, for the pathways the cards carry."""
    found = {pathway for card in card_list for pathway in card.pathways}
    return [pathway for pathway in PATHWAYS if pathway in found]


def filter_by_pathway(card_list: Sequence[Card], pathway: str | None) -> list[Card]:
    """Cards for one goal, or all of them when ``pathway`` is None."""
    if pathway is None:
        return list(card_list)
    return [card for card in card_list if pathway in card.pathways]


def filter_cards(
    card_list: Sequence[Card],
    pathway: str | None = None,
    task_family: str | None = None,
) -> list[Card]:
    """The picker's visible list for the selected goal chip and task chip (None = "All")."""
    return [
        card for card in card_list
        if (task_family is None or card.task_family == task_family)
        and (pathway is None or pathway in card.pathways)
    ]


def task_families_for(card_list: Sequence[Card], pathway: str | None = None) -> list[str]:
    """Task chips to offer under the selected goal.

    Android clears the task chip whenever the goal changes — a family chosen
    under one goal may have no cases under the next, leaving an empty list — and
    only draws this row (and the goal row) when it holds more than one entry.
    """
    return ordered_task_families(card.task_family for card in filter_by_pathway(card_list, pathway))


# ── Cards ───────────────────────────────────────────────────────────────────

def card_from(row: Mapping[str, Any]) -> Card | None:
    """Map one catalog row to a card, or None when the row is not a usable nursing scenario.

    A row is the compact, flat record :func:`catalog_row` produces (Android
    generates the same shape at build time). ``team_title``/``team_description``
    come from the case's ``team_brief``, which is also what the in-session brief
    renders — so the card and the brief can never describe different scenarios.
    """
    if _opt_string(row, "group") != CATALOG_GROUP:
        return None
    asset_path = _opt_string(row, "asset_path")
    if not asset_path.strip():
        return None
    fallback_id = asset_path.rsplit("/", 1)[-1]
    if fallback_id.endswith(".json"):
        fallback_id = fallback_id[: -len(".json")]
    case_id = _opt_string(row, "id")
    if not case_id.strip():
        case_id = fallback_id
    if not case_id.strip():
        return None

    title = _opt_string(row, "team_title")
    if not title.strip():
        title = _opt_string(row, "patient_name")
    if not title.strip():
        title = fallback_id
    description = _opt_string(row, "team_description")
    if not description.strip():
        description = _opt_string(row, "chief_complaint")
    if not description.strip():
        description = "Nursing scenario."

    return Card(
        id=case_id,
        title=title,
        description=description,
        task_family=_opt_string(row, "nursing_task"),
        difficulty=_opt_string(row, "difficulty").lower(),
        asset_path=asset_path,
        pathways=tuple(parse_pathways(row.get("nursing_pathways"))),
        counterpart=_opt_string(row, "counterpart").strip().lower(),
        station_minutes=_station_minutes(row.get("station_minutes")),
    )


def cards(catalog: Iterable[Mapping[str, Any]]) -> list[Card]:
    """Every nursing card in the catalog, in curriculum order then alphabetically by title."""
    found = [card for card in (card_from(row) for row in catalog) if card is not None]
    return sorted(found, key=lambda card: (task_family_rank(card.task_family), card.title))


def parse_pathways(raw: Any) -> list[str]:
    """Pathways as a catalog row carries them (a comma-joined string) or as a case does (a list).

    Unknown ids are dropped, order normalised to :data:`PATHWAYS`.
    """
    if isinstance(raw, str):
        values = raw.split(",")
    elif isinstance(raw, (list, tuple, set, frozenset)):
        values = [_to_string(item) for item in raw]
    else:
        values = []
    found = {value.strip().lower() for value in values}
    return [pathway for pathway in PATHWAYS if pathway in found]


def catalog_row(case: Mapping[str, Any], asset_path: str) -> dict[str, Any]:
    """The flat catalog row for one case JSON.

    Mirrors the nursing-relevant part of Android's ``generateCaseCatalog`` Gradle
    task, which the desktop has no build step for: scalar fields are stringified,
    ``nursing_pathways`` is comma-joined, and the card title/description are
    lifted out of ``team_brief`` (description = patient and situation joined by
    an em dash).
    """
    normalized = str(asset_path or "").replace("\\", "/")
    parts = normalized.split("/")
    group = parts[-2] if len(parts) >= 2 else ""
    row: dict[str, Any] = {
        "asset_path": normalized,
        "group": group,
        "id": _to_string(case.get("id")) if case.get("id") is not None else parts[-1],
    }
    for key in ("difficulty", "patient_name", "chief_complaint", "nursing_task",
                "counterpart", "station_minutes", "urgency"):
        if key in case:
            row[key] = _to_string(case.get(key))
    pathways = case.get("nursing_pathways")
    if isinstance(pathways, (list, tuple)):
        row["nursing_pathways"] = ",".join(_to_string(item) for item in pathways)
    brief = case.get("team_brief")
    if isinstance(brief, Mapping):
        row["team_title"] = _to_string(brief.get("title"))
        row["team_case_type"] = _to_string(brief.get("case_type"))
        patient = _to_string(brief.get("patient")).strip()
        situation = _to_string(brief.get("situation")).strip()
        row["team_description"] = " — ".join(part for part in (patient, situation) if part)
    return row


def load_catalog(cases_dir: str | None = None) -> list[dict[str, Any]]:
    """Catalog rows for every readable JSON in ``<cases_dir>/nursing/``, sorted by file name.

    ``cases_dir`` defaults to ``config.CASES_DIR``. An unreadable or malformed
    file is skipped rather than raised: one bad scenario must not empty the picker.
    """
    if cases_dir is None:
        import config

        cases_dir = config.CASES_DIR
    folder = os.path.join(cases_dir, CATALOG_GROUP)
    if not os.path.isdir(folder):
        return []
    rows: list[dict[str, Any]] = []
    for name in sorted(os.listdir(folder)):
        if not name.lower().endswith(".json"):
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                case = json.load(handle)
        except (OSError, ValueError):
            continue
        if isinstance(case, dict):
            rows.append(catalog_row(case, f"cases/{CATALOG_GROUP}/{name}"))
    return rows


def load_cards(cases_dir: str | None = None) -> list[Card]:
    """Every nursing card on disk, ready for the picker (see :func:`cards`)."""
    return cards(load_catalog(cases_dir))


def load_case(card: Card, data_dir: str | None = None) -> dict[str, Any] | None:
    """The full case JSON behind a card (``asset_path`` is relative to ``config.DATA_DIR``)."""
    if data_dir is None:
        import config

        data_dir = config.DATA_DIR
    path = os.path.join(data_dir, *card.asset_path.split("/"))
    try:
        with open(path, encoding="utf-8") as handle:
            case = json.load(handle)
    except (OSError, ValueError):
        return None
    return case if isinstance(case, dict) else None


def load_eval_template(
    case_data: Mapping[str, Any] | str | None,
    eval_dir: str | None = None,
) -> dict[str, Any]:
    """The rubric a nursing case declares (``data/eval/<eval_template>.json``), or ``{}``.

    Pass the result as ``eval_data`` when creating and analysing the session:
    its ``metrics`` are the rubric anchors and the keys
    :func:`assessment_contract` asks the model to score.
    """
    template = _to_string(_case_root(case_data).get("eval_template")).strip()
    if not template:
        return {}
    if eval_dir is None:
        import config

        eval_dir = config.EVAL_DIR
    try:
        with open(os.path.join(eval_dir, f"{template}.json"), encoding="utf-8") as handle:
            rubric = json.load(handle)
    except (OSError, ValueError):
        return {}
    return rubric if isinstance(rubric, dict) else {}


def counterpart_phrase(counterpart: str) -> str:
    """Who a nursing case puts the learner opposite, as the card meta line reads it."""
    return {
        "physician": "with a doctor",
        "nurse": "with a nurse colleague",
        "interviewer": "with an interviewer",
    }.get(counterpart, f"with a {counterpart}")


def card_meta(card: Card) -> str:
    """One scannable line of how-long and who, e.g. ``"5 min · with a relative"`` ("" if neither)."""
    parts = []
    if card.station_minutes is not None:
        parts.append(f"{card.station_minutes} min")
    if card.counterpart.strip():
        parts.append(counterpart_phrase(card.counterpart))
    return " · ".join(parts)


def card_description(card: Card) -> str:
    """The card body: the meta line, an em dash, then the scenario text."""
    meta = card_meta(card)
    return card.description if not meta else f"{meta} — {card.description}"


def card_context_label(card: Card, difficulty_label: Callable[[str], str] | None = None) -> str:
    """The card's small context line: task family, then difficulty, joined by a bullet."""
    difficulty = card.difficulty
    if difficulty.strip() and difficulty_label is not None:
        difficulty = difficulty_label(difficulty)
    return " • ".join(part for part in (card.task_family, difficulty) if part.strip())


def progress_summary(
    card_list: Sequence[Card],
    progress_by_case: Mapping[str, Any],
    recent_oet_estimate: int | None,
    translate: Callable[[str], str] | None = None,
) -> str:
    """The picker header's progress line, or "" before the first finished scenario.

    ``"Scenarios done: 3/45 · Recent OET estimate: B ≈360"``. ``card_list`` is the
    full (unfiltered) list; ``progress_by_case`` and ``recent_oet_estimate`` come
    from :func:`app.analysis.nursing_scorecard.progress_by_case` and
    :func:`~app.analysis.nursing_scorecard.recent_oet_estimate`. ``translate`` is
    applied to the two templates before substitution.
    """
    from app.analysis import nursing_scorecard

    tr = translate or (lambda text: text)
    ids = {card.id for card in card_list}
    done = sum(1 for case_id in progress_by_case if case_id in ids)
    if done <= 0:
        return ""
    line = (tr(SCENARIOS_DONE_TEMPLATE)
            .replace("{done}", str(done))
            .replace("{total}", str(len(card_list))))
    if recent_oet_estimate is not None:
        line += " · " + (tr(RECENT_OET_TEMPLATE)
                         .replace("{grade}", nursing_scorecard.oet_grade(recent_oet_estimate))
                         .replace("{score}", str(recent_oet_estimate)))
    return line


# ── Case reading ────────────────────────────────────────────────────────────

def _case_root(case: Mapping[str, Any] | str | None) -> Mapping[str, Any]:
    """Accept a case dict or its JSON text; anything unusable reads as an empty case."""
    if isinstance(case, Mapping):
        return case
    if not isinstance(case, str) or not case.strip():
        return {}
    try:
        parsed = json.loads(case)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def is_nursing_case(case_data: Mapping[str, Any] | str | None) -> bool:
    """True when this case JSON declares itself a nursing scenario."""
    mode = _case_root(case_data).get("session_mode")
    return mode is not None and _to_string(mode).strip().lower() == SESSION_MODE


def counterpart_of(case_data: Mapping[str, Any] | str | None) -> str:
    """The counterpart a case declares, or the one its family implies (older cases predate the field)."""
    case = _case_root(case_data)
    declared = _to_string(case.get("counterpart")).strip().lower()
    if declared in COUNTERPARTS:
        return declared
    return nursing_signals.infer_counterpart(_to_string(case.get("nursing_task")))


def framework_of(case_data: Mapping[str, Any] | str | None) -> str:
    """OET role-plays are scored on the OET criteria; every other family on its own rubric."""
    case = _case_root(case_data)
    family = _to_string(case.get("nursing_task")).strip()
    eval_template = _to_string(case.get("eval_template")).strip()
    if family == FAMILY_OET or eval_template == "nursing_oet_roleplay":
        return FRAMEWORK_OET
    return FRAMEWORK_RUBRIC


def must_include(case_data: Mapping[str, Any] | str | None) -> list[str]:
    """The brief's task list — the authority on what the learner was asked to do."""
    brief = _case_root(case_data).get("team_brief")
    raw = brief.get("must_include") if isinstance(brief, Mapping) else None
    if not isinstance(raw, (list, tuple)):
        return []
    return [text for text in (_to_string(item).strip() for item in raw) if text]


# ── Brief (shared sheet with Team Communication) ────────────────────────────

def _brief_case_type(case: Mapping[str, Any]) -> str:
    brief = case.get("team_brief")
    return _to_string(brief.get("case_type")) if isinstance(brief, Mapping) else ""


def station_minutes_of(case_data: Mapping[str, Any] | str | None) -> int | None:
    """The case's ``station_minutes`` as a positive whole number, else None."""
    raw = _case_root(case_data).get("station_minutes")
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    return _station_minutes(raw)


def station_seconds(case_data: Mapping[str, Any] | str | None) -> int:
    """Station length to show beside the session clock, in seconds; 0 when the case has none.

    OET role-plays are five minutes, so the learner practises pacing the
    conversation the way the exam will time it.
    """
    return (station_minutes_of(case_data) or 0) * 60


def brief_heading(case_data: Mapping[str, Any] | str | None) -> str:
    """Title of the pre-session brief sheet for this case."""
    case = _case_root(case_data)
    case_type = _brief_case_type(case)
    if case_type == "skill_drill":
        return "Communication skill drill"
    if case_type == "oet_roleplay":
        return "OET role-play card"
    if case_type == "interview":
        return "Interview brief"
    if is_nursing_case(case):
        return "Nursing scenario brief"
    return "Team handoff brief"


OET_BRIEF_SUBTITLE_TEMPLATE = (
    "Exam format: read the card for up to 3 minutes, then a {n}-minute role-play. "
    "The card stays open during the conversation."
)
DEFAULT_BRIEF_SUBTITLE = "Keep this brief open during the conversation."


def brief_subtitle(
    case_data: Mapping[str, Any] | str | None,
    translate: Callable[[str], str] | None = None,
) -> str:
    """Line under the brief title. OET gives 3 minutes to read the card; the role-play runs ~5."""
    tr = translate or (lambda text: text)
    case = _case_root(case_data)
    if _brief_case_type(case) == "oet_roleplay":
        minutes = station_minutes_of(case) or 5
        return tr(OET_BRIEF_SUBTITLE_TEMPLATE).replace("{n}", str(minutes))
    return tr(DEFAULT_BRIEF_SUBTITLE)


def must_include_heading(case_data: Mapping[str, Any] | str | None) -> str:
    """Heading of the brief's task list.

    OET cards list tasks, and every one is scored — said in the exam's own terms.
    """
    case = _case_root(case_data)
    case_type = _brief_case_type(case)
    if case_type == "oet_roleplay":
        return "Tasks on your card (each one is scored)"
    if case_type == "interview":
        return "What to show the interviewer"
    return "Tasks (each one is scored)" if is_nursing_case(case) else "Include in your message"


# ── Live role-play ──────────────────────────────────────────────────────────

def live_role_play_rules(counterpart: str, task_family: str) -> str:
    """Rules appended to every nursing persona for the live voice session.

    Each case authors who the counterpart is and how they push back; these are
    the behaviours every one of them needs so the session trains the learner
    rather than rescuing them — above all, never finishing the task for the
    nurse and never turning into an English teacher mid-scenario.
    """
    who = str(counterpart or "").strip().lower()
    family = str(task_family or "").strip()
    if family == FAMILY_OET:
        extra = (
            "\n- This is an OET-style role-play of about five minutes. Let the nurse lead. Raise your "
            "worry or resistance early and hold it until the nurse genuinely addresses it. When the "
            "tasks feel covered, wind down naturally (thank them, confirm what you will do)."
        )
    elif family == FAMILY_INTERVIEW or who == "interviewer":
        extra = (
            "\n- Ask one question at a time and wait for the full answer. Probe a vague answer once "
            "before moving on. Never tell the candidate how they did."
        )
    elif who in nursing_signals.CLINICIAN_COUNTERPARTS:
        extra = (
            "\n- You are a busy colleague. If the nurse's message is unclear, disorganised, or has no "
            "request, respond the way a real colleague would (ask what they need, or what their "
            "concern is) rather than filling the gap for them."
        )
    else:
        extra = (
            "\n- You are not medically trained. If the nurse uses a medical term or abbreviation without "
            "explaining it, ask what it means."
        )
    # Kotlin: a raw literal followed by `.trimEnd()` (no trimIndent), so the two
    # leading newlines stay and only the trailing one goes.
    return ("""

NURSING ROLE-PLAY RULES: You are voicing the other person in a spoken nursing practice scenario. The
learner is the nurse, speaking English as a second language.
- Stay in character for the whole conversation. Never mention being an AI, a simulation, or a test.
- Keep each turn short and spoken (usually one to three sentences). React to what the nurse actually
  said, not to what the case expects them to say.
- Never coach, hint, score, or correct the nurse's English, and never complete the nurse's task for
  them (do not volunteer the key information they are supposed to ask for, explain, or request).
- If you genuinely cannot understand something the nurse said, ask them to repeat or rephrase it,
  as a real person would.""" + extra + "\n").rstrip()


# ── Scoring ─────────────────────────────────────────────────────────────────

# Scoping note appended to the post-session analysis prompt for a nursing session.
#
# This exists because the analysis schema is a fixed two-way branch: everyday
# sessions get the everyday keys, and *everything else* — nursing included — gets
# the clinical schema, which asks for a SOAP note, a history-completeness
# fraction, an ideas/concerns/expectations flag, and a `clinical_reasoning_score`.
# Those are the right questions for a physician taking a history and the wrong
# ones for a nurse handing over a patient or teaching an inhaler.
#
# Widening the schema per profession would change the shape of every stored
# session, so instead this note does what the follow-up and exam notes already
# do: it keeps the schema and redefines what the keys mean for this session. The
# rubric anchors carried alongside it (SCORING RUBRIC ANCHORS, from
# `data/eval/nursing_*.json`) stay the authority on quality.
SCORING_NOTE = trim_indent("""

NURSING SCOPE SCORING NOTE: This session is a nursing scenario, not a physician history-taking
station. The learner is a nurse, and the other voice may be a physician, another nurse, a patient,
or a relative. Score only what a nurse is responsible for: the structure, clarity, and safety of
what they said, and whether they achieved the task set out in the case brief.

Do not require, and do not reward, a diagnosis, a differential, a prescribing decision, or a
physician's management plan. A nurse who correctly states a concern and escalates it — rather than
naming the underlying diagnosis — has done the right thing, and a nurse who declines to answer
something outside their scope and says who will answer it has also done the right thing. Score
those as strengths, never as gaps.

Map the required score keys onto this session as follows, and judge each one against the supplied
rubric anchors rather than the generic clinical meaning of its name:
- `clinical_reasoning_score` — nursing judgement: the completeness and structure of the assessment,
  handover, or teaching, whether the urgency and the specific request were made explicit, and
  whether the learner stayed within nursing scope.
- `medical_accuracy_score` — accuracy and precision of the clinical information the learner
  conveyed: observations, trends, outstanding tasks, warning signs, and terminology.
- `professionalism_score` — collegiality and advocacy, including holding a safety concern under
  pushback from a more senior clinician, and empathy toward a patient or relative.
- `grammar_score` and `fluency_score` — spoken English as usual.

For the remaining clinical keys: set `history_completeness` to how completely the learner covered
what the case brief's `must_include` list required, not to how much past medical history they
elicited. Set `ice_elicited` true only when eliciting the patient's or relative's own ideas,
concerns, or expectations was actually part of this nursing task. Fill `soap_note` only with what
the transcript supports for this task, and leave any section empty rather than inventing a clinical
workup the nurse was never asked to perform. Report a `misconception_review` entry only for a
clinical claim the learner actually made, never for a physician-level judgement they correctly
left alone.

The case brief was visible to the learner throughout, by design: these scenarios assess structured
spoken communication, not recall of the chart. Do not penalize the learner for reading from it.
    """)

#: Extra mapping for OET role-plays: the five stored scores in OET terms.
OET_NOTE = trim_indent("""
OET ROLE-PLAY NOTE: This is an OET-style Nursing Speaking role-play (about five minutes, nurse with
a patient, relative or carer). Judge it the way an OET assessor would: on the four linguistic
criteria (Intelligibility, Fluency, Appropriateness of Language, Resources of Grammar and
Expression, each 0-6) and the five clinical communication criteria (Relationship-building,
Understanding and Incorporating the Patient's Perspective, Providing Structure,
Information-gathering, Information-giving, each 0-3). Keep the five stored 0-100 scores consistent
with those bands: `grammar_score` = Resources of Grammar and Expression; `fluency_score` = Fluency
together with Intelligibility; `professionalism_score` = Relationship-building together with the
Patient's Perspective; `clinical_reasoning_score` = Providing Structure together with
Information-gathering; `medical_accuracy_score` = Information-giving together with
Appropriateness of Language. Clinical knowledge is not assessed in OET Speaking — never lower a
score for a clinical detail the card did not ask for. Covering every task on the card matters.
    """)

#: Extra mapping for job interviews: the clinical keys mean the interview dimensions.
INTERVIEW_NOTE = trim_indent("""
NURSE JOB INTERVIEW NOTE: This is an employment interview, not a clinical encounter. The other voice
is an interviewer. Map the stored scores as follows: `clinical_reasoning_score` = answer structure
(STAR for behavioural questions) together with clinical judgement and safety in any scenario
question; `medical_accuracy_score` = accuracy of clinical content and use of the destination
country's terminology; `professionalism_score` = motivation, fit, and professional presence. Leave
`soap_note` sections empty and set `ice_elicited` false. Judge what the candidate said about their
own experience as given — do not invent facts about their background.
    """)


def scoring_note(case_data: Mapping[str, Any] | str | None) -> str:
    """The complete nursing scoring note for one case: the scope note plus its framework's mapping."""
    case = _case_root(case_data)
    family = _to_string(case.get("nursing_task")).strip()
    note = SCORING_NOTE
    if framework_of(case) == FRAMEWORK_OET:
        note += "\n\n" + OET_NOTE
    elif family == FAMILY_INTERVIEW:
        note += "\n\n" + INTERVIEW_NOTE
    return note


def assessment_contract(
    case_data: Mapping[str, Any] | str | None,
    eval_data: Mapping[str, Any] | None,
) -> str:
    """The extra JSON key a nursing session's analysis must return, ``nursing_assessment``.

    :mod:`app.analysis.nursing_scorecard` turns that object into the nursing
    feedback card. Append this *after* anything that length-caps the prompt, so
    a long case never truncates the contract away. Extra keys are safe: the main
    parser ignores what it does not know, and the raw response is stored verbatim
    for History to rebuild the card.

    Rubric metric keys are listed in ``eval_data["metrics"]`` order, which on the
    desktop (and on a device) is the order the eval template was authored in.
    """
    case = _case_root(case_data)
    tasks = must_include(case)
    task_lines = (
        "\n".join(f"{index + 1}. {task}" for index, task in enumerate(tasks))
        if tasks else "(none listed)"
    )
    if framework_of(case) == FRAMEWORK_OET:
        linguistic = ", ".join(f"\"{key}\"" for key, _ in OET_LINGUISTIC)
        clinical = ", ".join(f"\"{key}\"" for key, _ in OET_CLINICAL)
        criteria_spec = (
            "\n    \"criteria\": {"
            f"\n      // OET linguistic criteria, integer band 0-6 each: {linguistic}"
            f"\n      // OET clinical communication criteria, integer band 0-3 each: {clinical}"
            "\n      \"<criterion key>\": {\"band\": <integer>, \"evidence\": \"<short transcript quote or reason>\"}"
            "\n    },"
        )
    else:
        metrics = (eval_data or {}).get("metrics")
        pairs = []
        if isinstance(metrics, Mapping):
            for key, value in metrics.items():
                label = value.get("label") if isinstance(value, Mapping) else None
                pairs.append((_to_string(key), _to_string(label) if label is not None else _to_string(key)))
        keys = ", ".join(f"\"{key}\" ({label})" for key, label in pairs) or "the rubric metric keys"
        criteria_spec = (
            "\n    \"criteria\": {"
            f"\n      // One entry for EVERY rubric metric key: {keys}"
            "\n      \"<metric key>\": {\"score\": <integer 0-100 judged against that metric's anchors>, \"evidence\": \"<short transcript quote or reason>\"}"
            "\n    },"
        )
    return (
        "\n\nNURSING ASSESSMENT OUTPUT (required for this session): add a top-level key \"nursing_assessment\" to"
        "\nyour JSON output, in addition to every other required key:"
        "\n"
        "\n\"nursing_assessment\": {" + criteria_spec +
        "\n    \"task_items\": ["
        "\n      // One entry per task below, in this exact order, restating the task text in \"item\"."
        "\n      {\"item\": \"<task text>\", \"status\": \"done | partial | missed\", \"evidence\": \"<short transcript quote, or what was missing>\"}"
        "\n    ],"
        "\n    \"safety_flags\": ["
        "\n      // Only for something the learner actually SAID or clearly failed to do that could harm a"
        "\n      // patient or breach professional standards (wrong information, unsafe advice, missed"
        "\n      // escalation of a deteriorating patient, privacy breach). Empty array when there is none."
        "\n      {\"issue\": \"<what was unsafe>\", \"severity\": \"critical | major | minor\", \"quote\": \"<learner's words>\"}"
        "\n    ],"
        "\n    \"line_upgrades\": ["
        "\n      // 1-3 of the learner's weakest spoken lines for this task, rewritten the way a confident"
        "\n      // native-speaking nurse in the destination country would say them."
        "\n      {\"original\": \"<learner's exact words>\", \"better\": \"<improved line>\", \"why\": \"<one short reason>\"}"
        "\n    ]"
        "\n}"
        "\n"
        "\nTasks from the learner's brief (score each one):"
        "\n" + task_lines +
        "\n"
        "\nJudge \"status\" strictly from the transcript: \"done\" needs clear evidence, \"partial\" means attempted"
        "\nbut incomplete or unclear, \"missed\" means no attempt. Never invent quotes."
    )
