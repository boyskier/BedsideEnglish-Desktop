"""First-run guidance: one-time primers, empty-state copy, and a re-openable
"How it works" tour.

The app has many powerful surfaces; a brand-new user only needs a calm path to
their first successful voice session. Everything here is *additive* — no feature
is removed. Each one-time primer is gated on a saved setting so it shows once,
and every string is localizable via :func:`app.i18n.t` with an English default
(per project i18n conventions; locale JSONs stay English-only for now).
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk

from app.voice.mic_level import mic_level_from_rms, pcm16_rms
from app.voice.session_safety import QUIET_MIC_RMS_THRESHOLD
from app.db import queries
from app.i18n import t
from app.ui.widgets import ScrollableFrame


# ── plain-language hover tooltips ─────────────────────────────────────────────

class _Tooltip:
    """A tiny hover tooltip — used to explain jargon (Mistake Genome, stubborn,
    L1 interference) in plain English without cluttering the layout."""

    def __init__(self, widget: tk.Widget, text: str):
        self.widget = widget
        self.text = text
        self.tip = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _evt=None) -> None:
        if self.tip is not None or not self.text:
            return
        try:
            dpi = max(72, round(self.widget.winfo_fpixels("1i")))
            dpi_scale = dpi / 96.0
        except Exception:
            dpi_scale = 1.0

        try:
            x = self.widget.winfo_rootx() + int(12 * dpi_scale)
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + int(6 * dpi_scale)
        except Exception:
            return
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, justify=tk.LEFT, bg="#111827", fg="#f9fafb",
                 font=("Segoe UI", 8), wraplength=int(260 * dpi_scale),
                 padx=int(8 * dpi_scale), pady=int(5 * dpi_scale)).pack()

    def _hide(self, _evt=None) -> None:
        if self.tip is not None:
            try:
                self.tip.destroy()
            except Exception:
                pass
            self.tip = None


def attach_tooltip(widget: tk.Widget, text: str) -> None:
    """Attach a plain-language hover tooltip to ``widget``."""
    _Tooltip(widget, text)


# ── one-time gating ───────────────────────────────────────────────────────────

def seen(key: str) -> bool:
    """True if the one-time primer ``key`` has already been shown."""
    return queries.get_setting(key, "false") == "true"


def mark_seen(key: str) -> None:
    queries.set_setting(key, "true")


# Setting keys for the one-time primers.
KEY_AUDIO_PREFLIGHT = "coach_audio_preflight_done"
KEY_SESSION_TIP = "coach_session_tip_seen"
KEY_FEEDBACK_EXPLAINER = "coach_feedback_explainer_seen"
#: UI-17's banner priority queue (docs/parity/specs/UI-17.md §배너 우선순위 큐).
KEY_FIRST_COST_PRIMER = "coach_first_cost_primer_seen"
KEY_REMINDER_OPTIN = "coach_reminder_optin_seen"


# ── the six practice modes, in one plain sentence each ────────────────────────

def practice_modes() -> list[tuple[str, str, str]]:
    """(emoji, title, one-line description) for each practice surface.

    Used by the first-run dashboard intro and the Help → How it works tour so a
    newcomer can tell the modes apart without opening each tab."""
    return [
        ("🩺", t("modes.encounter_title", "Patient Encounter"),
         t("modes.encounter_desc",
           "Talk with an AI patient and take a history — the core daily practice.")),
        ("📋", t("modes.exam_title", "Exam & Diagnostic"),
         t("modes.exam_desc",
           "Timed OSCE / OET style stations, plus a baseline diagnostic.")),
        ("🎓", t("modes.teachback_title", "Lecture Teach-back"),
         t("modes.teachback_desc",
           "Explain a topic back to an AI tutor to sharpen clarity.")),
        ("💼", t("modes.interview_title", "Residency Interview"),
         t("modes.interview_desc",
           "Rehearse common residency interview questions out loud.")),
        ("☕", t("modes.lounge_title", "Free English Lounge"),
         t("modes.lounge_desc",
           "Low-pressure open conversation to build everyday fluency.")),
        ("🌍", t("modes.survival_title", "Survival English"),
         t("modes.survival_desc",
           "Random real-life situations, real accents, real speed — react like abroad.")),
        ("🛠", t("modes.custom_title", "Custom Scenario"),
         t("modes.custom_desc",
           "Describe any situation and practice it your way.")),
    ]


# ── audio pre-flight (headphones + quick mic check) ───────────────────────────

def audio_preflight(parent: tk.Widget, dev_mode: bool = False) -> bool:
    """Show a one-time primer before the user's first real voice session.

    Returns True if the session should proceed, False if the user cancelled.
    In dev/demo mode (no real audio) this is a no-op that returns True. After
    the user confirms once, it never shows again.
    """
    backend = queries.get_setting("voice_backend", "gemini")
    if dev_mode or backend == "demo" or seen(KEY_AUDIO_PREFLIGHT):
        return True

    dlg = _AudioPreflightDialog(parent)
    parent.wait_window(dlg.win)
    if dlg.proceed:
        mark_seen(KEY_AUDIO_PREFLIGHT)
    return dlg.proceed


class _AudioPreflightDialog:
    """Modal: recommend headphones, offer a live mic check, then start."""

    _METER_SECONDS = 6.0
    # "We heard you" is the same judgement the live session makes when it
    # decides the microphone is dead, so it is the same number (LOG-36).
    _OK_PEAK = QUIET_MIC_RMS_THRESHOLD

    def __init__(self, parent: tk.Widget):
        self.proceed = False
        self._level = 0.0      # RMS written by the PortAudio thread
        self._peak = 0.0
        self._capture = None
        self._metering = False
        self._poll_id = None
        self._stop_at = 0.0

        self.win = tk.Toplevel(parent)
        self.win.title(t("preflight.title", "Before your first session"))
        try:
            dpi = max(72, round(parent.winfo_fpixels("1i")))
            self._dpi_scale = dpi / 96.0
        except Exception:
            self._dpi_scale = 1.0

        from app.ui import dialogs
        self.win.resizable(True, True)
        dialogs.place_window(self.win, parent, 520, 520, scale=self._dpi_scale)
        self.win.grab_set()
        self.win.protocol("WM_DELETE_WINDOW", self._cancel)

        header = tk.Frame(self.win, bg="#1e40af")
        header.pack(fill=tk.X)
        tk.Label(header, text=t("preflight.title", "Before your first session"),
                 font=("Segoe UI", 14, "bold"), bg="#1e40af", fg="#ffffff").pack(
            anchor="w", padx=int(20 * self._dpi_scale), pady=int(14 * self._dpi_scale))

        nav = tk.Frame(self.win, bg="#ffffff")
        nav.pack(side=tk.BOTTOM, fill=tk.X, padx=int(22 * self._dpi_scale), pady=int(16 * self._dpi_scale))
        ttk.Button(nav, text=t("preflight.cancel", "Cancel"), command=self._cancel).pack(side=tk.LEFT)
        tk.Button(nav, text=t("preflight.start", "Start my first session →"),
                  font=("Segoe UI", 10, "bold"), bg="#10b981", fg="#ffffff",
                  activebackground="#059669", relief=tk.FLAT, cursor="hand2",
                  padx=int(12 * self._dpi_scale), pady=int(6 * self._dpi_scale), command=self._start).pack(side=tk.RIGHT)

        sf = ScrollableFrame(self.win, bg="#ffffff")
        sf.pack(fill=tk.BOTH, expand=True, padx=int(22 * self._dpi_scale), pady=int(16 * self._dpi_scale))
        body = sf.scrollable_frame

        # 1. Headphones — the single biggest first-session quality fix.
        tk.Label(body, text=t("preflight.headphones_title", "🎧  Please wear headphones"),
                 font=("Segoe UI", 11, "bold"), bg="#ffffff", fg="#111827").pack(anchor="w")
        tk.Label(body, text=t("preflight.headphones_body",
                              "Without headphones, your microphone picks up the AI's voice "
                              "from your speakers and the AI starts replying to itself. "
                              "Headphones (or earbuds) prevent this."),
                 font=("Segoe UI", 9), bg="#ffffff", fg="#374151",
                 wraplength=int(450 * self._dpi_scale), justify=tk.LEFT).pack(anchor="w", pady=(int(2 * self._dpi_scale), int(14 * self._dpi_scale)))

        # 2. Quick mic check.
        tk.Label(body, text=t("preflight.mic_title", "🎤  Quick microphone check"),
                 font=("Segoe UI", 11, "bold"), bg="#ffffff", fg="#111827").pack(anchor="w")
        tk.Label(body, text=t("preflight.mic_body",
                              "Click Test, then talk for a few seconds. The bar should move "
                              "when you speak."),
                 font=("Segoe UI", 9), bg="#ffffff", fg="#374151",
                 wraplength=int(450 * self._dpi_scale), justify=tk.LEFT).pack(anchor="w", pady=(int(2 * self._dpi_scale), int(6 * self._dpi_scale)))

        meter_row = tk.Frame(body, bg="#ffffff")
        meter_row.pack(fill=tk.X, pady=(0, int(2 * self._dpi_scale)))
        self._test_btn = ttk.Button(meter_row, text=t("preflight.test_btn", "Test microphone"),
                                    command=self._toggle_test)
        self._test_btn.pack(side=tk.LEFT)
        self._meter = ttk.Progressbar(meter_row, maximum=100, mode="determinate")
        self._meter.pack(side=tk.LEFT, padx=(int(10 * self._dpi_scale), 0), fill=tk.X, expand=True)

        self._mic_status = tk.Label(body, text="", font=("Segoe UI", 9, "bold"),
                                    bg="#ffffff", fg="#6b7280")
        self._mic_status.pack(anchor="w", pady=(int(4 * self._dpi_scale), int(14 * self._dpi_scale)))

        # 3. What happens next — primes the in-session controls.
        tk.Label(body, text=t("preflight.flow_title", "▶  What happens next"),
                 font=("Segoe UI", 11, "bold"), bg="#ffffff", fg="#111827").pack(anchor="w")
        tk.Label(body, text=t("preflight.flow_body",
                              "When the session starts and you see “🎤 Listening…”, just speak "
                              "naturally — there is no push-to-talk. When you are done, click "
                              "“■ End & Analyze” to get your scored feedback."),
                 font=("Segoe UI", 9), bg="#ffffff", fg="#374151",
                 wraplength=int(450 * self._dpi_scale), justify=tk.LEFT).pack(anchor="w", pady=(int(2 * self._dpi_scale), 0))

    # — mic meter —
    def _toggle_test(self) -> None:
        if self._metering:
            self._stop_meter()
        else:
            self._start_meter()

    def _start_meter(self) -> None:
        from app.voice.audio_io import (
            AudioCapture, resolve_input_device, sounddevice_available,
        )
        if not sounddevice_available():
            self._mic_status.config(
                text=t("preflight.no_sounddevice",
                       "Audio library not installed — skipping the mic test is fine."),
                fg="#b45309")
            return
        try:
            device = resolve_input_device(queries.get_setting("input_device", ""))
            self._peak = 0.0
            self._level = 0.0
            self._capture = AudioCapture(self._on_chunk, 16000, device=device)
            self._capture.start()
        except Exception as exc:
            self._mic_status.config(
                text=t("preflight.mic_error", "Could not open microphone: {err}", err=str(exc)),
                fg="#b91c1c")
            self._capture = None
            return
        self._metering = True
        import time
        self._stop_at = time.monotonic() + self._METER_SECONDS
        self._test_btn.config(text=t("preflight.stop_btn", "Stop"))
        self._mic_status.config(text=t("preflight.listening", "Listening… talk now"), fg="#1d4ed8")
        self._poll_meter()

    def _on_chunk(self, data: bytes) -> None:  # PortAudio thread — no tk here
        rms = pcm16_rms(data)
        if rms:
            self._level = rms
            if rms > self._peak:
                self._peak = rms

    def _poll_meter(self) -> None:
        if not self._metering:
            return
        import time
        # The shared meter curve (ledger LOG-36). This bar used to be linear and
        # full at RMS 3000 while every other meter in the app used the sqrt
        # curve — so a learner learned "the bar fills, my mic is fine" here and
        # then watched the same voice half-fill the meter in a real session.
        pct = mic_level_from_rms(self._level) * 100.0
        try:
            self._meter["value"] = pct
        except Exception:
            pass
        if time.monotonic() >= self._stop_at:
            self._stop_meter()
            return
        self._poll_id = self.win.after(100, self._poll_meter)

    def _stop_meter(self) -> None:
        self._metering = False
        if self._poll_id is not None:
            try:
                self.win.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            self._capture = None
        try:
            self._meter["value"] = 0
        except Exception:
            pass
        self._test_btn.config(text=t("preflight.test_btn", "Test microphone"))
        if self._peak >= self._OK_PEAK:
            self._mic_status.config(
                text=t("preflight.mic_ok", "✓ Microphone works — we heard you."), fg="#16a34a")
        elif self._peak > 0:
            self._mic_status.config(
                text=t("preflight.mic_quiet",
                       "We barely heard you. Check your input device in Preferences, "
                       "then try again."),
                fg="#b45309")

    def _start(self) -> None:
        self._stop_meter()
        self.proceed = True
        self.win.destroy()

    def _cancel(self) -> None:
        self._stop_meter()
        self.proceed = False
        self.win.destroy()


# ── in-session first-time tip ─────────────────────────────────────────────────

def first_session_tip(typed_demo: bool = False) -> str | None:
    """One-line in-session coaching shown once, or None if already seen.

    The caller prints this into the transcript as a system message at the start
    of the first session, then we mark it seen so it never repeats. Typed Demo
    gets input instructions instead of microphone instructions.
    """
    if seen(KEY_SESSION_TIP):
        return None
    mark_seen(KEY_SESSION_TIP)
    if typed_demo:
        return t(
            "coach.session_tip_typed",
            "Tip: type your reply below and press Enter or Send. "
            "Click ‘End & Analyze’ whenever you are ready for feedback.",
        )
    return t("coach.session_tip",
             "Tip: when you see “🎤 Listening…”, just speak naturally. "
             "Click “■ End & Analyze” whenever you are ready for feedback.")


def opening_scaffold_line(patient_name: str | None) -> str:
    """The model opening line for UI-18's Opening Scaffold card — a literal
    sentence the learner can say (or hear via TTS) the moment the mic opens
    on an empty transcript.

    Android's ``Coach.openingScaffoldLine`` parses the greeting name out of a
    display label formatted as "Chief complaint — Patient label (age/sex)".
    The desktop case dict already carries ``patient_name`` as its own field,
    so this reads that directly instead of re-deriving it from a label string
    that is a view-layer artifact, not part of the case schema.
    """
    name = (patient_name or "").strip()
    if not name:
        name = t("coach.opening_scaffold.fallback_name", "there")
    return t("coach.opening_scaffold.greeting",
             "Hello {name}, I'm your doctor today. What brings you in?",
             name=name)


# ── re-openable 'How it works' tour ───────────────────────────────────────────

def how_it_works(parent: tk.Widget) -> None:
    """A calm overview of the workflow and the practice modes. Re-openable from
    Help, and reused as the first-run dashboard intro."""
    win = tk.Toplevel(parent)
    win.title(t("tour.title", "How MedVoiceTrainer works"))
    try:
        dpi = max(72, round(win.winfo_fpixels("1i")))
        dpi_scale = dpi / 96.0
    except Exception:
        dpi_scale = 1.0

    from app.ui import dialogs
    win.resizable(True, True)
    dialogs.place_window(win, parent, 560, 600, scale=dpi_scale)
    win.grab_set()

    header = tk.Frame(win, bg="#1e40af")
    header.pack(fill=tk.X)
    tk.Label(header, text=t("tour.title", "How MedVoiceTrainer works"),
             font=("Segoe UI", 14, "bold"), bg="#1e40af", fg="#ffffff").pack(
        anchor="w", padx=int(20 * dpi_scale), pady=int(14 * dpi_scale))

    tk.Button(win, text=t("tour.close", "Got it"),
              font=("Segoe UI", 10, "bold"), bg="#3b82f6", fg="#ffffff",
              activebackground="#2563eb", relief=tk.FLAT, cursor="hand2",
              padx=int(16 * dpi_scale), pady=int(6 * dpi_scale), command=win.destroy).pack(side=tk.BOTTOM, pady=int(16 * dpi_scale))

    sf = ScrollableFrame(win, bg="#ffffff")
    sf.pack(fill=tk.BOTH, expand=True, padx=int(22 * dpi_scale), pady=int(16 * dpi_scale))
    body = sf.scrollable_frame

    tk.Label(body, text=t("tour.loop_title", "The practice loop"),
             font=("Segoe UI", 11, "bold"), bg="#ffffff", fg="#111827").pack(anchor="w")
    for step in [
        t("tour.loop_1", "1.  Pick a case, or just press “Start Now” on the Dashboard."),
        t("tour.loop_2", "2.  Speak with the AI in English — no typing, no push-to-talk."),
        t("tour.loop_3", "3.  Press “End & Analyze” to get scored feedback and fixes."),
        t("tour.loop_4", "4.  Your mistakes are saved and resurface later for review."),
    ]:
        tk.Label(body, text=step, font=("Segoe UI", 9), bg="#ffffff", fg="#374151",
                 wraplength=int(480 * dpi_scale), justify=tk.LEFT).pack(anchor="w", padx=int(8 * dpi_scale), pady=1)

    ttk.Separator(body, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=int(12 * dpi_scale))

    tk.Label(body, text=t("tour.modes_title", "Ways to practice"),
             font=("Segoe UI", 11, "bold"), bg="#ffffff", fg="#111827").pack(anchor="w")
    tk.Label(body, text=t("tour.modes_sub",
                          "More modes unlock after your first session — start with Patient "
                          "Encounter."),
             font=("Segoe UI", 8), bg="#ffffff", fg="#6b7280",
             wraplength=int(480 * dpi_scale), justify=tk.LEFT).pack(anchor="w", pady=(0, int(6 * dpi_scale)))
    for emoji, title, desc in practice_modes():
        row = tk.Frame(body, bg="#ffffff")
        row.pack(fill=tk.X, anchor="w", pady=2)
        tk.Label(row, text=emoji, font=("Segoe UI", 12), bg="#ffffff").pack(side=tk.LEFT)
        col = tk.Frame(row, bg="#ffffff")
        col.pack(side=tk.LEFT, padx=(int(8 * dpi_scale), 0), fill=tk.X, expand=True)
        tk.Label(col, text=title, font=("Segoe UI", 9, "bold"), bg="#ffffff",
                 fg="#111827", anchor="w").pack(anchor="w")
        tk.Label(col, text=desc, font=("Segoe UI", 8), bg="#ffffff", fg="#6b7280",
                 wraplength=int(440 * dpi_scale), justify=tk.LEFT).pack(anchor="w")
