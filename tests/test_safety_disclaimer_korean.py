"""The Korean half of the safety-notice filter (port of Android `SafetyDisclaimerFilterTest`)."""
from app.analysis.safety_disclaimer_filter import is_disclaimer_onset, strip


def test_korean_notice_is_cut_from_the_patient_line():
    assert strip("네, 혈압약 먹어요 이건 의학적 조언이 아니에요 의료 전문가와 상담하세요") == "네, 혈압약 먹어요"
    assert strip("네, 기침할 때 피가 나와요. 이 정보는 의료 정보가 아닙니다.") == "네, 기침할 때 피가 나와요."
    assert strip("이것은 의학적 진단이 아닙니다. 전문가와 상담하세요.") == ""
    assert is_disclaimer_onset("네. 이 정보는 의료 정보가 아닙")


def test_patient_speech_about_doctors_survives():
    for line in ("의사 선생님이 상담받아 보라고 하셨어요.", "예전에 의료진이 괜찮다고 했어요.", "건강검진에서 의료 정보를 받아 봤어요."):
        assert strip(line) == line
        assert not is_disclaimer_onset(line)
