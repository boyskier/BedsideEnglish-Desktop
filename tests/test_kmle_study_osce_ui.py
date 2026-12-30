"""공부하기 and 기본진료술기, drawn from the real content (`KmleStudyScreen`, `KmleOsceScreen`)."""
from __future__ import annotations

from app.analysis import kmle_cpx, kmle_osce, kmle_session
from app.ui.kmle_osce_screen import LIMIT_SECONDS, KmleOsceView
from app.ui.kmle_study_screen import KmleStudyView
from tests.kmle_ui_support import STATION, cpx, home, pump, run_station  # noqa: F401


def _labels(widget) -> list[str]:
    out = []
    for child in widget.winfo_children():
        if child.winfo_class() == "Label":
            out.append(str(child.cget("text")))
        out.extend(_labels(child))
    return out


# ── 공부하기 ───────────────────────────────────────────────────────────────────

def test_study_lists_official_items_then_supplementary_stations(cpx):
    view = KmleStudyView(cpx.root, on_close=lambda: None, on_practice=lambda p: None,
                         on_open_osce=lambda: None)
    view.refresh([])
    presentations = kmle_cpx.load_presentations()
    official = [p for p in presentations if p.kmle_item.strip()]
    extra = [p for p in presentations if not p.kmle_item.strip()]
    assert view.tree.item("g:official", "text") == "국시 임상표현 (48개 항목)"
    assert len(view.tree.get_children("g:official")) == len(official)
    assert view.tree.item("g:extra", "text") == "보충 스테이션 (국시 목록 밖)"
    assert len(view.tree.get_children("g:extra")) == len(extra) > 0
    # Official stations are ordered by the item they train.
    items = [view.tree.item(iid, "text").split("  ·  ")[1] for iid in view.tree.get_children("g:official")]
    assert items == sorted(items)
    # Nothing graded yet: no most-missed card, only the hint.
    text = "\n".join(_labels(view))
    assert "내가 자주 놓치는 항목" not in text and "스테이션별 공부" in text


def test_station_study_sheet_shows_the_rubric_the_grader_uses(cpx):
    practiced = []
    view = KmleStudyView(cpx.root, on_close=lambda: None, on_practice=practiced.append,
                         on_open_osce=lambda: None)
    view.refresh([])
    view.tree.selection_set(f"p:{STATION}")
    view._on_select()
    station = kmle_cpx.load_presentation(STATION)
    assert view.open_id == STATION
    labels = _labels(view)
    text = "\n".join(labels)
    assert station.title in labels
    for title in ("문제 해결 흐름 (감별 범주)", "병력청취 (증상별 항목)", "신체진찰",
                  "환자교육 (증상별 항목)", "검사·치료 핵심 (채점 기준)", "모든 스테이션 공통 흐름"):
        assert title in labels, title
    for group in station.groups:
        assert group.label in labels
    key_item = next(item for item in station.history if item.key)
    assert f"{key_item.text} ★" in labels
    assert f"\"{key_item.say}\"" in labels
    assert f"• {station.grader_notes[0]}" in labels
    common = kmle_cpx.load_common()
    assert f"• {common.opening[0].text}" in labels
    assert "★ 놓치면 안 되는 항목" in text

    button = next(w for w in _walk(view) if w.winfo_class() == "TButton"
                  and str(w.cget("text")) == "이 증상으로 연습하기")
    button.invoke()
    assert [p.id for p in practiced] == [STATION]


def _walk(widget):
    for child in widget.winfo_children():
        yield child
        yield from _walk(child)


def test_most_missed_lines_come_from_the_graded_stations(cpx, home):
    run_station(cpx, home)
    home.show("study")
    view = home.study_view
    weak = kmle_session.weak_items(home._records())
    assert weak and view.weak == weak
    labels = _labels(view)
    assert "내가 자주 놓치는 항목" in labels
    assert f"{weak[0].text}  · {weak[0].missed}/{weak[0].seen}회 놓침" in labels
    # The station's own sheet lists what was missed there.
    view.open_station(STATION)
    assert "이 스테이션에서 내가 놓친 것" in _labels(view)
    # 이 증상으로 연습하기 draws a patient and opens the problem sheet.
    home.open_presentation(next(p for p in home.presentations if p.id == STATION))
    assert pump(cpx.root, lambda: home.sheet_dialog is not None)
    home.sheet_dialog.close()


# ── 기본진료술기 ────────────────────────────────────────────────────────────────

def test_osce_lists_the_nine_skills_by_group(cpx):
    view = KmleOsceView(cpx.root, on_close=lambda: None)
    view.refresh()
    skills = kmle_osce.load_skills()
    assert len(view.skills) == len(skills) == 9
    listed = [iid for group in view.tree.get_children("") for iid in view.tree.get_children(group)]
    assert listed == [f"s:{skill.id}" for skill in skills]
    first = skills[0]
    keys = sum(1 for step in first.steps if step.key)
    assert view.tree.item(f"s:{first.id}", "text") == (
        f"{first.title}  ·  {len(first.steps)}단계 · 핵심 {keys}개"
    )


def test_osce_self_check_ticks_steps_and_lists_missed_key_steps_at_time(cpx):
    view = KmleOsceView(cpx.root, on_close=lambda: None)
    view.refresh()
    skill = next(s for s in view.skills if any(step.key for step in s.steps))
    view.tree.selection_set(f"s:{skill.id}")
    view._on_select()
    assert view.skill is skill
    labels = _labels(view)
    assert skill.title in labels and "셀프 체크 12:00" in labels
    for phase in kmle_osce.PHASES:
        if any(step.phase == phase for step in skill.steps):
            assert phase in labels
    key_step = next(step for step in skill.steps if step.key)
    assert f"{key_step.text} ★" in labels

    view.start()
    assert view.running and view.ticked == set()
    plain = next(step for step in skill.steps if not step.key)
    view.toggle_step(plain.id)
    assert view._tick_vars[plain.id].get() is True
    assert view._count_label["text"] == f"체크 1 / {len(skill.steps)} ({100 // len(skill.steps)}%)"

    view.apply_clock(LIMIT_SECONDS - 120)
    assert cpx.chimes == [False] and view.running
    assert "10:00 / 12:00" == view._clock_label["text"]
    view.apply_clock(LIMIT_SECONDS)
    assert cpx.chimes == [False, True]
    assert not view.running and view.finished
    labels = _labels(view)
    assert "빠뜨린 핵심 단계" in labels
    assert f"• {key_step.text}" in labels
    assert view.self_check().missed_key == tuple(step for step in skill.steps if step.key)

    # 다시: a fresh run clears the ticks.
    view.start()
    assert view.ticked == set() and not view.finished
    view.stop()
