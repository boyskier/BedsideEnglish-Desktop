"""기본진료술기 checklists — port of Android's `KmleOsceTest.kt`."""
import os

import config
from app.analysis import kmle_osce

OSCE_DIR = os.path.join(config.DATA_DIR, "kmle_cpx", "osce")

# The nine skills of the exam's 기본진료술기 list (국시원, applied since 2021 H2).
OFFICIAL = {
    "기본 심폐소생법", "심장전기충격요법", "기관삽관법",
    "상처드레싱/화상드레싱", "국소마취", "봉합술",
    "정맥주사/안전수혈술기", "정맥혈 채혈/혈액배양을 위한 채혈", "동맥혈 채혈",
}


def test_every_official_skill_has_a_well_formed_checklist():
    skills = []
    for name in sorted(os.listdir(OSCE_DIR)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(OSCE_DIR, name), encoding="utf-8") as handle:
            skill = kmle_osce.parse(handle.read())
        assert skill is not None, f"{name} does not parse"
        assert skill.id == name[:-len(".json")], f"{name} id"
        skills.append(skill)
    assert {s.official_skill for s in skills} == OFFICIAL
    for s in skills:
        assert 15 <= len(s.steps) <= 30, f"{s.id}: 15-30 steps"
        assert sum(1 for step in s.steps if step.key) >= 3, f"{s.id}: at least 3 must-not-miss steps"
        assert len(s.steps) == len({step.id for step in s.steps}), f"{s.id}: unique step ids"
        assert all(step.phase in kmle_osce.PHASES for step in s.steps), f"{s.id}: phases"
        assert s.scenario.strip(), f"{s.id}: a scenario"


def test_self_check_counts_ticks_and_lists_unticked_key_steps():
    skill = kmle_osce.parse(
        """{"id":"x","title":"t","steps":[
            {"id":"a","phase":"준비","text":"손 위생","key":true},
            {"id":"b","phase":"술기","text":"b"},
            {"id":"c","phase":"마무리","text":"주사침 폐기","key":true}]}"""
    )
    check = kmle_osce.self_check(skill, {"a", "b"})
    assert check.done == 2
    assert check.total == 3
    assert check.percent == 66  # integer division, not rounding
    assert [step.id for step in check.missed_key] == ["c"]
    assert kmle_osce.self_check(skill, []).percent == 0
    assert kmle_osce.SelfCheck(0, 0, ()).percent == 0


def test_parse_applies_defaults_and_rejects_incomplete_files():
    skill = kmle_osce.parse({"id": " x ", "title": " t ", "steps": [
        {"id": "a", "text": "손 위생"}, {"id": "", "text": "no id"}, {"id": "b", "text": ""}, "junk",
    ]})
    assert (skill.id, skill.title, skill.group) == ("x", "t", "기타")
    assert skill.steps == (kmle_osce.Step("a", "술기", "손 위생", "", False),)
    assert skill.equipment == () and skill.common_errors == () and skill.notes == ()
    assert kmle_osce.parse({"id": "x", "title": "t", "steps": []}) is None
    assert kmle_osce.parse({"id": "x", "steps": [{"id": "a", "text": "b"}]}) is None
    assert kmle_osce.parse("not json") is None


def test_the_loader_returns_the_nine_skills_by_group_then_title():
    skills = kmle_osce.load_skills()
    assert len(skills) == 9
    assert skills == sorted(skills, key=lambda s: (s.group, s.title))
    assert {s.official_skill for s in skills} == OFFICIAL
