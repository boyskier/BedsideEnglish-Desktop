"""UI-18 — the 8-state turn machine (pure logic, no Tk)."""
from app.analysis import turn_state as ts


def test_not_running_is_connecting():
    assert ts.derive_turn_state(running=False) == ts.CONNECTING


def test_explicit_connecting_flag_wins_even_while_running():
    assert ts.derive_turn_state(running=True, connecting=True) == ts.CONNECTING


def test_default_running_state_is_your_turn():
    assert ts.derive_turn_state(running=True) == ts.YOUR_TURN


def test_ai_speaking_overrides_your_turn():
    assert ts.derive_turn_state(running=True, ai_speaking=True) == ts.PATIENT_SPEAKING


def test_user_mute_overrides_ai_speaking():
    """A learner who muted mid-response should see MUTED, not PATIENT_SPEAKING
    — the badge is about their own mic state once connection issues are ruled
    out, and mute is a deliberate, more specific signal than "AI is talking"."""
    assert ts.derive_turn_state(
        running=True, mic_muted=True, ai_speaking=True) == ts.MUTED


def test_mic_unavailable_overrides_mute_and_speaking():
    assert ts.derive_turn_state(
        running=True, mic_available=False, mic_muted=True,
        ai_speaking=True) == ts.MIC_UNAVAILABLE


def test_connection_failed_overrides_mic_state():
    assert ts.derive_turn_state(
        running=True, connection_failed=True, mic_available=False) == ts.FAILED


def test_reconnecting_overrides_connection_failed_and_mic_state():
    assert ts.derive_turn_state(
        running=True, reconnecting=True, connection_failed=True,
        mic_available=False) == ts.RECONNECTING


def test_user_paused_is_the_highest_priority_after_connecting():
    assert ts.derive_turn_state(
        running=True, user_paused=True, reconnecting=True,
        connection_failed=True, mic_available=False, mic_muted=True,
        ai_speaking=True) == ts.USER_PAUSED


def test_every_state_has_a_badge():
    for state in ts.ALL_STATES:
        badge = ts.BADGES[state]
        assert badge.emoji
        assert badge.text_default
        assert badge.color.startswith("#")
