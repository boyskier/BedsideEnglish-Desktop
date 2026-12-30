"""A scripted CPX grader for `--dev` (desktop only; Android has no equivalent).

`python main.py --dev` makes no API calls, and a Korean CPX station without a
grader stores a locked card — which leaves the whole result screen (section
scores, PPI levels, disputed verdicts, the mock-exam verdict) impossible to look
at offline. This returns a reply in the real grader's JSON contract
(`kmle_cpx._GRADING_USER_PROMPT`) so `kmle_cpx_scorecard` builds a full card from
it exactly as it would from a model's reply.

The verdicts are a fixed pattern, not an assessment. Every text field says so.
"""
from __future__ import annotations

from typing import Sequence

from app.analysis import kmle_cpx
from app.analysis import org_json as oj

NOTICE = "[개발용 모의 채점] 실제 채점이 아닙니다."

# Repeats down the checklist: mostly done, some partial, some missed.
_PATTERN = (
    kmle_cpx.STATUS_DONE, kmle_cpx.STATUS_DONE, kmle_cpx.STATUS_PARTIAL,
    kmle_cpx.STATUS_DONE, kmle_cpx.STATUS_MISSED,
)


def reply(session: kmle_cpx.SessionCase, turns: Sequence[tuple[str, str]]) -> str:
    """The scripted grader reply for `session`, as JSON text."""
    said = [text.strip() for role, text in turns if role in ("doctor", "user") and text and text.strip()]
    performed = set(kmle_cpx.performed_maneuvers(session, turns))
    items: list[dict] = []
    index = 0
    for section in session.checklist:
        if section.key in (kmle_cpx.SECTION_PPI, kmle_cpx.SECTION_CONTENT):
            continue
        for ci in section.items:
            status = _PATTERN[index % len(_PATTERN)] if said else kmle_cpx.STATUS_MISSED
            # An examination section only earns credit when something was examined out loud.
            if section.key == kmle_cpx.SECTION_EXAM and not performed:
                status = kmle_cpx.STATUS_MISSED
            evidence = said[index % len(said)] if said and status != kmle_cpx.STATUS_MISSED else "대화에 없음"
            row = {"key": ci.key, "status": status, "evidence": evidence}
            if ci.item.from_case:
                row["label"] = "증례 핵심 질문"
            items.append(row)
            index += 1

    scale = session.common.ppi_scale
    ppi = [
        {"id": item.id, "score": max(1, scale - 1) if said else 1, "comment": NOTICE}
        for item in kmle_cpx.scored_ppi(session)
    ]
    root: dict = {"items": items, "ppi": ppi}
    content = kmle_cpx.scored_content(session)
    if content:
        root["clinical_content"] = [
            {"id": item.id, "rating": "partial" if said else "not_stated", "comment": NOTICE}
            for item in content
        ]
    root.update({
        "student_diagnosis": "",
        "actual_diagnosis": "",
        "safety_flags": [],
        "summary": f"{NOTICE} 화면과 점수 계산을 확인하기 위한 고정된 판정입니다.",
        "strengths": ["인사와 자기소개로 진료를 시작했습니다."] if said else [],
        "improvements": ["API 키를 연결하면 실제 대화 내용으로 채점됩니다."],
        "model_lines": [
            {"situation": "진료를 마무리할 때", "better": "지금까지 말씀드린 내용 중에 궁금한 점이 있으실까요?"},
        ],
    })
    return oj.to_json(root)
