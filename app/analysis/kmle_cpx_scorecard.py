"""The Korean CPX feedback card.

Port of Android's `analysis/KmleCpxScorecard.kt`.

Built from the session's case snapshot and the grader's raw JSON. The grader only
judges each checklist line (done / partial / missed / not applicable), each PPI
behaviour and each diagnosis-and-plan point; every number the learner sees is
computed here from those judgements with the weights in `common.json`. That
keeps the score reproducible — History rebuilds the same card from the same two
stored strings — and stops a model from handing out a score its own item-by-item
verdicts do not support.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from app.analysis import kmle_cpx
from app.analysis import org_json as oj

OVERRIDES_KEY = "_overrides"


@dataclass(frozen=True)
class ScoredItem:
    key: str
    section: str
    text: str
    say: str
    critical: bool
    status: str
    evidence: str
    # True when the learner corrected the grader's verdict for this line (see `with_override`).
    overridden: bool = False


@dataclass(frozen=True)
class PpiScore:
    id: str
    label: str
    description: str
    score: int | None
    comment: str
    # The level's own name ("우수"), or "n점" for a snapshot without level names.
    level: str = ""
    scale: int = 5


@dataclass(frozen=True)
class ContentScore:
    id: str
    label: str
    description: str
    rating: str
    comment: str


@dataclass(frozen=True)
class SectionScore:
    key: str
    label: str
    weight: float
    # 0-100, or None when nothing in the section could be scored.
    percent: int | None
    items: tuple[ScoredItem, ...] = ()


@dataclass(frozen=True)
class SafetyFlag:
    issue: str
    severity: str
    quote: str


@dataclass(frozen=True)
class ModelLine:
    situation: str
    better: str


@dataclass(frozen=True)
class Scorecard:
    presentation_title: str
    door_note: str
    disclaimer: str
    # 0-100 weighted total, or None when the session was not graded.
    overall: int | None
    sections: tuple[SectionScore, ...]
    ppi: tuple[PpiScore, ...]
    content: tuple[ContentScore, ...]
    student_diagnosis: str
    actual_diagnosis: str
    safety_flags: tuple[SafetyFlag, ...]
    summary: str
    strengths: tuple[str, ...]
    improvements: tuple[str, ...]
    model_lines: tuple[ModelLine, ...]
    # Checklist lines marked [핵심] that were missed or only partly done.
    missed_key_items: tuple[ScoredItem, ...]
    # True when no analysis ran (no API key): the checklist is shown for self-review only.
    locked: bool
    # What this session asked for ("병력청취만" …).
    scope_label: str = ""
    # The problem sheet as the learner saw it.
    situation_card: kmle_cpx.SituationCard | None = None
    answer_key: kmle_cpx.AnswerKey | None = None


def credit(status: str) -> float | None:
    """Credit for a checklist status; None means the line does not count toward the section."""
    if status == kmle_cpx.STATUS_DONE:
        return 1.0
    if status == kmle_cpx.STATUS_PARTIAL:
        return 0.5
    if status == kmle_cpx.STATUS_MISSED:
        return 0.0
    return None


def content_credit(rating: str) -> float | None:
    if rating == "good":
        return 1.0
    if rating == "partial":
        return 0.5
    if rating in ("poor", "not_stated"):
        return 0.0
    return None


def ppi_credit(score: int | None, scale: int = 5) -> float | None:
    """A PPI score as 0.0-1.0 credit on its scale, or None when it is off the scale."""
    if score is None or scale <= 1 or not (1 <= score <= scale):
        return None
    return (score - 1) / (scale - 1)


_STATUS_ALIASES = {
    **dict.fromkeys(("done", "yes", "met", "complete", "completed", "pass", "passed", "수행"),
                    kmle_cpx.STATUS_DONE),
    **dict.fromkeys(("partial", "partially", "partly", "부분"), kmle_cpx.STATUS_PARTIAL),
    **dict.fromkeys(("missed", "no", "not_done", "not done", "missing", "fail", "미수행"),
                    kmle_cpx.STATUS_MISSED),
    **dict.fromkeys(("na", "n/a", "not_applicable", "not applicable", "해당없음"), kmle_cpx.STATUS_NA),
}

_RATING_ALIASES = {
    **dict.fromkeys(("good", "correct", "appropriate", "적절"), "good"),
    **dict.fromkeys(("partial", "partially", "부분"), "partial"),
    **dict.fromkeys(("poor", "incorrect", "wrong", "inappropriate", "부적절"), "poor"),
    **dict.fromkeys(("not_stated", "not stated", "none", "missing", "언급 없음"), "not_stated"),
}


def normalize_status(raw: str) -> str:
    return _STATUS_ALIASES.get((raw or "").strip().lower(), kmle_cpx.STATUS_UNSCORED)


def normalize_rating(raw: str) -> str:
    return _RATING_ALIASES.get((raw or "").strip().lower(), "")


def rating_label(rating: str) -> str:
    return {
        "good": "적절",
        "partial": "부분적",
        "poor": "부적절",
        "not_stated": "언급 없음",
    }.get(rating, "채점 안 됨")


def status_label(status: str) -> str:
    return {
        kmle_cpx.STATUS_DONE: "수행",
        kmle_cpx.STATUS_PARTIAL: "부분",
        kmle_cpx.STATUS_MISSED: "누락",
        kmle_cpx.STATUS_NA: "해당 없음",
    }.get(status, "채점 안 됨")


def parse_model_json(raw: str | None) -> dict | None:
    """Extract the JSON object from a model reply that may wrap it in fences or prose."""
    if raw is None or not raw.strip():
        return None
    cleaned = raw.replace("```json", "").replace("```", "").strip()
    direct = oj.parse_object(cleaned)
    if direct is not None:
        return direct
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    return oj.parse_object(cleaned[start:end + 1])


def build(case_json: Mapping[str, Any] | str | None, raw_model_json: str | None) -> Scorecard | None:
    """Build the card from the two stored strings, or None when `case_json` is not a CPX session case."""
    session = kmle_cpx.session_case(case_json)
    if session is None:
        return None
    root = parse_model_json(raw_model_json)
    locked = root is None or oj.opt_boolean(root, "_locked", False)
    return build_for_session(session, None if locked else root)


# Common history lines that legitimately do not apply to every patient even without an
# explicit condition (a family history is not owed for a sprained ankle, nor a social history
# for a toddler's rash), so the grader's "not applicable" is accepted for them.
_CONTEXTUAL_COMMON_KEYS = frozenset({"history.family", "history.social", "education.feasibility"})


def _ppi_score(raw: Any, scale: int) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        value: float | None = float(raw)
    elif isinstance(raw, str):
        value = oj.to_double_or_none(raw)
    else:
        value = None
    if value is None or value != value or value in (float("inf"), float("-inf")):
        return None
    score = oj.round_to_int(value)
    return score if 1 <= score <= scale else None


def build_for_session(session: kmle_cpx.SessionCase, root: Mapping[str, Any] | None) -> Scorecard:
    """Build the card for a parsed session and the grader's parsed reply (None = not graded).

    Kotlin's `build(session: SessionCase, root: JSONObject?)` overload.
    """
    common = session.common
    verdicts: dict[str, tuple[str, str]] = {}
    labels: dict[str, str] = {}
    for o in oj.objects(oj.opt_array(root, "items")):
        key = oj.opt_string(o, "key")
        if not key.strip():
            key = oj.opt_string(o, "id")
        key = key.strip()
        if not key or key in verdicts:
            continue
        verdicts[key] = (normalize_status(oj.opt_string(o, "status")), oj.opt_string(o, "evidence").strip())
        label = oj.opt_string(o, "label").strip()
        if label:
            labels[key] = label
    # The learner's own corrections ("I did ask that; the transcript garbled it") win over the
    # grader's verdict. They live beside the reply so History rebuilds the corrected card.
    overrides: dict[str, str] = {}
    overrides_obj = oj.opt_object(root, OVERRIDES_KEY)
    if overrides_obj is not None:
        for k in overrides_obj:
            status = normalize_status(oj.opt_string(overrides_obj, k))
            if status != kmle_cpx.STATUS_UNSCORED:
                overrides[str(k)] = status
    ppi_verdicts: dict[str, tuple[int | None, str]] = {}
    for o in oj.objects(oj.opt_array(root, "ppi")):
        ppi_id = oj.opt_string(o, "id").strip()
        if not ppi_id or ppi_id in ppi_verdicts:
            continue
        ppi_verdicts[ppi_id] = (_ppi_score(o.get("score"), common.ppi_scale), oj.opt_string(o, "comment").strip())
    content_verdicts: dict[str, tuple[str, str]] = {}
    for o in oj.objects(oj.opt_array(root, "clinical_content")):
        content_id = oj.opt_string(o, "id").strip()
        if not content_id or content_id in content_verdicts:
            continue
        content_verdicts[content_id] = (
            normalize_rating(oj.opt_string(o, "rating")), oj.opt_string(o, "comment").strip(),
        )

    ppi: list[PpiScore] = []
    for item in kmle_cpx.scored_ppi(session):
        score, comment = ppi_verdicts.get(item.id, (None, ""))
        ppi.append(PpiScore(
            item.id, item.text, item.description, score, comment,
            common.ppi_level_label(score), common.ppi_scale,
        ))
    content: list[ContentScore] = []
    for item in kmle_cpx.scored_content(session):
        rating, comment = content_verdicts.get(item.id, ("", ""))
        content.append(ContentScore(item.id, item.text, item.description, rating, comment))

    sections: list[SectionScore] = []
    for section in session.checklist:
        weight = common.weights.get(section.key, 0.0)
        if section.key == kmle_cpx.SECTION_PPI:
            sections.append(SectionScore(
                section.key, section.label, weight,
                percent_of([ppi_credit(p.score, common.ppi_scale) for p in ppi]),
            ))
        elif section.key == kmle_cpx.SECTION_CONTENT:
            sections.append(SectionScore(
                section.key, section.label, weight,
                percent_of([content_credit(c.rating) for c in content]),
            ))
        else:
            items: list[ScoredItem] = []
            for ci in section.items:
                status, evidence = verdicts.get(ci.key, (kmle_cpx.STATUS_UNSCORED, ""))
                # "Not applicable" is only honoured for a line that can genuinely not apply;
                # anything else the grader waves away is still something the student owed.
                if (status == kmle_cpx.STATUS_NA and not ci.item.conditional
                        and not ci.item.applies and ci.key not in _CONTEXTUAL_COMMON_KEYS):
                    resolved = kmle_cpx.STATUS_MISSED
                else:
                    resolved = status
                # A case's own must-ask line is authored in English; show the grader's Korean
                # label when it gave one.
                text = labels.get(ci.key, ci.item.text) if ci.item.from_case else ci.item.text
                corrected = overrides.get(ci.key)
                items.append(ScoredItem(
                    ci.key, section.key, text, ci.item.say, ci.item.key,
                    corrected if corrected is not None else resolved, evidence,
                    overridden=corrected is not None and corrected != resolved,
                ))
            sections.append(SectionScore(
                section.key, section.label, weight,
                percent_of([credit(it.status) for it in items]), tuple(items),
            ))

    overall = None if root is None else weighted_overall(sections)
    missed_key = tuple(
        it for section in sections for it in section.items
        if it.critical and it.status in (kmle_cpx.STATUS_MISSED, kmle_cpx.STATUS_PARTIAL)
    )
    actual = oj.opt_string(root, "actual_diagnosis").strip() if root is not None else ""
    if not actual:
        actual = oj.opt_string(oj.opt_object(session.case, "teaching"), "diagnosis").strip()

    return Scorecard(
        presentation_title=session.presentation.title,
        door_note=session.door_note,
        disclaimer=common.disclaimer,
        overall=overall,
        sections=tuple(sections),
        ppi=tuple(ppi),
        content=tuple(content),
        student_diagnosis=oj.opt_string(root, "student_diagnosis").strip() if root is not None else "",
        actual_diagnosis=actual,
        safety_flags=_parse_safety_flags(oj.opt_array(root, "safety_flags")),
        summary=oj.opt_string(root, "summary").strip() if root is not None else "",
        strengths=tuple(oj.strings(oj.opt_array(root, "strengths"))),
        improvements=tuple(oj.strings(oj.opt_array(root, "improvements"))),
        model_lines=_parse_model_lines(oj.opt_array(root, "model_lines")),
        missed_key_items=missed_key,
        locked=root is None,
        scope_label=kmle_cpx.scope_label(session.scope),
        situation_card=session.situation_card,
        answer_key=kmle_cpx.answer_key(session),
    )


def percent_of(credits: Sequence[float | None]) -> int | None:
    """Mean credit as 0-100 (half rounds up), or None when nothing counted."""
    counted = [c for c in credits if c is not None]
    if not counted:
        return None
    return min(max(oj.round_to_int(sum(counted) / len(counted) * 100), 0), 100)


def weighted_overall(sections: Sequence[SectionScore]) -> int | None:
    """Weighted mean of the section percents; sections with nothing scorable drop out of the weights."""
    scored = [s for s in sections if s.percent is not None and s.weight > 0]
    total_weight = sum(s.weight for s in scored)
    if not scored or total_weight <= 0:
        return None
    return min(max(oj.round_to_int(sum(s.weight * s.percent for s in scored) / total_weight), 0), 100)


def _parse_safety_flags(arr: Any) -> tuple[SafetyFlag, ...]:
    found: list[SafetyFlag] = []
    for o in oj.objects(arr):
        issue = oj.opt_string(o, "issue").strip()
        if issue:
            found.append(SafetyFlag(
                issue, oj.opt_string(o, "severity").strip().lower() or "major", oj.opt_string(o, "quote").strip(),
            ))
    return tuple(found)


def _parse_model_lines(arr: Any) -> tuple[ModelLine, ...]:
    found: list[ModelLine] = []
    for o in oj.objects(arr):
        better = oj.opt_string(o, "better").strip()
        if better:
            found.append(ModelLine(oj.opt_string(o, "situation").strip(), better))
    return tuple(found)


def with_override(
    raw_eval_json: str | None, key: str, status: str, grader_status: str | None = None,
) -> str | None:
    """The stored grader reply with the learner's correction for one checklist line.

    Passing the grader's own verdict back removes the correction. None when the
    reply is unreadable or the card is locked (ungraded).
    """
    root = parse_model_json(raw_eval_json)
    if root is None or oj.opt_boolean(root, "_locked", False):
        return None
    overrides = oj.opt_object(root, OVERRIDES_KEY)
    if overrides is None:
        overrides = {}
        root[OVERRIDES_KEY] = overrides
    if status == grader_status:
        overrides.pop(key, None)
    else:
        overrides[key] = status
    return oj.to_json(root)


def locked_placeholder() -> str:
    """Stored in `raw_eval_json` when no analysis key was available, so History shows a locked card."""
    return oj.to_json({"_locked": True})
