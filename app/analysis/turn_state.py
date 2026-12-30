"""UI-18 — the 8-state turn machine behind the live session badge.

Port of Android's ``TurnState`` enum + ``deriveTurnState`` (``MainActivity.kt``).
Android derives this from a formal ``voiceConnectionState`` enum
(CONNECTING/READY/USER_PAUSED/RECONNECTING/FAILED/CLOSED) plus a separate
``micState``/``isAILoading``. The desktop voice pipeline is event-driven rather
than state-machine-driven (``session_base.py``'s ``_mic_state`` is one of a
looser "idle"/"listening"/"waiting"/"speaking" set updated ad hoc by whichever
event just arrived), so this module's ``derive_turn_state`` takes the
individually-tracked booleans the desktop *can* produce and applies the same
priority order Android's pseudocode uses — connection trouble first, then mic
hardware, then user mute, then who is actually talking.
"""
from __future__ import annotations

from typing import NamedTuple

CONNECTING = "connecting"
YOUR_TURN = "your_turn"
PATIENT_SPEAKING = "patient_speaking"
MUTED = "muted"
MIC_UNAVAILABLE = "mic_unavailable"
USER_PAUSED = "user_paused"
RECONNECTING = "reconnecting"
FAILED = "failed"

ALL_STATES = (
    CONNECTING, YOUR_TURN, PATIENT_SPEAKING, MUTED, MIC_UNAVAILABLE,
    USER_PAUSED, RECONNECTING, FAILED,
)


class TurnBadge(NamedTuple):
    emoji: str
    text_key: str
    text_default: str
    color: str


#: One badge per state, in the priority order derive_turn_state checks them.
#: Colors are hex to match the rest of the app's raw-tk widgets (no ttk style
#: dependency needed for a single label).
BADGES: dict[str, TurnBadge] = {
    CONNECTING: TurnBadge("…", "turnstate.connecting", "Connecting", "#9ca3af"),
    USER_PAUSED: TurnBadge("⏸", "turnstate.user_paused", "Paused", "#9ca3af"),
    RECONNECTING: TurnBadge("⟳", "turnstate.reconnecting", "Reconnecting", "#d97706"),
    FAILED: TurnBadge("!", "turnstate.failed", "Unavailable", "#dc2626"),
    MIC_UNAVAILABLE: TurnBadge("!", "turnstate.mic_unavailable", "Type instead", "#dc2626"),
    MUTED: TurnBadge("🔇", "turnstate.muted", "Muted", "#6b7280"),
    PATIENT_SPEAKING: TurnBadge("🔵", "turnstate.patient_speaking", "Patient speaking", "#2563eb"),
    YOUR_TURN: TurnBadge("🟢", "turnstate.your_turn", "Your turn", "#16a34a"),
}


#: Modes whose other voice is not a patient (Android ``MainActivity``'s
#: ``partnerIsPatient``, commit 2c391462): the badge must not announce "Patient
#: speaking" while an interviewer, a colleague or a chat partner is talking.
NON_PATIENT_PARTNER_MODES = frozenset({
    "interview", "teachback", "survival", "listening", "lounge",
    "presentation", "team_communication", "nursing",
})

PARTNER_SPEAKING_BADGE = TurnBadge(
    "🔵", "turnstate.partner_speaking", "Partner speaking", "#2563eb")


def badge_for(state: str, mode: str = "") -> TurnBadge:
    """The badge to draw for ``state`` in a session of ``mode``.

    Identical to ``BADGES[state]`` except that the AI's turn reads "Partner
    speaking" in the modes where the counterpart is not a patient.
    """
    if state == PATIENT_SPEAKING and str(mode or "").lower() in NON_PATIENT_PARTNER_MODES:
        return PARTNER_SPEAKING_BADGE
    return BADGES[state]


def derive_turn_state(
    *,
    running: bool,
    connecting: bool = False,
    user_paused: bool = False,
    reconnecting: bool = False,
    connection_failed: bool = False,
    mic_available: bool = True,
    mic_muted: bool = False,
    ai_speaking: bool = False,
) -> str:
    """Same priority order as Android's ``deriveTurnState``: connection state
    first (nothing else matters if the socket isn't usable), then mic
    hardware, then a deliberate user mute, then who is actually talking."""
    if not running or connecting:
        return CONNECTING
    if user_paused:
        return USER_PAUSED
    if reconnecting:
        return RECONNECTING
    if connection_failed:
        return FAILED
    if not mic_available:
        return MIC_UNAVAILABLE
    if mic_muted:
        return MUTED
    if ai_speaking:
        return PATIENT_SPEAKING
    return YOUR_TURN
