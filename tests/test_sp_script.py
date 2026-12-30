"""`sp_script` — port of Android's `SpScriptTest.kt`, plus the JVM-semantics edges."""
import os

import config
from app.analysis import prompt_builder, sp_script

MANEUVERS = sp_script.load_maneuvers()


def ko(turn):
    return sp_script.detect(turn, MANEUVERS.values(), korean=True)


def en(turn):
    return sp_script.detect(turn, MANEUVERS.values(), korean=False)


def test_vocabulary_loads_with_korean_and_english_triggers():
    assert len(MANEUVERS) >= 40
    for m in MANEUVERS.values():
        assert m.ko.strip(), f"{m.id} needs a Korean name"
        assert m.triggers_ko, f"{m.id} needs Korean triggers"
        assert m.triggers_en, f"{m.id} needs English triggers"


def test_vocabulary_path_goes_through_the_data_dir():
    assert sp_script.maneuvers_path() == os.path.join(config.DATA_DIR, "exam_maneuvers.json")


def test_korean_exam_turns_are_detected():
    assert ko("이제 배를 눌러 보겠습니다. 아프면 말씀해 주세요.") == ["abdominal_palpation"]
    assert "cva_tenderness" in ko("앉으세요. 등을 두드려 볼게요.")
    assert "lung_auscultation" in ko("숨을 크게 쉬어 보세요. 청진하겠습니다.")
    # Speech recognition may drop the spaces.
    assert "abdominal_palpation" in ko("배를눌러보겠습니다")


def test_a_history_question_is_not_an_examination():
    assert ko("피부에 발진이 있으세요?") == []
    assert ko("혈압약 드세요?") == []
    assert ko("배가 아프세요?") == []
    assert ko("   ") == []


def test_korean_triggers_allow_particles_between_their_words():
    assert ko("우선 확실하게 하기 위해서 제가 환자분 폐를 청진해 볼 건데 괜찮으신가요?") == ["lung_auscultation"]
    assert ko("폐에 청진기 대 볼게요.") == ["lung_auscultation"]
    assert ko("숨 크게 쉬어 보세요.") == ["lung_auscultation"]
    assert ko("심장을 청진하겠습니다.") == ["heart_auscultation"]
    assert ko("배에서 소리 좀 들어볼게요.") == ["abdominal_auscultation"]


def test_auscultation_without_a_body_part_or_as_a_question_reveals_nothing():
    assert ko("네, 청진하겠습니다.") == []
    assert ko("근데 혹시 청진해서 지금 천명음이 들리나요?") == []
    assert ko("숨을 크게 쉬면 아프세요?") == []
    assert ko("잡음 같은 거 들어보신 적 있어요? 확인해볼게요") == []


def test_english_exam_turns_are_detected():
    assert "abdominal_palpation" in en("I'm going to press on your abdomen now.")
    assert en("Do you have a rash?") == []


def test_parses_a_script_and_ignores_a_broken_one():
    case = {
        "sp_script": {
            "vitals": {"temp_c": 38.4, "hr": 104, "rr": 20, "bp": "100/60", "spo2": 96},
            "history": [{"topic": "Fever", "answer": "Yes, since yesterday."}, {"topic": ""}],
            "exam": [{"maneuver": "cva_tenderness", "finding": "Tender on the right.", "response": "pain"}],
        }
    }
    script = sp_script.parse(case)
    assert script.vitals.temp_c == 38.4
    assert script.vitals.blood_pressure == "100/60"
    assert len(script.history) == 1
    assert len(script.exam) == 1 and script.exam[0].painful
    assert sp_script.format_temp(script.vitals.temp_c) == "38.4℃"
    assert sp_script.parse({}) is None
    assert sp_script.parse({"sp_script": {}}) is None
    assert sp_script.parse("not json") is None


def test_parse_accepts_json_text_and_coerces_like_org_json():
    script = sp_script.parse(
        '{"sp_script": {"vitals": {"temp_c": "37", "hr": "72", "rr": 0, "bp": " 118/76 "},'
        ' "exam": [{"maneuver": "x", "finding": "ok", "response": " PAIN "}]}}'
    )
    assert script.vitals.temp_c == 37.0
    assert script.vitals.heart_rate == 72
    assert script.vitals.resp_rate is None  # optInt(...).takeIf { it > 0 }
    assert script.vitals.spo2 is None
    assert script.vitals.blood_pressure == "118/76"
    assert script.exam[0].painful


def test_format_temp_rounds_half_up_like_java():
    assert sp_script.format_temp(None) == ""
    assert sp_script.format_temp(36.8) == "36.8℃"
    assert sp_script.format_temp(37) == "37.0℃"
    # Python's own "%.1f" gives 37.0 here; Java's Formatter gives 37.1.
    assert sp_script.format_temp(37.05) == "37.1℃"
    assert sp_script.format_temp(36.25) == "36.3℃"


def test_findings_follow_the_order_the_learner_examined_in():
    script = sp_script.parse({"sp_script": {"exam": [
        {"maneuver": "a", "finding": "A", "response": "none"},
        {"maneuver": "b", "finding": "B", "response": "pain"},
    ]}})
    assert [f.finding for f in sp_script.findings_for(script, ["b", "a", "zzz"])] == ["B", "A"]


def test_english_patient_block_text():
    script = sp_script.parse({"sp_script": {
        "history": [{"topic": "Urine odor", "answer": "It smells stronger than usual."}],
        "exam": [
            {"maneuver": "cva_tenderness", "finding": "No tenderness.", "response": "none"},
            {"maneuver": "abdominal_palpation", "finding": "Tender.", "response": "pain"},
        ],
    }})
    assert sp_script.english_patient_block(script, MANEUVERS) == (
        '\n\nYOUR ANSWERS — the facts of this case. They are your memories, not lines to read. '
        'Pick only the one fact the question asks about and say it briefly in your own casual words; a line that holds several facts is never said whole. '
        'Never contradict these facts or invent symptoms.\n'
        f'- {sp_script.EN_ABSENT_DEFAULT}\n'
        '- (say each "no" only when the doctor names that item): the things this line says you do not have are each said only when the doctor names that item, and only that item.\n'
        '- (only when the doctor asks exactly this): your own thoughts, worries or hopes. Say it only when the doctor asks exactly that.\n'
        "- Urine odor: It smells stronger than usual.\n"
        "\nPHYSICAL EXAM — the doctor may describe examining you. React only as below; never state "
        "objective findings (sounds, measurements) yourself.\n"
        "- Costovertebral angle tenderness: no pain or discomfort\n"
        "- Abdominal palpation: it hurts when this is done (wince, say where it hurts)"
    )
    # Without the vocabulary the id is shown with its underscores opened up.
    assert "- cva tenderness: no pain or discomfort" in sp_script.english_patient_block(script)


def test_english_patient_gets_the_scripted_answers():
    scenario = {
        "patient_name": "Ms. Lee",
        "age": 30,
        "gender": "female",
        "chief_complaint": "painful urination",
        "sp_script": {
            "history": [{"topic": "Urine odor", "answer": "It smells stronger than usual."}],
            "exam": [{"maneuver": "cva_tenderness", "finding": "No tenderness.", "response": "none"}],
        },
    }
    prompt = prompt_builder.build_patient_prompt(scenario)
    assert "YOUR ANSWERS" in prompt
    assert "- Urine odor: It smells stronger than usual." in prompt
    assert "no pain or discomfort" in prompt
    without = {k: v for k, v in scenario.items() if k != "sp_script"}
    assert "YOUR ANSWERS" not in prompt_builder.build_patient_prompt(without)


def test_scripted_answers_follow_the_hidden_information_block_and_skip_personas():
    scenario = {
        "chief_complaint": "cough",
        "sp_script": {"history": [{"topic": "Fever", "answer": "No fever."}]},
    }
    prompt = prompt_builder.build_patient_prompt(scenario)
    # After the first-visit template, before anything appended later.
    assert 'HIDDEN INFORMATION' not in prompt
    assert prompt.index('YOUR OWN THOUGHTS') < prompt.index('YOUR ANSWERS')
    assert prompt.index("YOUR ANSWERS") < prompt.index("ENDING THE VISIT NATURALLY")
    # A free-form drill persona has no hidden-information block to pin.
    drill = dict(scenario, persona_override="You are a nurse taking a phone order.")
    assert "YOUR ANSWERS" not in prompt_builder.build_patient_prompt(drill)
    # A script held as JSON text (a case round-tripped through a string column) still counts.
    as_text = dict(scenario, sp_script='{"history": [{"topic": "Fever", "answer": "No fever."}]}')
    assert "- Fever: No fever." in prompt_builder.build_patient_prompt(as_text)


def test_only_absent_facts_separates_purely_negative_rows():
    for answer in (
        "No nosebleeds, no crusting in my nose, and no facial or sinus pain.",
        "No, neither leg is swollen, red, or painful.",
        "No bleeding from my gums, no unusual bruising. I don't take aspirin or warfarin.",
    ):
        assert sp_script.only_absent_facts(answer), answer
    for answer in (
        "I have lost about 4 kilograms over the past two months without trying to diet.",
        "I had mild asthma as a child, but I have no other chronic medical problems.",
        "Tylenol and ibuprofen didn't help at all.",
        "I can't breathe through my nose, and I can't smell anything.",
        "No, I have never smoked.",
    ):
        assert not sp_script.only_absent_facts(answer), answer
