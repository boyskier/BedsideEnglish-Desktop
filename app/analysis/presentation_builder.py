"""Builds a deferred 'present this case to an attending' session from a past
patient encounter.

The student picks any finished encounter in Session History — minutes or days
later — and presents that patient to an AI attending who knows both the case
ground truth and what the student actually elicited in the original interview
(their own transcript). Information the student never gathered will be missing
from the presentation, exactly as on real ward rounds; the attending probes
those gaps. Deliberately decoupled from the encounter itself so presenting is a
low-pressure, optional follow-up (and a spaced-retrieval exercise when done the
next day).
"""
import json
import os

import config

# Keep the injected encounter transcript bounded so the live-session system
# prompt stays well inside the realtime models' context budgets.
MAX_TRANSCRIPT_CHARS = 6000

PRESENTATION_EVAL_TEMPLATE = "case_presentation"


def _parse_json_field(session: dict, key: str):
    raw = session.get(key)
    if not raw:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def is_presentable(session: dict) -> bool:
    """A session can be presented if it was a standard patient encounter
    (not a drill/review persona) and actually produced a transcript."""
    if session.get("mode") != "encounter":
        return False
    case = _parse_json_field(session, "raw_case_json")
    if not case or case.get("persona_override"):
        return False
    transcript = _parse_json_field(session, "raw_transcript")
    return bool(transcript)


def _transcript_block(transcript: list[dict]) -> str:
    lines = [
        f"{t.get('role', '?').upper()}: {t.get('text', '')}"
        for t in transcript
        if isinstance(t, dict) and t.get("text")
    ]
    block = "\n".join(lines)
    if len(block) > MAX_TRANSCRIPT_CHARS:
        block = "…(earlier turns omitted)\n" + block[-MAX_TRANSCRIPT_CHARS:]
    return block


def _case_summary(case: dict) -> str:
    """Compact ground-truth digest for the attending (not the full JSON)."""
    fields = [
        ("Patient", " · ".join(str(x) for x in [
            case.get("patient_name"), case.get("age") and f"{case['age']} y",
            case.get("gender")] if x)),
        ("Chief complaint", case.get("chief_complaint")),
        ("HPI", case.get("hpi_details")),
        ("PMH", case.get("pmh")),
        ("Medications", case.get("medications")),
        ("Social history", case.get("social_hx")),
    ]
    parts = [f"{label}: {value}" for label, value in fields if value]
    soap = case.get("reference_soap") or {}
    if soap:
        parts.append("Reference assessment/plan: "
                     + "; ".join(f"{k}: {v}" for k, v in soap.items() if v))
    return "\n".join(parts)


def _build_persona(case: dict, transcript: list[dict]) -> str:
    return (
        "You are Dr. Park, a supportive but rigorous attending physician on ward "
        "rounds at a US teaching hospital. A medical student is about to give you an "
        "ORAL CASE PRESENTATION of a patient they interviewed.\n\n"
        "CASE GROUND TRUTH (what the patient really has — the student may not have "
        "elicited all of it):\n"
        f"{_case_summary(case)}\n\n"
        "WHAT THE STUDENT ACTUALLY ELICITED (their original interview transcript):\n"
        f"{_transcript_block(transcript)}\n\n"
        "How to run the round:\n"
        "- Listen to the full presentation first. Only interject if the student stalls "
        "for a long time — then nudge with the standard structure (one-liner, HPI, "
        "relevant positives/negatives, PMH/meds/social, assessment, plan).\n"
        "- Then ask 2-4 probing questions, prioritising (a) clinically important "
        "information the student elicited but left out of the presentation, and "
        "(b) gaps they never asked the patient about — for those, ask what they "
        "would still want to know and why.\n"
        "- Pimp gently: one question at a time, give them time to think, and give a "
        "short teaching point after each answer.\n"
        "- Stay in character as an attending. Do not grade numerically or lecture "
        "about grammar; the post-session review handles that.\n"
        "- Close the round with one strength and one thing to sharpen next time. "
        'The session ends when the student says "I\'d like to end the session."'
    )


#: Session-owned notes exposed to the learner during the live presentation
#: (UI-11). Matches Android's ``PresentationBuilder.AI_SOAP_FIELD`` /
#: ``STUDENT_SOAP_FIELD`` exactly, since the SOAP reference sheet's
#: gating (``has_presentation_soap``) reads these two keys.
AI_SOAP_FIELD = "presentation_ai_soap"
STUDENT_SOAP_FIELD = "presentation_student_soap"


def build_presentation_case(session: dict) -> dict | None:
    """Dynamic case dict for EncounterTab/SessionBase, or None if ineligible."""
    if not is_presentable(session):
        return None
    case = _parse_json_field(session, "raw_case_json") or {}
    transcript = _parse_json_field(session, "raw_transcript") or []
    presentation_case = {
        "id": f"present_{case.get('id', session.get('id', 'unknown'))}",
        "system": "presentation",
        "difficulty": case.get("difficulty", "intermediate"),
        "eval_template": PRESENTATION_EVAL_TEMPLATE,
        "patient_name": f"Present: {session.get('case_name', case.get('patient_name', 'case'))}",
        "chief_complaint": f"Oral case presentation — {case.get('chief_complaint', 'past encounter')}",
        "persona_override": _build_persona(case, transcript),
        "kickoff_text": (
            "(The student has joined you on ward rounds.) Greet them briefly and "
            "ask them to present the patient."
        ),
        "source_session_id": session.get("id"),
        "suggested_questions": [],
        "phrase_categories": [
            {
                "name": "Presentation skeleton",
                "phrases": [
                    "This is a [age]-year-old [man/woman] presenting with…",
                    "The pain started…, is … in character, and radiates to…",
                    "Relevant negatives include…",
                    "My leading diagnosis is…, because…",
                    "For the plan, I would like to…",
                ],
            }
        ],
    }

    # Snapshots of the notes produced from this exact encounter, not reloaded by
    # id — every entry point (History, Feedback, Dashboard, Practice) then
    # behaves identically, and a since-deleted source session can't strand an
    # already-created presentation launch. The reference/model-answer SOAP
    # (``reference_soap``) is deliberately excluded: this aid is a memory
    # support for what the student themselves produced, not an answer key.
    ai_soap = str(session.get("soap_note") or "").strip()
    if ai_soap:
        presentation_case[AI_SOAP_FIELD] = ai_soap
    student_soap = str(session.get("student_soap_note") or "").strip()
    if student_soap:
        presentation_case[STUDENT_SOAP_FIELD] = student_soap

    return presentation_case


def build_presentation_eval() -> dict | None:
    path = os.path.join(config.EVAL_DIR, f"{PRESENTATION_EVAL_TEMPLATE}.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None
