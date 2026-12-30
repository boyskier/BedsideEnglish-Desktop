"""The nursing-specific half of a nursing session's feedback.

Port of Android's ``analysis/NursingScorecard.kt``. The card is built from three
sources:

1. The LLM's ``nursing_assessment`` object (requested by
   :func:`app.analysis.nursing_track.assessment_contract`): per-criterion bands
   or scores, one status per brief ``must_include`` task, safety flags, and a
   stronger rewrite of the learner's weakest line.
2. The case JSON: family, counterpart, framework, and the brief's task list —
   the authority on *what* was asked, so a model that drops or rewords a task
   cannot make it vanish.
3. The transcript, through :mod:`app.analysis.nursing_signals`: deterministic
   checks that need no model at all.

Everything numeric that the learner reads as a verdict — the OET scaled-score
estimate, the grade, the task-completion fraction, the readiness level — is
computed here, in code, from those inputs. The model supplies judgements per
criterion; it never supplies the grade. That keeps the verdict stable across
providers and re-renders, and testable.

Stored nowhere new: the result is rebuilt from the stored analysis response, the
stored case snapshot and the transcript, so History shows the identical card and
no database migration is needed. On the desktop the analysis response lives in
the ``raw_claude_response`` column (Android calls the same blob ``rawEvalJson``;
the desktop's ``raw_eval_json`` is the eval *template*) — :func:`card_for_session`
and :func:`attempts_from_sessions` hide that difference.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from app.analysis import nursing_signals, nursing_track
from app.analysis.nursing_track import _to_double_or_none, _to_string


@dataclass(frozen=True)
class Criterion:
    """One criterion as rendered: a band (OET) or a 0–100 score (rubric)."""

    key: str
    label: str
    score: float | None
    max: int
    evidence: str
    group: str = ""

    @property
    def fraction(self) -> float | None:
        if self.score is None:
            return None
        return min(max(self.score / self.max, 0.0), 1.0)


@dataclass(frozen=True)
class TaskItem:
    item: str
    #: "done" | "partial" | "missed" | "unknown"
    status: str
    evidence: str


@dataclass(frozen=True)
class SafetyFlag:
    issue: str
    #: "critical" | "major" | "minor"
    severity: str
    quote: str


@dataclass(frozen=True)
class LineUpgrade:
    original: str
    better: str
    why: str


@dataclass(frozen=True)
class OetEstimate:
    raw: int
    raw_max: int
    scaled: int
    grade: str
    weakest: tuple[str, ...]

    @property
    def meets_grade_b(self) -> bool:
        return self.scaled >= GRADE_B_SCALED


@dataclass(frozen=True)
class Verdict:
    #: "ready" | "close" | "not_yet" | "too_short" | "unscored"
    level: str
    headline: str


@dataclass(frozen=True)
class Scorecard:
    framework: str
    task_family: str
    counterpart: str
    criteria: tuple[Criterion, ...]
    oet: OetEstimate | None
    task_items: tuple[TaskItem, ...]
    task_completion: float | None
    safety_flags: tuple[SafetyFlag, ...]
    upgrades: tuple[LineUpgrade, ...]
    signals: nursing_signals.Result
    verdict: Verdict
    learner_words: int


# ── OET ─────────────────────────────────────────────────────────────────────

#: The four OET linguistic criteria ``(key, label)``, each banded 0–6.
OET_LINGUISTIC = nursing_track.OET_LINGUISTIC

#: The five OET clinical-communication criteria ``(key, label)``, each banded 0–3.
OET_CLINICAL = nursing_track.OET_CLINICAL

OET_LINGUISTIC_MAX = 6
OET_CLINICAL_MAX = 3
OET_RAW_MAX = 4 * OET_LINGUISTIC_MAX + 5 * OET_CLINICAL_MAX  # 39
GRADE_B_SCALED = 350

#: Raw total treated as the Grade B threshold (350). OET does not publish its
#: raw-to-scaled conversion, so this anchor is a deliberately conservative
#: practice estimate: 28/39 means a performance like 5-4-5-4 on the linguistic
#: criteria with a solid 2 on every clinical one. Setting it slightly high is
#: intentional — an app that tells a nurse "B" when an examiner would say "C+"
#: costs them an exam fee and months.
OET_B_ANCHOR_RAW = 28

#: Minimum learner words for a verdict to mean anything; below it the card says "too short".
MIN_WORDS_FOR_VERDICT = 60

#: How the five stored scores are labelled on a nursing session's feedback, in
#: place of the physician labels: ``(section heading, ((label, overall_scores key), …))``.
#: The nursing scoring note re-scopes the clinical keys, so the physician labels
#: would describe something that was not scored. Use these when the card's
#: ``framework`` is present.
SCORE_GROUPS = (
    ("How you communicated in English", (
        ("Grammar & Expression", "grammar"),
        ("Fluency", "fluency"),
        ("Rapport & Professionalism", "professionalism"),
    )),
    ("How you did the nursing task", (
        ("Accuracy of what you conveyed", "medical_accuracy"),
        ("Nursing judgement & structure", "clinical_reasoning"),
    )),
)


def _round_half_up(value: float) -> int:
    """Kotlin ``Double.roundToInt()``: ties go toward positive infinity (Python's ``round`` is banker's)."""
    return int(math.floor(value + 0.5))


def _clamp(value, low, high):
    return min(max(value, low), high)


def oet_scaled_estimate(raw: int) -> int:
    """Practice estimate of the OET scaled score (0–500, in steps of 10) from a raw criterion total.

    Piecewise-linear through (0, 0), (:data:`OET_B_ANCHOR_RAW`, 350) and (:data:`OET_RAW_MAX`, 500).
    """
    r = _clamp(int(raw), 0, OET_RAW_MAX)
    if r <= OET_B_ANCHOR_RAW:
        scaled = r * float(GRADE_B_SCALED) / OET_B_ANCHOR_RAW
    else:
        scaled = GRADE_B_SCALED + (r - OET_B_ANCHOR_RAW) * (500.0 - GRADE_B_SCALED) / (OET_RAW_MAX - OET_B_ANCHOR_RAW)
    return _clamp(_round_half_up(scaled / 10.0) * 10, 0, 500)


def oet_grade(scaled: int) -> str:
    """OET's published grade bands for a scaled score."""
    if scaled >= 450:
        return "A"
    if scaled >= 350:
        return "B"
    if scaled >= 300:
        return "C+"
    if scaled >= 200:
        return "C"
    if scaled >= 100:
        return "D"
    return "E"


# ── Building ────────────────────────────────────────────────────────────────

def build(
    case: Mapping[str, Any] | str | None,
    analysis: Mapping[str, Any] | None,
    transcript: Sequence[tuple[str, str]],
) -> Scorecard | None:
    """Build the scorecard for a finished session, or None when the case is not a nursing case.

    ``case`` is the session's case snapshot (dict or JSON text); ``analysis`` the
    parsed analysis response; ``transcript`` a list of ``(role, text)`` pairs.

    ``analysis`` may be None or lack ``nursing_assessment`` (an older session, a
    provider that ignored the request, a locked evaluation): the card then
    degrades to the deterministic checks and the brief's task list with unknown
    status, rather than disappearing.
    """
    if isinstance(case, str):
        try:
            parsed = json.loads(case if case.strip() else "{}")
        except (TypeError, ValueError):
            return None
        if not isinstance(parsed, dict):
            return None
        case = parsed
    if not isinstance(case, Mapping):
        return None
    if _to_string(case.get("session_mode")).strip().lower() != nursing_track.SESSION_MODE:
        return None

    family = _to_string(case.get("nursing_task")).strip()
    counterpart = nursing_track.counterpart_of(case)
    framework = nursing_track.framework_of(case)
    assessment = _obj(analysis, "nursing_assessment")

    if framework == nursing_track.FRAMEWORK_OET:
        criteria = _oet_criteria(assessment)
        oet = oet_estimate(criteria)
    else:
        criteria = _rubric_criteria(assessment)
        oet = None

    items = task_items(nursing_track.must_include(case), _arr(assessment, "task_items"))
    judged = [item for item in items if item.status in ("done", "partial", "missed")]
    task_completion = None if not judged else sum(
        1.0 if item.status == "done" else 0.5 if item.status == "partial" else 0.0
        for item in judged
    ) / len(judged)

    flags = _safety_flags(_arr(assessment, "safety_flags"))
    upgrades = _upgrades(_arr(assessment, "line_upgrades"))
    signals = nursing_signals.analyze(
        transcript, family, counterpart, _to_string(case.get("urgency"))
    )

    return Scorecard(
        framework=framework,
        task_family=family,
        counterpart=counterpart,
        criteria=tuple(criteria),
        oet=oet,
        task_items=tuple(items),
        task_completion=task_completion,
        safety_flags=tuple(flags),
        upgrades=tuple(upgrades),
        signals=signals,
        verdict=verdict(framework, criteria, oet, task_completion, flags, signals.learner_words),
        learner_words=signals.learner_words,
    )


def verdict(
    framework: str,
    criteria: Sequence[Criterion],
    oet: OetEstimate | None,
    task_completion: float | None,
    safety_flags: Sequence[SafetyFlag],
    learner_words: int,
) -> Verdict:
    """The readiness level and its one-line headline. Computed, never model-supplied."""
    critical = any(flag.severity == "critical" for flag in safety_flags)
    if learner_words < MIN_WORDS_FOR_VERDICT:
        return Verdict("too_short", "Too short to judge — try the full scenario to get a verdict.")
    if critical:
        return Verdict("not_yet", "Fix the safety issue first — it would fail this task on its own.")
    if framework == nursing_track.FRAMEWORK_OET:
        if oet is None:
            return Verdict("unscored", "Not enough criterion evidence for an OET estimate.")
        tasks_ok = task_completion is None or task_completion >= 0.75
        if oet.meets_grade_b and tasks_ok:
            return Verdict("ready", "In the Grade B range on this role-play (practice estimate).")
        if oet.meets_grade_b:
            return Verdict("close", "Grade B-level language, but you missed part of the card's tasks.")
        if oet.scaled >= 300:
            return Verdict("close", "Close to Grade B — work on your weakest criteria below.")
        return Verdict("not_yet", "Below Grade B for now — focus on the weakest criteria below.")
    scored = [c.fraction for c in criteria if c.fraction is not None]
    if not scored:
        return Verdict("unscored", "The rubric scores for this session are unavailable.")
    criteria_average = sum(scored) / len(scored)
    composite = (
        criteria_average if task_completion is None
        else criteria_average * 0.7 + task_completion * 0.3
    )
    major = any(flag.severity == "major" for flag in safety_flags)
    if composite >= 0.80 and not major and (1.0 if task_completion is None else task_completion) >= 0.8:
        return Verdict("ready", "Ready for the real thing — this would hold up on a real shift.")
    if composite >= 0.65:
        return Verdict("close", "Nearly there — tighten the items marked below.")
    return Verdict("not_yet", "Not yet — repeat this scenario after reviewing the checks below.")


def _oet_criteria(assessment: Mapping[str, Any] | None) -> list[Criterion]:
    bands = _obj(assessment, "criteria")

    def criterion(key: str, label: str, maximum: int, group: str) -> Criterion:
        entry = bands.get(key) if bands is not None else None
        if isinstance(entry, Mapping):
            band = _to_band_or_none(entry.get("band"), maximum)
            evidence = _to_string(entry.get("evidence")).strip()
        elif _is_number(entry) or isinstance(entry, str):
            band, evidence = _to_band_or_none(entry, maximum), ""
        else:
            band, evidence = None, ""
        return Criterion(key, label, None if band is None else float(band), maximum, evidence, group)

    return (
        [criterion(key, label, OET_LINGUISTIC_MAX, "linguistic") for key, label in OET_LINGUISTIC]
        + [criterion(key, label, OET_CLINICAL_MAX, "clinical") for key, label in OET_CLINICAL]
    )


def oet_estimate(criteria: Sequence[Criterion]) -> OetEstimate | None:
    """None when any of the nine bands is missing: a partial sum would silently read as a low grade."""
    if len(criteria) != len(OET_LINGUISTIC) + len(OET_CLINICAL) or any(c.score is None for c in criteria):
        return None
    raw = sum(_round_half_up(c.score) for c in criteria)
    scaled = oet_scaled_estimate(raw)
    fractions = [1.0 if c.fraction is None else c.fraction for c in criteria]
    lowest = min(fractions)
    weakest = tuple(c.label for c, fraction in zip(criteria, fractions) if fraction <= lowest + 1e-9)
    return OetEstimate(raw, OET_RAW_MAX, scaled, oet_grade(scaled), weakest)


def _rubric_criteria(assessment: Mapping[str, Any] | None) -> list[Criterion]:
    """Rubric criteria: one per metric key the model scored under ``nursing_assessment.criteria`` (0–100).

    The five stored clinical-schema scores are *not* reused here — they are
    already shown as the score bars, and repeating them would make two different
    numbers look like one.
    """
    scores = _obj(assessment, "criteria")
    if scores is None:
        return []
    labels = _obj(assessment, "criteria_labels")
    found: list[Criterion] = []
    for key in sorted(str(k) for k in scores):
        entry = scores.get(key)
        if isinstance(entry, Mapping):
            value = _to_score_or_none(entry.get("score"))
            evidence = _to_string(entry.get("evidence")).strip()
            label = _to_string(entry.get("label")).strip()
        else:
            value, evidence, label = _to_score_or_none(entry), "", ""
        if value is None:
            continue
        display = label or (_to_string(labels.get(key)) if labels is not None else "") or _humanize(key)
        found.append(Criterion(key, display, value, 100, evidence))
    return found


def task_items(must_include: Sequence[str], returned: Sequence[Any] | None) -> list[TaskItem]:
    """Align the model's task statuses with the brief's own ``must_include`` list.

    The brief is the authority on what the tasks are: matching is by index first
    (the contract asks for the same order), then by text overlap, and a task the
    model skipped is reported as "unknown" rather than silently dropped or
    counted as missed.
    """
    parsed = [
        (_to_string(entry.get("item")).strip(),
         normalize_status(_to_string(entry.get("status"))),
         _to_string(entry.get("evidence")).strip())
        for entry in (returned or [])
        if isinstance(entry, Mapping)
    ]
    if not must_include:
        return [TaskItem(item, status, evidence) for item, status, evidence in parsed if item]
    used: set[int] = set()
    aligned: list[TaskItem] = []
    for index, task in enumerate(must_include):
        match = None
        if index < len(parsed) and index not in used and _overlap(task, parsed[index][0]) >= 0.3:
            match = parsed[index]
            used.add(index)
        else:
            best_index, best_score = -1, -1.0
            for candidate, entry in enumerate(parsed):
                if candidate in used:
                    continue
                score = _overlap(task, entry[0])
                if score > best_score:  # strict: maxByOrNull keeps the first of equal maxima
                    best_index, best_score = candidate, score
            if best_index >= 0 and best_score >= 0.3:
                match = parsed[best_index]
                used.add(best_index)
        aligned.append(TaskItem(task, match[1] if match else "unknown", match[2] if match else ""))
    return aligned


def normalize_status(raw: str) -> str:
    """Fold the model's status wording onto done / partial / missed / unknown."""
    value = str(raw or "").strip().lower()
    if value in ("done", "passed", "complete", "completed", "met", "yes", "true"):
        return "done"
    if value in ("partial", "partially", "partly", "partially_done", "partially met"):
        return "partial"
    if value in ("missed", "failed", "not done", "no", "false", "missing", "not_done"):
        return "missed"
    return "unknown"


_SEVERITY_ORDER = ("critical", "major", "minor")


def _safety_flags(array: Sequence[Any] | None) -> list[SafetyFlag]:
    flags: list[SafetyFlag] = []
    for entry in array or []:
        if not isinstance(entry, Mapping):
            continue
        issue = _to_string(entry.get("issue")).strip()
        if not issue:
            continue
        raw_severity = _to_string(entry.get("severity")).strip().lower()
        if raw_severity in ("critical", "high", "severe"):
            severity = "critical"
        elif raw_severity in ("major", "moderate", "medium"):
            severity = "major"
        else:
            severity = "minor"
        flags.append(SafetyFlag(issue, severity, _to_string(entry.get("quote")).strip()))
    flags.sort(key=lambda flag: _SEVERITY_ORDER.index(flag.severity))  # stable, like sortedBy
    return flags[:5]


def _upgrades(array: Sequence[Any] | None) -> list[LineUpgrade]:
    upgrades: list[LineUpgrade] = []
    for entry in array or []:
        if not isinstance(entry, Mapping):
            continue
        better = _to_string(entry.get("better")).strip()
        if not better:
            continue
        upgrades.append(LineUpgrade(
            _to_string(entry.get("original")).strip(), better, _to_string(entry.get("why")).strip()
        ))
    return upgrades[:3]


# ── Serialisation (the feedback layer carries the card as plain JSON data) ───

def to_json(card: Scorecard) -> dict[str, Any]:
    """The card as a JSON-ready dict — the shape a feedback panel renders.

    Keys: ``framework``, ``task_family``, ``counterpart``, ``learner_words``,
    ``criteria`` [{key, label, score, max, evidence, group}], ``oet`` {raw,
    raw_max, scaled, grade, meets_b, weakest} (OET with all nine bands only),
    ``task_items`` [{item, status, evidence}], ``task_completion`` (0..1 or
    None), ``safety_flags`` [{issue, severity, quote}], ``line_upgrades``
    [{original, better, why}], ``checks`` [{id, label, passed, detail, tip}],
    ``jargon`` [{term, plain, count}], ``talk_share`` (present only when someone
    spoke), ``verdict`` {level, headline}.
    """
    result: dict[str, Any] = {
        "framework": card.framework,
        "task_family": card.task_family,
        "counterpart": card.counterpart,
        "learner_words": card.learner_words,
        "criteria": [
            {"key": c.key, "label": c.label, "score": c.score, "max": c.max,
             "evidence": c.evidence, "group": c.group}
            for c in card.criteria
        ],
    }
    if card.oet is not None:
        result["oet"] = {
            "raw": card.oet.raw, "raw_max": card.oet.raw_max, "scaled": card.oet.scaled,
            "grade": card.oet.grade, "meets_b": card.oet.meets_grade_b,
            "weakest": list(card.oet.weakest),
        }
    result["task_items"] = [
        {"item": item.item, "status": item.status, "evidence": item.evidence}
        for item in card.task_items
    ]
    result["task_completion"] = card.task_completion
    result["safety_flags"] = [
        {"issue": flag.issue, "severity": flag.severity, "quote": flag.quote}
        for flag in card.safety_flags
    ]
    result["line_upgrades"] = [
        {"original": up.original, "better": up.better, "why": up.why} for up in card.upgrades
    ]
    result["checks"] = [
        {"id": check.id, "label": check.label, "passed": check.passed,
         "detail": check.detail, "tip": check.tip}
        for check in card.signals.checks
    ]
    result["jargon"] = [
        {"term": hit.term, "plain": hit.plain, "count": hit.count} for hit in card.signals.jargon
    ]
    if card.signals.talk_share is not None:
        result["talk_share"] = card.signals.talk_share
    result["verdict"] = {"level": card.verdict.level, "headline": card.verdict.headline}
    return result


def build_json(
    case_json: Mapping[str, Any] | str | None,
    raw_analysis: Mapping[str, Any] | str | None,
    transcript: Sequence[tuple[str, str]],
) -> str:
    """Convenience for the two call sites (live finish and History): ``"{}"`` when not a nursing case.

    ``raw_analysis`` may be the provider's raw text (markdown fences are
    stripped) or an already-parsed dict.
    """
    try:
        card = build(case_json, _parse_analysis(raw_analysis), transcript)
        return json.dumps(to_json(card), ensure_ascii=False) if card is not None else "{}"
    except Exception:  # noqa: BLE001 - a broken card must never break the feedback screen
        return "{}"


def _parse_analysis(raw_analysis: Mapping[str, Any] | str | None) -> Mapping[str, Any] | None:
    if isinstance(raw_analysis, Mapping):
        return raw_analysis
    clean = str(raw_analysis or "").replace("```json", "").replace("```", "").strip()
    try:
        parsed = json.loads(clean if clean else "{}")
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


# ── Desktop session-row adapters ────────────────────────────────────────────

def _row_get(session: Any, key: str) -> Any:
    if isinstance(session, Mapping):
        return session.get(key)
    try:
        return session[key]
    except (TypeError, KeyError, IndexError):
        return getattr(session, key, None)


def stored_analysis(session: Any) -> Mapping[str, Any] | None:
    """The stored analysis response of a session row.

    ``raw_claude_response`` is where the desktop keeps it; ``raw_eval_json`` is
    consulted second so a row carried over from Android (where that column holds
    the response) still rebuilds its card.
    """
    for column in ("raw_claude_response", "raw_eval_json"):
        parsed = _parse_analysis(_row_get(session, column))
        if parsed and "nursing_assessment" in parsed:
            return parsed
    return _parse_analysis(_row_get(session, "raw_claude_response"))


def card_for_session(session: Any, analysis: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The nursing card for one stored session row, as :func:`to_json` data; ``{}`` if none applies.

    ``session`` is a ``sessions`` row (dict / sqlite3.Row) with ``raw_case_json``
    and ``raw_transcript``. Pass ``analysis`` (the parsed analysis dict) right
    after a live finish; omit it in History and the stored response is read.
    Returns ``{}`` for a non-nursing session, an everyday-domain session, or a
    locked evaluation (``analysis["_locked"]``) — the three cases in which
    Android does not draw the card.
    """
    try:
        if str(_row_get(session, "analysis_domain") or "").lower() == "everyday":
            return {}
        if analysis is None:
            analysis = stored_analysis(session)
        if isinstance(analysis, Mapping) and analysis.get("_locked") is True:
            return {}
        card = build(
            _row_get(session, "raw_case_json"),
            analysis,
            transcript_pairs(_row_get(session, "raw_transcript")),
        )
        return to_json(card) if card is not None else {}
    except Exception:  # noqa: BLE001 - never let the card take the feedback window down
        return {}


def attempts_from_sessions(sessions: Iterable[Any] | None) -> list[Attempt]:
    """Reduce stored session rows to the nursing attempts progress is computed from.

    Keeps rows whose ``mode`` is ``"nursing"`` and that have a ``case_id``; each
    attempt's card is rebuilt exactly as History rebuilds it. Feed the result to
    :func:`progress_by_case` and :func:`recent_oet_estimate`. Not free — run it
    only while the nursing picker is open (Android does it off the main thread).
    """
    attempts: list[Attempt] = []
    for session in sessions or []:
        if session is None:
            continue
        if str(_row_get(session, "mode") or "") != nursing_track.SESSION_MODE:
            continue
        case_id = str(_row_get(session, "case_id") or "")
        if not case_id.strip():
            continue
        attempts.append(Attempt(
            case_id=case_id,
            created_at=str(_row_get(session, "created_at") or ""),
            scorecard_json=build_json(
                _row_get(session, "raw_case_json"),
                stored_analysis(session),
                transcript_pairs(_row_get(session, "raw_transcript")),
            ),
        ))
    return attempts


# ── Progress across sessions (drives the picker's per-card and track summary lines) ──

@dataclass(frozen=True)
class Attempt:
    """One finished nursing session, reduced to what progress needs."""

    case_id: str
    created_at: str
    scorecard_json: str


@dataclass(frozen=True)
class CaseProgress:
    attempts: int
    last_level: str
    last_oet_grade: str | None
    last_oet_scaled: int | None
    best_oet_scaled: int | None


def _card_of(attempt: Attempt) -> Mapping[str, Any] | None:
    try:
        parsed = json.loads(attempt.scorecard_json)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _oet_scaled(card: Mapping[str, Any] | None) -> int | None:
    oet = _obj(card, "oet")
    if oet is None:
        return None
    value = _opt_int(oet, "scaled", -1)
    return value if value >= 0 else None


def progress_by_case(attempts: Sequence[Attempt]) -> dict[str, CaseProgress]:
    """Per-case progress, keyed by case id. Order of ``attempts`` does not matter; ``created_at`` decides "last"."""
    grouped: dict[str, list[Attempt]] = {}
    for attempt in attempts:
        if attempt.case_id.strip():
            grouped.setdefault(attempt.case_id, []).append(attempt)
    progress: dict[str, CaseProgress] = {}
    for case_id, group in grouped.items():
        ordered = sorted(group, key=lambda attempt: attempt.created_at)
        card_list = [_card_of(attempt) or {} for attempt in ordered]
        last = card_list[-1]
        oet_scores = [score for score in (_oet_scaled(card) for card in card_list) if score is not None]
        last_oet = _obj(last, "oet")
        last_verdict = _obj(last, "verdict")
        last_grade = _to_string(last_oet.get("grade")) if last_oet is not None else ""
        progress[case_id] = CaseProgress(
            attempts=len(group),
            last_level=_to_string(last_verdict.get("level")) if last_verdict is not None else "",
            last_oet_grade=last_grade if last_grade.strip() else None,
            last_oet_scaled=_oet_scaled(last),
            best_oet_scaled=max(oet_scores) if oet_scores else None,
        )
    return progress


def recent_oet_estimate(attempts: Sequence[Attempt], window: int = 3, minimum: int = 2) -> int | None:
    """Mean OET estimate over the learner's most recent OET role-plays (any case).

    None with fewer than ``minimum`` scored attempts — one role-play is too noisy
    to call a level.
    """
    recent: list[int] = []
    for attempt in sorted(attempts, key=lambda attempt: attempt.created_at, reverse=True):
        score = _oet_scaled(_card_of(attempt))
        if score is not None:
            recent.append(score)
    recent = recent[:window]
    if len(recent) < minimum:
        return None
    return _clamp(_round_half_up(sum(recent) / len(recent) / 10.0) * 10, 0, 500)


def progress_label(progress: CaseProgress) -> str:
    """Short English line for a card, e.g. ``"Done ×2 · last: OET B ≈380"``.

    The picker prefixes it with ``"✓ "`` and puts it on its own line above the
    card description.
    """
    if progress.last_oet_grade is not None and progress.last_oet_scaled is not None:
        last = f"OET {progress.last_oet_grade} ≈{progress.last_oet_scaled}"
    else:
        last = {
            "ready": "ready",
            "close": "nearly there",
            "not_yet": "not yet",
            "too_short": "too short",
        }.get(progress.last_level, "")
    return f"Done ×{progress.attempts}" + (f" · last: {last}" if last else "")


def transcript_pairs(raw_transcript: Any) -> list[tuple[str, str]]:
    """``(role, text)`` pairs from a stored transcript (JSON text or an already-parsed list)."""
    turns = raw_transcript
    if not isinstance(turns, list):
        text = "" if raw_transcript is None else str(raw_transcript)
        try:
            turns = json.loads(text if text.strip() else "[]")
        except (TypeError, ValueError):
            return []
    if not isinstance(turns, list):
        return []
    return [
        (_to_string(turn.get("role")), _to_string(turn.get("text")))
        for turn in turns
        if isinstance(turn, Mapping)
    ]


# ── helpers ─────────────────────────────────────────────────────────────────

def _obj(source: Mapping[str, Any] | None, key: str) -> Mapping[str, Any] | None:
    """``optJSONObject``: the nested object, or None when absent or not an object."""
    if not isinstance(source, Mapping):
        return None
    value = source.get(key)
    return value if isinstance(value, Mapping) else None


def _arr(source: Mapping[str, Any] | None, key: str) -> list[Any] | None:
    """``optJSONArray``: the nested array, or None when absent or not an array."""
    if not isinstance(source, Mapping):
        return None
    value = source.get(key)
    return value if isinstance(value, list) else None


def _is_number(value: Any) -> bool:
    # JSON booleans are not numbers in org.json; in Python `bool` subclasses `int`.
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _opt_int(source: Mapping[str, Any], key: str, fallback: int) -> int:
    """``JSONObject.optInt``: a number truncates, a numeric string parses, anything else is the fallback."""
    value = source.get(key)
    if _is_number(value):
        number = float(value)
    elif isinstance(value, str):
        parsed = _to_double_or_none(value.strip())
        if parsed is None:
            return fallback
        number = parsed
    else:
        return fallback
    if not math.isfinite(number):
        return fallback
    return int(number)


def _to_band_or_none(value: Any, maximum: int) -> int | None:
    if _is_number(value):
        number = float(value)
    elif isinstance(value, str):
        number = _to_double_or_none(value.strip().split("/", 1)[0].strip())
        if number is None:
            return None
    else:
        return None
    if not math.isfinite(number):
        return None
    return _clamp(_round_half_up(number), 0, maximum)


def _to_score_or_none(value: Any) -> float | None:
    if _is_number(value):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith("%"):
            text = text[:-1]
        number = _to_double_or_none(text.split("/", 1)[0].strip())
        if number is None:
            return None
    else:
        return None
    if not math.isfinite(number):
        return None
    # Same convention as the main score parser: a 0–10 value is a tenth-scale score.
    return _clamp(number * 10.0 if number <= 10.0 else number, 0.0, 100.0)


def _humanize(key: str) -> str:
    text = key.replace("_", " ").strip()
    return text[:1].upper() + text[1:]


_TOKEN = re.compile("[a-z0-9]+")
_STOP = frozenset({
    "the", "a", "an", "and", "or", "to", "of", "for", "you", "your", "that", "they", "what",
    "with", "is", "are", "in", "on", "it", "so", "do", "not", "be",
})


def _tokens(text: str) -> set[str]:
    return {token for token in _TOKEN.findall(text.lower()) if len(token) > 2 and token not in _STOP}


def _overlap(task: str, returned: str) -> float:
    """Share of the brief task's content words that also appear in the model's restatement."""
    wanted = _tokens(task)
    if not wanted:
        return 0.0
    return len(wanted & _tokens(returned)) / len(wanted)
