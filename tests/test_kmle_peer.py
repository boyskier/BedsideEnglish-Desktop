"""Korean CPX peer mode — port of the peer cases in Android's `KmlePeerAndMockTest.kt`."""
import json
import os

import config
from app.analysis import kmle_cpx, kmle_peer

CONTENT_DIR = os.path.join(config.DATA_DIR, "kmle_cpx")


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def base_case(age=26, with_script=True):
    case = {
        "id": "fm_017", "age": age, "gender": "female",
        "chief_complaint": "dysuria", "ideas": "thinks it is a bladder infection",
        "concerns": "worried about her kidneys", "expectations": "wants antibiotics",
        "available_results": [{"test": "Urine nitrite", "value": "Positive", "reference_range": "Negative"}],
    }
    if with_script:
        case["sp_script"] = {
            "vitals": {"temp_c": 36.8, "hr": 72, "rr": 14, "bp": "118/76"},
            "history": [{"topic": "Fever", "answer": "No fever."}],
            "exam": [{"maneuver": "cva_tenderness", "finding": "None.", "response": "none"}],
        }
    return case


def composed(age=26, with_script=True, speaker=""):
    return kmle_cpx.compose_case_json(
        json.dumps(base_case(age, with_script)),
        _read(os.path.join(CONTENT_DIR, "presentations", "dysuria.json")),
        _read(os.path.join(CONTENT_DIR, "common.json")),
        "소변볼 때 아프다고",
        speaker,
        maneuvers_json=_read(os.path.join(config.DATA_DIR, "exam_maneuvers.json")),
    )


def test_peer_transcript_keeps_the_two_roles_merges_runs_and_drops_chatter():
    raw = """{"turns":[
        {"speaker":"other","text":"자 시작할게"},
        {"speaker":"doctor","text":"안녕하세요."},
        {"speaker":"doctor","text":"성함이 어떻게 되세요?"},
        {"speaker":"patient","text":"김지은이에요."},
        {"speaker":"patient","text":""}
    ]}"""
    assert kmle_peer.parse_transcript(raw) == [
        ("doctor", "안녕하세요. 성함이 어떻게 되세요?"), ("patient", "김지은이에요."),
    ]
    assert kmle_peer.parse_transcript("not json") == []
    assert kmle_peer.parse_transcript(None) == []
    assert kmle_peer.parse_transcript('{"turns": "nope"}') == []


def test_peer_transcript_accepts_the_korean_and_alternate_speaker_labels():
    raw = json.dumps({"turns": [
        {"speaker": " Student ", "text": " 어디가 불편하세요? "},
        {"speaker": "보호자", "text": "아이가 열이 나요."},
        {"speaker": "GUARDIAN", "text": "어제부터요."},
        {"speaker": "학생의사", "text": "네."},
        {"speaker": "narrator", "text": "(웃음)"},
    ]}, ensure_ascii=False)
    assert kmle_peer.parse_transcript("```json\n" + raw + "\n```") == [
        ("doctor", "어디가 불편하세요?"), ("patient", "아이가 열이 나요. 어제부터요."), ("doctor", "네."),
    ]


def test_peer_marker_round_trips():
    marked = kmle_peer.mark_peer(composed())
    assert kmle_peer.is_peer(marked)
    assert not kmle_peer.is_peer(composed())
    assert json.loads(marked)[kmle_cpx.CASE_KEY][kmle_peer.PEER_KEY] is True
    # Anything that is not a composed CPX case is handed back untouched.
    assert kmle_peer.mark_peer("not json") == "not json"
    plain = json.dumps(base_case())
    assert kmle_peer.mark_peer(plain) == plain
    assert not kmle_peer.is_peer("not json")


def test_role_card_gives_the_partner_the_script():
    session = kmle_cpx.session_case(composed())
    card = kmle_peer.role_card(session)
    assert card.complaint == "소변볼 때 아프다"
    assert [f.answer for f in card.facts] == ["No fever."]
    assert card.exam_reactions == (("갈비척추각 압통", False),)
    assert card.who == f"26세 여자 {session.patient_name}"
    assert card.speaker_note == "당신이 환자 본인입니다."
    # With a script, the raw ICE fields are withheld: they often name the diagnosis.
    assert (card.ideas, card.concerns, card.expectations) == ("", "", "")
    assert len(card.rules) == 5
    assert card.rules[1] == "\"어디가 불편해서 오셨어요?\"에는 주호소 한 가지만 말하세요."


def test_role_card_falls_back_to_the_case_ice_and_names_the_speaker():
    card = kmle_peer.role_card(kmle_cpx.session_case(composed(with_script=False)))
    assert card.ideas == "thinks it is a bladder infection"
    assert card.concerns == "worried about her kidneys"
    assert card.expectations == "wants antibiotics"
    assert card.facts == () and card.exam_reactions == ()
    child = kmle_peer.role_card(kmle_cpx.session_case(composed(age=6)))
    assert child.speaker_note == "당신은 아이의 엄마 또는 아빠입니다. 아이의 증상을 보호자가 본 대로 말하세요."
    family = kmle_peer.role_card(kmle_cpx.session_case(composed(speaker=kmle_cpx.SPEAKER_GUARDIAN)))
    assert family.speaker_note == "환자가 직접 말하기 어려운 상태입니다. 당신은 함께 온 가족입니다."


def test_transcription_prompt_asks_for_labelled_turns():
    prompt = kmle_peer.transcription_prompt(kmle_cpx.session_case(composed()))
    assert "\"doctor\"" in prompt
    assert "\"patient\"" in prompt
    assert prompt.startswith(
        "이 녹음은 한국 의과대학생 두 명이 CPX(진료수행시험)를 연습하는 역할극입니다. "
        "한 명은 학생의사, 다른 한 명은 환자(표준화 환자 역할을 맡은 학생) 역할입니다.\n"
        "상황: 26세 여자가 소변볼 때 아프다고 왔다.\n"
        "\n"
        "할 일: 녹음 전체를 처음부터 끝까지 빠짐없이 한국어로 받아 적고, 말한 사람을 구분하세요.\n"
    )
    assert prompt.endswith(
        "JSON 객체 하나만 출력하세요: {\"turns\": [{\"speaker\": \"doctor | patient | other\", \"text\": \"...\"}]}"
    )
    guardian = kmle_peer.transcription_prompt(kmle_cpx.session_case(composed(age=6)))
    assert "다른 한 명은 보호자(환자 역할을 맡은 학생이 보호자를 연기) 역할입니다." in guardian


def test_transcription_schema_is_the_gemini_response_schema():
    schema = kmle_peer.transcription_schema()
    assert schema["type"] == "OBJECT"
    assert schema["required"] == ["turns"]
    turn = schema["properties"]["turns"]["items"]
    assert schema["properties"]["turns"]["type"] == "ARRAY"
    assert turn["properties"]["speaker"] == {"type": "STRING", "enum": ["doctor", "patient", "other"]}
    assert turn["properties"]["text"] == {"type": "STRING"}
    assert turn["required"] == ["speaker", "text"]
    assert kmle_peer.AUDIO_MIME == "audio/aac"
