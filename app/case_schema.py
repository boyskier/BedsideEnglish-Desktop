"""Canonical registry of every field a case JSON may carry.

Case content is authored in the Android repo and mirrored into `data/` by
`tools/sync_content.py` (see `docs/parity/PARITY_LEDGER.md`, CON-01/CON-02).
This module is the desktop side's contract with that content: every key the
upstream authors may write is listed here together with the desktop feature
that consumes it.

The registry exists so an unrecognised field becomes a *test failure* rather
than a silently dropped feature. `tools/parity_check_content.py --only schema`
walks every mirrored case and fails on any key that is not registered here.

A field whose `consumer` is `PENDING` is one the loader carries through intact
but that no desktop feature reads yet; the ledger item named in `note` is where
that work is tracked. Registering such a field is deliberately *not* the same as
implementing it -- it only guarantees the data survives the trip.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Marker for fields that are mirrored and validated but not yet consumed by any
# desktop feature. Never means "ignore" -- every PENDING field names the ledger
# item that will consume it.
PENDING = "PENDING"


@dataclass(frozen=True)
class CaseField:
    """One authored key in a case JSON."""

    name: str
    types: tuple[type, ...]
    consumer: str
    note: str = ""

    @property
    def pending(self) -> bool:
        return self.consumer == PENDING


_NUM = (int, float)
_TEXT = (str,)
_LIST = (list,)
_DICT = (dict,)
_BOOL = (bool,)


# ── Identity and routing ──────────────────────────────────────────────
_IDENTITY = (
    CaseField("id", _TEXT, "encounter_tab, session_base, queries"),
    CaseField("system", _TEXT, "config.CASE_SYSTEMS, encounter_tab"),
    CaseField("eval_template", _TEXT, "encounter_tab._load_eval"),
    CaseField("difficulty", _TEXT, "encounter_tab difficulty filter"),
    CaseField("scenario_type", _TEXT, "exam_mode, score_domains"),
    CaseField("category", _TEXT, "lounge_tab, survival_composer"),
    CaseField("session_mode", _TEXT, "score_domains.is_everyday_case",
              note="Desktop also injects this at runtime (session_base.py:1071), "
                   "which overwrites an authored value. Reconciled in LOG-28."),
    CaseField("encounter_type", _TEXT, "prompt_builder follow-up rubric branch"),
    CaseField("care_setting", _TEXT, "prompt_builder patient persona and emergency rubric"),
    CaseField("no_score", _BOOL, "score_domains"),
)

# ── Patient identity and presentation ─────────────────────────────────
_PATIENT = (
    CaseField("patient_name", _TEXT, "encounter_tab, prompt_builder"),
    CaseField("age", _NUM, "prompt_builder.build_patient_prompt"),
    CaseField("gender", _TEXT, "prompt_builder.build_patient_prompt"),
    CaseField("chief_complaint", _TEXT, "encounter_tab, prompt_builder"),
    CaseField("hpi_details", _TEXT, "prompt_builder.build_patient_prompt"),
    CaseField("pmh", _TEXT, "prompt_builder.build_patient_prompt"),
    CaseField("medications", _TEXT, "prompt_builder.build_patient_prompt"),
    CaseField("social_hx", _TEXT, "prompt_builder.build_patient_prompt"),
    CaseField("ideas", _TEXT, "prompt_builder (ICE)"),
    CaseField("concerns", _TEXT, "prompt_builder (ICE)"),
    CaseField("expectations", _TEXT, "prompt_builder (ICE)"),
    CaseField("sp_script", _DICT,
              "sp_script.parse; prompt_builder.build_patient_prompt (scripted answers), "
              "kmle_cpx (Korean CPX patient, problem-sheet vitals, grader ground truth)",
              note="standardized-patient script: vitals, scripted answers, exam "
                   "findings keyed to data/exam_maneuvers.json"),
    CaseField("urgency", _TEXT, "team_communication_brief",
              note="also LOG-10 / UI-18 pacing cue (not yet wired)"),
)

# ── Persona and delivery ──────────────────────────────────────────────
_PERSONA = (
    CaseField("persona_override", _TEXT, "prompt_builder"),
    CaseField("persona_template", _TEXT, "prompt_builder, teachback"),
    CaseField("prompt_template", _TEXT, "prompt_builder"),
    CaseField("kickoff_text", _TEXT, "session_base.py:1154"),
    CaseField("coaching_mode", _BOOL, "prompt_builder.py:581"),
    CaseField("learner_level", _TEXT, "prompt_builder.py:581"),
    CaseField("suggested_questions", _LIST, "encounter_tab hint rail"),
    CaseField("doorknob_disclosure", _TEXT, PENDING,
              note="LOG-28 PhaseTracker -- late-disclosure behaviour"),
    CaseField("doorknob_probability", _NUM, PENDING,
              note="LOG-28 PhaseTracker -- late-disclosure behaviour"),
)

# ── Teaching payloads (Open Book / answer sheets) ─────────────────────
_TEACHING = (
    CaseField("clinical_knowledge", _DICT, PENDING,
              note="LOG-01 Open Book engine v2 (1,220 cases carry this)"),
    CaseField("teaching", _DICT, PENDING,
              note="LOG-01 Open Book engine v2 (1,204 cases carry this)"),
    CaseField("clinical_safety_note", _TEXT, PENDING, note="LOG-01"),
    CaseField("learning_objectives", _LIST, "encounter_tab, review_builder"),
    CaseField("phrase_categories", _LIST, "prompt_builder, vocabulary_tracker"),
)

# ── Scoring and reference material ────────────────────────────────────
_SCORING = (
    CaseField("reference_soap", _DICT, "presentation_builder"),
    CaseField("evaluation_checklist", _LIST, PENDING,
              note="LOG-09 Coverage v2 -- per-case checklist override"),
    CaseField("objective_cues", _LIST, PENDING, note="LOG-09 Coverage v2"),
    CaseField("objective_rules", _LIST, PENDING, note="LOG-10 Follow-up evaluation"),
    CaseField("station_minutes", (int,), "exam_mode"),
)

# ── Follow-up (return visit) cases ────────────────────────────────────
_FOLLOW_UP = (
    CaseField("follow_up_type", _TEXT, "follow_up_chart"),
    CaseField("visit_title", _TEXT, "follow_up_tab"),
    CaseField("follow_up_reason", _TEXT, "follow_up_chart / follow_up_tab"),
    CaseField("follow_up_hints", _LIST, "follow_up_flow.derive / follow_up_chart english plan card"),
    CaseField("clinician_brief", _DICT, "follow_up_chart"),
    CaseField("patient_private", _DICT, "prompt_builder.build_follow_up_patient_prompt",
              note="patient-side facts withheld from the learner's briefing, fed only to the live persona"),
)

# ── Team communication cases ──────────────────────────────────────────
_TEAM = (
    CaseField("communication_task", _TEXT, "team_communication_brief"),
    CaseField("team_brief", _DICT, "team_communication_brief"),
)

# ── Chart and drill payloads ──────────────────────────────────────────
_CHART = (
    CaseField("chart_task", _DICT, "chart drills (session_base)"),
    CaseField("clinical_chart", _DICT, "chart drills (session_base)"),
)

# ── Case-authored investigations ─────────────────────────────────────
_INVESTIGATIONS = (
    CaseField("available_results", _LIST,
              "investigation_results pre-encounter and live results sheet"),
    CaseField("investigation_events", _LIST,
              "investigation_results deterministic order detection and live sheet"),
)

# ── Display copy ──────────────────────────────────────────────────────
_DISPLAY = (
    CaseField("name", _TEXT, "teachback, lounge_tab"),
    CaseField("title", _TEXT, "encounter_tab._case_display_label"),
    CaseField("description", _TEXT, "teachback, lounge_tab"),
    CaseField("summary", _TEXT, "review_builder"),
)

# ── Learner-language gating ───────────────────────────────────────────
_L1 = (
    CaseField("requires_native_language", _TEXT, "encounter_tab._case_matches_language"),
    CaseField("exclude_native_languages", _LIST, "encounter_tab._case_matches_language"),
)


# ── Nursing track (data/cases/nursing/) ──────────────────────────────────────
# Read by the engine modules; the picker/brief/feedback screens are built on
# their public functions.
_NURSING = (
    CaseField("counterpart", _TEXT,
              "nursing_track.counterpart_of / card_from; prompt_builder.build_patient_prompt "
              "(live role-play rules); nursing_signals.analyze (which checks apply)",
              note="who the learner talks to: patient, relative, physician, nurse, "
                   "pharmacist or interviewer"),
    CaseField("nursing_task", _TEXT,
              "nursing_track (task family: picker chips, framework_of, scoring_note, "
              "live_role_play_rules); nursing_scorecard.build; nursing_signals.analyze",
              note="one of nursing_track.TASK_FAMILIES"),
    CaseField("nursing_pathways", _LIST,
              "nursing_track.parse_pathways / card_from (goal chips: oet, us, uk_au)"),
)

# ── Free Talk (data/cases/lounge/free_talk.json) ─────────────────────────────
_FREE_TALK = (
    CaseField("topic_suggestions", _LIST, "free_talk.topic_suggestions (topic chips)"),
    CaseField("key_expressions", _LIST,
              "everyday_phrasebook (SCENE_FIELD: scene-phrase preview and in-session card)"),
)

# ── Android-only tracks mirrored by CON-01, not yet ported ───────────────────
# Register a field here (consumer PENDING, note naming where the Android work is
# described) when the mirror brings one in ahead of its desktop port, so it
# survives the CON-02 schema audit. Empty: every mirrored field has a reader.
_UPSTREAM_ONLY: tuple[CaseField, ...] = ()


CASE_FIELDS: tuple[CaseField, ...] = (
    _IDENTITY + _PATIENT + _PERSONA + _TEACHING + _SCORING
    + _FOLLOW_UP + _TEAM + _CHART + _INVESTIGATIONS + _DISPLAY + _L1
    + _NURSING + _FREE_TALK + _UPSTREAM_ONLY
)

FIELDS_BY_NAME: dict[str, CaseField] = {f.name: f for f in CASE_FIELDS}
KNOWN_CASE_FIELDS: frozenset[str] = frozenset(FIELDS_BY_NAME)
PENDING_CASE_FIELDS: frozenset[str] = frozenset(
    f.name for f in CASE_FIELDS if f.pending
)

# Every case, in every folder, must carry these. Kept deliberately small:
# drill and teachback cases share the encounter schema but populate very
# different subsets of it.
REQUIRED_CASE_FIELDS: tuple[str, ...] = ("id",)


def unknown_fields(case: dict[str, Any]) -> list[str]:
    """Keys present in the case that this registry does not know about."""
    return sorted(set(case) - KNOWN_CASE_FIELDS)


def pending_fields(case: dict[str, Any]) -> list[str]:
    """Registered keys that no desktop feature consumes yet."""
    return sorted(set(case) & PENDING_CASE_FIELDS)


def type_violations(case: dict[str, Any]) -> list[str]:
    """Registered keys whose value is not one of the declared types."""
    problems = []
    for key, value in case.items():
        field = FIELDS_BY_NAME.get(key)
        if field is None or value is None:
            continue
        # bool is a subclass of int; a numeric field must not accept True.
        if bool in field.types:
            ok = isinstance(value, bool)
        elif field.types == _NUM or field.types == (int,):
            ok = isinstance(value, field.types) and not isinstance(value, bool)
        else:
            ok = isinstance(value, field.types)
        if not ok:
            expected = "/".join(t.__name__ for t in field.types)
            problems.append(f"{key}: expected {expected}, got {type(value).__name__}")
    return sorted(problems)


def validate_case(case: dict[str, Any]) -> list[str]:
    """Return every schema problem in one case. Empty list means valid."""
    problems = [f"unknown field: {name}" for name in unknown_fields(case)]
    problems += [f"missing required field: {name}"
                 for name in REQUIRED_CASE_FIELDS if not case.get(name)]
    problems += type_violations(case)
    return problems
