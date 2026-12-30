"""The CPX result card and its disputed-verdict chips (Android `KmleCpxResultScreen`)."""
from __future__ import annotations

import json

from app.analysis import kmle_cpx, kmle_cpx_scorecard, kmle_session
from app.db import kmle_queries, queries
from app.ui import kmle_grading
from app.ui.kmle_result_view import KmleResultView, ppi_text
from tests.kmle_ui_support import cpx, home, pump, run_station  # noqa: F401


def _labels(widget) -> list[str]:
    out = []
    for child in widget.winfo_children():
        if child.winfo_class() == "Label":
            out.append(str(child.cget("text")))
        out.extend(_labels(child))
    return out


def test_card_draws_every_block_of_a_graded_station(cpx, home):
    run_station(cpx, home)
    view = home.result_view
    card = view.result.scorecard
    text = "\n".join(_labels(view))

    assert "CPX 채점 결과" in text and " / 100" in text
    for section in card.sections:
        assert f"{section.label} ({int(section.weight)}%)" in text
    lines = text.split("\n")
    ppi_percent = next(s.percent for s in card.sections if s.key == kmle_cpx.SECTION_PPI)
    assert f"환자-의사 관계 (PPI) · {ppi_percent}점" in lines
    assert any(line.startswith("진단·계획 (의학 내용) · ") for line in lines)
    assert "이렇게 말해 보세요" in text
    assert "문제지" in text and "대화 기록" in text
    assert any(line.startswith("이 환자의 실제 진찰 소견 (진찰함 1 / ") for line in text.split("\n"))
    assert card.disclaimer in text
    # Every checklist line has a chip, and the PPI levels are named, not numbered.
    scored = [it.key for s in card.sections for it in s.items]
    assert set(view.status_chips) == set(scored)
    assert all(ppi_text(p) in ("미흡", "보통", "우수", "아주 우수") for p in card.ppi)


def test_disputing_a_verdict_is_stored_and_rescored_everywhere(cpx, home):
    run_station(cpx, home)
    view = home.result_view
    before = view.result.scorecard
    session_id = view.result.session_id
    missed = next(it for s in before.sections for it in s.items if it.status == kmle_cpx.STATUS_MISSED)
    section_before = next(s.percent for s in before.sections if s.key == missed.section)

    view.override(missed.key, kmle_cpx.STATUS_DONE)

    row = queries.get_session(session_id)
    stored = json.loads(row["raw_eval_json"])
    assert stored[kmle_cpx_scorecard.OVERRIDES_KEY] == {missed.key: kmle_cpx.STATUS_DONE}
    after = view.result.scorecard
    corrected = next(it for s in after.sections for it in s.items if it.key == missed.key)
    assert corrected.status == kmle_cpx.STATUS_DONE and corrected.overridden
    assert next(s.percent for s in after.sections if s.key == missed.section) > section_before
    assert view.status_chips[missed.key]["text"] == "수행*"
    assert "* 내가 고친 판정" in _labels(view)
    # History rebuilds the same corrected card from the row.
    assert kmle_session.open_result(row).scorecard == after
    assert kmle_session.stored_overall(row) == after.overall

    # Choosing the grader's own verdict again removes the correction.
    view.override(missed.key, kmle_cpx.STATUS_MISSED)
    stored = json.loads(queries.get_session(session_id)["raw_eval_json"])
    assert stored.get(kmle_cpx_scorecard.OVERRIDES_KEY) in ({}, None)
    assert view.result.scorecard == before
    assert view.status_chips[missed.key]["text"] == "누락"


def test_fold_state_survives_a_correction(cpx, home):
    run_station(cpx, home)
    view = home.result_view
    key = f"section:{kmle_cpx.SECTION_HISTORY}"
    assert view._expanded[key] is True
    view.toggle_section(key)
    history_keys = [it.key for s in view.result.scorecard.sections
                    if s.key == kmle_cpx.SECTION_HISTORY for it in s.items]
    assert not set(history_keys) & set(view.status_chips)  # folded: its rows are gone
    other = next(it for s in view.result.scorecard.sections
                 if s.key == kmle_cpx.SECTION_OPENING for it in s.items)
    view.override(other.key, kmle_cpx.STATUS_PARTIAL)
    assert view._expanded[key] is False


def test_locked_card_has_no_dispute_chips_and_can_be_graded(cpx):
    launch = kmle_session.prepare_session("dysuria")
    turns = [("doctor", "어떻게 오셨어요?"), ("patient", "소변볼 때 아파요.")]
    session_id = queries.create_session(
        mode="kmle_cpx", case_name=launch.title, case_id=launch.case_id, eval_template="kmle_cpx",
        voice_backend="mock", raw_case_json=json.loads(launch.case_json), raw_eval_json=None,
    )
    kmle_queries.finalize_station(
        session_id, duration_seconds=60, raw_case_json=launch.case_json,
        raw_transcript=kmle_session.transcript_json(turns), learner_turn_count=1,
        raw_eval_json=kmle_cpx_scorecard.locked_placeholder(),
        summary_feedback="채점되지 않음 (분석용 API 키 필요)",
    )
    overrides, grades = [], []
    view = KmleResultView(cpx.root, kmle_grading.stored_result(session_id),
                          on_override=lambda k, s: overrides.append((k, s)),
                          on_grade=lambda: grades.append(True), columns=1)
    text = "\n".join(_labels(view))
    assert "채점되지 않았어요" in text
    assert "채점이 틀렸다고 생각하면" not in text
    assert view.overall_label["text"] == "—"
    chip = next(iter(view.status_chips.values()))
    assert chip["text"] == "채점 안 됨" and not chip.bind("<Button-1>")
    assert kmle_grading.apply_override(session_id, next(iter(view.status_chips)), "done") is None
    assert view.grade_button is not None
    view.grade_button.invoke()
    assert grades == [True]
