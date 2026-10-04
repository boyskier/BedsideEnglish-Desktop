"""LOG-06 screen — record one sentence, hear it back, get it judged.

Port of Android `ui/screens/PronunciationPracticeUi.PronunciationAttemptPanel`
and the `SpokenRedoPanel` built on it (`ui/screens/FeedbackScreen.kt`).

The panel exists because reading a correction is recognition and saying it is
retrieval, and only the second one survives a ward round. Everything here is in
service of getting the learner to make a sound while the mistake is still warm.

Threading: capture runs on PortAudio's thread and the judge on a worker thread;
both marshal back through ``widget.after(0, ...)``, because every other line in
this file touches tkinter.
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from app.analysis import intelligibility_assessment as intelligibility
from app.analysis import pronunciation_audio_quality
from app.analysis.speaking_judge import SpeakingJudgment
from app.voice import audio_effects
from app.voice.attempt_recorder import (
    SAMPLE_RATE,
    AttemptRecorder,
    play_attempt_pcm,
)

#: Peak mic level under which a recording in progress is treated as "nothing is
#: reaching the app". Well below normal speech, so quiet talkers do not trip it.
QUIET_MIC_LEVEL = 0.08

#: Shorter than this holds no usable attempt.
MIN_KEEPABLE_PCM_BYTES = 8_000

_IDLE, _RECORDING, _RECORDED, _JUDGING = "idle", "recording", "recorded", "judging"

_QUALITY_HINTS = {
    pronunciation_audio_quality.REASON_NO_AUDIO:
        "Nothing was recorded — say the sentence after pressing Record.",
    pronunciation_audio_quality.REASON_TOO_SHORT:
        "That was too short to judge. Say the whole sentence.",
    pronunciation_audio_quality.REASON_TOO_QUIET:
        "Barely audible — move closer to the microphone and try again.",
    pronunciation_audio_quality.REASON_CLIPPED:
        "Too loud, so the sound is distorted. Move back a little.",
    pronunciation_audio_quality.REASON_BROADBAND_NOISE:
        "Too much background noise to judge this reliably.",
    pronunciation_audio_quality.REASON_LOW_SNR:
        "Too much background noise to judge this reliably.",
    pronunciation_audio_quality.REASON_NO_SPEECH:
        "No speech was detected in that recording.",
}

_OUTCOME_LABELS = {
    intelligibility.COMFORTABLE: "Comfortably understood",
    intelligibility.EFFORTFUL: "Understood with effort",
    intelligibility.CRITICAL_MISMATCH: "A meaning-critical word sounded different",
    intelligibility.COULD_NOT_ASSESS: "Could not be assessed",
}

_OUTCOME_COLORS = {
    intelligibility.COMFORTABLE: ("#f0fdf4", "#166534"),
    intelligibility.EFFORTFUL: ("#fefce8", "#854d0e"),
    intelligibility.COULD_NOT_ASSESS: ("#fefce8", "#854d0e"),
    intelligibility.CRITICAL_MISMATCH: ("#fef2f2", "#991b1b"),
}


def quality_hint(quality: Optional[dict]) -> str:
    """What to change about the recording, or "" when nothing is wrong with it."""
    if not quality or quality.get("accepted"):
        return ""
    return _QUALITY_HINTS.get(quality.get("reasonCode") or "", "")


class SpeakingAttemptPanel(tk.Frame):
    """Record → play back → check, for one target sentence.

    ``judge`` receives normalized PCM and returns a
    :class:`~app.analysis.speaking_judge.SpeakingJudgment` or ``None``. Passing
    ``None`` for ``judge`` is a supported mode, not a broken one: without a key
    the learner still records, still hears themselves, and still self-grades —
    which is the whole exercise minus the second opinion.
    """

    def __init__(
        self,
        parent: tk.Misc,
        target_text: str,
        judge: Optional[Callable[[bytes], Optional[SpeakingJudgment]]] = None,
        on_verdict: Optional[Callable[[SpeakingJudgment], None]] = None,
        on_speak_target: Optional[Callable[[], None]] = None,
        bg: str = "#ffffff",
        recorder: Optional[AttemptRecorder] = None,
        on_attempt_recorded: Optional[Callable[[bytes], None]] = None,
    ) -> None:
        super().__init__(parent, bg=bg)
        self._target_text = target_text
        self._judge = judge
        self._on_verdict = on_verdict
        self._on_speak_target = on_speak_target
        self._bg = bg
        #: Fires with the raw PCM once a recording finishes, independent of
        #: (and before) any judging — UI-04's Say It keeps every attempt as a
        #: playable take, whether or not it was ever AI-judged.
        self._on_attempt_recorded = on_attempt_recorded

        self._recorder = recorder or AttemptRecorder()
        self._phase = _IDLE
        self._attempt: bytes = b""
        self._quality: Optional[dict] = None
        self._player = None
        self._peak_level = 0.0
        self._latest_level = 0.0
        self._pending_mic_error: Optional[str] = None
        self._judge_generation = 0

        self._build()
        self.bind("<Destroy>", self._on_destroy)

    # ── construction ─────────────────────────────────────────────────────────

    def _build(self) -> None:
        row = tk.Frame(self, bg=self._bg)
        row.pack(fill=tk.X)

        self._listen_btn = ttk.Button(
            row, text="▶ Listen", width=11, command=self._speak_target)
        if self._on_speak_target is None:
            self._listen_btn.state(["disabled"])
        self._listen_btn.pack(side=tk.LEFT, padx=(0, 6))

        self._record_btn = ttk.Button(
            row, text="🎤 Record", width=13, command=self._toggle_record)
        self._record_btn.pack(side=tk.LEFT, padx=(0, 6))

        self._play_btn = ttk.Button(
            row, text="▶ My attempt", width=13, command=self._toggle_playback)
        self._check_btn = ttk.Button(
            row, text="Check with AI", width=13, command=self._start_judge)

        self._meter = ttk.Progressbar(self, orient=tk.HORIZONTAL, mode="determinate",
                                      maximum=100.0)
        self._status = tk.Label(self, text="", bg=self._bg, font=("Segoe UI", 8),
                                fg="#6b7280", anchor="w", justify=tk.LEFT,
                                wraplength=560)
        self._verdict_frame = tk.Frame(self, bg=self._bg)

    # ── recording ────────────────────────────────────────────────────────────

    def _speak_target(self) -> None:
        self._stop_playback()
        if self._on_speak_target is not None:
            self._on_speak_target()

    def _toggle_record(self) -> None:
        if self._phase == _RECORDING:
            self._finish_recording()
        else:
            self._start_recording()

    def _start_recording(self) -> None:
        self._stop_playback()
        self._clear_verdict()
        self._quality = None
        self._peak_level = 0.0
        self._attempt = b""
        self._set_status("")
        self._latest_level = 0.0
        self._pending_mic_error = None
        started = self._recorder.start(
            on_level=self._on_level, on_error=self._on_mic_error)
        if not started:
            self._set_status("The microphone could not be opened.", error=True)
            return
        self._phase = _RECORDING
        self._record_btn.config(text="■ Stop")
        self._play_btn.pack_forget()
        self._check_btn.pack_forget()
        self._meter.pack(fill=tk.X, pady=(4, 0))
        self._meter["value"] = 0
        self._set_status("Recording — say the sentence out loud.")
        self._poll_level()

    def _on_level(self, level: float) -> None:
        # PortAudio thread, dozens of calls a second. Never touch Tk from here
        # (not even ``after``, which crashes Tk on Windows under that load):
        # just record the value for the main-thread poll below to render.
        if level > self._peak_level:
            self._peak_level = level
        self._latest_level = level

    def _poll_level(self) -> None:
        if self._phase != _RECORDING:
            return
        message, self._pending_mic_error = self._pending_mic_error, None
        if message:
            self._set_status(message, error=True)
        else:
            self._render_level(self._latest_level)
        try:
            self.after(80, self._poll_level)
        except tk.TclError:
            pass

    def _render_level(self, level: float) -> None:
        if self._phase != _RECORDING:
            return
        try:
            self._meter["value"] = max(0.0, min(1.0, level)) * 100.0
        except tk.TclError:
            return
        if self._peak_level < QUIET_MIC_LEVEL:
            # The commonest reason a check "does not work" is a mic that captured
            # nothing — and the only moment it can still be fixed is now.
            self._set_status("Nothing is reaching the microphone.", error=True)

    def _on_mic_error(self, message: str) -> None:
        # Audio thread as well — handed to ``_poll_level``.
        self._pending_mic_error = message

    def _finish_recording(self) -> None:
        pcm = self._recorder.stop()
        self._attempt = pcm
        self._phase = _RECORDED
        self._record_btn.config(text="🎤 Re-record")
        self._meter.pack_forget()
        if self._on_attempt_recorded is not None and pcm:
            self._on_attempt_recorded(pcm)
        if len(pcm) < MIN_KEEPABLE_PCM_BYTES:
            self._quality = pronunciation_audio_quality.analyze(pcm, SAMPLE_RATE)
            self._set_status(quality_hint(self._quality) or
                             "That was too short to judge.", error=True)
            return
        self._quality = pronunciation_audio_quality.analyze(pcm, SAMPLE_RATE)
        self._play_btn.pack(side=tk.LEFT, padx=(0, 6))
        if self._judge is not None:
            self._check_btn.pack(side=tk.LEFT)
            self._check_btn.state(["!disabled"])
        # Said before an API call is spent on audio that cannot carry one.
        hint = quality_hint(self._quality)
        self._set_status(hint or "Play it back, or check it with the AI listener.",
                         error=bool(hint))
        if self._judge is None:
            self._set_status("Add a Gemini key in Preferences to have this checked.")

    # ── playback ─────────────────────────────────────────────────────────────

    def _toggle_playback(self) -> None:
        if self._player is not None:
            self._stop_playback()
            return
        if not self._attempt:
            return
        self._player = play_attempt_pcm(
            self._attempt, SAMPLE_RATE, on_complete=self._on_playback_done)
        if self._player is None:
            self._set_status("Playback is unavailable on this device.", error=True)
            return
        self._play_btn.config(text="■ Stop")

    def _on_playback_done(self) -> None:
        try:
            self.after(0, self._stop_playback)
        except (tk.TclError, RuntimeError):
            pass

    def _stop_playback(self) -> None:
        player = self._player
        self._player = None
        if player is not None:
            try:
                player.stop()
            except Exception:
                pass
        try:
            self._play_btn.config(text="▶ My attempt")
        except tk.TclError:
            pass

    # ── judging ──────────────────────────────────────────────────────────────

    def _start_judge(self) -> None:
        if self._judge is None or not self._attempt:
            return
        self._stop_playback()
        self._phase = _JUDGING
        self._judge_generation += 1
        generation = self._judge_generation
        self._check_btn.state(["disabled"])
        self._record_btn.state(["disabled"])
        self._clear_verdict()
        self._set_status("Listening…")
        payload = self._attempt

        def worker() -> None:
            try:
                normalized = audio_effects.normalize_for_speech(payload, SAMPLE_RATE)
                verdict = self._judge(normalized)
            except Exception:
                verdict = None
            try:
                self.after(0, lambda: self._on_judged(generation, verdict))
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _on_judged(self, generation: int, verdict: Optional[SpeakingJudgment]) -> None:
        if generation != self._judge_generation:
            return
        self._phase = _RECORDED
        try:
            self._check_btn.state(["!disabled"])
            self._record_btn.state(["!disabled"])
        except tk.TclError:
            return
        if verdict is None:
            # When the recording was the problem, say that: "the check didn't come
            # back" sends the learner to look at their API key for a mic issue.
            hint = quality_hint(self._quality)
            self._set_status(hint or self._judge_failure_message(), error=True)
            return
        self._set_status("")
        self._render_verdict(verdict)
        if self._on_verdict is not None:
            self._on_verdict(verdict)

    @staticmethod
    def _judge_failure_message() -> str:
        from app.analysis import speaking_judge
        from app.api.gemini_service import is_gemini_quota_error
        reason = speaking_judge.last_failure_reason()
        if is_gemini_quota_error(reason):
            return ("The free daily quota for this model is used up. Wait for the "
                    "reset, or switch model/provider in Preferences.")
        return "The check did not come back. Try again in a moment."

    # ── rendering ────────────────────────────────────────────────────────────

    def _render_verdict(self, verdict: SpeakingJudgment) -> None:
        bg, fg = _OUTCOME_COLORS.get(verdict.outcome, ("#f3f4f6", "#374151"))
        self._verdict_frame.configure(bg=bg, highlightbackground="#e5e7eb",
                                      highlightthickness=1)
        self._verdict_frame.pack(fill=tk.X, pady=(6, 0))

        mark = "✓" if verdict.pass_ else "↻"
        label = _OUTCOME_LABELS.get(verdict.outcome, verdict.outcome)
        tk.Label(self._verdict_frame, text=f"{mark} {label}", bg=bg, fg=fg,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=8, pady=(6, 2))

        if verdict.heard_transcript.strip():
            # The heard line is the whole argument of the blind design: the learner
            # sees what a listener actually received, not a score for it.
            tk.Label(self._verdict_frame, text="Heard as:", bg=bg, fg=fg,
                     font=("Segoe UI", 8)).pack(anchor="w", padx=8)
            tk.Label(self._verdict_frame, text=f"“{verdict.heard_transcript}”",
                     bg=bg, fg=fg, font=("Segoe UI", 9, "bold"), wraplength=540,
                     justify=tk.LEFT).pack(anchor="w", padx=8, pady=(0, 2))

        for difference in verdict.critical_differences:
            expected = difference.get("expected") or ""
            heard = (difference.get("heard") or "").strip() or "not heard"
            tk.Label(self._verdict_frame, text=f"• {expected} → {heard}", bg=bg,
                     fg="#991b1b", font=("Segoe UI", 8), wraplength=540,
                     justify=tk.LEFT).pack(anchor="w", padx=12)

        if verdict.feedback.strip():
            tk.Label(self._verdict_frame, text=verdict.feedback, bg=bg, fg=fg,
                     font=("Segoe UI", 8), wraplength=540,
                     justify=tk.LEFT).pack(anchor="w", padx=8, pady=(2, 0))

        if verdict.focus_words:
            tk.Label(self._verdict_frame,
                     text="Focus: " + ", ".join(verdict.focus_words), bg=bg, fg=fg,
                     font=("Segoe UI", 8, "bold"), wraplength=540,
                     justify=tk.LEFT).pack(anchor="w", padx=8, pady=(2, 6))
        else:
            tk.Frame(self._verdict_frame, bg=bg, height=4).pack()

    def _clear_verdict(self) -> None:
        for child in self._verdict_frame.winfo_children():
            child.destroy()
        self._verdict_frame.pack_forget()

    def _set_status(self, text: str, error: bool = False) -> None:
        try:
            if not text:
                self._status.pack_forget()
                return
            self._status.config(text=text, fg="#dc2626" if error else "#6b7280")
            self._status.pack(fill=tk.X, pady=(4, 0))
        except tk.TclError:
            pass

    # ── teardown ─────────────────────────────────────────────────────────────

    def _on_destroy(self, event=None) -> None:
        if event is not None and event.widget is not self:
            return
        # A recorder left running holds the input device open for the whole app.
        self._judge_generation += 1
        try:
            self._recorder.cancel()
        except Exception:
            pass
        self._stop_playback()
