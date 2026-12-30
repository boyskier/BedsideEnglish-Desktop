"""Korean CPX track — port of Android's `KmleCpxTest.kt` and `KmleCpxExamFormatTest.kt`.

Like the Kotlin tests, these run against the real `data/` content. Scorecard
cases from the same Kotlin files live in tests/test_kmle_cpx_scorecard.py.
"""
import json
import os

import pytest

import config
from app.analysis import kmle_cpx, score_domains, sp_script

CONTENT_DIR = os.path.join(config.DATA_DIR, "kmle_cpx")
PRESENTATION_DIR = os.path.join(CONTENT_DIR, "presentations")
CASES_DIR = config.CASES_DIR


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def common_json():
    return _read(os.path.join(CONTENT_DIR, "common.json"))


def presentation_json(presentation_id):
    return _read(os.path.join(PRESENTATION_DIR, f"{presentation_id}.json"))


def maneuvers_json():
    return _read(os.path.join(config.DATA_DIR, "exam_maneuvers.json"))


def case_index():
    return kmle_cpx.parse_case_index(_read(os.path.join(CONTENT_DIR, "case_index.json")))


def presentation_files():
    return sorted(name for name in os.listdir(PRESENTATION_DIR) if name.endswith(".json"))


def case_file(case_id):
    for group in sorted(os.listdir(CASES_DIR)):
        path = os.path.join(CASES_DIR, group, f"{case_id}.json")
        if os.path.isfile(path):
            return path
    return None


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


def composed(age=45, gender="female"):
    return kmle_cpx.compose_case_json(
        json.dumps(cystitis_case(age, gender)), presentation_json("dysuria"), common_json(),
    )


def checklist_keys(session):
    return [ci.key for section in session.checklist for ci in section.items]


# ── Content integrity ─────────────────────────────────────────────────────────

def test_common_rubric_weights_cover_every_section_and_sum_to_one_hundred():
    common = kmle_cpx.parse_common(common_json())
    assert abs(sum(common.weights.values()) - 100.0) < 0.001
    for section in common.section_order:
        assert common.weights.get(section, 0.0) > 0, f"no weight for {section}"
    assert common.ppi
    assert {"diagnosis", "differential", "workup", "treatment"} <= {it.id for it in common.clinical_content}
    assert common.disclaimer.strip()


def test_every_presentation_file_is_well_formed_and_points_at_real_encounter_cases():
    files = presentation_files()
    assert files, "expected presentation files"
    index = case_index()
    all_ids = set()
    for name in files:
        raw = json.loads(_read(os.path.join(PRESENTATION_DIR, name)))
        p = kmle_cpx.parse_presentation(raw)
        assert p is not None, f"{name} does not parse"
        assert p.id == name[:-len(".json")], f"{name} id must match its file name"
        assert p.id not in all_ids, f"duplicate presentation id {p.id}"
        all_ids.add(p.id)
        assert p.door_complaint.strip(), f"{p.id} needs a door complaint"
        assert len(p.history) >= 8, f"{p.id} needs history items"
        # A station whose sheet asks for no examination (breaking bad news, suicide risk…) has none.
        if kmle_cpx.TASK_EXAM in p.tasks:
            assert p.physical_exam, f"{p.id} needs physical exam items"
        else:
            assert not p.physical_exam, f"{p.id} declares no exam task but lists exam items"
        assert p.grader_notes, f"{p.id} needs grader notes"
        assert kmle_cpx.case_pool(p, index), f"{p.id} needs cases"
        group_keys = {g.key for g in p.groups}
        items = p.history + p.physical_exam + p.education
        prefixed = (
            [f"h.{it.id}" for it in p.history] + [f"p.{it.id}" for it in p.physical_exam]
            + [f"e.{it.id}" for it in p.education]
        )
        assert len(items) == len(set(prefixed)), f"{p.id} item ids must be unique"
        for item in items:
            for tag in item.tags:
                assert tag in group_keys, f"{p.id}.{item.id} uses undeclared tag {tag}"
            assert not item.applies or item.applies in kmle_cpx.APPLIES_VALUES, (
                f"{p.id}.{item.id} has unknown applies '{item.applies}'"
            )
        for case_id in p.case_ids:
            path = case_file(case_id)
            assert path is not None, f"{p.id} lists missing case {case_id}"
            case = json.loads(_read(path))
            assert not case.get("session_mode") and "persona_override" not in case, (
                f"{p.id} lists {case_id}, which is not a plain encounter case"
            )


def test_the_desktop_loaders_read_the_same_content():
    presentations = kmle_cpx.load_presentations()
    assert [p.id for p in sorted(presentations, key=lambda p: p.id)] == [n[:-5] for n in presentation_files()]
    assert presentations == sorted(presentations, key=lambda p: (p.category, p.title))
    assert kmle_cpx.load_common() == kmle_cpx.parse_common(common_json())
    assert kmle_cpx.load_case_index() == case_index()
    assert kmle_cpx.load_presentation("dysuria") == kmle_cpx.parse_presentation(presentation_json("dysuria"))
    assert kmle_cpx.load_presentation("no_such_station") is None
    assert kmle_cpx.read_asset("kmle_cpx/nope.json") == ""
    assert kmle_cpx.data_path(kmle_cpx.COMMON_ASSET) == os.path.join(config.DATA_DIR, "kmle_cpx", "common.json")


# ── Session case ──────────────────────────────────────────────────────────────

def test_composed_case_is_tagged_and_drops_results_and_scripted_lines():
    case = json.loads(composed())
    assert case["session_mode"] == kmle_cpx.SESSION_MODE
    assert "investigation_events" not in case
    assert "kickoff_text" not in case
    assert case["station_minutes"] > 0
    assert kmle_cpx.is_kmle_case(json.dumps(case))
    assert kmle_cpx.is_kmle_case(case)
    assert not kmle_cpx.is_kmle_case(cystitis_case())
    assert not kmle_cpx.is_kmle_case(json.dumps(cystitis_case()))
    assert not kmle_cpx.is_kmle_case("not json")
    assert not kmle_cpx.is_kmle_case(None)


def test_compose_accepts_dicts_without_mutating_them_and_rejects_a_broken_station():
    base = cystitis_case()
    presentation = json.loads(presentation_json("dysuria"))
    common = json.loads(common_json())
    from_dicts = kmle_cpx.compose_case_json(base, presentation, common)
    assert json.loads(from_dicts) == json.loads(composed())
    assert "investigation_events" in base and "session_mode" not in base
    with pytest.raises(ValueError):
        kmle_cpx.compose_case_json(base, "not json", common)
    # An unreadable base case or rubric still composes, from an empty object.
    empty = kmle_cpx.session_case(kmle_cpx.compose_case_json("nope", presentation, "nope"))
    assert empty is not None and empty.age is None and empty.patient_name == ""


def test_door_note_reads_like_a_cpx_door_card():
    session = kmle_cpx.session_case(composed())
    assert session.door_note == "45세 여자가 소변볼 때 아프다고 왔다."
    child = kmle_cpx.session_case(composed(age=7, gender="male"))
    assert child.door_note == "7세 남자아이가 보호자와 함께 소변볼 때 아프다고 왔다."
    assert kmle_cpx.session_title(session.presentation, 45, "female") == "소변볼 때 아파요 · 45세 여자"


def test_checklist_drops_items_that_cannot_apply_to_this_patient():
    woman = checklist_keys(kmle_cpx.session_case(composed(age=30, gender="female")))
    man = checklist_keys(kmle_cpx.session_case(composed(age=60, gender="male")))
    assert "history.womens_history" in woman
    assert "history.womens_history" not in man
    assert "physical_exam.prostate_exam" not in woman
    assert "physical_exam.prostate_exam" in man
    # Menopause is only asked of women 45 and over.
    assert "history.menopause" not in woman
    assert "history.menopause" in checklist_keys(kmle_cpx.session_case(composed(age=58)))
    assert len(woman) == len(set(woman))


def test_checklist_follows_section_order_and_slots_station_teaching_before_questions():
    sections = kmle_cpx.session_case(composed()).checklist
    assert [s.key for s in sections] == [
        "opening", "history", "physical_exam", "education", "clinical_content", "ppi",
    ]
    education = [ci.key for ci in next(s for s in sections if s.key == "education").items]
    assert education.index("education.fluids") > education.index("education.self_care")
    assert education.index("education.fluids") < education.index("education.questions")
    history = [ci.key for ci in next(s for s in sections if s.key == "history").items]
    assert history[0] == "history.open_question"
    assert history.index("history.character") < history.index("history.pmh")


def test_patient_facts_are_read_like_kotlin():
    assert kmle_cpx.age_of({"age": 45}) == 45
    assert kmle_cpx.age_of({"age": 45.9}) == 45
    assert kmle_cpx.age_of({"age": "6 years"}) == 6
    assert kmle_cpx.age_of({"age": "unknown"}) is None
    assert kmle_cpx.age_of({"age": 121}) is None
    assert kmle_cpx.age_of({"age": None}) is None
    assert kmle_cpx.age_of({"age": True}) is None
    assert kmle_cpx.age_of({}) is None
    assert kmle_cpx.gender_of({"gender": " Female "}) == "female"
    assert kmle_cpx.gender_of({"gender": "M"}) == "male"
    assert kmle_cpx.gender_of({"gender": "boy"}) == "male"
    assert kmle_cpx.gender_of({"gender": "woman"}) == "female"
    assert kmle_cpx.gender_of({"gender": "nonbinary"}) == ""
    assert kmle_cpx.patient_label(45, "female") == "45세 여자"
    assert kmle_cpx.patient_label(7, "male") == "7세 남자아이"
    assert kmle_cpx.patient_label(None, "") == "환자"
    assert kmle_cpx.patient_label(3, "") == "3세 아이"
    assert kmle_cpx.is_child(12) and not kmle_cpx.is_child(13) and not kmle_cpx.is_child(None)


# ── Prompts ───────────────────────────────────────────────────────────────────

def test_patient_does_not_translate_bundled_facts_or_volunteer_urinary_checklist():
    prompt = kmle_cpx.build_patient_prompt(json.dumps(cystitis_case(78)))
    assert "78세" in prompt
    assert "차분하고 담담한" in prompt
    assert "한 줄에 여러 사실이 있어도 줄 전체를 말하지 않습니다" in prompt
    assert "피도 없고 거품도 없어요" in prompt
    assert "직접 물은 것은 숨기거나 일부러 모른다고 하지 않습니다" in prompt
    assert "증상이 있고 없음은 반드시 이 사례의 사실을 따릅니다" in prompt


def test_live_system_prompt_is_the_korean_patient():
    prompt = kmle_cpx.build_patient_prompt(composed())
    assert "한국어로만" in prompt
    # The 2026 problem sheet has no complaint, so the patient is told to say it themself.
    assert "주호소는 없습니다" in prompt
    assert "\"소변볼 때 아프다\"" in prompt
    assert "Dysuria and frequency for 2 days" in prompt
    assert "Mild suprapubic tenderness" in prompt
    assert "학생이 방금 물은 것에만, 물은 만큼만 대답하고 멈춥니다" in prompt
    # Not the English standardized patient.
    assert "HIDDEN INFORMATION" not in prompt
    # A generic delivery instruction mentions guardian cases; only this section assigns the role.
    assert "[보호자 역할]" not in prompt
    assert "[보호자 역할]" in kmle_cpx.build_patient_prompt(composed(age=6))
    # The prompt is trimmed and reads the same from the parsed case.
    assert prompt == prompt.strip()
    assert kmle_cpx.build_patient_prompt(json.loads(composed())) == prompt


def test_patient_prompt_head_is_exact():
    """The interpolated lines, character for character."""
    session = kmle_cpx.session_case(composed())
    prompt = kmle_cpx.build_patient_prompt(composed())
    assert prompt.startswith('당신은 한국 의사국가시험 실기(CPX)의 표준화 환자입니다. 진료실에 들어온 학생의사와 한국어로만 대화합니다.\n\n[목소리]')
    assert (
        "[환자 정보]\n"
        "- 나이: 45세, 성별: 여자\n"
        f"- 이름: {session.patient_name} (학생이 확인하면 이 이름으로 답합니다)\n"
        "- 진료 장소: 외래 진료실\n"
        "- 학생이 받은 문제지에는 나이, 성별, 이름, 활력징후만 있고 주호소는 없습니다. 왜 왔는지는 당신이 말해야 학생이 압니다.\n"
        "- 오늘 온 이유(당신이 말할 주호소): \"소변볼 때 아프다\"\n"
        "- 사례의 주호소(영어 원문): burning urination for 2 days\n"
        "\n"
    ) in prompt
    for line in ['- 현병력: Dysuria and frequency for 2 days, no fever, no flank pain.',
                 '- 과거력: none\n- 복용 약: none\n- 사회력: office worker',
                 '- 걱정("걱정되시는 게 있으세요?"): worried it could be a kidney infection',
                 '- 진찰 참고(학생이 그 부위를 진찰할 때만 반영, 먼저 말하지 않음): Mild suprapubic tenderness, no CVA tenderness.']:
        assert line in prompt
    assert prompt.endswith('안내나 주의 문구는 덧붙이지 않습니다.')


def test_a_case_that_is_not_composed_still_gets_a_korean_patient():
    prompt = kmle_cpx.build_patient_prompt(json.dumps({"age": 30, "gender": "male", "system": "em"}))
    assert "- 나이: 30세, 성별: 남자" in prompt
    assert "- 이름: 사례의 이름이 한국 이름이 아니면 같은 성별의 흔한 한국 이름을 하나 정해 끝까지 씁니다." in prompt
    assert "- 진료 장소: 응급실" in prompt
    assert "- 오늘 온 이유(당신이 말할 주호소): 사례의 주호소" in prompt
    assert "- 진찰 참고(학생이 그 부위를 진찰할 때만 반영, 먼저 말하지 않음): not provided" in prompt
    unknown = kmle_cpx.build_patient_prompt("not json")
    assert "- 나이: 알 수 없음, 성별: 알 수 없음" in unknown


def test_grading_does_not_credit_volunteered_facts_and_keeps_complete_compact_checklist():
    session = kmle_cpx.session_case(composed())
    system, user = kmle_cpx.build_grading_prompts(session, [("doctor", "소변에 특이한 게 있나요?")])
    assert system is kmle_cpx.GRADER_SYSTEM_PROMPT
    assert "환자가 먼저 나열한 사실만으로" in system
    assert "들여쓰기 없는 간결한 JSON" in user
    assert "채점 항목이나 안전 문제를 생략하지 않습니다" in user
    for section in session.checklist:
        if section.key in (kmle_cpx.SECTION_PPI, kmle_cpx.SECTION_CONTENT):
            continue
        for item in section.items:
            assert f"- {item.key}:" in user


def test_grading_prompt_lists_every_checklist_key_the_ground_truth_and_the_transcript():
    session = kmle_cpx.session_case(composed())
    system, user = kmle_cpx.build_grading_prompts(
        session, [("doctor", "안녕하세요, 성함이 어떻게 되세요?"), ("patient", "김지은이에요.")],
    )
    assert "JSON" in system
    for section in session.checklist:
        if section.key in ("ppi", "clinical_content"):
            continue
        for ci in section.items:
            assert f"- {ci.key}: " in user, f"missing {ci.key}"
    for item in session.common.ppi:
        assert f"- {item.id}: " in user
    assert "Acute Uncomplicated Cystitis" in user
    assert "[1] 학생의사: 안녕하세요, 성함이 어떻게 되세요?" in user
    assert "[2] 환자: 김지은이에요." in user
    assert "investigation_events" not in user, "the grader must not see the removed result events"


def test_grading_prompt_frame_is_exact():
    session = kmle_cpx.session_case(composed())
    _, user = kmle_cpx.build_grading_prompts(session, [("user", " 안녕하세요 "), ("model", ""), ("model", "네")])
    assert user.startswith(
        "# 스테이션\n"
        "증상: 소변볼 때 아파요\n"
        "환자 요약: 45세 여자가 소변볼 때 아프다고 왔다.\n"
        "이번 연습 범위: 병력청취, 신체진찰, 추정진단·계획 설명 (범위 밖의 일은 채점하지 않습니다. 학생이 하지 않았다고 감점하지 마세요.)\n"
        "\n"
        "# 감별 범주 (이 증상에서 생각해야 할 질환)\n"
        "- "
    )
    # No must-ask lines on this case: the optional block leaves a single blank line.
    assert "\n\n# CASE GROUND TRUTH (학생에게 보이지 않은 실제 증례, 영어)\n{\n  \"age\": 45,\n  \"gender\": \"female\"," in user
    assert "# 이 증례에서 특히 물어야 할 것" not in user
    assert "\n\n# 채점표 — 각 항목을 판정하세요\n## 면담 시작\n- opening." in user
    assert "# PPI (환자-의사 관계) — 표준화 환자의 입장에서 각 항목을 1~4점으로 평가하세요 (1 미흡, 2 보통, 3 우수, 4 아주 우수)\n- " in user
    assert "\n\n# 진단·계획 — 각 항목을 good(적절) / partial(부분적) / poor(부적절하거나 틀림) / not_stated(말하지 않음)로 평가하세요\n- diagnosis: " in user
    # Blank turns are dropped before numbering; "user" is the learner, anything else the patient.
    assert "\n\n# 대화 기록\n[1] 학생의사: 안녕하세요\n[2] 환자: 네\n\n# 출력 형식 (JSON 객체 하나만)\n{\n  \"items\": [\n" in user
    assert "    {\"id\": \"<PPI id>\", \"score\": <1-4 정수>, \"comment\": \"<한 문장>\"}\n  ],\n  \"clinical_content\": [\n" in user
    assert "채점표의 모든 항목을 순서대로 한 번씩 판정하고, PPI와 진단·계획도 모든 id를 채우세요. evidence와 comment는 짧게 쓰세요.\n" in user
    assert user.endswith("출력 길이를 줄이려고 채점 항목이나 안전 문제를 생략하지 않습니다.")


def test_ground_truth_is_serialized_the_way_android_does():
    """Android's JSONStringer escapes '/' and prints 37.0 as 37; the grader sees those bytes."""
    case = cystitis_case()
    case["sp_script"] = {"vitals": {"temp_c": 37.0, "bp": "118/76"}}
    case["available_results"] = [{"test": "Urine nitrite", "value": "Positive"}]
    session = kmle_cpx.session_case(
        kmle_cpx.compose_case_json(json.dumps(case), presentation_json("dysuria"), common_json())
    )
    truth = kmle_cpx.ground_truth(session.case)
    assert list(truth) == [
        "age", "gender", "chief_complaint", "hpi_details", "concerns", "pmh", "medications", "social_hx",
        "teaching", "reference_soap", "sp_script", "results_on_problem_sheet",
    ]
    assert truth["teaching"] == {"diagnosis": "Acute Uncomplicated Cystitis", "differentials": ["Pyelonephritis"]}
    _, user = kmle_cpx.build_grading_prompts(session, [("doctor", "안녕하세요")])
    assert '"temp_c": 37,' in user
    assert '"bp": "118\\/76"' in user
    assert '"results_on_problem_sheet": [\n    {\n      "test": "Urine nitrite",' in user


# ── Whole case library ────────────────────────────────────────────────────────

NON_ENCOUNTER_GROUPS = {
    "nursing", "lounge", "drills", "foundations", "teachback", "team_communication", "chart_drills", "follow_up",
}


def test_every_encounter_case_in_the_library_is_playable_in_korean():
    index = case_index()
    stations = {name[:-len(".json")] for name in presentation_files()}
    encounter_ids = set()
    all_ids = set()
    for group in os.listdir(CASES_DIR):
        folder = os.path.join(CASES_DIR, group)
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if not name.endswith(".json"):
                continue
            all_ids.add(name[:-len(".json")])
            if group in NON_ENCOUNTER_GROUPS:
                continue
            case = json.loads(_read(os.path.join(folder, name)))
            if "persona_override" in case or "session_mode" in case:
                continue
            encounter_ids.add(case.get("id") or name[:-len(".json")])
    assert len(encounter_ids) > 1000, "the library should have its ~1,100 encounter cases"
    assert encounter_ids - set(index) == set(), "case_index.json must list every encounter case"
    for entry in index.values():
        assert entry.case_id in all_ids, f"{entry.case_id} is not a real case"
        assert entry.presentation_id in stations, (
            f"{entry.case_id} is filed under unknown station {entry.presentation_id}"
        )
        assert any("가" <= ch <= "힣" for ch in entry.door_complaint), (
            f"{entry.case_id} needs a Korean door complaint"
        )


def test_every_composed_case_routes_to_the_cpx_mode_and_domain():
    """`PracticeModeRoutingTest.routesEveryComposedKoreanCpxCaseToTheCpxMode`.

    The composed case is still the English case underneath (its own system,
    eval_template and id survive), so the CPX marker must win over every
    encounter-shaped field. Every case in the CPX index is composed, i.e. the
    whole encounter library.
    """
    from app.analysis.practice_mode_routing import mode_for_generic_practice_case

    common = common_json()
    index = case_index()
    assert index, "data/kmle_cpx/case_index.json must list cases"
    presentations = {}
    for entry in index.values():
        presentation = presentations.setdefault(entry.presentation_id, presentation_json(entry.presentation_id))
        composed_case = kmle_cpx.compose_case_json(
            _read(case_file(entry.case_id)), presentation, common, entry.door_complaint,
        )
        label = f"{entry.presentation_id}/{entry.case_id}"
        assert mode_for_generic_practice_case(entry.case_id, composed_case) == kmle_cpx.SESSION_MODE, (
            f"{label} must route to the Korean CPX mode"
        )
        assert kmle_cpx.is_kmle_case(composed_case), label
        parsed = json.loads(composed_case)
        assert parsed["session_mode"] == kmle_cpx.SESSION_MODE, label
        assert score_domains.infer_analysis_domain(
            parsed, mode="encounter", eval_template=parsed.get("eval_template"),
        ) == kmle_cpx.ANALYSIS_DOMAIN, label
        assert kmle_cpx.session_case(composed_case) is not None, label


def test_a_case_filed_under_the_catch_all_station_uses_its_own_complaint_and_must_ask_lines():
    case = cystitis_case(age=62, gender="male")
    case["teaching"] = {
        "diagnosis": "Acute angle-closure glaucoma",
        "must_ask": [
            {"objective": "Halos around lights", "say": "Do you see rings?"},
            {"objective": "Vomiting with the eye pain"},
        ],
    }
    composed_case = kmle_cpx.compose_case_json(
        json.dumps(case), presentation_json("general"), common_json(), "오른쪽 눈이 빨갛고 아프다고",
    )
    session = kmle_cpx.session_case(composed_case)
    assert session.door_note == "62세 남자가 오른쪽 눈이 빨갛고 아프다고 왔다."
    assert kmle_cpx.session_title(
        session.presentation, 62, "male", "오른쪽 눈이 빨갛고 아프다고",
    ) == "오른쪽 눈이 빨갛고 아프다 · 62세 남자"

    history = next(s for s in session.checklist if s.key == "history").items
    case_lines = [ci for ci in history if ci.item.from_case]
    assert [ci.item.text for ci in case_lines] == ["Halos around lights", "Vomiting with the eye pain"]
    assert [ci.key for ci in case_lines] == ["history.case_1", "history.case_2"]
    # English "say" lines are never shown to a Korean learner.
    assert all(ci.item.say == "" for ci in case_lines)

    _, user = kmle_cpx.build_grading_prompts(session, [("doctor", "눈 주위에 빛 번짐이 보이세요?")])
    assert "[증례 핵심 질문" in user


def test_an_adult_who_cannot_give_a_history_is_voiced_by_a_family_member():
    composed_case = kmle_cpx.compose_case_json(
        json.dumps(cystitis_case(age=78, gender="female")), presentation_json("general"), common_json(),
        "갑자기 정신이 오락가락한다고", kmle_cpx.SPEAKER_GUARDIAN,
    )
    session = kmle_cpx.session_case(composed_case)
    assert session.uses_guardian
    assert session.door_note == "78세 여자가 보호자와 함께 갑자기 정신이 오락가락한다고 왔다."
    prompt = kmle_cpx.build_patient_prompt(composed_case)
    assert "환자와 함께 온 가족" in prompt
    assert f"- 환자 이름: {session.patient_name} (학생이 확인하면 이 이름으로 답합니다)" in prompt
    _, user = kmle_cpx.build_grading_prompts(
        session, [("doctor", "언제부터 그러셨어요?"), ("patient", "어제 저녁부터요.")],
    )
    assert "[2] 보호자: 어제 저녁부터요." in user
    # An unmarked adult still speaks for themselves.
    assert not kmle_cpx.session_case(composed()).uses_guardian


def test_symptom_stations_keep_their_own_checklist_and_pass_must_ask_as_reference():
    case = cystitis_case()
    case["teaching"] = {
        "diagnosis": "Acute Uncomplicated Cystitis",
        "must_ask": [{"objective": "Pregnancy possibility"}],
    }
    session = kmle_cpx.session_case(
        kmle_cpx.compose_case_json(json.dumps(case), presentation_json("dysuria"), common_json())
    )
    assert not any(ci.item.from_case for section in session.checklist for ci in section.items)
    _, user = kmle_cpx.build_grading_prompts(session, [("doctor", "안녕하세요")])
    assert "\n\n# 이 증례에서 특히 물어야 할 것 (영어, 병력청취 판정 참고용)\n- Pregnancy possibility\n\n# CASE GROUND TRUTH" in user
    # No per-case complaint: the station's own door line is used.
    assert session.door_note == "45세 여자가 소변볼 때 아프다고 왔다."


def test_station_pools_join_listed_cases_with_every_indexed_case():
    dysuria = kmle_cpx.parse_presentation(presentation_json("dysuria"))
    index = {
        "extra_1": kmle_cpx.IndexEntry("extra_1", "dysuria", "소변볼 때 따갑다고"),
        "fm_017": kmle_cpx.IndexEntry("fm_017", "dysuria", "소변볼 때 아프다고"),
        "other": kmle_cpx.IndexEntry("other", "fever", "열이 난다고"),
    }
    assert kmle_cpx.case_pool(dysuria, index) == list(dysuria.case_ids) + ["extra_1"]


def test_kmle_sessions_are_recognised_by_mode_or_domain():
    assert kmle_cpx.is_kmle_session("kmle_cpx", "clinical")
    assert kmle_cpx.is_kmle_session("encounter", "kmle")
    assert not kmle_cpx.is_kmle_session("encounter", "clinical")
    assert not kmle_cpx.is_kmle_session(None, None)


def test_kmle_sessions_get_their_own_domain_and_stay_out_of_clinical_analytics():
    """`ScoreDomains.inferAnalysisDomain`: the CPX marker is checked before anything English."""
    assert score_domains.infer_analysis_domain(mode="kmle_cpx") == "kmle"
    assert score_domains.infer_analysis_domain(mode=" kmle_cpx ") == "kmle"
    assert score_domains.infer_analysis_domain({"session_mode": "kmle_cpx", "system": "lounge"}) == "kmle"
    assert score_domains.infer_analysis_domain(mode="encounter") == "clinical"
    assert score_domains.infer_analysis_domain(mode="nursing") == "clinical"
    assert score_domains.infer_analysis_domain(mode="lounge") == "everyday"
    assert score_domains.infer_analysis_domain({"session_mode": "nursing"}) == "clinical"
    rows = [
        {"id": 1, "mode": "encounter", "analysis_domain": "clinical", "raw_case_json": "{}"},
        {"id": 2, "mode": "kmle_cpx", "analysis_domain": "kmle", "raw_case_json": "{}"},
        {"id": 3, "mode": "encounter", "analysis_domain": "kmle", "raw_case_json": "{}"},
        {"id": 4, "mode": "lounge", "analysis_domain": "everyday", "raw_case_json": "{}"},
    ]
    assert score_domains.is_kmle_session(rows[1]) and score_domains.is_kmle_session(rows[2])
    assert not score_domains.is_kmle_session(rows[0])
    assert [r["id"] for r in score_domains.clinical_sessions(rows)] == [1]


# ── Exam format: problem sheet ────────────────────────────────────────────────

def script():
    return {
        "vitals": {"temp_c": 36.8, "hr": 72, "rr": 14, "bp": "118/76", "spo2": 99},
        "history": [
            {"topic": "Opening statement", "answer": "It burns when I pee."},
            {"topic": "Urine odor", "answer": "It smells stronger than usual."},
        ],
        "exam": [
            {"maneuver": "abdominal_palpation", "finding": "Mild suprapubic tenderness.", "response": "pain"},
            {"maneuver": "cva_tenderness", "finding": "No tenderness on either side.", "response": "none"},
        ],
    }


def format_case(age=45, gender="female", with_script=True):
    case = {
        "id": "fm_017",
        "system": "fm",
        "patient_name": "Ms. Martin",
        "age": age,
        "gender": gender,
        "chief_complaint": "burning urination for 2 days",
        "hpi_details": "Dysuria and frequency for 2 days.",
        "teaching": {"diagnosis": "Acute Uncomplicated Cystitis"},
        "reference_soap": {"objective": "Mild suprapubic tenderness."},
    }
    if with_script:
        case["sp_script"] = script()
    return json.dumps(case)


def format_composed(scope=kmle_cpx.SCOPE_FULL, age=45, with_script=True):
    return kmle_cpx.compose_case_json(
        format_case(age, with_script=with_script), presentation_json("dysuria"), common_json(), "소변볼 때 아프다고",
        scope=scope, maneuvers_json=maneuvers_json(),
    )


def test_problem_sheet_follows_the_exam_template_without_the_complaint():
    session = kmle_cpx.session_case(format_composed())
    card = session.situation_card
    assert card.title == "문제 (제한시간 12분)"
    assert 2 <= len(session.patient_name) <= 4
    assert card.intro == f"45세 여자 {session.patient_name} 씨가 외래에 왔다."
    assert "아프" not in card.intro, "the 2026 sheet carries no complaint"
    assert card.vitals == ("혈압: 118/76 mmHg", "맥박수: 72회/분", "호흡수: 14회/분", "체온: 36.8℃")
    assert card.task_intro == "응시자는 이 환자에게"
    assert card.tasks == (
        "증상과 관련한 병력을 청취하고,", "증상과 관련한 신체진찰을 시행하고,", "추정진단과 향후 계획을 환자와 논의하시오.",
    )
    assert card.complaint_hint == "소변볼 때 아프다"
    assert kmle_cpx.situation_card(session, 9).title == "문제 (제한시간 9분)"


def test_a_low_saturation_earns_the_fifth_vitals_line_and_the_place_follows_the_case():
    case = json.loads(format_case())
    case["sp_script"]["vitals"]["spo2"] = 91
    case["system"] = "em"
    card = kmle_cpx.session_case(kmle_cpx.compose_case_json(
        case, presentation_json("dysuria"), common_json(),
    )).situation_card
    assert card.vitals[-1] == "산소포화도: 91%"
    assert card.intro.endswith(" 씨가 응급실에 왔다.")
    case["system"] = "fm"
    case["care_setting"] = "Inpatient"
    ward = kmle_cpx.session_case(kmle_cpx.compose_case_json(case, presentation_json("dysuria"), common_json()))
    assert ward.situation_card.intro.endswith(" 씨가 병동에 왔다.")
    assert "- 진료 장소: 병동" in kmle_cpx.build_patient_prompt(ward.case)


def test_history_only_scope_asks_only_for_the_history():
    card = kmle_cpx.session_case(format_composed(kmle_cpx.SCOPE_HISTORY)).situation_card
    assert card.tasks == ("증상과 관련한 병력을 청취하시오.",)


def test_a_case_without_a_script_shows_no_vitals():
    assert kmle_cpx.session_case(format_composed(with_script=False)).situation_card.vitals == ()


def test_child_sheet_names_the_child_and_the_guardian():
    session = kmle_cpx.session_case(format_composed(age=5))
    intro = session.situation_card.intro
    assert intro.startswith(f"5세 여자아이 {session.patient_name}"), intro
    assert "보호자와 함께 외래에 왔다." in intro, intro
    assert "씨" not in intro
    assert f"- 아이 이름: {session.patient_name} (학생이 확인하면 이 이름으로 답합니다)" in kmle_cpx.build_patient_prompt(
        session.case
    )


def test_subject_particle_follows_the_final_consonant():
    assert kmle_cpx.has_batchim("김도윤")
    assert not kmle_cpx.has_batchim("박서아")
    assert not kmle_cpx.has_batchim("씨")
    assert not kmle_cpx.has_batchim("")
    assert not kmle_cpx.has_batchim("Kim")


def test_pre_encounter_results_move_onto_the_problem_sheet():
    case = json.loads(format_case())
    case["available_results"] = [
        {"test": "Urine nitrite", "value": "Positive", "reference_range": "Negative"},
        {"test": "LDL cholesterol", "value": 168, "unit": "mg/dL"},
        {"test": "", "value": "ignored"},
    ]
    composed_case = kmle_cpx.compose_case_json(case, presentation_json("dysuria"), common_json())
    assert "available_results" not in json.loads(composed_case), "the English results table must not open"
    card = kmle_cpx.session_case(composed_case).situation_card
    assert card.results == ("Urine nitrite: Positive (참고치 Negative)", "LDL cholesterol: 168 mg/dL")


# ── Exam format: names ────────────────────────────────────────────────────────

def test_korean_names_are_stable_per_case_and_fit_the_generation():
    pools = kmle_cpx.parse_common(common_json()).names
    a = kmle_cpx.korean_name("fm_017", 45, "female", pools)
    assert a == kmle_cpx.korean_name("fm_017", 45, "female", pools)
    child = kmle_cpx.korean_name("peds_001", 4, "male", pools)
    elder = kmle_cpx.korean_name("peds_001", 80, "male", pools)
    assert child[1:] in pools.given["male"]["child"]
    assert elder[1:] in pools.given["male"]["elder"]
    names = {kmle_cpx.korean_name(f"case_{i}", 40, "female", pools) for i in range(1, 61)}
    assert len(names) > 20, "names should vary across cases"
    assert kmle_cpx.korean_name("fm_017", 45, "female", kmle_cpx.NamePools()) == ""


def test_korean_names_use_the_jvm_hash_so_both_apps_name_a_case_alike():
    """Pinned against values printed by a real JVM (`"s:fm_017".hashCode()` etc.)."""
    pools = kmle_cpx.NamePools(
        surnames=("김", "이", "박"),
        given={"female": {"middle": ("미경", "은주")}, "male": {"middle": ("성호", "영수", "정훈")}},
    )
    # "s:fm_017".hashCode() = 1519046597 -> floorMod 3 = 2 ; "g:fm_017".hashCode() = 2080159057 -> floorMod 2 = 1
    assert kmle_cpx.korean_name("fm_017", 45, "female", pools) == "박은주"
    # ... and floorMod 3 = 1 for the three male names.
    assert kmle_cpx.korean_name("fm_017", 45, "male", pools) == "박영수"
    # Unknown sex: the parity of caseId.hashCode() chooses; "fm_017".hashCode() = -1271252258, even -> female.
    assert kmle_cpx.korean_name("fm_017", 45, "", pools) == "박은주"
    # A band with no names falls back to every name of that sex.
    assert kmle_cpx.korean_name("fm_017", 4, "female", pools)[1:] in ("미경", "은주")


def test_the_name_is_frozen_in_the_snapshot():
    composed_case = format_composed()
    stored = json.loads(composed_case)[kmle_cpx.CASE_KEY]["patient_name"]
    assert stored == kmle_cpx.session_case(composed_case).patient_name
    named = kmle_cpx.compose_case_json(
        format_case(), presentation_json("dysuria"), common_json(), patient_name="홍길동",
    )
    assert kmle_cpx.session_case(named).patient_name == "홍길동"


# ── Exam format: scope and checklist ──────────────────────────────────────────

def test_scope_narrows_the_checklist_and_the_ppi_items():
    full = kmle_cpx.session_case(format_composed(kmle_cpx.SCOPE_FULL))
    history = kmle_cpx.session_case(format_composed(kmle_cpx.SCOPE_HISTORY))
    history_exam = kmle_cpx.session_case(format_composed(kmle_cpx.SCOPE_HISTORY_EXAM))

    assert [s.key for s in full.checklist] == [
        "opening", "history", "physical_exam", "education", "clinical_content", "ppi",
    ]
    assert [s.key for s in history.checklist] == ["opening", "history", "ppi"]
    assert [s.key for s in history_exam.checklist] == ["opening", "history", "physical_exam", "ppi"]

    history_ppi = [it.id for it in kmle_cpx.scored_ppi(history)]
    assert "exam_attitude" not in history_ppi, "exam manner needs an exam"
    assert "clear_explanation" not in history_ppi, "explanation needs the education task"
    assert "exam_attitude" in [it.id for it in kmle_cpx.scored_ppi(history_exam)]
    assert len(kmle_cpx.scored_ppi(full)) == 6
    assert kmle_cpx.scored_content(history) == ()


def test_scope_helpers():
    assert kmle_cpx.normalize_scope("nonsense") == kmle_cpx.SCOPE_FULL
    assert kmle_cpx.normalize_scope(None) == kmle_cpx.SCOPE_FULL
    assert kmle_cpx.normalize_scope(" history ") == kmle_cpx.SCOPE_HISTORY
    assert kmle_cpx.scope_label(kmle_cpx.SCOPE_HISTORY) == "병력청취만"
    assert kmle_cpx.scope_label(kmle_cpx.SCOPE_HISTORY_EXAM) == "병력청취 + 신체진찰"
    assert kmle_cpx.scope_label(kmle_cpx.SCOPE_FULL) == "전체 (병력·진찰·설명)"
    # A counselling station with no examination keeps its own tasks under a wider scope.
    no_exam = kmle_cpx.parse_presentation(
        {"id": "x", "title": "상담", "tasks": ["education", "history", "bogus"]}
    )
    assert no_exam.tasks == ("history", "education")
    assert kmle_cpx.effective_tasks(no_exam, kmle_cpx.SCOPE_HISTORY_EXAM) == ("history",)
    exam_only = kmle_cpx.parse_presentation({"id": "x", "title": "진찰", "tasks": ["physical_exam"]})
    assert kmle_cpx.effective_tasks(exam_only, kmle_cpx.SCOPE_HISTORY) == ("history",)


def test_rescoping_rewrites_only_the_scope():
    composed_case = format_composed(kmle_cpx.SCOPE_FULL)
    rescoped = kmle_cpx.with_scope(composed_case, kmle_cpx.SCOPE_HISTORY)
    before = kmle_cpx.session_case(composed_case)
    after = kmle_cpx.session_case(rescoped)
    assert after.scope == kmle_cpx.SCOPE_HISTORY
    assert after.patient_name == before.patient_name
    changed = json.loads(rescoped)
    changed[kmle_cpx.CASE_KEY]["scope"] = kmle_cpx.SCOPE_FULL
    assert changed == json.loads(composed_case)
    assert kmle_cpx.with_scope("not json", "history") == "not json"
    assert kmle_cpx.with_scope(format_case(), "history") == format_case()


def test_grader_is_told_the_scope_and_gets_no_content_block_for_history_only():
    session = kmle_cpx.session_case(format_composed(kmle_cpx.SCOPE_HISTORY))
    _, user = kmle_cpx.build_grading_prompts(session, [("doctor", "어디가 불편해서 오셨어요?")])
    assert "이번 연습 범위: 병력청취 (범위 밖의" in user
    assert "\"clinical_content\"" not in user
    assert "1~4점" in user
    assert "4 아주 우수" in user
    assert "채점표의 모든 항목을 순서대로 한 번씩 판정하고, PPI도 모든 id를 채우세요." in user
    # The authored script is ground truth for the grader.
    assert "It smells stronger than usual." in user


# ── Exam format: patient and result card ──────────────────────────────────────

def test_patient_prompt_carries_the_script_the_name_and_the_pain_reactions():
    composed_case = format_composed()
    session = kmle_cpx.session_case(composed_case)
    prompt = kmle_cpx.build_patient_prompt(composed_case)
    assert session.patient_name in prompt
    assert "Urine odor: It smells stronger than usual." in prompt
    assert "복부 촉진: 아파합니다" in prompt
    assert "갈비척추각 압통: 아프거나 불편하지 않습니다" in prompt
    assert (
        "[진찰 반응]\n"
        "- 진찰할 때의 반응(여기 적힌 대로만 반응합니다):\n"
        "  · 복부 촉진: 아파합니다. \"아, 거기 아파요\"처럼 짧게 반응하고 어디가 아픈지 말합니다.\n"
        "  · 갈비척추각 압통: 아프거나 불편하지 않습니다.\n"
    ) in prompt
    assert '- Opening statement: It burns when I pee.\n- Urine odor: It smells stronger than usual.' in prompt
    assert '[대답 자료]' in prompt and '한 줄에 여러 사실이 있어도 줄 전체를 말하지 않습니다' in prompt


def test_exam_review_marks_what_was_examined():
    session = kmle_cpx.session_case(format_composed())
    turns = [
        ("doctor", "소변 냄새는 어떠세요?"),
        ("patient", "냄새가 좀 나요."),
        ("doctor", "이제 배를 눌러 보겠습니다. 아프면 말씀해 주세요."),
    ]
    review = {row.maneuver: row for row in kmle_cpx.exam_review(session, turns)}
    assert review["abdominal_palpation"].performed
    assert review["abdominal_palpation"].painful
    assert not review["cva_tenderness"].performed
    assert review["cva_tenderness"].name == "갈비척추각 압통"
    assert kmle_cpx.performed_maneuvers(session, turns) == ["abdominal_palpation"]
    # The patient saying the words examines nothing.
    assert kmle_cpx.performed_maneuvers(session, [("patient", "배를 눌러 보겠습니다")]) == []
    assert kmle_cpx.exam_review(kmle_cpx.session_case(format_composed(with_script=False)), turns) == []


def test_snapshot_embeds_only_the_maneuvers_the_script_uses():
    embedded = json.loads(format_composed())[kmle_cpx.CASE_KEY]["maneuvers"]
    assert {row["id"] for row in embedded} == {"abdominal_palpation", "cva_tenderness"}
    session = kmle_cpx.session_case(format_composed())
    assert len(session.maneuvers) == 2
    assert session.maneuver_ko("abdominal_palpation") == "복부 촉진"
    assert session.maneuver_ko("not_in_snapshot") == "not in snapshot"
    # Without a vocabulary nothing is embedded and the id stands in for the name.
    bare = kmle_cpx.session_case(kmle_cpx.compose_case_json(format_case(), presentation_json("dysuria"), common_json()))
    assert bare.maneuvers == {}
    assert sp_script.parse_maneuvers(maneuvers_json())["cva_tenderness"].ko == "갈비척추각 압통"


# ── Exam format: official list ────────────────────────────────────────────────

def test_every_station_kmle_item_is_on_the_official_list():
    names = {item.name for item in kmle_cpx.load_official_items()}
    assert len(names) == 48
    for name in presentation_files():
        p = kmle_cpx.parse_presentation(_read(os.path.join(PRESENTATION_DIR, name)))
        if p.kmle_item.strip():
            assert p.kmle_item in names, f"{p.id}: {p.kmle_item}"
    exam = kmle_cpx.load_exam_format()
    assert exam["stations"] == 10 and exam["minutes_per_station"] == 12


# ── Mock exam ─────────────────────────────────────────────────────────────────

def test_mock_verdict_needs_both_the_total_and_enough_stations():
    passing = kmle_cpx.mock_verdict([80, 75, 72, 90, 60, 74, 78, 65, 80])
    assert passing.passed
    assert passing.stations_needed == 6
    low_total = kmle_cpx.mock_verdict([72, 72, 72, 72, 72, 72, 40, 40, 40])
    assert not low_total.passed, "total below 72%"
    few_stations = kmle_cpx.mock_verdict([100, 100, 100, 100, 100, 71, 71, 71, 71])
    assert few_stations.total * 100 >= few_stations.max * 72
    assert not few_stations.passed, "only 5 of 9 stations at the cut"
    assert not kmle_cpx.mock_verdict([]).passed
    # An ungraded station counts as 0; a 3-station circuit needs ceil(1.8) = 2.
    short = kmle_cpx.mock_verdict([100, None, 100])
    assert (short.total, short.max, short.stations_passed, short.stations_needed) == (200, 300, 2, 2)
    assert not short.passed


def test_mock_tag_is_read_back():
    tagged = kmle_cpx.with_mock_exam(format_composed(), "mock_1", 2)
    assert kmle_cpx.mock_exam_id(tagged) == "mock_1"
    assert json.loads(tagged)[kmle_cpx.CASE_KEY]["mock_index"] == 2
    assert kmle_cpx.mock_exam_id(format_composed()) == ""
    assert kmle_cpx.mock_exam_id("not json") == ""
    assert kmle_cpx.with_mock_exam(format_case(), "mock_1", 0) == format_case()
