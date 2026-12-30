"""The exam's tenth room: 기본진료술기.

Port of Android's `analysis/KmleOsce.kt`.

One of nine hands-on skills scored by a faculty examiner on a model or
standardized patient. A voice model cannot judge hand technique, so this is what
students actually drill with: the step checklist (preparation → patient →
procedure → wrap-up, must-not-miss steps marked), common errors, key numbers, and
a 12-minute self-check. Content: `data/kmle_cpx/osce/<id>.json`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from app.analysis import kmle_cpx
from app.analysis import org_json as oj

DIR = "kmle_cpx/osce"
PHASES = ("준비", "환자", "술기", "마무리")


@dataclass(frozen=True)
class Step:
    id: str
    phase: str
    text: str
    say: str
    key: bool


@dataclass(frozen=True)
class Skill:
    id: str
    title: str
    official_skill: str
    group: str
    scenario: str
    equipment: tuple[str, ...]
    steps: tuple[Step, ...]
    common_errors: tuple[str, ...]
    notes: tuple[str, ...]


def parse(source: Mapping[str, Any] | str | None) -> Skill | None:
    """One skill file (dict or JSON text), or None when it has no id, title or steps."""
    o = oj.parse_object(source)
    if o is None:
        return None
    skill_id = oj.opt_string(o, "id").strip()
    title = oj.opt_string(o, "title").strip()
    if not skill_id or not title:
        return None
    steps: list[Step] = []
    for s in oj.objects(oj.opt_array(o, "steps")):
        step_id = oj.opt_string(s, "id").strip()
        text = oj.opt_string(s, "text").strip()
        if step_id and text:
            steps.append(Step(
                step_id, oj.opt_string(s, "phase").strip() or "술기", text,
                oj.opt_string(s, "say").strip(), oj.opt_boolean(s, "key", False),
            ))
    if not steps:
        return None
    return Skill(
        id=skill_id,
        title=title,
        official_skill=oj.opt_string(o, "official_skill").strip(),
        group=oj.opt_string(o, "group").strip() or "기타",
        scenario=oj.opt_string(o, "scenario").strip(),
        equipment=tuple(oj.strings(oj.opt_array(o, "equipment"))),
        steps=tuple(steps),
        common_errors=tuple(oj.strings(oj.opt_array(o, "common_errors"))),
        notes=tuple(oj.strings(oj.opt_array(o, "notes"))),
    )


@dataclass(frozen=True)
class SelfCheck:
    """Self-check result: share of steps ticked, and the must-not-miss steps left unticked."""

    done: int
    total: int
    missed_key: tuple[Step, ...]

    @property
    def percent(self) -> int:
        return 0 if self.total == 0 else self.done * 100 // self.total


def self_check(skill: Skill, ticked: Iterable[str]) -> SelfCheck:
    ticked_ids = set(ticked)
    done = sum(1 for s in skill.steps if s.id in ticked_ids)
    return SelfCheck(done, len(skill.steps), tuple(s for s in skill.steps if s.key and s.id not in ticked_ids))


# ── Content loading (desktop) ─────────────────────────────────────────────────

def skill_ids() -> list[str]:
    """Ids of every skill file shipped in `data/kmle_cpx/osce/`, sorted."""
    try:
        names = os.listdir(kmle_cpx.data_path(DIR))
    except OSError:
        return []
    return sorted(name[:-len(".json")] for name in names if name.endswith(".json"))


def load_skills() -> list[Skill]:
    """The nine 기본진료술기 checklists, by group then title (`MainViewModel.loadKmleOsceSkills`)."""
    loaded = [s for s in (parse(kmle_cpx.read_asset(f"{DIR}/{sid}.json")) for sid in skill_ids()) if s is not None]
    return sorted(loaded, key=lambda s: (s.group, s.title))
