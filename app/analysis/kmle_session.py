"""Korean CPX session orchestration — the UI-free half of Android's ViewModel.

On Android this logic sits inside `ui/MainViewModel.kt` (and two screens:
`KmleCpxScreens.kt`, `KmleStudyScreen.kt`, `KmleMockScreen.kt`) wrapped in
coroutines and `StateFlow`s. None of it draws anything, so it is ported here as
plain functions over plain data; a tkinter screen only has to call them.

What lives here:

* practice settings (`KmlePrefs`, the `kmle_cpx_*` setting keys)
* picking a case for a station, unseen patients first (`prepare_session`)
* composing a launch (`KmleCpxLaunch`) and re-scoping it
* the mock exam circuit (`start_mock_exam`, `record_mock_station`)
* live examination detection (`detect_exam_maneuvers`)
* grading a finished station (`grade`) and the strings stored with it
* reading stored rows back: result cards, verdict corrections, coverage of the
  official list, the learner's most-missed lines, the all-cases browser

Nothing here imports tkinter, opens a socket, or touches the DB except through
the two small settings helpers, which take the getter/setter as arguments (the
default is `app.db.queries`).

Session rows are read with `row[key]`, so a `sqlite3.Row`, a dict, or any mapping
with the `sessions` column names works.
"""
from __future__ import annotations

import os
import random as _random
import time
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Mapping, Sequence

from app.analysis import kmle_cpx, kmle_cpx_scorecard, kmle_peer, sp_script
from app.analysis import org_json as oj

# ── Voice-layer constants ─────────────────────────────────────────────────────
#
# Two things Android's voice layer special-cases for a CPX session. They are data,
# so they are kept with the track; wiring them into the voice clients is the
# caller's job.

# `VoiceManager`: the OpenAI Realtime input-transcription language for a CPX
# session (every other mode leaves it unset). Without it Korean speech is often
# transcribed as English-sounding text, which the examination detector and the
# grader then read.
TRANSCRIPTION_LANGUAGE = "ko"

# `MockVoiceClient.MOCK_KMLE_PATIENT_LINES`: a short Korean scripted patient so
# the track runs offline (`--dev`) too.
MOCK_PATIENT_LINES = (
    "안녕하세요.",
    "소변볼 때 아파서 왔어요.",
    "이틀 전부터요.",
    "화끈거리고 따가워요. 끝날 때 더 아파요.",
    "네, 자주 마려워요.",
    "아니요, 열은 없었어요.",
    "혹시 콩팥까지 번진 건 아닌가 걱정돼요.",
    "네, 알겠습니다. 감사합니다.",
)

# Desktop only: the learner's half of the `--dev` auto-played movie (Android has
# no such harness — its mock waits for typed turns). One line performs an
# examination out loud, so the finding banner can be exercised offline too.
MOCK_LEARNER_LINES = (
    "안녕하세요, 저는 학생의사입니다. 성함과 나이를 확인해도 될까요?",
    "오늘 어떻게 오셨어요?",
    "언제부터 그러셨어요?",
    "어떻게 아프세요? 소변 볼 때 양상을 자세히 말씀해 주세요.",
    "소변을 자주 보시나요? 열이 나거나 옆구리가 아프지는 않으세요?",
    "배를 눌러 보겠습니다. 아랫배를 촉진하겠습니다.",
    "혹시 걱정되는 점이 있으세요?",
)

# `PromptBuilder.buildSystemPrompt` appends these two notes to every live prompt,
# the CPX patient's included. The desktop prompt builder has no shared tail, so
# they are kept here for this path (`live_system_prompt`).
SESSION_CONTINUITY_NOTE = (
    "\n\nIMPORTANT: If your connection to the user is briefly interrupted and reconnects, "
    "or if you are reminded partway through that the conversation is continuing, treat "
    "everything that already happened as real and already-established. Never restart the "
    "scene, never re-introduce yourself, and never reinterpret who anyone is or what already "
    "happened — pick the conversation up naturally from where it left off."
)
NO_SAFETY_DISCLAIMER_NOTE = (
    "\n\nIMPORTANT: You are playing a character in a training roleplay for a qualified "
    "clinician — you are never the one giving medical advice, so no safety disclaimer is "
    "ever warranted. Never say or append anything like \"this is not medical advice\", "
    "\"this is not a diagnosis\", \"consult a healthcare professional\", or \"seek "
    "professional medical attention\". Never step outside the character to add a note, "
    "caveat, or reminder of any kind. Speak only the words your character would speak."
)


def live_system_prompt(case_json: Mapping[str, Any] | str) -> str:
    """The live patient prompt for a station, as Android's voice layer receives it."""
    return kmle_cpx.build_patient_prompt(case_json) + KMLE_SESSION_NOTES


KMLE_SESSION_NOTES = ('\n\n[대화 유지]\n'
    '- 연결이 잠깐 끊겼다가 다시 이어지거나, 대화가 계속되고 있다는 안내를 중간에 받아도, 지금까지 있었던 일은 모두 실제로 있었던 일입니다. 처음부터 다시 시작하거나 자기소개를 다시 하지 않고, 끊긴 곳에서 자연스럽게 이어 갑니다.\n'
    '- 학생이 "음", "어", "그러니까"처럼 머뭇거리거나 문장을 끝맺지 않았으면 다음 말을 기다립니다. 응답이 필요해도 한국어로 "네?" 정도로만 받습니다. 학생의 말이나 계획을 추측해서 완성하거나 다음 진행을 안내하거나 진료를 마무리하지 않습니다. 영어나 다른 언어로 넘어가지 않습니다.\n'
    '- 괄호 속 지문이나 행동 묘사를 소리 내어 말하지 않습니다. 환자가 실제로 할 말만 합니다.\n'
    '- 당신은 진료 연습 속의 환자 역할이며 의학적 조언을 하는 사람이 아닙니다. "이것은 의학적 조언이 아닙니다", "진단이 아닙니다", "전문가와 상담하세요" 같은 안내나 주의 문구를 말하거나 덧붙이지 않습니다. 역할 밖으로 나와 설명하지 않습니다.')


# ── Practice settings ─────────────────────────────────────────────────────────

PREF_SCOPE = "kmle_cpx_scope"
PREF_SHOW_COMPLAINT = "kmle_cpx_show_complaint"
PREF_STRICT_TIMER = "kmle_cpx_strict_timer"
PREF_SHOW_FINDINGS = "kmle_cpx_show_findings"
PREF_SHOW_HINT = "kmle_cpx_show_hint"
# + presentation id: the comma-joined case ids already played at that station.
PLAYED_KEY_PREFIX = "kmle_cpx_played_"

GetSetting = Callable[[str, str], str]
SetSetting = Callable[[str, str], None]


def _default_get() -> GetSetting:
    from app.db.queries import get_setting

    return get_setting


def _default_set() -> SetSetting:
    from app.db.queries import set_setting

    return set_setting


@dataclass(frozen=True)
class KmlePrefs:
    """The learner's CPX practice settings (`MainViewModel.KmlePrefs`).

    How far each station goes, whether the sheet shows the complaint
    (school-practice style; the national exam dropped it in 2026), whether the
    station clock ends the session at time like the exam, and whether performed
    examinations show their findings.
    """

    scope: str = kmle_cpx.SCOPE_FULL
    show_complaint: bool = False
    strict_timer: bool = False
    show_findings: bool = True
    # Beginner aid: the station's checklist, with model lines, in the in-station sheet.
    show_checklist_hint: bool = False


def read_prefs(get_setting: GetSetting | None = None) -> KmlePrefs:
    """The stored practice settings, with Android's defaults for unset keys."""
    get = get_setting or _default_get()
    return KmlePrefs(
        scope=kmle_cpx.normalize_scope(get(PREF_SCOPE, kmle_cpx.SCOPE_FULL)),
        show_complaint=get(PREF_SHOW_COMPLAINT, "false") == "true",
        strict_timer=get(PREF_STRICT_TIMER, "false") == "true",
        show_findings=get(PREF_SHOW_FINDINGS, "true") == "true",
        show_checklist_hint=get(PREF_SHOW_HINT, "false") == "true",
    )


def prefs_to_settings(prefs: KmlePrefs) -> dict[str, str]:
    """The setting rows `prefs` is stored as ("true" / "false", like Kotlin's `Boolean.toString`)."""
    return {
        PREF_SCOPE: kmle_cpx.normalize_scope(prefs.scope),
        PREF_SHOW_COMPLAINT: "true" if prefs.show_complaint else "false",
        PREF_STRICT_TIMER: "true" if prefs.strict_timer else "false",
        PREF_SHOW_FINDINGS: "true" if prefs.show_findings else "false",
        PREF_SHOW_HINT: "true" if prefs.show_checklist_hint else "false",
    }


def write_prefs(prefs: KmlePrefs, set_setting: SetSetting | None = None) -> KmlePrefs:
    """Store `prefs` and return them with the scope normalised (`updateKmlePrefs`)."""
    store = set_setting or _default_set()
    for key, value in prefs_to_settings(prefs).items():
        store(key, value)
    return replace(prefs, scope=kmle_cpx.normalize_scope(prefs.scope))


def mock_station_prefs(prefs: KmlePrefs) -> KmlePrefs:
    """What a mock-exam station runs with: strict clock, no findings, complaint hint or checklist."""
    return replace(prefs, strict_timer=True, show_findings=False, show_complaint=False, show_checklist_hint=False)


# ── The case library ──────────────────────────────────────────────────────────
#
# Android reads a build-generated `case_catalog.json` (id -> asset path, folder,
# age, gender, difficulty). The desktop has no build step, so the same catalog is
# read from `data/cases/<group>/<id>.json` once and cached.

@dataclass(frozen=True)
class CatalogRow:
    id: str
    path: str
    group: str
    age: str
    gender: str
    difficulty: str


_catalog_cache: tuple[str, dict[str, CatalogRow]] | None = None


def case_catalog() -> dict[str, CatalogRow]:
    """Every case under `data/cases/`, by id (first folder wins on a duplicate id)."""
    global _catalog_cache
    import config

    root = config.CASES_DIR
    if _catalog_cache is not None and _catalog_cache[0] == root:
        return _catalog_cache[1]
    rows: dict[str, CatalogRow] = {}
    try:
        groups = sorted(name for name in os.listdir(root) if os.path.isdir(os.path.join(root, name)))
    except OSError:
        groups = []
    for group in groups:
        folder = os.path.join(root, group)
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".json"):
                continue
            path = os.path.join(folder, name)
            try:
                with open(path, encoding="utf-8") as handle:
                    case = oj.parse_object(handle.read())
            except OSError:
                case = None
            if case is None:
                continue
            case_id = oj.opt_string(case, "id").strip() or name[:-len(".json")]
            rows.setdefault(case_id, CatalogRow(
                id=case_id,
                path=path,
                group=group,
                age=oj.opt_string(case, "age"),
                gender=oj.opt_string(case, "gender"),
                difficulty=oj.opt_string(case, "difficulty"),
            ))
    _catalog_cache = (root, rows)
    return rows


def clear_caches() -> None:
    """Forget the case catalog and the cached content files (tests, a content resync)."""
    global _catalog_cache
    _catalog_cache = None
    kmle_cpx.clear_content_cache()


def load_case_text(case_id: str) -> str:
    """The English case file's text, or "" when the library has no such case."""
    row = case_catalog().get(case_id)
    if row is None:
        return ""
    try:
        with open(row.path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


# ── Launching a station ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class KmleCpxLaunch:
    """A composed station, ready to start (`MainViewModel.KmleCpxLaunch`).

    `case_json` is what the session stores as `raw_case_json` and what
    `kmle_cpx.build_patient_prompt` reads.
    """

    case_id: str
    title: str
    case_json: str
    door_note: str
    scope: str = kmle_cpx.SCOPE_FULL

    @property
    def situation_card(self) -> kmle_cpx.SituationCard | None:
        """The problem sheet for this launch, as the session will store it."""
        session = kmle_cpx.session_case(self.case_json)
        return session.situation_card if session is not None else None


def played_setting_key(presentation_id: str) -> str:
    return f"{PLAYED_KEY_PREFIX}{presentation_id}"


def parse_played(stored: str | None) -> list[str]:
    """The case ids already played at a station, in the order stored."""
    return list(dict.fromkeys(part for part in (stored or "").split(",") if part.strip()))


def pick_case(
    candidates: Sequence[str], played: Iterable[str], rng: Any = None,
) -> tuple[str, list[str]]:
    """Choose the next patient for a station: `(case_id, played_after)`.

    Cases the learner has not met yet for this presentation come first, so
    repeating a station rotates through its patients before any repeats; once all
    have been met the rotation starts over from the one just drawn.
    """
    chooser = rng or _random
    played_list = list(dict.fromkeys(played))
    fresh = [c for c in candidates if c not in played_list]
    case_id = chooser.choice(fresh or list(candidates))
    next_played = [case_id] if not fresh else list(dict.fromkeys(played_list + [case_id]))
    return case_id, next_played


def compose_launch(
    presentation_text: str,
    presentation: kmle_cpx.Presentation,
    case_id: str,
    door_complaint: str,
    speaker: str,
    scope: str = kmle_cpx.SCOPE_FULL,
) -> KmleCpxLaunch | None:
    """Compose the session case for one English case at one station; None when the case is missing."""
    base = load_case_text(case_id)
    if not base.strip():
        return None
    case_obj = oj.parse_object(base)
    if case_obj is None:
        return None
    age = kmle_cpx.age_of(case_obj)
    gender = kmle_cpx.gender_of(case_obj)
    scope = kmle_cpx.normalize_scope(scope)
    return KmleCpxLaunch(
        case_id=case_id,
        title=kmle_cpx.session_title(presentation, age, gender, door_complaint),
        case_json=kmle_cpx.compose_case_json(
            base, presentation_text, kmle_cpx.load_common_text(), door_complaint, speaker,
            scope=scope, maneuvers_json=sp_script.load_maneuvers_text(),
        ),
        door_note=kmle_cpx.door_note(
            presentation, age, gender, door_complaint,
            kmle_cpx.is_child(age) or speaker == kmle_cpx.SPEAKER_GUARDIAN,
        ),
        scope=scope,
    )


def station_candidates(presentation: kmle_cpx.Presentation, index: Mapping[str, kmle_cpx.IndexEntry]) -> list[str]:
    """The station's pool restricted to cases the library actually ships."""
    catalog = case_catalog()
    return [case_id for case_id in kmle_cpx.case_pool(presentation, index) if case_id in catalog]


def prepare_session(
    presentation_id: str,
    scope: str | None = None,
    *,
    get_setting: GetSetting | None = None,
    set_setting: SetSetting | None = None,
    rng: Any = None,
) -> KmleCpxLaunch | None:
    """Pick a case for `presentation_id` and compose its Korean CPX session case.

    Unseen patients first (see `pick_case`); the rotation is remembered in the
    `kmle_cpx_played_<id>` setting. `scope` defaults to the stored practice scope.
    None when the presentation or all its cases are missing.
    """
    get = get_setting or _default_get()
    store = set_setting or _default_set()
    presentation_text = kmle_cpx.load_presentation_text(presentation_id)
    presentation = kmle_cpx.parse_presentation(presentation_text)
    if presentation is None:
        return None
    index = kmle_cpx.load_case_index()
    candidates = station_candidates(presentation, index)
    if not candidates:
        return None
    played_key = played_setting_key(presentation_id)
    case_id, next_played = pick_case(candidates, parse_played(get(played_key, "")), rng)
    store(played_key, ",".join(next_played))
    # A case a station lists itself may be filed elsewhere in the index (its lead complaint
    # fits another station better); its index door line then describes that other complaint.
    entry = index.get(case_id)
    if entry is not None and entry.presentation_id != presentation.id:
        entry = None
    if scope is None:
        scope = read_prefs(get).scope
    return compose_launch(
        presentation_text, presentation, case_id,
        entry.door_complaint if entry else "", entry.speaker if entry else "", scope,
    )


def prepare_case(
    case_id: str, scope: str | None = None, *, get_setting: GetSetting | None = None,
) -> KmleCpxLaunch | None:
    """Compose a CPX session for one specific case, at the station the case index files it under."""
    entry = kmle_cpx.load_case_index().get(case_id)
    presentation_id = entry.presentation_id if entry else kmle_cpx.GENERAL_PRESENTATION
    presentation_text = kmle_cpx.load_presentation_text(presentation_id)
    presentation = kmle_cpx.parse_presentation(presentation_text)
    if presentation is None:
        return None
    if scope is None:
        scope = read_prefs(get_setting).scope
    return compose_launch(
        presentation_text, presentation, case_id,
        entry.door_complaint if entry else "", entry.speaker if entry else "", scope,
    )


def rescope_launch(launch: KmleCpxLaunch, scope: str) -> KmleCpxLaunch:
    """The same launch with another practice scope.

    Android also remembers the scope for next time; do that with
    `write_prefs(replace(prefs, scope=scope))`.
    """
    return replace(
        launch,
        case_json=kmle_cpx.with_scope(launch.case_json, scope),
        scope=kmle_cpx.normalize_scope(scope),
    )


def open_peer(launch: KmleCpxLaunch) -> KmleCpxLaunch:
    """The launch marked as a peer role-play session (`MainViewModel.openKmlePeer`)."""
    return replace(launch, case_json=kmle_peer.mark_peer(launch.case_json))


def pool_sizes(presentations: Iterable[kmle_cpx.Presentation] | None = None) -> dict[str, int]:
    """How many shipped cases each station can play, by presentation id."""
    index = kmle_cpx.load_case_index()
    stations = kmle_cpx.load_presentations() if presentations is None else presentations
    return {p.id: len(station_candidates(p, index)) for p in stations}


# ── The all-cases browser ─────────────────────────────────────────────────────

# Korean names for the case library's body-system folders (`data/cases/<system>/`).
SYSTEM_LABELS = {
    "allergy": "알레르기", "cardio": "순환기", "cs": "흉부외과", "derm": "피부과",
    "em": "응급의학", "endo": "내분비", "ent": "이비인후과", "fm": "가정의학",
    "gi": "소화기", "gs": "일반외과", "hemato": "혈액종양", "id": "감염",
    "nephro": "신장", "neuro": "신경과", "ns": "신경외과", "obgyn": "산부인과",
    "opht": "안과", "ortho": "정형외과", "peds": "소아청소년과", "pmr": "재활의학",
    "ps": "성형외과", "psych": "정신건강의학", "pulm": "호흡기", "rheum": "류마티스",
    "urology": "비뇨의학",
}


def system_label(system: str) -> str:
    return SYSTEM_LABELS.get(system, system)


def difficulty_label(difficulty: str) -> str:
    return {"beginner": "기초", "intermediate": "중급", "advanced": "고급"}.get(difficulty, "")


@dataclass(frozen=True)
class KmleCaseRow:
    """One row of the CPX "all cases" browser. Deliberately carries no diagnosis."""

    case_id: str
    system: str
    age: int | None
    gender: str
    difficulty: str
    door_complaint: str
    presentation_id: str
    presentation_title: str


def load_case_rows() -> list[KmleCaseRow]:
    """Every case in the CPX index that the library ships, in body-system then id order."""
    titles = {p.id: p.title for p in kmle_cpx.load_presentations()}
    catalog = case_catalog()
    rows: list[KmleCaseRow] = []
    for entry in kmle_cpx.load_case_index().values():
        row = catalog.get(entry.case_id)
        if row is None:
            continue
        age = oj.to_double_or_none(row.age)
        gender = row.gender.strip().lower()
        rows.append(KmleCaseRow(
            case_id=entry.case_id,
            system=row.group,
            age=int(age) if age is not None else None,
            gender="female" if gender.startswith("f") else "male" if gender.startswith("m") else "",
            difficulty=row.difficulty.lower(),
            door_complaint=entry.door_complaint,
            presentation_id=entry.presentation_id,
            presentation_title=titles.get(entry.presentation_id, "기타 증상"),
        ))
    return sorted(rows, key=lambda r: (r.system, r.case_id))


# ── Mock exam (모의고사) ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class KmleMockExam:
    """A circuit of stations run back to back like exam day.

    Each from a different official clinical presentation, full scope, strict
    clock, no study aids, and no feedback until the last station — then one
    summary with an estimated pass verdict.
    """

    id: str
    launches: tuple[KmleCpxLaunch, ...]
    # Stations completed so far, in order (their session row ids).
    session_ids: tuple[int, ...] = ()

    @property
    def index(self) -> int:
        return len(self.session_ids)

    @property
    def finished(self) -> bool:
        return len(self.session_ids) >= len(self.launches)

    @property
    def current(self) -> KmleCpxLaunch | None:
        return self.launches[self.index] if self.index < len(self.launches) else None


def new_mock_exam_id(now_ms: int | None = None) -> str:
    return f"mock_{int(time.time() * 1000) if now_ms is None else now_ms}"


def start_mock_exam(
    station_count: int,
    *,
    presentations: Iterable[kmle_cpx.Presentation] | None = None,
    prepare: Callable[[str], KmleCpxLaunch | None] | None = None,
    exam_id: str | None = None,
    rng: Any = None,
) -> KmleMockExam | None:
    """Draw a circuit of up to `station_count` stations, one per official item.

    The official items are shuffled, one station is drawn from each, and each is
    composed at full scope and tagged with the exam id and its position. `prepare`
    defaults to `prepare_session`; a station that cannot be prepared is skipped.
    None when nothing could be prepared.
    """
    chooser = rng or _random
    prepare = prepare or (lambda presentation_id: prepare_session(presentation_id, rng=rng))
    exam_id = exam_id or new_mock_exam_id()
    by_item = official_item_groups(kmle_cpx.load_presentations() if presentations is None else presentations)
    items = list(by_item)
    chooser.shuffle(items)
    launches: list[KmleCpxLaunch] = []
    for item in items:
        if len(launches) >= station_count:
            break
        station = chooser.choice(by_item[item])
        launch = prepare(station.id)
        if launch is None:
            continue
        scoped = kmle_cpx.with_scope(launch.case_json, kmle_cpx.SCOPE_FULL)
        launches.append(replace(
            launch,
            case_json=kmle_cpx.with_mock_exam(scoped, exam_id, len(launches)),
            title=f"모의고사 {len(launches) + 1}번 · {launch.title}",
            scope=kmle_cpx.SCOPE_FULL,
        ))
    return KmleMockExam(exam_id, tuple(launches)) if launches else None


def is_mock_running(mock: KmleMockExam | None) -> bool:
    """True while a circuit is in progress (not yet at its summary)."""
    return mock is not None and not mock.finished


def in_mock_circuit(case_json: Mapping[str, Any] | str | None, mock: KmleMockExam | None) -> bool:
    """True when this session case is a station of the running circuit."""
    exam_id = kmle_cpx.mock_exam_id(case_json)
    return bool(exam_id) and mock is not None and exam_id == mock.id


def record_mock_station(
    mock: KmleMockExam | None, case_json: Mapping[str, Any] | str | None, session_id: int,
) -> tuple[KmleMockExam | None, bool]:
    """Call when a station's session is stored: `(circuit_after, belonged_to_it)`.

    When it belonged, the circuit moves on to the next room and the station's
    card waits for the summary.
    """
    if mock is None or mock.finished or kmle_cpx.mock_exam_id(case_json) != mock.id:
        return mock, False
    return replace(mock, session_ids=mock.session_ids + (session_id,)), True


def mock_scores(mock: KmleMockExam, sessions: Iterable[Any]) -> list[int | None]:
    """Each completed station's score in circuit order; None for an ungraded or missing row."""
    by_id = {_value(row, "id"): row for row in sessions}
    return [
        stored_overall(by_id[session_id]) if session_id in by_id else None
        for session_id in mock.session_ids
    ]


# ── Live examination detection ────────────────────────────────────────────────

def detect_exam_maneuvers(
    case_json: Mapping[str, Any] | str | kmle_cpx.SessionCase | None,
    learner_turn: str,
    revealed: Sequence[str] = (),
) -> list[str]:
    """The revealed-maneuver list after one learner turn (`MainViewModel.detectExamManeuvers`).

    Matches the turn against the examination vocabulary embedded in the session
    snapshot. Local and deterministic: the finding shown is the one authored in
    the case's `sp_script`, never one a model produced. Returns `revealed` with
    any newly performed maneuvers appended (unchanged when there are none or the
    case is not a CPX session).
    """
    current = list(revealed)
    session = case_json if isinstance(case_json, kmle_cpx.SessionCase) else kmle_cpx.session_case(case_json)
    if session is None or not session.maneuvers:
        return current
    for maneuver_id in sp_script.detect(learner_turn, session.maneuvers.values(), korean=True):
        if maneuver_id not in current:
            current.append(maneuver_id)
    return current


def revealed_findings(session: kmle_cpx.SessionCase, revealed: Sequence[str]) -> list[sp_script.Finding]:
    """The scripted findings for every examination performed so far (the "문제·소견" sheet)."""
    return sp_script.findings_for(session.script, revealed) if session.script is not None else []


def latest_exam_finding(session: kmle_cpx.SessionCase, revealed: Sequence[str]) -> sp_script.Finding | None:
    """The finding for the examination just performed (the banner), or None."""
    if not revealed or session.script is None:
        return None
    found = sp_script.findings_for(session.script, [revealed[-1]])
    return found[0] if found else None


# ── The station clock ─────────────────────────────────────────────────────────

WARNING_SECONDS = 120
ANNOUNCE_TWO_MINUTES = "종료 2분 전입니다. 진료를 마무리하세요."
ANNOUNCE_TIME_UP_STRICT = "시험 종료. 채점을 시작합니다."
ANNOUNCE_TIME_UP = "시험 종료 시간입니다. 실제 시험에서는 여기서 바로 나가야 합니다."


def station_seconds(case_json: Mapping[str, Any] | str | None) -> int:
    """The station length in seconds (`station_minutes` of the composed case), or 0 for no clock."""
    case = oj.parse_object(case_json)
    return oj.opt_int(case, "station_minutes", 0) * 60 if case is not None else 0


@dataclass(frozen=True)
class ClockEvent:
    """One thing the station clock asks the screen to do."""

    # "warning" (two minutes left) or "time_up".
    kind: str
    announcement: str
    # One chime for the warning, two for the end, as in the exam room.
    double_chime: bool
    # True when the station must end now and grading start (strict timer only).
    finish: bool = False


def station_clock_events(
    elapsed_seconds: int,
    total_seconds: int,
    *,
    warned: bool,
    time_up: bool,
    strict_timer: bool,
) -> list[ClockEvent]:
    """What the clock announces at this tick (the `LaunchedEffect` in Android's session screen).

    `warned` / `time_up` say whether each announcement was already made this
    station; the caller sets them when the matching event comes back. Returns
    nothing when the station has no clock.
    """
    events: list[ClockEvent] = []
    if total_seconds <= 0:
        return events
    if not warned and total_seconds - WARNING_SECONDS <= elapsed_seconds < total_seconds:
        events.append(ClockEvent("warning", ANNOUNCE_TWO_MINUTES, double_chime=False))
    if not time_up and elapsed_seconds >= total_seconds:
        if strict_timer:
            events.append(ClockEvent("time_up", ANNOUNCE_TIME_UP_STRICT, double_chime=True, finish=True))
        else:
            events.append(ClockEvent("time_up", ANNOUNCE_TIME_UP, double_chime=True))
    return events


# ── Grading and storing a station ─────────────────────────────────────────────

@dataclass(frozen=True)
class GradeOutcome:
    # What to store in `raw_eval_json`.
    raw_eval: str
    scorecard: kmle_cpx_scorecard.Scorecard
    # False when the card is locked (no key, or a mock station whose grading failed).
    graded: bool


def grade(
    session: kmle_cpx.SessionCase,
    turns: Sequence[tuple[str, str]],
    evaluate: Callable[[str, str], str] | None,
    *,
    in_mock: bool = False,
) -> GradeOutcome:
    """Grade one finished station (the pure core of `completeKmleCpxSession`).

    `evaluate(system_prompt, user_prompt)` makes the analysis call and returns the
    model's raw text; pass None when no analysis key is available, which stores a
    locked card that can be graded later.

    A failed or unreadable grading call raises, so the caller can mark the row
    analysis-failed and offer a retry — except for a mock-exam station
    (`in_mock=True`), which must not stall the circuit: it is stored ungraded and
    the learner moves on to the next room.
    """
    if evaluate is None:
        return GradeOutcome(
            kmle_cpx_scorecard.locked_placeholder(), kmle_cpx_scorecard.build_for_session(session, None), False,
        )
    try:
        system, user = kmle_cpx.build_grading_prompts(session, turns)
        root = kmle_cpx_scorecard.parse_model_json(evaluate(system, user))
        if root is None:
            raise ValueError(
                "The grader's reply could not be read. Your transcript is saved; "
                "retry grading from the CPX history."
            )
        return GradeOutcome(oj.to_json(root), kmle_cpx_scorecard.build_for_session(session, root), True)
    except Exception:
        if not in_mock:
            raise
        return GradeOutcome(
            kmle_cpx_scorecard.locked_placeholder(), kmle_cpx_scorecard.build_for_session(session, None), False,
        )


def summary_feedback(scorecard: kmle_cpx_scorecard.Scorecard, peer: bool = False) -> str:
    """The `summary_feedback` column for a CPX row. Never blank: a blank summary reads as "still analysing"."""
    if scorecard.summary.strip():
        return scorecard.summary
    if scorecard.overall is not None:
        return f"CPX {scorecard.overall}점"
    return "채점됨" if peer else "채점되지 않음 (분석용 API 키 필요)"


def transcript_json(turns: Iterable[tuple[str, str]]) -> str:
    """Turns as the `[{"role", "text"}]` array stored in `raw_transcript`."""
    return oj.to_json([{"role": role, "text": text} for role, text in turns])


def parse_transcript_turns(raw_transcript: Any) -> list[tuple[str, str]]:
    """A stored `raw_transcript` (JSON text or list) as `(role, text)` turns; [] when unreadable."""
    import json

    turns = raw_transcript
    if isinstance(raw_transcript, str):
        try:
            turns = json.loads(raw_transcript)
        except ValueError:
            return []
    if not isinstance(turns, list):
        return []
    return [(oj.opt_string(t, "role"), oj.opt_string(t, "text")) for t in turns if isinstance(t, dict)]


def learner_turn_count(turns: Iterable[tuple[str, str]]) -> int:
    """The `learner_turn_count` column: the learner's non-blank turns."""
    return sum(1 for role, text in turns if role in ("doctor", "user") and text and text.strip())


# ── Reading stored sessions ───────────────────────────────────────────────────

def _value(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, Mapping):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return getattr(row, key, default)


def is_kmle_row(row: Any) -> bool:
    return kmle_cpx.is_kmle_session(_value(row, "mode"), _value(row, "analysis_domain"))


def kmle_sessions(rows: Iterable[Any]) -> list[Any]:
    """Only the Korean CPX rows (Android's `MainViewModel.kmleSessions`)."""
    return [row for row in rows if is_kmle_row(row)]


def english_sessions(rows: Iterable[Any]) -> list[Any]:
    """Every row except the Korean CPX ones (Android's `MainViewModel.sessions`)."""
    return [row for row in rows if not is_kmle_row(row)]


def stored_scorecard(row: Any) -> kmle_cpx_scorecard.Scorecard | None:
    return kmle_cpx_scorecard.build(_value(row, "raw_case_json"), _value(row, "raw_eval_json"))


def stored_overall(row: Any) -> int | None:
    """Score for one stored CPX session, or None when it was never graded."""
    card = stored_scorecard(row)
    return card.overall if card is not None else None


def is_record(row: Any) -> bool:
    """A started-then-abandoned station (nothing said, nothing graded) is not a practice record."""
    raw_eval = _value(row, "raw_eval_json")
    return (_value(row, "learner_turn_count") or 0) > 0 or bool(raw_eval and str(raw_eval).strip())


def presentation_id_of(row: Any) -> str:
    session = kmle_cpx.session_case(_value(row, "raw_case_json"))
    return session.presentation.id if session is not None else ""


@dataclass(frozen=True)
class KmleCpxResult:
    """A Korean CPX card on screen, either just graded or reopened from CPX history."""

    session_id: int
    case_name: str
    created_at: str
    scorecard: kmle_cpx_scorecard.Scorecard
    transcript: tuple[tuple[str, str], ...]
    # False when the session was saved without grading (no analysis key); it can be graded later.
    analyzed: bool
    # The case's scripted findings and whether the learner performed each examination.
    exam_review: tuple[kmle_cpx.ExamReviewRow, ...] = ()
    allow_grading: bool = True


def ungraded_result(case_json, turns, session_id=0, case_name=''):
    """Ephemeral review of a discarded ordinary station; never creates a record."""
    turns = tuple(turns)
    session = kmle_cpx.session_case(case_json)
    if session is None or learner_turn_count(turns) == 0 or kmle_cpx.mock_exam_id(case_json):
        return None
    return KmleCpxResult(session_id,case_name,'',kmle_cpx_scorecard.build_for_session(session,None),
                         turns,False,tuple(kmle_cpx.exam_review(session,turns)),False)


def open_result(row: Any) -> KmleCpxResult | None:
    """Re-open a stored CPX session's card; the scorecard is rebuilt from the stored case and reply."""
    card = stored_scorecard(row)
    if card is None:
        return None
    turns = parse_transcript_turns(_value(row, "raw_transcript"))
    session = kmle_cpx.session_case(_value(row, "raw_case_json"))
    return KmleCpxResult(
        session_id=_value(row, "id"),
        case_name=_value(row, "case_name") or "",
        created_at=_value(row, "created_at") or "",
        scorecard=card,
        transcript=tuple(turns),
        analyzed=not card.locked,
        exam_review=tuple(kmle_cpx.exam_review(session, turns)) if session is not None else (),
    )


def override_item(
    raw_case_json: str, raw_eval_json: str | None, key: str, status: str,
) -> tuple[str, kmle_cpx_scorecard.Scorecard | None] | None:
    """The learner disputes one checklist verdict: `(raw_eval_json_to_store, rebuilt_card)`.

    Speech recognition garbled a question they did ask, or the grader missed it.
    The correction is stored beside the grader's reply and the card is rebuilt, so
    every score, here and in History, reflects it. Choosing the grader's own
    verdict again removes the correction. None when the card cannot be corrected
    (unreadable or locked).
    """
    grader_only = None
    if raw_eval_json is not None:
        root = kmle_cpx_scorecard.parse_model_json(raw_eval_json)
        if root is not None:
            root.pop(kmle_cpx_scorecard.OVERRIDES_KEY, None)
            grader_only = oj.to_json(root)
    grader_card = kmle_cpx_scorecard.build(raw_case_json, grader_only)
    grader_status = None
    if grader_card is not None:
        grader_status = next(
            (it.status for section in grader_card.sections for it in section.items if it.key == key), None,
        )
    updated = kmle_cpx_scorecard.with_override(raw_eval_json, key, status, grader_status)
    if updated is None:
        return None
    return updated, kmle_cpx_scorecard.build(raw_case_json, updated)


# ── Home statistics and official-item coverage ────────────────────────────────

def latest_score_by_presentation(rows: Iterable[Any]) -> dict[str, int]:
    """The most recent graded score at each station, by presentation id."""
    latest: dict[str, tuple[str, int]] = {}
    for row in rows:
        overall = stored_overall(row)
        if overall is None:
            continue
        presentation_id = presentation_id_of(row)
        created_at = str(_value(row, "created_at") or "")
        if presentation_id not in latest or created_at > latest[presentation_id][0]:
            latest[presentation_id] = (created_at, overall)
    return {presentation_id: score for presentation_id, (_, score) in latest.items()}


def recent_mean(rows: Iterable[Any], count: int = 10) -> int | None:
    """Mean of the `count` most recent graded scores, truncated; None with no graded session."""
    scored = [
        (str(_value(row, "created_at") or ""), overall)
        for row in rows if (overall := stored_overall(row)) is not None
    ]
    recent = [score for _, score in sorted(scored, key=lambda pair: pair[0], reverse=True)[:count]]
    return int(sum(recent) / len(recent)) if recent else None


def official_item_groups(
    presentations: Iterable[kmle_cpx.Presentation],
) -> dict[str, list[kmle_cpx.Presentation]]:
    """Stations by the official item they train, in first-appearance order (supplementary stations excluded)."""
    groups: dict[str, list[kmle_cpx.Presentation]] = {}
    for p in presentations:
        if p.kmle_item.strip():
            groups.setdefault(p.kmle_item, []).append(p)
    return groups


@dataclass(frozen=True)
class OfficialCoverage:
    """Coverage of the official list: which of the 48 presentations this learner has met at least once."""

    # Official item name -> its stations.
    items: Mapping[str, tuple[kmle_cpx.Presentation, ...]]
    practiced: frozenset[str]

    @property
    def total(self) -> int:
        return len(self.items)

    @property
    def untried(self) -> dict[str, tuple[kmle_cpx.Presentation, ...]]:
        return {item: stations for item, stations in self.items.items() if item not in self.practiced}


def official_coverage(presentations: Iterable[kmle_cpx.Presentation], rows: Iterable[Any]) -> OfficialCoverage:
    """How much of the official list the learner's stored CPX sessions cover."""
    practiced_ids = {presentation_id_of(row) for row in rows}
    items = {item: tuple(stations) for item, stations in official_item_groups(presentations).items()}
    practiced = frozenset(
        item for item, stations in items.items() if any(p.id in practiced_ids for p in stations)
    )
    return OfficialCoverage(items, practiced)


def pick_untried_station(coverage: OfficialCoverage, rng: Any = None) -> kmle_cpx.Presentation | None:
    """A random station from a random official item the learner has not met yet."""
    untried = list(coverage.untried.values())
    if not untried:
        return None
    chooser = rng or _random
    return chooser.choice(chooser.choice(untried))


# ── 공부하기: the learner's most-missed lines ──────────────────────────────────

@dataclass(frozen=True)
class WeakItem:
    """One checklist line and how often the learner missed it across graded stations."""

    # "" for a line every station shares (greeting, interim summary, ICE…).
    presentation_id: str
    text: str
    say: str
    missed: int
    seen: int


def weak_items(rows: Iterable[Any]) -> list[WeakItem]:
    """Most-missed checklist lines, from every graded CPX session.

    Common lines are pooled across stations (`presentation_id == ""`), station
    lines stay per station. Sorted by miss rate, then by miss count.
    """
    tally: dict[tuple[str, str], list] = {}
    for row in rows:
        raw_case = _value(row, "raw_case_json")
        session = kmle_cpx.session_case(raw_case)
        if session is None:
            continue
        card = kmle_cpx_scorecard.build(raw_case, _value(row, "raw_eval_json"))
        if card is None or card.locked:
            continue
        station_item_ids = {
            it.id for it in
            session.presentation.history + session.presentation.physical_exam + session.presentation.education
        }
        for section in card.sections:
            for item in section.items:
                if kmle_cpx_scorecard.credit(item.status) is None or ".case_" in item.key:
                    continue
                item_id = item.key.split(".", 1)[1] if "." in item.key else item.key
                owner = session.presentation.id if item_id in station_item_ids else ""
                entry = tally.setdefault((owner, item.key), [0, 0, "", ""])
                entry[1] += 1
                entry[2] = item.text
                entry[3] = item.say
                if item.status != kmle_cpx.STATUS_DONE:
                    entry[0] += 1
    weak = [
        WeakItem(owner, text, say, missed, seen)
        for (owner, _), (missed, seen, text, say) in tally.items() if missed > 0
    ]
    return sorted(weak, key=lambda w: (-(w.missed / w.seen), -w.missed))
