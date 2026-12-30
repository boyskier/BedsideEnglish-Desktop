"""Deterministic nursing checks — port of Android's ``NursingSignalsTest.kt``.

Each check is only useful if it fires on the phrase a nurse would really say and
stays quiet on the near-miss a learner really produces.
"""
from __future__ import annotations

from app.analysis import nursing_signals, nursing_track


def _check(result: nursing_signals.Result, check_id: str) -> nursing_signals.Check | None:
    return next((check for check in result.checks if check.id == check_id), None)


def test_teach_back_passes_but_a_yes_no_check_does_not():
    teach_back = nursing_signals.analyze(
        [("doctor", "Can you tell me in your own words when you'll take it?")],
        nursing_track.FAMILY_EDUCATION, "patient",
    )
    assert _check(teach_back, "checked_understanding").passed

    closed = nursing_signals.analyze(
        [("doctor", "Take it twice a day. Do you understand?")],
        nursing_track.FAMILY_EDUCATION, "patient",
    )
    miss = _check(closed, "checked_understanding")
    assert not miss.passed
    assert "yes/no" in miss.detail, "the miss should name the yes/no trap"


def test_unexplained_jargon_to_a_patient_is_flagged_with_a_plain_swap():
    result = nursing_signals.analyze(
        [("user", "You'll need to stay NPO after midnight and we'll check your vitals.")],
        nursing_track.FAMILY_EDUCATION, "patient",
    )
    terms = [hit.term for hit in result.jargon]
    assert "npo" in terms
    assert "vitals" in terms
    assert next(hit for hit in result.jargon if hit.term == "npo").plain == "nothing to eat or drink"
    plain = _check(result, "plain_language")
    assert not plain.passed
    assert plain.detail == "Unexplained: npo, vitals"
    assert plain.tip == "Say \"nothing to eat or drink\" instead of \"npo\"."


def test_jargon_that_is_explained_on_the_spot_is_not_flagged():
    result = nursing_signals.analyze(
        [("user", "Your blood pressure is low — the medical word is hypotension — and "
                  "hypotension, which means low pressure, can make you dizzy.")],
        nursing_track.FAMILY_EDUCATION, "patient",
    )
    assert result.jargon == ()


def test_jargon_is_not_policed_between_clinicians():
    result = nursing_signals.analyze(
        [("user", "He's hypotensive and tachycardic, NPO since midnight.")],
        nursing_track.FAMILY_HANDOVER, "physician",
    )
    assert result.jargon == ()
    assert _check(result, "plain_language") is None


def test_escalation_checks_fire_on_sbar_language():
    result = nursing_signals.analyze(
        [
            ("patient", "On-call, go ahead."),
            ("doctor", "Hi, this is Mina, the night nurse on 5 West. I'm calling about Mr. Lee "
                       "because his pressure has dropped over three hours."),
            ("patient", "What do you need?"),
            ("doctor", "I need you to come and see him in the next 15 minutes. Let me read that "
                       "back: fluids now, repeat obs in 30 minutes. Is that correct?"),
        ],
        nursing_track.FAMILY_HANDOVER, "physician", urgency="urgent",
    )
    for check_id in ("introduced_self", "purpose_up_front", "specific_request",
                     "closed_loop", "urgency_explicit"):
        assert _check(result, check_id).passed, f"{check_id} should pass"


def test_urgency_is_only_checked_for_an_urgent_handover():
    turns = [("doctor", "Hi, this is Mina, the nurse on 5 West, calling about Mr. Lee.")]
    routine = nursing_signals.analyze(turns, nursing_track.FAMILY_HANDOVER, "physician", urgency="routine")
    assert _check(routine, "urgency_explicit") is None
    urgent = nursing_signals.analyze(turns, nursing_track.FAMILY_HANDOVER, "physician", urgency=" URGENT ")
    assert _check(urgent, "urgency_explicit") is not None


def test_burying_the_reason_fails_purpose_up_front():
    result = nursing_signals.analyze(
        [
            ("doctor", "Hello. Mr. Lee is 68, he came in yesterday for a bowel resection."),
            ("doctor", "He has hypertension and takes amlodipine at home."),
            ("doctor", "I'm worried about his blood pressure."),
        ],
        nursing_track.FAMILY_HANDOVER, "physician",
    )
    assert not _check(result, "purpose_up_front").passed


def test_speak_up_counts_apologies_and_hedges():
    result = nursing_signals.analyze(
        [("doctor", "Sorry, sorry to bother you, maybe it's just me, sorry, but I think maybe "
                    "the dose is a bit high.")],
        nursing_track.FAMILY_SPEAK_UP, "physician",
    )
    assert result.softeners["sorry"] == 3
    assert not _check(result, "softeners").passed
    assert not _check(result, "safety_language").passed
    # Top four by count, ties in the order the phrases are listed.
    assert _check(result, "softeners").detail == '"sorry" ×3, "maybe" ×2, "just" ×1, "i think" ×1'

    assertive = nursing_signals.analyze(
        [("doctor", "Dr. Hughes, I'm concerned about this potassium rate. This is a safety "
                    "issue and I can't give it as written.")],
        nursing_track.FAMILY_SPEAK_UP, "physician",
    )
    assert _check(assertive, "softeners").passed
    assert _check(assertive, "softeners").detail == "No apologising or hedging."
    assert _check(assertive, "safety_language").passed


def test_interview_checks_reward_first_person_star_answers():
    answer = (
        "In my last role on a cardiology ward, I noticed a patient's heart rate climbing. "
        "I checked his vital signs, I escalated to the charge nurse using SBAR, and I stayed "
        "with him until the rapid response team arrived. As a result, he was transferred "
        "safely, and what I learned was to trust the trend, not a single number."
    )
    result = nursing_signals.analyze(
        [
            ("patient", "Tell me about a time a patient deteriorated."),
            ("doctor", answer),
            ("patient", "Do you have any questions for me?"),
            ("doctor", "Yes — what does orientation look like for international nurses on this unit?"),
        ],
        nursing_track.FAMILY_INTERVIEW, "interviewer",
    )
    assert _check(result, "first_person").passed
    assert _check(result, "star_result").passed
    assert _check(result, "asked_question").passed
    assert _check(result, "introduced_self") is None, "no self-introduction check in an interview"
    # Integer average over the substantive answers (58 and 12 words -> 35).
    assert _check(result, "answer_length").detail.startswith("Your answers averaged 35 words.")


def test_we_answers_fail_first_person():
    result = nursing_signals.analyze(
        [("doctor", "We always check the patient, we call the doctor, and our team is very "
                    "good. We did our best.")],
        nursing_track.FAMILY_INTERVIEW, "interviewer",
    )
    first_person = _check(result, "first_person")
    assert not first_person.passed
    assert first_person.detail == '"I"-words ×0 vs "we"-words ×5.'


def test_oet_talk_share_flags_a_lecture():
    lecture = " ".join(["word"] * 60)
    result = nursing_signals.analyze(
        [("patient", "Okay."), ("doctor", lecture), ("patient", "Right.")],
        nursing_track.FAMILY_OET, "relative",
    )
    balanced = _check(result, "balanced_talk")
    assert not balanced.passed
    assert result.talk_share > 0.75
    # 60 of 62 words is 96.77%: Kotlin truncates, so the card says 96, not 97.
    assert balanced.detail.startswith("You spoke 96% of the words.")


def test_introduction_needs_a_name_or_role_not_just_this_is():
    def introduced(line: str) -> bool:
        result = nursing_signals.analyze([("doctor", line)], nursing_track.FAMILY_EDUCATION, "patient")
        return _check(result, "introduced_self").passed

    assert introduced("Hello, my name is Mina.")
    assert introduced("Hi, I'm Mina, one of the nurses looking after you today.")
    assert introduced("Hi, this is Mina from 5 West.")
    assert introduced("I'm your nurse today.")
    assert not introduced("OK, this is a spacer, and this is the inhaler.")
    assert not introduced("I'm just going to check your blood pressure.")


def test_an_empty_transcript_yields_no_checks():
    result = nursing_signals.analyze([], nursing_track.FAMILY_OET, "patient")
    assert result.checks == ()
    assert result.talk_share is None
    assert result.passed_count == 0


def test_only_the_counterpart_speaking_still_yields_no_checks_but_counts_their_words():
    result = nursing_signals.analyze(
        [("patient", "Hello nurse, are you there?")], nursing_track.FAMILY_OET, "patient"
    )
    assert result.checks == ()
    assert result.learner_words == 0
    assert result.counterpart_words == 5
    assert result.talk_share == 0.0


def test_older_cases_without_a_counterpart_infer_one_from_their_family():
    assert nursing_signals.infer_counterpart(nursing_track.FAMILY_HANDOVER) == "physician"
    assert nursing_signals.infer_counterpart(nursing_track.FAMILY_SPEAK_UP) == "physician"
    assert nursing_signals.infer_counterpart(nursing_track.FAMILY_INTERVIEW) == "interviewer"
    assert nursing_signals.infer_counterpart(nursing_track.FAMILY_EDUCATION) == "patient"
    # A blank counterpart on the call falls back the same way.
    result = nursing_signals.analyze(
        [("doctor", "He's hypotensive.")], nursing_track.FAMILY_HANDOVER, ""
    )
    assert _check(result, "purpose_up_front") is not None


def test_learner_roles_cover_both_app_conventions():
    for role in ("user", "learner", "doctor", "nurse", "candidate", "you", " USER "):
        assert nursing_signals.is_learner_role(role)
    for role in ("model", "patient", "narrator", ""):
        assert not nursing_signals.is_learner_role(role)


def test_family_names_match_the_track():
    # nursing_signals keeps private copies to avoid a circular import.
    assert nursing_signals._FAMILY_OET == nursing_track.FAMILY_OET
    assert nursing_signals._FAMILY_HANDOVER == nursing_track.FAMILY_HANDOVER
    assert nursing_signals._FAMILY_SPEAK_UP == nursing_track.FAMILY_SPEAK_UP
    assert nursing_signals._FAMILY_INTERVIEW == nursing_track.FAMILY_INTERVIEW
