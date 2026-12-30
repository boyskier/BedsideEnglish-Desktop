"""Korean CPX scorecard — the scorecard cases of Android's `KmleCpxTest.kt`,
`KmleCpxExamFormatTest.kt` and `KmlePeerAndMockTest.kt`, against the real `data/`."""
import json
import os

import config
from app.analysis import kmle_cpx, kmle_cpx_scorecard as scorecards

CONTENT_DIR = os.path.join(config.DATA_DIR, "kmle_cpx")


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def common_json():
    return _read(os.path.join(CONTENT_DIR, "common.json"))


def presentation_json(presentation_id):
    return _read(os.path.join(CONTENT_DIR, "presentations", f"{presentation_id}.json"))


def cystitis_case(age=45, gender="female"):
    return {
        "id": "test_case",
        "system": "fm",
        "patient_name": "Ms. Kim",
        "age": age,
        "gender": gender,
        "chief_complaint": "burning urination for 2 days",
        "hpi_details": "Dysuria and frequency for 2 days, no fever, no flank pain.",
        "concerns": "worried it could be a kidney infection",
        "pmh": "none",
        "medications": "none",
        "social_hx": "office worker",
        "teaching": {"diagnosis": "Acute Uncomplicated Cystitis", "differentials": ["Pyelonephritis"]},
        "reference_soap": {"objective": "Mild suprapubic tenderness, no CVA tenderness."},
        "investigation_events": [{"id": "ua"}],
        "kickoff_text": "Hello doctor",
    }


def composed(age=45, gender="female", scope=kmle_cpx.SCOPE_FULL):
    return kmle_cpx.compose_case_json(
        json.dumps(cystitis_case(age, gender)), presentation_json("dysuria"), common_json(), scope=scope,
    )


def graded_response(session, status=lambda key: "done"):
    items = [
        {"key": ci.key, "status": status(ci.key), "evidence": "e"}
        for section in session.checklist if section.key not in ("ppi", "clinical_content")
        for ci in section.items
    ]
    return json.dumps({
        "items": items,
        "ppi": [{"id": it.id, "score": session.common.ppi_scale, "comment": "c"} for it in session.common.ppi],
        "clinical_content": [
            {"id": it.id, "rating": "good", "comment": "c"} for it in session.common.clinical_content
        ],
        "student_diagnosis": "방광염",
        "actual_diagnosis": "급성 단순 방광염",
        "safety_flags": [],
        "summary": "좋습니다.",
        "strengths": ["공감"],
        "improvements": ["옆구리 통증 확인"],
    }, ensure_ascii=False)


def items_by_key(card):
    return {it.key: it for section in card.sections for it in section.items}


def section(card, key):
    return next(s for s in card.sections if s.key == key)


def test_perfect_session_scores_one_hundred_and_is_reproducible_from_stored_strings():
    case_json = composed()
    session = kmle_cpx.session_case(case_json)
    raw = "```json\n" + graded_response(session) + "\n```"
    card = scorecards.build(case_json, raw)
    assert card.overall == 100
    assert not card.locked
    assert card.missed_key_items == ()
    assert card.student_diagnosis == "방광염"
    assert card.actual_diagnosis == "급성 단순 방광염"
    assert card.strengths == ("공감",)
    assert card.scope_label == "전체 (병력·진찰·설명)"
    assert card.situation_card == session.situation_card
    assert card == scorecards.build(case_json, raw)


def test_partial_and_missed_lines_lower_only_their_section_and_key_misses_are_surfaced():
    case_json = composed()
    session = kmle_cpx.session_case(case_json)
    raw = graded_response(
        session,
        lambda key: {"history.fever_chills": "missed", "history.flank_pain": "partial"}.get(key, "done"),
    )
    card = scorecards.build(case_json, raw)
    history = section(card, "history")
    scorable = sum(1 for it in history.items if scorecards.credit(it.status) is not None)
    # Math.round, i.e. half up.
    assert history.percent == int((scorable - 1.5) / scorable * 100 + 0.5)
    assert section(card, "opening").percent == 100
    assert [it.key for it in card.missed_key_items] == ["history.fever_chills", "history.flank_pain"]
    assert card.overall < 100


def test_not_applicable_is_only_honoured_for_lines_that_can_genuinely_not_apply():
    case_json = composed()
    session = kmle_cpx.session_case(case_json)
    raw = graded_response(session, lambda key: {
        "physical_exam.genital_exam": "na",  # conditional: allowed
        "history.family": "na",  # contextual common line: allowed
        "history.character": "na",  # core line: counted as missed
    }.get(key, "done"))
    items = items_by_key(scorecards.build(case_json, raw))
    assert items["physical_exam.genital_exam"].status == kmle_cpx.STATUS_NA
    assert items["history.family"].status == kmle_cpx.STATUS_NA
    assert items["history.character"].status == kmle_cpx.STATUS_MISSED


def test_ungraded_session_is_locked_with_no_score():
    case_json = composed()
    locked = scorecards.build(case_json, scorecards.locked_placeholder())
    assert scorecards.locked_placeholder() == '{"_locked":true}'
    assert locked.locked
    assert locked.overall is None
    assert all(it.status == kmle_cpx.STATUS_UNSCORED for s in locked.sections for it in s.items)
    # The real diagnosis still shows on a locked card, from the case itself.
    assert locked.actual_diagnosis == "Acute Uncomplicated Cystitis"
    assert scorecards.build(case_json, "not json at all").overall is None
    assert scorecards.build(case_json, None).locked
    assert scorecards.build(json.dumps(cystitis_case()), "{}") is None
    # An empty reply is a graded card with nothing scorable, not a locked one.
    empty = scorecards.build(case_json, "{}")
    assert not empty.locked and empty.overall is None


def test_items_the_grader_skipped_are_unscored_not_failed():
    case_json = composed()
    session = kmle_cpx.session_case(case_json)
    reply = json.loads(graded_response(session))
    reply["items"] = [it for it in reply["items"] if it["key"] != "history.onset"]
    card = scorecards.build(case_json, json.dumps(reply, ensure_ascii=False))
    assert items_by_key(card)["history.onset"].status == kmle_cpx.STATUS_UNSCORED
    assert section(card, "history").percent == 100


def test_the_first_verdict_for_a_key_wins_and_id_stands_in_for_key():
    case_json = composed()
    reply = {"items": [
        {"key": "history.onset", "status": "partial", "evidence": " 일부 "},
        {"key": "history.onset", "status": "done"},
        {"id": "history.character", "status": "YES"},
        {"key": "  ", "id": "history.pain_timing", "status": "수행"},
        "not an object",
    ]}
    items = items_by_key(scorecards.build(case_json, json.dumps(reply, ensure_ascii=False)))
    assert items["history.onset"].status == kmle_cpx.STATUS_PARTIAL
    assert items["history.onset"].evidence == "일부"
    assert items["history.character"].status == kmle_cpx.STATUS_DONE
    assert items["history.pain_timing"].status == kmle_cpx.STATUS_DONE


def test_weighted_overall_ignores_sections_with_nothing_scorable():
    sections = [
        scorecards.SectionScore("a", "A", 30.0, 100),
        scorecards.SectionScore("b", "B", 10.0, 0),
        scorecards.SectionScore("c", "C", 60.0, None),
    ]
    assert scorecards.weighted_overall(sections) == 75
    assert scorecards.weighted_overall([scorecards.SectionScore("c", "C", 60.0, None)]) is None
    assert scorecards.weighted_overall([scorecards.SectionScore("a", "A", 0.0, 80)]) is None
    # 62.5 rounds half up, like Kotlin's roundToInt (Python's round() would give 62).
    assert scorecards.weighted_overall([
        scorecards.SectionScore("a", "A", 1.0, 100), scorecards.SectionScore("b", "B", 1.0, 25),
    ]) == 63


def test_percent_of_rounds_half_up_and_skips_unscored_lines():
    assert scorecards.percent_of([None]) is None
    assert scorecards.percent_of([]) is None
    assert scorecards.percent_of([1.0, None]) == 100
    assert scorecards.percent_of([0.5, 0.0, None]) == 25
    assert scorecards.percent_of([1.0, 0.5, 0.0]) == 50
    assert scorecards.percent_of([1.0] * 5 + [0.0] * 3) == 63  # 62.5


def test_status_and_rating_vocabulary():
    assert scorecards.normalize_status(" Done ") == "done"
    assert scorecards.normalize_status("미수행") == "missed"
    assert scorecards.normalize_status("N/A") == "na"
    assert scorecards.normalize_status("") == "unscored"
    assert scorecards.normalize_status("maybe") == "unscored"
    assert scorecards.credit("done") == 1.0
    assert scorecards.credit("partial") == 0.5
    assert scorecards.credit("missed") == 0.0
    assert scorecards.credit("na") is None and scorecards.credit("unscored") is None
    assert scorecards.status_label("missed") == "누락"
    assert scorecards.status_label("na") == "해당 없음"
    assert scorecards.status_label("unscored") == "채점 안 됨"
    assert scorecards.normalize_rating(" Appropriate ") == "good"
    assert scorecards.normalize_rating("언급 없음") == "not_stated"
    assert scorecards.normalize_rating("?") == ""
    assert scorecards.content_credit("good") == 1.0
    assert scorecards.content_credit("not_stated") == 0.0
    assert scorecards.content_credit("") is None
    assert scorecards.rating_label("poor") == "부적절"
    assert scorecards.rating_label("") == "채점 안 됨"


def test_parse_model_json_finds_the_object_in_fences_or_prose():
    assert scorecards.parse_model_json('{"a": 1}') == {"a": 1}
    assert scorecards.parse_model_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert scorecards.parse_model_json('채점 결과입니다: {"a": {"b": 2}} 이상입니다.') == {"a": {"b": 2}}
    assert scorecards.parse_model_json("") is None
    assert scorecards.parse_model_json("   ") is None
    assert scorecards.parse_model_json(None) is None
    assert scorecards.parse_model_json("no braces") is None
    assert scorecards.parse_model_json("} {") is None


def test_a_case_must_ask_line_shows_the_graders_korean_label():
    case = cystitis_case(age=62, gender="male")
    case["teaching"] = {
        "diagnosis": "Acute angle-closure glaucoma",
        "must_ask": [{"objective": "Halos around lights"}, {"objective": "Vomiting with the eye pain"}],
    }
    case_json = kmle_cpx.compose_case_json(
        json.dumps(case), presentation_json("general"), common_json(), "오른쪽 눈이 빨갛고 아프다고",
    )
    reply = {"items": [
        {"key": "history.case_1", "status": "done", "evidence": "빛 번짐", "label": "빛 주위 무리(달무리) 여부"},
    ]}
    items = items_by_key(scorecards.build(case_json, json.dumps(reply, ensure_ascii=False)))
    assert items["history.case_1"].text == "빛 주위 무리(달무리) 여부"
    # Without a label the English objective is shown.
    assert items["history.case_2"].text == "Vomiting with the eye pain"


# ── PPI scale ─────────────────────────────────────────────────────────────────

def test_ppi_uses_the_exams_four_level_scale():
    assert abs(scorecards.ppi_credit(4, 4) - 1.0) < 1e-9
    assert abs(scorecards.ppi_credit(1, 4) - 0.0) < 1e-9
    assert abs(scorecards.ppi_credit(2, 4) - 1.0 / 3) < 1e-9
    assert scorecards.ppi_credit(5, 4) is None
    assert scorecards.ppi_credit(None, 4) is None
    assert scorecards.ppi_credit(1, 1) is None
    # A session stored before the change keeps its own 5-point scale.
    assert abs(scorecards.ppi_credit(5, 5) - 1.0) < 1e-9
    assert scorecards.ppi_credit(3) == 0.5

    session = kmle_cpx.session_case(composed())
    card = scorecards.build_for_session(
        session, {"ppi": [{"id": "rapport", "score": 4, "comment": "좋음"}]},
    )
    rapport = next(p for p in card.ppi if p.id == "rapport")
    assert rapport.level == "아주 우수"
    assert rapport.scale == 4
    assert rapport.comment == "좋음"
    unrated = next(p for p in card.ppi if p.id != "rapport")
    assert unrated.score is None and unrated.level == "채점 안 됨"


def test_ppi_scores_are_read_leniently_but_kept_on_the_scale():
    session = kmle_cpx.session_case(composed())
    ids = [it.id for it in session.common.ppi]
    reply = {"ppi": [
        {"id": ids[0], "score": "3"},
        {"id": ids[1], "score": 2.5},      # rounds half up -> 3
        {"id": ids[2], "score": 5},        # off the 4-level scale
        {"id": ids[3], "score": "우수"},
        {"id": ids[4], "score": True},
        {"id": ids[0], "score": 1},        # duplicate: the first verdict wins
    ]}
    scores = {p.id: p.score for p in scorecards.build_for_session(session, reply).ppi}
    assert scores[ids[0]] == 3
    assert scores[ids[1]] == 3
    assert scores[ids[2]] is None
    assert scores[ids[3]] is None
    assert scores[ids[4]] is None
    assert scores[ids[5]] is None


def test_a_snapshot_without_level_names_falls_back_to_points():
    common = kmle_cpx.parse_common({"ppi_scale": 5})
    assert common.ppi_level_label(4) == "4점"
    assert common.ppi_level_label(None) == "채점 안 됨"
    assert kmle_cpx.parse_common({"ppi_scale": 1}).ppi_scale == 5
    assert kmle_cpx.parse_common("not json").ppi_scale == 5


def test_history_only_scope_scores_no_examination_or_plan():
    card = scorecards.build(composed(scope=kmle_cpx.SCOPE_HISTORY), "{}")
    assert [s.key for s in card.sections] == ["opening", "history", "ppi"]
    assert card.content == ()
    assert card.scope_label == "병력청취만"
    assert "exam_attitude" not in [p.id for p in card.ppi]


# ── Disputed verdicts ─────────────────────────────────────────────────────────

def test_a_corrected_verdict_changes_the_score_and_can_be_undone():
    case_json = composed()
    session = kmle_cpx.session_case(case_json)
    key = next(s for s in session.checklist if s.key == "history").items[0].key
    reply = json.dumps({"items": [{"key": key, "status": "missed", "evidence": "없음"}]}, ensure_ascii=False)
    before = scorecards.build(case_json, reply)
    corrected = scorecards.with_override(reply, key, kmle_cpx.STATUS_DONE, grader_status=kmle_cpx.STATUS_MISSED)
    assert json.loads(corrected)[scorecards.OVERRIDES_KEY] == {key: "done"}
    after = scorecards.build(case_json, corrected)
    item = items_by_key(after)[key]
    assert item.status == kmle_cpx.STATUS_DONE
    assert item.overridden
    assert item.evidence == "없음"
    assert section(after, "history").percent > section(before, "history").percent
    # Choosing the grader's own verdict again removes the correction.
    undone = scorecards.with_override(corrected, key, kmle_cpx.STATUS_MISSED, grader_status=kmle_cpx.STATUS_MISSED)
    assert json.loads(undone)[scorecards.OVERRIDES_KEY] == {}
    assert not items_by_key(scorecards.build(case_json, undone))[key].overridden
    # A locked (ungraded) card cannot be corrected.
    assert scorecards.with_override(scorecards.locked_placeholder(), key, kmle_cpx.STATUS_DONE) is None
    assert scorecards.with_override("not json", key, kmle_cpx.STATUS_DONE) is None
    assert scorecards.with_override(None, key, kmle_cpx.STATUS_DONE) is None


def test_an_override_naming_no_real_status_is_ignored():
    case_json = composed()
    reply = json.dumps({
        "items": [{"key": "history.onset", "status": "missed"}],
        "_overrides": {"history.onset": "whatever", "history.character": "done"},
    })
    items = items_by_key(scorecards.build(case_json, reply))
    assert items["history.onset"].status == kmle_cpx.STATUS_MISSED and not items["history.onset"].overridden
    assert items["history.character"].status == kmle_cpx.STATUS_DONE and items["history.character"].overridden


def test_safety_flags_and_model_lines_are_cleaned():
    reply = {
        "safety_flags": [
            {"issue": " 항생제 알레르기 미확인 ", "severity": " CRITICAL ", "quote": " q "},
            {"issue": "", "severity": "minor"},
            {"issue": "심각도 없음"},
        ],
        "model_lines": [{"situation": " 시작 ", "better": " 안녕하세요 "}, {"situation": "x", "better": ""}],
        "summary": "  총평  ",
    }
    card = scorecards.build(composed(), json.dumps(reply, ensure_ascii=False))
    assert card.safety_flags == (
        scorecards.SafetyFlag("항생제 알레르기 미확인", "critical", "q"),
        scorecards.SafetyFlag("심각도 없음", "major", ""),
    )
    assert card.model_lines == (scorecards.ModelLine("시작", "안녕하세요"),)
    assert card.summary == "총평"
