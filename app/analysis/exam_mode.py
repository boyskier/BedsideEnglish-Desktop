"""Exam and diagnostic scenario definitions."""
from __future__ import annotations


EXAM_SCENARIOS = [
    {
        "id": "diagnostic_english_baseline",
        "kind": "diagnostic",
        "title": "10-minute Clinical English Diagnostic",
        "eval_template": "diagnostic_clinical_english",
        "station_minutes": 10,
        "exam_mode": True,
        "patient_name": "Diagnostic Examiner",
        "kickoff_text": (
            "Start the diagnostic. Greet the learner briefly, then give the first task."
        ),
        "persona_override": (
            "You are a clinical-English examiner running a 10-minute baseline diagnostic "
            "for an international medical student or IMG. Run four short tasks, one at a time: "
            "1) ask the learner to explain a common diagnosis in patient-friendly English; "
            "2) play a patient with a simple symptom and ask two follow-up questions; "
            "3) ask for a 45-second SBAR handover from a short case you provide; "
            "4) ask one residency-style question about learning from feedback. Keep your turns "
            "short. Do not grade during the live session. The post-session analysis will score it."
        ),
        "learning_objective": "Baseline grammar, fluency, patient-friendly wording, structure, and repair strategies.",
    },
    {
        "id": "oet_speaking_hypertension",
        "kind": "oet",
        "title": "OET-style Speaking: New Hypertension",
        "eval_template": "oet_speaking",
        "station_minutes": 5,
        "exam_mode": True,
        "patient_name": "OET Role-play Patient",
        "kickoff_text": "Begin as the patient. Say you are worried about your new diagnosis.",
        "persona_override": (
            "You are a 52-year-old patient in a primary care clinic. You were just told your "
            "blood pressure is high and you are worried about taking medication forever. "
            "The learner is the doctor. Ask practical questions about what hypertension means, "
            "side effects, lifestyle changes, follow-up, and warning signs. Reveal concerns only "
            "when asked. Stay natural and a little anxious. This is OET-style speaking practice, "
            "but do not mention scores during the role play."
        ),
        "learning_objective": "OET-style relationship building, information gathering, and information giving.",
    },
    {
        "id": "osce_history_chest_pain",
        "kind": "osce",
        "title": "OSCE History: Chest Pain",
        "eval_template": "history_taking",
        "station_minutes": 8,
        "exam_mode": True,
        "patient_name": "Mr. Hayes",
        "age": 58,
        "gender": "male",
        "chief_complaint": "central chest pain",
        "hpi_details": "Central pressure-like chest pain for two hours, severity 7/10, started at rest, mild nausea, no relief with antacid.",
        "ideas": "Maybe it is indigestion.",
        "concerns": "Father died of a heart attack.",
        "expectations": "Wants to know if it is serious and what happens next.",
        "pmh": "Hypertension and type 2 diabetes.",
        "medications": "Metformin and lisinopril.",
        "social_hx": "Smokes one pack per day, occasional alcohol, taxi driver.",
        "learning_objective": "Focused OSCE history with ICE, red flags, empathy, and closure.",
    },
    {
        "id": "residency_interview_growth",
        "kind": "residency",
        "title": "Residency Interview: Growth From Feedback",
        "eval_template": "residency_interview",
        "station_minutes": 10,
        "exam_mode": True,
        "patient_name": "Program Director",
        "kickoff_text": "Greet the applicant and ask the opening question.",
        "persona_override": (
            "You are a US internal medicine Program Director interviewing an IMG applicant. "
            "Opening question: Tell me about a time you received difficult feedback and how you "
            "changed your behavior. Probe for STAR structure, specificity, humility, and mature "
            "reflection. Ask follow-up questions if the answer is vague. Do not score live."
        ),
        "learning_objective": "Specific, mature, structured residency interview answers.",
    },
    {
        "id": "ward_round_presentation_pneumonia",
        "kind": "ward_round",
        "title": "Ward Round: Present Pneumonia Case",
        "eval_template": "case_presentation",
        "station_minutes": 5,
        "exam_mode": True,
        "patient_name": "Attending",
        "kickoff_text": "Ask the learner to present the patient from room 12.",
        "persona_override": (
            "You are an attending physician on morning rounds. Ask the learner to present: "
            "Room 12 is a 67-year-old woman admitted overnight with community-acquired pneumonia. "
            "Provide details only if the learner asks for the chart: fever 38.6 C, productive cough, "
            "right lower-zone crackles, WBC 15, CXR right lower-lobe infiltrate, started ceftriaxone "
            "and azithromycin, oxygen 2 L nasal cannula. After the presentation, ask one concise "
            "question about assessment and one about plan. Do not grade live."
        ),
        "learning_objective": "Concise oral case presentation with assessment and plan.",
    },
]


KIND_LABELS = {
    "diagnostic": "10-min Diagnostic",
    "oet": "OET Speaking",
    "osce": "OSCE",
    "residency": "Residency Interview",
    "ward_round": "Ward Round",
}


def list_exam_scenarios(kind: str | None = None) -> list[dict]:
    scenarios = [dict(s) for s in EXAM_SCENARIOS]
    if kind:
        scenarios = [s for s in scenarios if s.get("kind") == kind]
    return scenarios


def build_exam_prompt(scenario: dict) -> str:
    prompt = scenario.get("persona_override", "").strip()
    if not prompt:
        from app.analysis.prompt_builder import build_patient_prompt
        prompt = build_patient_prompt(scenario)
    prompt += (
        "\n\nEXAM PRACTICE RULES:\n"
        "- Stay in role throughout the live session.\n"
        "- Ask one prompt or question at a time, then wait.\n"
        "- Do not reveal the rubric or give numeric scores during the session.\n"
        "- Keep pressure realistic but educational.\n"
        "- The learner ends the session by saying they would like to end."
    )
    return prompt
