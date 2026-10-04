"""Open Book — the in-session answer sheet for clinical cases.

Port of Android ``analysis/OpenBookEngine.kt``.

**Only :class:`OpenBookMicPolicy` is ported so far (ledger LOG-02).**  The engine
itself — the staged candidate/diagnosis/checklist reveal — is LOG-01 and belongs
in this module when it lands.

The policy is here rather than in LOG-01 because the Everyday Phrasebook
(LOG-02) shares it: ``EverydayPhrasebook.shouldHoldMic`` takes an
``OpenBookMicPolicy``, and the learner's answer to "may a scaffold mute me while
I read it" is one preference, not one per scaffold.  Porting the phrasebook
without it would have meant either a second enum to delete later or a
``should_hold_mic`` that could not be pinned.  Same reasoning as LOG-30 taking
``PronunciationAudioQuality.kt`` from LOG-04 (ledger §4.3).
"""
from __future__ import annotations

from enum import Enum


class OpenBookMicPolicy(Enum):
    """What holds the microphone muted while an answer sheet is open.

    Declaration order is the order the settings screen offers them, so the
    default leads.
    """

    #: Muted only while what is on screen has to be *read and thought about* —
    #: the candidate list and the diagnosis.  The moment the sheet turns into
    #: something to say out loud (the checklist, the model questions, the
    #: closing script) the microphone comes back, because the learner is meant
    #: to be reading those aloud to the patient, not memorising them and
    #: toggling the mic.
    READING = "reading"
    #: Muted for as long as the sheet is open. Exam-style: read, close, speak.
    ALWAYS = "always"
    #: Never touches the microphone.
    NEVER = "never"

    @property
    def key(self) -> str:
        return self.value

    @classmethod
    def of(cls, key: str | None) -> "OpenBookMicPolicy":
        """Unknown or absent reads as :data:`DEFAULT_MIC_POLICY`, so a settings
        value written by a newer build never leaves the sheet without a rule."""
        if key is not None:
            target = key.strip().lower()
            for entry in cls:
                if entry.value == target:
                    return entry
        return DEFAULT_MIC_POLICY


#: Kotlin's ``OpenBookMicPolicy.Companion.DEFAULT``.  A module constant because
#: an ``Enum`` member cannot hold a reference to another member of its own class.
DEFAULT_MIC_POLICY = OpenBookMicPolicy.READING
