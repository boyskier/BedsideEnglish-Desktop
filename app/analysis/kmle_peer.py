"""Korean CPX peer mode (친구와 역할극).

Port of Android's `analysis/KmlePeer.kt`.

Two students practise the way Korean students actually prepare — one plays the
doctor, the other the standardized patient from a script — while one device
records the room. Afterwards the recording is transcribed with speaker labels and
graded by the same checklist grader as an AI-patient station, so a pair gets an
examiner's feedback in seconds instead of relying on the partner's memory.

No live voice model runs, so a station costs one transcription and one grading
call. Pure logic only (prompts, parsing, the partner's role card); recording and
network calls live elsewhere.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Mapping

from app.analysis import kmle_cpx, kmle_cpx_scorecard, sp_script
from app.analysis import org_json as oj

# Marker in the composed case's `kmle_cpx` block for a session graded from a peer recording.
PEER_KEY = "peer"
# Android records ADTS AAC. A desktop recorder that writes another container must
# send its own MIME type with the transcription call.
AUDIO_MIME = "audio/aac"
# `voice_backend` Android stores for a peer-graded session row.
VOICE_BACKEND = "peer"


def mark_peer(case_json: str) -> str:
    """The composed case tagged as a peer session; unchanged when it is not a CPX case."""
    case = oj.parse_object(case_json)
    if case is None:
        return case_json
    if not isinstance(case_json, str):
        case = copy.deepcopy(case)
    block = oj.opt_object(case, kmle_cpx.CASE_KEY)
    if block is None:
        return case_json
    block[PEER_KEY] = True
    return oj.to_json(case)


def is_peer(case_json: Mapping[str, Any] | str | None) -> bool:
    case = oj.parse_object(case_json)
    block = oj.opt_object(case, kmle_cpx.CASE_KEY) if case is not None else None
    return block is not None and oj.opt_boolean(block, PEER_KEY, False)


# ── Transcription ─────────────────────────────────────────────────────────────

_TRANSCRIPTION_PROMPT = """
이 녹음은 한국 의과대학생 두 명이 CPX(진료수행시험)를 연습하는 역할극입니다. 한 명은 학생의사, 다른 한 명은 @@other@@ 역할입니다.
상황: @@door_note@@

할 일: 녹음 전체를 처음부터 끝까지 빠짐없이 한국어로 받아 적고, 말한 사람을 구분하세요.
- speaker는 "doctor"(학생의사: 인사하고, 질문하고, 진찰을 말로 하고, 설명하는 사람) 또는 "patient"(대답하고 증상을 말하는 사람) 중 하나입니다.
- 말한 순서대로, 말이 바뀔 때마다 새 항목을 만듭니다. 요약하거나 고치지 말고 들리는 대로 적습니다. 의학용어도 들린 그대로 적습니다.
- 알아들을 수 없는 부분은 "(잘 안 들림)"으로 적습니다. 역할극 밖의 잡담(시작 전 준비, 웃음, "다시 할게" 등)은 speaker를 "other"로 적습니다.
- 녹음이 비어 있거나 대화가 없으면 turns를 빈 배열로 둡니다.

JSON 객체 하나만 출력하세요: {"turns": [{"speaker": "doctor | patient | other", "text": "..."}]}
"""


def transcription_prompt(session: kmle_cpx.SessionCase) -> str:
    """The prompt sent with the recording to get a speaker-labelled Korean transcript."""
    other = (
        "보호자(환자 역할을 맡은 학생이 보호자를 연기)" if session.uses_guardian
        else "환자(표준화 환자 역할을 맡은 학생)"
    )
    return (
        _TRANSCRIPTION_PROMPT
        .replace("@@other@@", other)
        .replace("@@door_note@@", session.door_note)
        .strip()
    )


def transcription_schema() -> dict:
    """Structured-output schema for the transcription call (Gemini `responseSchema`)."""
    return {
        "type": "OBJECT",
        "properties": {
            "turns": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "speaker": {"type": "STRING", "enum": ["doctor", "patient", "other"]},
                        "text": {"type": "STRING"},
                    },
                    "required": ["speaker", "text"],
                },
            },
        },
        "required": ["turns"],
    }


_DOCTOR_LABELS = frozenset({"doctor", "student", "학생의사"})
_PATIENT_LABELS = frozenset({"patient", "guardian", "환자", "보호자"})


def parse_transcript(raw: str | None) -> list[tuple[str, str]]:
    """The transcript as `(role, text)` turns in the app's usual roles ("doctor" / "patient").

    Off-script chatter is dropped; consecutive lines by the same speaker are merged.
    """
    root = kmle_cpx_scorecard.parse_model_json(raw)
    turns = oj.opt_array(root, "turns") if root is not None else None
    if turns is None:
        return []
    out: list[tuple[str, str]] = []
    for o in oj.objects(turns):
        speaker = oj.opt_string(o, "speaker").strip().lower()
        if speaker in _DOCTOR_LABELS:
            role = "doctor"
        elif speaker in _PATIENT_LABELS:
            role = "patient"
        else:
            continue
        text = oj.opt_string(o, "text").strip()
        if not text:
            continue
        if out and out[-1][0] == role:
            out[-1] = (role, out[-1][1] + " " + text)
        else:
            out.append((role, text))
    return out


# ── The partner's role card ───────────────────────────────────────────────────

@dataclass(frozen=True)
class RoleCard:
    who: str
    complaint: str
    speaker_note: str
    ideas: str
    concerns: str
    expectations: str
    facts: tuple[sp_script.Fact, ...]
    # (Korean maneuver name, painful?) — how to react when the "doctor" performs it.
    exam_reactions: tuple[tuple[str, bool], ...]
    rules: tuple[str, ...]


def role_card(session: kmle_cpx.SessionCase) -> RoleCard:
    """What the student playing the patient reads: who they are, the script, and the acting rules."""
    case = session.case
    name = session.patient_name if session.patient_name.strip() else "환자"
    who = f"{kmle_cpx.patient_label(session.age, session.gender)} {name}"
    if kmle_cpx.is_child(session.age):
        speaker_note = "당신은 아이의 엄마 또는 아빠입니다. 아이의 증상을 보호자가 본 대로 말하세요."
    elif session.uses_guardian:
        speaker_note = "환자가 직접 말하기 어려운 상태입니다. 당신은 함께 온 가족입니다."
    else:
        speaker_note = "당신이 환자 본인입니다."
    script = session.script
    # With a script, its answers already carry the patient's thoughts in lay words; the raw
    # `ideas` field of older cases often names the diagnosis ("thinks this is related to …"),
    # which would hand the answer to the student sitting opposite.
    has_script = script is not None and bool(script.history)
    own = session.door_complaint if session.door_complaint.strip() else session.presentation.door_complaint
    return RoleCard(
        who=who,
        complaint=own.removesuffix("고").strip(),
        speaker_note=speaker_note,
        ideas="" if has_script else oj.opt_string(case, "ideas").strip(),
        concerns="" if has_script else oj.opt_string(case, "concerns").strip(),
        expectations="" if has_script else oj.opt_string(case, "expectations").strip(),
        facts=script.history if script is not None else (),
        exam_reactions=tuple(
            (session.maneuver_ko(f.maneuver), f.painful) for f in (script.exam if script is not None else ())
        ),
        rules=(
            "학생의사가 물어본 것에만 짧게 대답하세요. 먼저 줄줄 말하지 마세요.",
            "\"어디가 불편해서 오셨어요?\"에는 주호소 한 가지만 말하세요.",
            "대본에 없는 것을 물으면 \"아니요\"나 \"잘 모르겠어요\"로 답하세요.",
            "생각·걱정·기대는 학생의사가 물을 때 말하고, 설명이 끝났는데도 걱정을 묻지 않으면 한 번 물어보세요.",
            "진찰할 때는 아래 반응표대로만 아파하세요.",
        ),
    )
