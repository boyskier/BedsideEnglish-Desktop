"""Korean CPX session orchestration — the UI-free logic Android keeps in
`MainViewModel.kt`, `KmleCpxScreens.kt`, `KmleStudyScreen.kt` and `KmleMockScreen.kt`.

Runs against the real `data/` content; settings go through an in-memory dict so
no test touches the database.
"""
import json
import os
import random

import pytest

import config
from app.analysis import kmle_cpx, kmle_cpx_scorecard, kmle_peer, kmle_session


class Settings(dict):
    """Stands in for `app.db.queries.get_setting` / `set_setting`."""

    def read(self, key, default=""):
        return self.get(key, default)

    def write(self, key, value):
        self[key] = value


class Scripted:
    """A chooser that always takes the first option and leaves order alone."""

    def choice(self, options):
        return list(options)[0]

    def shuffle(self, items):
        return None


def prepare(presentation_id, store=None, **kwargs):
    store = Settings() if store is None else store
    return kmle_session.prepare_session(
        presentation_id, get_setting=store.read, set_setting=store.write, **kwargs,
    )


def graded_reply(session, status=lambda key: "done"):
    return json.dumps({
        "items": [
            {"key": ci.key, "status": status(ci.key), "evidence": "e"}
            for section in session.checklist if section.key not in ("ppi", "clinical_content")
            for ci in section.items
        ],
        "ppi": [{"id": it.id, "score": session.common.ppi_scale} for it in kmle_cpx.scored_ppi(session)],
        "clinical_content": [{"id": it.id, "rating": "good"} for it in kmle_cpx.scored_content(session)],
        "summary": "좋습니다.",
    }, ensure_ascii=False)


def row(launch, raw_eval, session_id=1, created_at="2026-10-01T10:00:00", turns=1):
    return {
        "id": session_id,
        "mode": kmle_cpx.SESSION_MODE,
        "analysis_domain": kmle_cpx.ANALYSIS_DOMAIN,
        "case_name": launch.title,
        "case_id": launch.case_id,
        "created_at": created_at,
        "raw_case_json": launch.case_json,
        "raw_eval_json": raw_eval,
        "raw_transcript": kmle_session.transcript_json([("doctor", "배를 눌러 보겠습니다."), ("patient", "네")]),
        "learner_turn_count": turns,
    }


# ── Practice settings ─────────────────────────────────────────────────────────

def test_prefs_default_like_android_and_round_trip_through_settings():
    store = Settings()
    assert kmle_session.read_prefs(store.read) == kmle_session.KmlePrefs(
        scope="full", show_complaint=False, strict_timer=False, show_findings=True, show_checklist_hint=False,
    )
    prefs = kmle_session.KmlePrefs(
        scope="nonsense", show_complaint=True, strict_timer=True, show_findings=False, show_checklist_hint=True,
    )
    stored = kmle_session.write_prefs(prefs, store.write)
    assert stored.scope == "full"
    assert store == {
        "kmle_cpx_scope": "full",
        "kmle_cpx_show_complaint": "true",
        "kmle_cpx_strict_timer": "true",
        "kmle_cpx_show_findings": "false",
        "kmle_cpx_show_hint": "true",
    }
    assert kmle_session.read_prefs(store.read) == stored
    store["kmle_cpx_scope"] = "history_exam"
    store["kmle_cpx_show_findings"] = "TRUE"  # only the exact text "true" counts
    again = kmle_session.read_prefs(store.read)
    assert again.scope == "history_exam" and again.show_findings is False


def test_prefs_use_the_settings_table_by_default(tmp_path, monkeypatch):
    from app.db.database import init_db

    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    init_db()
    assert kmle_session.read_prefs() == kmle_session.KmlePrefs()
    kmle_session.write_prefs(kmle_session.KmlePrefs(scope="history", strict_timer=True))
    assert kmle_session.read_prefs() == kmle_session.KmlePrefs(scope="history", strict_timer=True)


def test_a_mock_station_overrides_every_study_aid():
    prefs = kmle_session.KmlePrefs(scope="history", show_complaint=True, show_findings=True, show_checklist_hint=True)
    assert kmle_session.mock_station_prefs(prefs) == kmle_session.KmlePrefs(
        scope="history", show_complaint=False, strict_timer=True, show_findings=False, show_checklist_hint=False,
    )


# ── The case library ──────────────────────────────────────────────────────────

def test_the_catalog_covers_every_indexed_case():
    catalog = kmle_session.case_catalog()
    index = kmle_cpx.load_case_index()
    assert set(index) <= set(catalog)
    fm = catalog["fm_017"]
    assert fm.group == "fm"
    assert fm.path == os.path.join(config.CASES_DIR, "fm", "fm_017.json")
    assert json.loads(kmle_session.load_case_text("fm_017"))["id"] == "fm_017"
    assert kmle_session.load_case_text("no_such_case") == ""


def test_every_station_has_cases_to_play():
    sizes = kmle_session.pool_sizes()
    assert set(sizes) == set(kmle_cpx.presentation_ids())
    assert all(count > 0 for count in sizes.values()), [k for k, v in sizes.items() if v == 0]
    assert sum(sizes.values()) >= len(kmle_cpx.load_case_index())


def test_the_all_cases_browser_lists_the_index_by_system_then_id():
    rows = kmle_session.load_case_rows()
    assert len(rows) == len(kmle_cpx.load_case_index())
    assert rows == sorted(rows, key=lambda r: (r.system, r.case_id))
    fm = next(r for r in rows if r.case_id == "fm_017")
    assert fm.system == "fm"
    assert fm.presentation_id == "dysuria" and fm.presentation_title == "소변볼 때 아파요"
    assert any("가" <= ch <= "힣" for ch in fm.door_complaint)
    assert fm.gender in ("female", "male", "") and (fm.age is None or 0 <= fm.age <= 120)
    assert fm.difficulty == fm.difficulty.lower()
    assert kmle_session.system_label("fm") == "가정의학"
    assert kmle_session.system_label("unknown") == "unknown"
    assert set(kmle_session.SYSTEM_LABELS) >= {r.system for r in rows}
    assert kmle_session.difficulty_label("beginner") == "기초"
    assert kmle_session.difficulty_label("intermediate") == "중급"
    assert kmle_session.difficulty_label("advanced") == "고급"
    assert kmle_session.difficulty_label("") == ""


# ── Launching a station ───────────────────────────────────────────────────────

def test_pick_case_rotates_through_unseen_patients_before_repeating():
    candidates = ["a", "b", "c"]
    rng = Scripted()
    case_id, played = kmle_session.pick_case(candidates, [], rng)
    assert (case_id, played) == ("a", ["a"])
    case_id, played = kmle_session.pick_case(candidates, played, rng)
    assert (case_id, played) == ("b", ["a", "b"])
    case_id, played = kmle_session.pick_case(candidates, played, rng)
    assert (case_id, played) == ("c", ["a", "b", "c"])
    # Everyone has been met: the rotation starts over from the one just drawn.
    case_id, played = kmle_session.pick_case(candidates, played, rng)
    assert (case_id, played) == ("a", ["a"])
    # Cases played at this station that have since left its pool do not block it.
    assert kmle_session.pick_case(["a"], ["gone"], rng) == ("a", ["gone", "a"])
    # Kotlin splits on ',' and drops blanks without trimming what is left.
    assert kmle_session.parse_played(" a,,b , a, ") == [" a", "b "]
    assert kmle_session.parse_played("") == [] and kmle_session.parse_played(None) == []
    assert kmle_session.parse_played("a,b,a") == ["a", "b"]
    assert kmle_session.played_setting_key("dysuria") == "kmle_cpx_played_dysuria"


def test_prepare_session_composes_a_station_and_remembers_the_patient():
    store = Settings()
    launch = prepare("dysuria", store, rng=random.Random(7))
    presentation = kmle_cpx.load_presentation("dysuria")
    index = kmle_cpx.load_case_index()
    assert launch.case_id in kmle_cpx.case_pool(presentation, index)
    assert store["kmle_cpx_played_dysuria"] == launch.case_id
    assert launch.scope == "full"
    session = kmle_cpx.session_case(launch.case_json)
    assert session.presentation.id == "dysuria"
    assert launch.door_note == session.door_note
    assert launch.title == kmle_cpx.session_title(session.presentation, session.age, session.gender, session.door_complaint)
    assert launch.situation_card == session.situation_card
    assert 2 <= len(session.patient_name) <= 4
    # The snapshot carries the maneuver vocabulary its script uses, so findings can be revealed.
    if session.script is not None and session.script.exam:
        assert {f.maneuver for f in session.script.exam} <= set(session.maneuvers)
    assert kmle_cpx.is_kmle_case(launch.case_json)

    seen = {launch.case_id}
    for _ in range(len(kmle_session.station_candidates(presentation, index)) - 1):
        seen.add(prepare("dysuria", store, rng=random.Random(7)).case_id)
    assert seen == set(kmle_session.station_candidates(presentation, index)), "no repeats before the pool is exhausted"
    assert prepare("no_such_station", store) is None


def test_prepare_session_uses_the_stored_scope_unless_told_otherwise():
    store = Settings({"kmle_cpx_scope": "history"})
    assert prepare("dysuria", store).scope == "history"
    launch = prepare("dysuria", store, scope="history_exam")
    assert launch.scope == "history_exam"
    assert kmle_cpx.session_case(launch.case_json).scope == "history_exam"


def test_a_case_listed_by_a_station_but_indexed_elsewhere_gets_the_stations_own_door_line():
    index = kmle_cpx.load_case_index()
    borrowed = [
        (p, case_id) for p in kmle_cpx.load_presentations() for case_id in p.case_ids
        if case_id in index and index[case_id].presentation_id != p.id
    ]
    if not borrowed:
        pytest.skip("no station currently lists a case the index files elsewhere")
    presentation, case_id = borrowed[0]

    class Pick:
        def choice(self, options):
            return case_id if case_id in options else list(options)[0]

    launch = prepare(presentation.id, rng=Pick())
    assert launch.case_id == case_id
    session = kmle_cpx.session_case(launch.case_json)
    assert session.door_complaint == ""
    assert presentation.door_complaint in launch.door_note


def test_prepare_case_files_the_case_under_its_indexed_station():
    store = Settings()
    launch = kmle_session.prepare_case("fm_017", get_setting=store.read)
    session = kmle_cpx.session_case(launch.case_json)
    entry = kmle_cpx.load_case_index()["fm_017"]
    assert launch.case_id == "fm_017"
    assert session.presentation.id == entry.presentation_id
    assert session.door_complaint == entry.door_complaint
    assert store == {}, "choosing a specific case does not advance the station rotation"
    assert kmle_session.prepare_case("no_such_case", get_setting=store.read) is None


def test_rescoping_and_peer_marking_a_launch():
    launch = prepare("dysuria")
    rescoped = kmle_session.rescope_launch(launch, "history")
    assert rescoped.scope == "history"
    assert kmle_cpx.session_case(rescoped.case_json).scope == "history"
    assert kmle_cpx.session_case(rescoped.case_json).patient_name == kmle_cpx.session_case(launch.case_json).patient_name
    assert kmle_session.rescope_launch(launch, "nonsense").scope == "full"
    peer = kmle_session.open_peer(launch)
    assert kmle_peer.is_peer(peer.case_json) and not kmle_peer.is_peer(launch.case_json)


# ── Mock exam ─────────────────────────────────────────────────────────────────

def test_mock_exam_draws_one_station_per_official_item_at_full_scope():
    store = Settings({"kmle_cpx_scope": "history"})
    mock = kmle_session.start_mock_exam(
        3, prepare=lambda pid: prepare(pid, store), exam_id="mock_42", rng=random.Random(3),
    )
    assert mock.id == "mock_42"
    assert len(mock.launches) == 3
    assert mock.index == 0 and not mock.finished and mock.current is mock.launches[0]
    official = set()
    for position, launch in enumerate(mock.launches):
        session = kmle_cpx.session_case(launch.case_json)
        assert launch.title.startswith(f"모의고사 {position + 1}번 · ")
        assert launch.scope == "full" and session.scope == "full", "a mock station is always full scope"
        assert kmle_cpx.mock_exam_id(launch.case_json) == "mock_42"
        assert json.loads(launch.case_json)[kmle_cpx.CASE_KEY]["mock_index"] == position
        assert session.presentation.kmle_item, "only official presentations are drawn"
        official.add(session.presentation.kmle_item)
    assert len(official) == 3, "each station comes from a different official item"


def test_mock_exam_skips_stations_that_cannot_be_prepared():
    presentations = kmle_cpx.load_presentations()
    official = list(kmle_session.official_item_groups(presentations))
    assert len(official) == 48
    unusable = kmle_session.official_item_groups(presentations)[official[0]][0].id
    real = prepare("dysuria")

    def prepare_some(presentation_id):
        return None if presentation_id == unusable else real

    mock = kmle_session.start_mock_exam(2, presentations=presentations, prepare=prepare_some, rng=Scripted())
    assert len(mock.launches) == 2
    assert [json.loads(l.case_json)[kmle_cpx.CASE_KEY]["mock_index"] for l in mock.launches] == [0, 1]
    assert mock.id.startswith("mock_")
    assert kmle_session.start_mock_exam(2, prepare=lambda pid: None, rng=Scripted()) is None
    assert kmle_session.new_mock_exam_id(1700000000000) == "mock_1700000000000"


def test_mock_circuit_advances_only_on_its_own_stations_and_then_reports_a_verdict():
    store = Settings()
    mock = kmle_session.start_mock_exam(
        2, prepare=lambda pid: prepare(pid, store), exam_id="mock_1", rng=random.Random(5),
    )
    assert kmle_session.is_mock_running(mock)
    assert kmle_session.in_mock_circuit(mock.launches[0].case_json, mock)
    stray = prepare("dysuria", store)
    assert not kmle_session.in_mock_circuit(stray.case_json, mock)
    assert kmle_session.record_mock_station(mock, stray.case_json, 99) == (mock, False)
    other_exam = kmle_cpx.with_mock_exam(stray.case_json, "mock_other", 0)
    assert kmle_session.record_mock_station(mock, other_exam, 99) == (mock, False)
    assert kmle_session.record_mock_station(None, stray.case_json, 99) == (None, False)

    mock, belonged = kmle_session.record_mock_station(mock, mock.launches[0].case_json, 11)
    assert belonged and mock.session_ids == (11,) and mock.current is mock.launches[1]
    mock, belonged = kmle_session.record_mock_station(mock, mock.launches[1].case_json, 12)
    assert belonged and mock.finished and mock.current is None
    assert not kmle_session.is_mock_running(mock)
    # A finished circuit takes no more stations.
    assert kmle_session.record_mock_station(mock, mock.launches[1].case_json, 13) == (mock, False)

    first = kmle_cpx.session_case(mock.launches[0].case_json)
    rows = [
        row(mock.launches[0], graded_reply(first), session_id=11),
        row(mock.launches[1], kmle_cpx_scorecard.locked_placeholder(), session_id=12),
    ]
    scores = kmle_session.mock_scores(mock, rows)
    assert scores == [100, None]
    verdict = kmle_cpx.mock_verdict(scores)
    assert (verdict.total, verdict.max, verdict.stations_passed, verdict.stations_needed) == (100, 200, 1, 2)
    assert kmle_session.mock_scores(mock, []) == [None, None]


# ── Live examination detection ────────────────────────────────────────────────

def scripted_launch():
    case = {
        "id": "fm_017", "age": 45, "gender": "female",
        "sp_script": {"exam": [
            {"maneuver": "abdominal_palpation", "finding": "Mild suprapubic tenderness.", "response": "pain"},
            {"maneuver": "cva_tenderness", "finding": "No tenderness on either side.", "response": "none"},
        ]},
    }
    with open(os.path.join(config.DATA_DIR, "exam_maneuvers.json"), encoding="utf-8") as handle:
        maneuvers = handle.read()
    return kmle_cpx.compose_case_json(
        case, kmle_cpx.load_presentation_text("dysuria"), kmle_cpx.load_common_text(), maneuvers_json=maneuvers,
    )


def test_exam_maneuvers_are_revealed_once_in_the_order_performed():
    case_json = scripted_launch()
    session = kmle_cpx.session_case(case_json)
    revealed = kmle_session.detect_exam_maneuvers(case_json, "소변 냄새는 어떠세요?")
    assert revealed == []
    assert kmle_session.latest_exam_finding(session, revealed) is None
    revealed = kmle_session.detect_exam_maneuvers(case_json, "등을 두드려 볼게요.", revealed)
    assert revealed == ["cva_tenderness"]
    revealed = kmle_session.detect_exam_maneuvers(session, "이제 배를 눌러 보겠습니다.", revealed)
    assert revealed == ["cva_tenderness", "abdominal_palpation"]
    assert kmle_session.detect_exam_maneuvers(case_json, "다시 배를 눌러 보겠습니다.", revealed) == revealed
    assert kmle_session.latest_exam_finding(session, revealed).finding == "Mild suprapubic tenderness."
    assert [f.finding for f in kmle_session.revealed_findings(session, revealed)] == [
        "No tenderness on either side.", "Mild suprapubic tenderness.",
    ]
    # Only maneuvers this case scripts are in the snapshot, so nothing else can be "found".
    assert kmle_session.detect_exam_maneuvers(case_json, "숨을 크게 쉬어 보세요. 청진하겠습니다.") == []
    # Not a CPX session: nothing is detected and the list is handed back.
    assert kmle_session.detect_exam_maneuvers("{}", "배를 눌러 보겠습니다.", ["x"]) == ["x"]


# ── The station clock ─────────────────────────────────────────────────────────

def test_the_station_clock_warns_at_two_minutes_and_ends_only_under_the_strict_timer():
    total = kmle_session.station_seconds(scripted_launch())
    assert total == 12 * 60
    assert kmle_session.station_seconds("{}") == 0 and kmle_session.station_seconds("not json") == 0

    def tick(elapsed, warned=False, time_up=False, strict=False):
        return kmle_session.station_clock_events(
            elapsed, total, warned=warned, time_up=time_up, strict_timer=strict,
        )

    assert tick(599) == []
    assert tick(600) == [kmle_session.ClockEvent("warning", "종료 2분 전입니다. 진료를 마무리하세요.", False)]
    assert tick(719, warned=True) == []
    relaxed = tick(720, warned=True)
    assert relaxed == [kmle_session.ClockEvent(
        "time_up", "시험 종료 시간입니다. 실제 시험에서는 여기서 바로 나가야 합니다.", True, False,
    )]
    strict = tick(720, warned=True, strict=True)
    assert strict == [kmle_session.ClockEvent("time_up", "시험 종료. 채점을 시작합니다.", True, True)]
    assert tick(900, warned=True, time_up=True, strict=True) == []
    # A session resumed past the end never plays the two-minute warning late.
    assert [e.kind for e in tick(800)] == ["time_up"]
    assert kmle_session.station_clock_events(999, 0, warned=False, time_up=False, strict_timer=True) == []


def test_voice_layer_constants():
    assert kmle_session.TRANSCRIPTION_LANGUAGE == "ko"
    assert len(kmle_session.MOCK_PATIENT_LINES) == 8
    assert kmle_session.MOCK_PATIENT_LINES[1] == "소변볼 때 아파서 왔어요."


# ── Grading and storing ───────────────────────────────────────────────────────

def test_grading_without_a_key_stores_a_locked_card():
    session = kmle_cpx.session_case(scripted_launch())
    outcome = kmle_session.grade(session, [("doctor", "안녕하세요")], None)
    assert outcome.raw_eval == kmle_cpx_scorecard.locked_placeholder()
    assert outcome.scorecard.locked and not outcome.graded
    assert kmle_session.summary_feedback(outcome.scorecard) == "채점되지 않음 (분석용 API 키 필요)"
    assert kmle_session.summary_feedback(outcome.scorecard, peer=True) == "채점됨"


def test_grading_sends_the_grading_prompts_and_stores_the_parsed_reply():
    session = kmle_cpx.session_case(scripted_launch())
    turns = [("doctor", "안녕하세요"), ("patient", "네")]
    calls = []

    def evaluate(system, user):
        calls.append((system, user))
        return "```json\n" + graded_reply(session) + "\n```"

    outcome = kmle_session.grade(session, turns, evaluate)
    assert calls == [kmle_cpx.build_grading_prompts(session, turns)]
    assert outcome.graded and outcome.scorecard.overall == 100
    assert json.loads(outcome.raw_eval) == json.loads(graded_reply(session))
    assert not outcome.raw_eval.startswith("```"), "the fences are not stored"
    assert kmle_session.summary_feedback(outcome.scorecard) == "좋습니다."
    silent = kmle_session.grade(session, turns, lambda s, u: "{}")
    assert kmle_session.summary_feedback(silent.scorecard) != ""


def test_a_failed_grading_call_raises_except_inside_a_mock_circuit():
    session = kmle_cpx.session_case(scripted_launch())

    def boom(system, user):
        raise RuntimeError("503")

    with pytest.raises(RuntimeError):
        kmle_session.grade(session, [], boom)
    with pytest.raises(ValueError):
        kmle_session.grade(session, [], lambda s, u: "the model said no")
    # A mock-exam station must not stall the circuit: it is stored ungraded.
    for evaluate in (boom, lambda s, u: "the model said no"):
        outcome = kmle_session.grade(session, [], evaluate, in_mock=True)
        assert outcome.raw_eval == kmle_cpx_scorecard.locked_placeholder() and not outcome.graded


def test_transcript_helpers_round_trip():
    turns = [("doctor", "안녕하세요"), ("patient", "네"), ("user", "  "), ("user", "성함이요?")]
    stored = kmle_session.transcript_json(turns)
    assert stored == (
        '[{"role":"doctor","text":"안녕하세요"},{"role":"patient","text":"네"},'
        '{"role":"user","text":"  "},{"role":"user","text":"성함이요?"}]'
    )
    assert kmle_session.parse_transcript_turns(stored) == turns
    assert kmle_session.parse_transcript_turns(json.loads(stored)) == turns
    assert kmle_session.parse_transcript_turns("not json") == []
    assert kmle_session.parse_transcript_turns('{"a": 1}') == []
    assert kmle_session.learner_turn_count(turns) == 2
    # The desktop session recorder stores extra keys per turn; they are ignored.
    assert kmle_session.parse_transcript_turns(
        [{"turn_index": 0, "role": "user", "text": "hi", "ts": 1.0}, "junk"]
    ) == [("user", "hi")]


# ── Reading stored sessions ───────────────────────────────────────────────────

def test_rows_are_split_between_the_cpx_track_and_everything_else():
    rows = [
        {"mode": "kmle_cpx", "analysis_domain": "kmle"},
        {"mode": "encounter", "analysis_domain": "kmle"},
        {"mode": "kmle_cpx", "analysis_domain": "clinical"},
        {"mode": "encounter", "analysis_domain": "clinical"},
        {"mode": "lounge", "analysis_domain": "everyday"},
    ]
    assert kmle_session.kmle_sessions(rows) == rows[:3]
    assert kmle_session.english_sessions(rows) == rows[3:]


def test_a_stored_row_reopens_as_the_same_card():
    launch = kmle_session.KmleCpxLaunch("fm_017", "소변볼 때 아파요 · 45세 여자", scripted_launch(), "", "full")
    session = kmle_cpx.session_case(launch.case_json)
    graded = row(launch, graded_reply(session), session_id=7)
    result = kmle_session.open_result(graded)
    assert result.session_id == 7 and result.case_name == launch.title
    assert result.analyzed and result.scorecard.overall == 100
    assert result.transcript == (("doctor", "배를 눌러 보겠습니다."), ("patient", "네"))
    review = {r.maneuver: r.performed for r in result.exam_review}
    assert review == {"abdominal_palpation": True, "cva_tenderness": False}
    assert kmle_session.stored_overall(graded) == 100
    assert kmle_session.presentation_id_of(graded) == "dysuria"

    locked = row(launch, kmle_cpx_scorecard.locked_placeholder(), session_id=8)
    assert not kmle_session.open_result(locked).analyzed
    assert kmle_session.stored_overall(locked) is None
    not_cpx = {"id": 9, "raw_case_json": "{}", "raw_eval_json": "{}", "raw_transcript": "[]"}
    assert kmle_session.open_result(not_cpx) is None
    assert kmle_session.presentation_id_of(not_cpx) == ""


def test_an_abandoned_station_is_not_a_practice_record():
    launch = kmle_session.KmleCpxLaunch("fm_017", "t", scripted_launch(), "", "full")
    assert not kmle_session.is_record(row(launch, None, turns=0))
    assert not kmle_session.is_record(row(launch, "  ", turns=0))
    assert kmle_session.is_record(row(launch, None, turns=1))
    assert kmle_session.is_record(row(launch, kmle_cpx_scorecard.locked_placeholder(), turns=0))


def test_rows_can_be_sqlite_rows(tmp_path):
    import sqlite3

    conn = sqlite3.connect(str(tmp_path / "rows.db"))
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE sessions (id INTEGER, mode TEXT, analysis_domain TEXT, case_name TEXT, created_at TEXT, "
        "raw_case_json TEXT, raw_eval_json TEXT, raw_transcript TEXT, learner_turn_count INTEGER)"
    )
    case_json = scripted_launch()
    session = kmle_cpx.session_case(case_json)
    conn.execute(
        "INSERT INTO sessions VALUES (3, 'kmle_cpx', 'kmle', 'x', '2026-10-01', ?, ?, '[]', 2)",
        (case_json, graded_reply(session)),
    )
    stored = conn.execute("SELECT * FROM sessions").fetchone()
    conn.close()
    assert kmle_session.is_kmle_row(stored)
    assert kmle_session.stored_overall(stored) == 100
    assert kmle_session.is_record(stored)
    assert kmle_session.open_result(stored).session_id == 3
    assert kmle_session.weak_items([stored]) == []


def test_a_disputed_verdict_is_stored_beside_the_reply_and_can_be_withdrawn():
    case_json = scripted_launch()
    session = kmle_cpx.session_case(case_json)
    raw = graded_reply(session, lambda key: "missed" if key == "history.onset" else "done")
    before = kmle_cpx_scorecard.build(case_json, raw)

    updated, card = kmle_session.override_item(case_json, raw, "history.onset", "done")
    assert json.loads(updated)["_overrides"] == {"history.onset": "done"}
    onset = next(it for s in card.sections for it in s.items if it.key == "history.onset")
    assert onset.status == "done" and onset.overridden
    assert card.overall > before.overall

    # Disputing again with the grader's own verdict removes the correction — the grader's
    # verdict is read with the earlier correction set aside, not from the corrected card.
    withdrawn, card = kmle_session.override_item(case_json, updated, "history.onset", "missed")
    assert json.loads(withdrawn)["_overrides"] == {}
    assert card.overall == before.overall
    assert kmle_session.override_item(case_json, kmle_cpx_scorecard.locked_placeholder(), "history.onset", "done") is None
    assert kmle_session.override_item(case_json, None, "history.onset", "done") is None


# ── Home statistics and official-item coverage ────────────────────────────────

def test_home_statistics_come_from_graded_rows_only():
    store = Settings()
    dysuria = prepare("dysuria", store)
    cough = prepare("cough", store)
    d_session = kmle_cpx.session_case(dysuria.case_json)
    c_session = kmle_cpx.session_case(cough.case_json)
    half = graded_reply(d_session, lambda key: "missed" if key.startswith("history.") else "done")
    rows = [
        row(dysuria, half, 1, "2026-10-01T09:00:00"),
        row(dysuria, graded_reply(d_session), 2, "2026-10-02T09:00:00"),
        row(cough, graded_reply(c_session), 3, "2026-10-03T09:00:00"),
        row(cough, kmle_cpx_scorecard.locked_placeholder(), 4, "2026-10-04T09:00:00"),
    ]
    first = kmle_session.stored_overall(rows[0])
    assert first < 100
    assert kmle_session.latest_score_by_presentation(rows) == {"dysuria": 100, "cough": 100}
    assert kmle_session.latest_score_by_presentation(reversed(rows)) == {"dysuria": 100, "cough": 100}
    assert kmle_session.recent_mean(rows) == int((first + 200) / 3)
    assert kmle_session.recent_mean(rows, count=1) == 100
    assert kmle_session.recent_mean([rows[3]]) is None


def test_official_coverage_counts_items_not_stations():
    presentations = kmle_cpx.load_presentations()
    groups = kmle_session.official_item_groups(presentations)
    assert len(groups) == 48
    assert set(groups) == {item.name for item in kmle_cpx.load_official_items()}
    assert sum(len(stations) for stations in groups.values()) == sum(1 for p in presentations if p.kmle_item)
    assert "general" not in [p.id for stations in groups.values() for p in stations]

    nothing = kmle_session.official_coverage(presentations, [])
    assert (nothing.total, len(nothing.practiced), len(nothing.untried)) == (48, 0, 48)

    launch = prepare("dysuria")
    one = kmle_session.official_coverage(presentations, [row(launch, None)])
    item = kmle_cpx.load_presentation("dysuria").kmle_item
    assert one.practiced == frozenset({item})
    assert len(one.untried) == 47 and item not in one.untried
    picked = kmle_session.pick_untried_station(one, Scripted())
    assert picked.kmle_item in one.untried
    done = kmle_session.OfficialCoverage(one.items, frozenset(one.items))
    assert kmle_session.pick_untried_station(done) is None


# ── 공부하기: most-missed lines ─────────────────────────────────────────────────

def test_weak_items_pool_common_lines_and_keep_station_lines_apart():
    store = Settings()
    dysuria = prepare("dysuria", store)
    cough = prepare("cough", store)
    d_session = kmle_cpx.session_case(dysuria.case_json)
    c_session = kmle_cpx.session_case(cough.case_json)

    def missing(*keys):
        return lambda key: "missed" if key in keys else "done"

    rows = [
        row(dysuria, graded_reply(d_session, missing("history.onset", "opening.greet_identify")), 1),
        row(dysuria, graded_reply(d_session, lambda k: {"history.onset": "partial"}.get(k, "done")), 2),
        row(cough, graded_reply(c_session, missing("opening.greet_identify")), 3),
        row(cough, kmle_cpx_scorecard.locked_placeholder(), 4),  # ungraded rows do not count
        {"raw_case_json": "{}", "raw_eval_json": "{}"},  # not a CPX row
    ]
    assert "greet_identify" in [it.id for it in d_session.common.opening]
    weak = kmle_session.weak_items(rows)
    by_owner = {(w.presentation_id, w.text): w for w in weak}
    onset_text = next(it.text for it in d_session.presentation.history if it.id == "onset")
    greeting_text = next(it.text for it in d_session.common.opening if it.id == "greet_identify")
    onset = by_owner[("dysuria", onset_text)]
    greeting = by_owner[("", greeting_text)]
    assert (onset.missed, onset.seen) == (2, 2), "partial counts as a miss"
    assert (greeting.missed, greeting.seen) == (2, 3), "a common line is pooled across stations"
    assert greeting.say == next(it.say for it in d_session.common.opening if it.id == "greet_identify")
    # Highest miss rate first; ties broken by miss count.
    assert weak[0] == onset and weak[1] == greeting
    assert len(weak) == 2


def test_weak_items_leave_out_unscored_lines_and_case_specific_questions():
    case = {"id": "x", "age": 40, "gender": "male", "teaching": {"must_ask": [{"objective": "Halos"}]}}
    case_json = kmle_cpx.compose_case_json(
        case, kmle_cpx.load_presentation_text("general"), kmle_cpx.load_common_text(),
    )
    session = kmle_cpx.session_case(case_json)
    reply = json.dumps({"items": [
        {"key": "history.case_1", "status": "missed"},
        {"key": "history.family", "status": "na"},
        {"key": "history.open_question", "status": "missed"},
    ]})
    weak = kmle_session.weak_items([{"raw_case_json": case_json, "raw_eval_json": reply}])
    assert [(w.presentation_id, w.missed, w.seen) for w in weak] == [("", 1, 1)]
    assert weak[0].text == next(it.text for it in session.common.history_before if it.id == "open_question")
