"""
Shared session control UI used by EncounterTab, InterviewTab, and CustomTab.
Provides: transcript display, start/stop controls, timer, mic indicator,
queue polling, and the full session lifecycle.
"""
import array
import asyncio
import copy
import json
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
from typing import Optional
import wave

import config
from app.analysis.safety_disclaimer_filter import strip as strip_disclaimer
from app.analysis import score_scale
from app.db import queries
from app.i18n import t
from app.ui import widgets
from app.ui.voice_waveform import VoiceWaveform
from app.voice import learner_audio_store
from app.voice import scene_transition
from app.voice.mic_level import mic_level_from_rms, pcm16_rms
from app.voice.scene_transition import NARRATOR_ROLE
from app.voice.session_safety import QUIET_MIC_RMS_THRESHOLD
from app.voice.gemini_client import SEND_TIMEOUT_SECONDS as _GEMINI_SEND_TIMEOUT_SECONDS


PATIENT_BG = "#dbeafe"   # blue-50
USER_BG    = "#dcfce7"   # green-50
SYSTEM_BG  = "#fef9c3"   # yellow-50
ERROR_BG   = "#fee2e2"   # red-50


class SessionBase:
    """Base class mixed into each tab frame. Not a tk.Frame itself."""

    SHOW_PHASE_TRACKER = False
    # Must stay comfortably above gemini_client's own SEND_TIMEOUT_SECONDS —
    # end_input_turn() is allowed that long to actually fail before this
    # watchdog gives up on it. If this were shorter (or equal), a turn-end
    # send that's merely slow (not dead) would trip a false "no response"
    # warning while the real send was still legitimately in flight.
    TURN_END_DISPATCH_TIMEOUT_MS = int(_GEMINI_SEND_TIMEOUT_SECONDS * 1000) + 3000
    TURN_RESPONSE_TIMEOUT_MS = 12000
    # When the voice client observed no local speech since the last turn, a
    # manual Send turn usually has nothing for the model to answer — fail fast
    # with a targeted hint instead of a 12 s dead wait.
    TURN_RESPONSE_NO_SPEECH_TIMEOUT_MS = 5000

    # How long the echo mute persists after the AI playback buffer empties:
    # covers the output device's own latency (audio still physically playing)
    # and bridges brief mid-turn network underruns. Class-level defaults so
    # tests building SessionBase via __new__ inherit them.
    _AI_ECHO_TAIL_SEC = 0.25
    _ai_output_last_audible = 0.0
    _turn_wait_local_activity = True

    # While the AI is speaking, poll tighter than the normal QUEUE_POLL_MS so
    # the "Listening…" bar flips green within a tick or two of the mic
    # actually unmuting (see _ai_output_audible) instead of lagging behind it
    # by up to a full 100 ms poll period — a gap that reads as "is this even
    # live?" to a student who doesn't know the mic already unmuted.
    _SPEAKING_POLL_MS = 30

    def __init__(self, parent_frame: tk.Frame, dev_mode: bool = False):
        self.parent_frame = parent_frame
        self.dev_mode = dev_mode

        self._ui_queue: queue.Queue = queue.Queue()
        self._voice_client = None
        self._voice_thread: Optional[threading.Thread] = None
        self._voice_loop: Optional[asyncio.AbstractEventLoop] = None

        self._session_id: Optional[int] = None
        self._transcript: list[dict] = []
        self._running = False
        # Picker state remains editable UI state; these are the authoritative
        # per-session inputs captured after all prompt-time choices resolve.
        self._active_snapshot_session_id: Optional[int] = None
        self._active_case_snapshot: Optional[dict] = None
        self._active_eval_snapshot: Optional[dict] = None
        self._active_prompt_snapshot: Optional[str] = None
        self._audio_capture = None
        self._audio_player = None
        self._start_time: Optional[float] = None
        self._timer_after_id = None
        self._time_limit_secs: Optional[int] = None
        self._time_up_notified = False
        self._mic_state = "idle"
        self._mic_level = 0.0       # RMS of the latest mic chunk (PortAudio thread writes)
        self._mic_peak = 0.0        # session peak, for the "mic seems dead" warning
        self._low_mic_warned = False
        # UI-18 turn-state machine inputs the desktop can actually produce —
        # see app/analysis/turn_state.py's module docstring for why this is a
        # set of tracked booleans rather than a formal connection-state enum.
        # USER_PAUSED has no desktop equivalent (no separate pause control;
        # `_user_muted` covers "the learner stopped the mic on purpose") so it
        # stays permanently False — a documented, deliberate simplification.
        self._user_muted = False
        self._mic_hardware_available = True
        self._reconnecting = False
        self._connection_failed = False
        self._opening_scaffold_card = None
        self._active_voice_backend = (
            "mock" if dev_mode else queries.get_setting("voice_backend", "gemini")
        )
        self._active_voice_model = ""  # set once the provider reports one (below)
        self._speed_plan = None
        self._pending_speed_plan = None
        # Exact per-response voice usage, accumulated across the session.
        self._voice_usage = None
        self._ai_audio_turn_active = False
        self._turn_wait_request_id: Optional[int] = None
        self._turn_wait_after_id = None
        self._turn_wait_phase: Optional[str] = None
        self._turn_wait_started_at: Optional[float] = None
        self._turn_request_seq = 0
        self._speed_provider_after_id = None
        self._buffered_ai_audio = bytearray()
        self._typed_demo = False

        # Case-authored investigation state.  The four lists mirror Android's
        # Available / Orderable / Results available / Reviewed sections.
        self._available_results = []
        self._authored_investigation_events = []
        self._pending_investigation_events = []
        self._revealed_investigation_events = []
        self._investigation_window = None

        # Pronunciation audio buffer — filled by PortAudio thread, capped at ~6 MB
        # (~3 min of 16 kHz PCM16) to stay within Gemini's inline audio limit.
        self._pron_audio_buffer: bytearray = bytearray()
        self._turn_audio_buffer: bytearray = bytearray()
        _MAX_PRON_BYTES = 6 * 1024 * 1024
        self._pron_audio_max = _MAX_PRON_BYTES

        # LOG-04 turn wiring (Android SessionAudioCapture). Each learner turn is
        # spooled to its own WAV so a finding can name the turn it came from; the
        # whole-session buffer above stays as the fallback for sessions where the
        # gate rejected everything. Written on the Tk thread only (the transcript
        # handler), so plain dicts are enough.
        self._pron_capture_enabled = False
        self._pron_turn_files: dict[int, str] = {}
        self._pron_quality_warnings: dict[int, str] = {}

        # These must be set by subclass before _build_session_ui is called
        self.mode: str = "encounter"
        self.current_case: Optional[dict] = None
        self.current_eval: Optional[dict] = None
        self.phase_tracker = None

        # Phase tracking state variables
        self._blink_state: bool = False
        self._current_ui_phase: int = -1
        self._phase_start_times: dict = {}

        # Survival "Advanced Beta" scene transitions (ledger UI-30 / LOG-13).
        # Every ordinary session leaves these at their initial values forever —
        # the chip/relay-card/return-bar frames are built but stay pack_forget()
        # unless a scene-transition event actually arrives.
        self._scene_transition: Optional[dict] = None  # the pending proposal (parsed from the event)
        self._scene_transition_deadline: Optional[float] = None  # time.time() the chip auto-declines at
        self._scene_transition_after_id = None  # root.after handle driving the countdown bar
        self._relay_fact_card: Optional[dict] = None  # {"place", "facts", "awaiting_return"}
        self._pending_relay_proposal: Optional[dict] = None  # accepted solo errand, response deferred
        self._scene_character_role: Optional[str] = None  # non-None while away with a stand-in
        self._scene_original_prompt: Optional[str] = None  # retained system prompt, for the return trip
        self._scene_previous_role: str = ""  # who the learner was with before any switch


    # ── Build shared UI (call from subclass) ─────────────────────────────────

    def _phase_tracker_enabled(self) -> bool:
        return bool(getattr(self, "SHOW_PHASE_TRACKER", False))

    def _build_session_ui(self, container: tk.Frame) -> None:
        """Build transcript + controls area into container."""
        # Controls bar — always visible at the bottom, outside the resizable
        # area. White surface + hairline outline; the two session-lifecycle
        # actions carry brand colors so the next click is obvious.
        from app.ui import theme as _theme
        ctrl_frame = tk.Frame(container, bg="#ffffff", relief=tk.FLAT, bd=0,
                              highlightbackground="#e5e7eb", highlightthickness=1)
        ctrl_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=6, pady=(2, 4))
        # Stashed so a mixin (e.g. OpenBookSessionMixin's pinned HUD strip)
        # can insert a sibling frame directly above the control row.
        self._ctrl_frame = ctrl_frame
        self._session_container = container

        # Two rows: what you can do (start, end, send turn, mode extras) and
        # what is happening (timer, turn state, mic, AI speed). In one row the
        # status text was clipped at the right edge on a normal laptop width.
        actions = tk.Frame(ctrl_frame, bg="#ffffff")
        actions.pack(fill=tk.X)
        status = tk.Frame(ctrl_frame, bg="#ffffff")
        status.pack(fill=tk.X)
        self._ctrl_actions = actions
        self._ctrl_status = status

        from app.i18n import t
        self._start_btn = ttk.Button(actions, text=t("session.start_btn", "● Start"),
                                     style=_theme.SUCCESS_BUTTON, command=self._on_start)
        self._start_btn.pack(side=tk.LEFT, padx=6, pady=6)

        self._stop_btn = ttk.Button(actions, text=t("session.end_btn", "■ End & Analyze"),
                                    style=_theme.PRIMARY_BUTTON,
                                    command=self._open_end_session_sheet, state=tk.DISABLED)
        self._stop_btn.pack(side=tk.LEFT, padx=4, pady=6)

        self._turn_end_btn = ttk.Button(
            actions,
            text=t("session.turn_end_btn", "Send turn  [Space]"),
            command=self._on_manual_turn_end,
            state=tk.DISABLED,
        )
        self._turn_end_btn.pack(side=tk.LEFT, padx=4, pady=6)
        container.winfo_toplevel().bind("<space>", self._on_manual_turn_end_key, add="+")

        self._investigation_btn = ttk.Button(
            actions,
            text=t("investigation.sheet_button", "🧪 Tests & results"),
            command=self._open_investigation_results,
        )

        self._add_extra_controls(actions)

        self._timer_label = ttk.Label(status, text=t("session.timer", "⏱ {time}", time="00:00"), style="Status.TLabel")
        self._timer_label.pack(side=tk.LEFT, padx=10)
        self._timer_label.pack_forget()  # hidden until session starts

        # UI-18 — the 8-state turn badge, additive alongside `_mic_label` (which
        # keeps its richer free-text detail, e.g. the live level bar). A single
        # tk.Label re-rendered by `_refresh_turn_badge`, not per-state widgets.
        self._turn_badge_label = ttk.Label(status, text="", style="Status.TLabel")
        self._turn_badge_label.pack(side=tk.LEFT, padx=(6, 0))

        self._mute_btn = ttk.Button(
            status, text=t("session.mute_btn", "🔇 Mute"),
            command=self._toggle_user_mute, state=tk.DISABLED)
        self._mute_btn.pack(side=tk.LEFT, padx=4)

        self._mic_label = ttk.Label(status, text=t("session.mic_idle", "🎤 Idle"), style="Status.TLabel")
        self._mic_label.pack(side=tk.LEFT, padx=4)

        # UI-12 — live mic level bars (`VoiceWaveform.kt`). Packed only while
        # it's the learner's turn (§진입점: turnState == YOUR_TURN), same as
        # Android; hidden the rest of the time rather than shown flat, since
        # "not the learner's turn" and "learner's turn but silent" are
        # different states and only the second one should read as a flatline.
        self._mic_waveform = VoiceWaveform(status, width=90, height=20)

        if self.dev_mode:
            dev_badge = ttk.Label(status, text=t("session.dev_mode", "[DEV MODE]"), foreground="red", style="Status.TLabel")
            dev_badge.pack(side=tk.RIGHT, padx=8)

        # AI voice speed dial — pitch-preserving client-side time-stretch of the
        # AI's speech (0.5× = half speed, 2.5× = extreme challenge). Works live mid-session
        # and independently of the prompt-level "AI speaking pace" preference,
        # so the learner always has a guaranteed listening-speed control.
        self._speed_frame = speed_frame = tk.Frame(status, bg="#ffffff")
        speed_frame.pack(side=tk.RIGHT, padx=8)
        saved_speed = self._current_playback_speed()
        self._speed_var = tk.DoubleVar(value=saved_speed)
        self._speed_save_after_id = None
        tk.Label(speed_frame, text=t("session.ai_speed", "🔊 AI speed"),
                 bg="#ffffff", font=("Segoe UI", 8), foreground="#6b7280").pack(side=tk.LEFT)
        speed_scale = ttk.Scale(
            speed_frame, from_=0.5, to=2.5, orient=tk.HORIZONTAL,
            variable=self._speed_var, length=90,
            command=self._on_playback_speed_change,
        )
        speed_scale.pack(side=tk.LEFT, padx=(4, 2))
        self._speed_value_label = tk.Label(
            speed_frame, text=f"{saved_speed:.2f}×", bg="#ffffff",
            font=("Segoe UI", 8, "bold"), foreground="#374151", width=5, anchor="w",
        )
        self._speed_value_label.pack(side=tk.LEFT)
        # Subclasses may add a larger mirrored control. Keeping one list makes
        # both readouts update from either slider without duplicating DSP logic.
        self._speed_value_labels = [self._speed_value_label]

        # Phase Tracker Bar: encounter-only horizontal bar showing initiation,
        # HPI, PMH, Meds/Allergies, and Social/Family.
        self._phase_frame = None
        self._phase_widgets = []
        self._phase_title_labels = []
        self._phase_time_labels = []

        if self._phase_tracker_enabled():
            self._phase_frame = tk.Frame(container, bg="#ffffff", relief=tk.FLAT, bd=0,
                                         highlightbackground="#e5e7eb", highlightthickness=1)
            self._phase_frame.pack(side=tk.TOP, fill=tk.X, padx=6, pady=(4, 2))
            self._phase_frame.columnconfigure((0, 1, 2, 3, 4), weight=1)

            phase_keys = [
                ("phase.initiation", "1. Initiation"),
                ("phase.hpi", "2. HPI"),
                ("phase.pmh", "3. Past Medical"),
                ("phase.meds", "4. Meds & Allergies"),
                ("phase.social", "5. Social & Family")
            ]

            for i, (key, default) in enumerate(phase_keys):
                f = tk.Frame(self._phase_frame, bg="#f9fafb", highlightthickness=1, highlightbackground="#e5e7eb")
                f.grid(row=0, column=i, sticky="ew", padx=2, pady=4)

                title_lbl = tk.Label(f, text=t(key, default), bg="#f9fafb", fg="#9ca3af", font=("Segoe UI", 9, "bold"))
                title_lbl.pack(anchor="center", pady=(4, 1))

                time_lbl = tk.Label(f, text="--:--", bg="#f9fafb", fg="#9ca3af", font=("Segoe UI", 8))
                time_lbl.pack(anchor="center", pady=(0, 4))

                self._phase_widgets.append(f)
                self._phase_title_labels.append(title_lbl)
                self._phase_time_labels.append(time_lbl)

        # Initial draw for idle state
        self._current_ui_phase = -1
        self._phase_start_times = {}
        if self._phase_tracker_enabled():
            self._tick_phase_tracker()

        # Layout: outer vertical paned (aids section | transcript)
        # Aids section: horizontal paned (left col | right col)
        # Left col: vertical paned (checklist | phrase helper)
        # Right col: vertical paned (answer sheet | guided script) — added by EncounterTab
        # All sashes are user-draggable for full size and position control.
        self._session_paned = ttk.PanedWindow(container, orient=tk.VERTICAL)
        self._session_paned.pack(fill=tk.BOTH, expand=True, padx=6, pady=(4, 2))


        # Aids section: horizontal split — left aids | right aids (encounter only)
        self._aids_paned = ttk.PanedWindow(self._session_paned, orient=tk.HORIZONTAL)
        self._session_paned.add(self._aids_paned, weight=1)

        # Left column: checklist on top, phrase helper below
        self._left_aids_paned = ttk.PanedWindow(self._aids_paned, orient=tk.VERTICAL)
        self._aids_paned.add(self._left_aids_paned, weight=1)

        # Checklist pane (always present; collapses to header height when closed)
        self._checklist_frame = tk.Frame(self._left_aids_paned, bg="#f0f4ff", relief=tk.FLAT, bd=0,
                                         highlightbackground="#dbe3f8", highlightthickness=1)
        self._left_aids_paned.add(self._checklist_frame, weight=0)
        self._checklist_visible = tk.BooleanVar(value=False)
        cl_header = tk.Frame(self._checklist_frame, bg="#f0f4ff")
        cl_header.pack(fill=tk.X)
        self._cl_toggle_btn = tk.Button(
            cl_header, text=t("session.pre_checklist_label", "▶ Pre-session Checklist"), font=("Segoe UI", 9, "bold"),
            bg="#f0f4ff", relief=tk.FLAT, anchor="w",
            command=self._toggle_checklist,
        )
        self._cl_toggle_btn.pack(fill=tk.X, padx=6, pady=2)
        self._cl_items_frame = tk.Frame(self._checklist_frame, bg="#f0f4ff")

        # Phrase Helper pane (optional; added/removed by refresh_phrase_helper)
        self._build_phrase_helper(self._left_aids_paned)

        # Transcript — fills remaining vertical space below the aids section
        transcript_frame = tk.Frame(self._session_paned)
        self._transcript_container = transcript_frame
        self._session_paned.add(transcript_frame, weight=1)

        # Analysis progress bar — shown only while analysis is running.
        # UI-18 AnalyzingScreen: an accumulating checklist (each _status()
        # call appends a line, done ones get a check), a reassurance that the
        # transcript survives even if this window/app closes, and the two
        # normal-path actions (error path instead shows _show_retry_analysis).
        self._analysis_progress_frame = tk.Frame(transcript_frame, bg="#eff6ff", relief=tk.FLAT, bd=0,
                                                 highlightbackground="#bfdbfe", highlightthickness=1)
        self._analysis_status_var = tk.StringVar(value="")
        tk.Label(
            self._analysis_progress_frame, textvariable=self._analysis_status_var,
            bg="#eff6ff", font=("Segoe UI", 9), foreground="#1d4ed8", anchor="w",
            justify=tk.LEFT,
        ).pack(fill=tk.X, padx=8, pady=(4, 0))
        self._analysis_progressbar = ttk.Progressbar(
            self._analysis_progress_frame, mode="indeterminate", length=400,
        )
        self._analysis_progressbar.pack(fill=tk.X, padx=8, pady=(2, 4))
        tk.Label(
            self._analysis_progress_frame,
            text=t("session.analysis_survives_close",
                   "If this window or the app closes, your saved transcript "
                   "resumes in History — nothing is lost."),
            bg="#eff6ff", font=("Segoe UI", 8), foreground="#3b82f6", anchor="w",
        ).pack(fill=tk.X, padx=8, pady=(0, 4))
        self._analysis_action_row = tk.Frame(self._analysis_progress_frame, bg="#eff6ff")
        self._analysis_action_row.pack(fill=tk.X, padx=8, pady=(0, 6))
        ttk.Button(
            self._analysis_action_row, text=t("session.analysis_continue_bg", "Continue in background"),
            command=self._hide_analysis_progress,
        ).pack(side=tk.LEFT)
        ttk.Button(
            self._analysis_action_row, text=t("session.analysis_skip", "Skip (keep transcript)"),
            command=self._skip_analysis,
        ).pack(side=tk.LEFT, padx=(6, 0))
        self._analysis_running = False
        self._analysis_skip_requested = False
        # UI-26 session-completion-ownership guard: bumped every time a new
        # session actually starts running (see _set_session_running). An
        # analysis worker captures this value at dispatch time and compares
        # it against the live value when its result arrives, so a session
        # that took long enough to be superseded by a new one never pops its
        # feedback window over the new session's live screen.
        self._session_generation = 0

        self._build_scene_transition_widgets(transcript_frame, theme=_theme)

        self._transcript_text = tk.Text(
            transcript_frame, state=tk.DISABLED, wrap=tk.WORD,
            font=("Segoe UI", 10), bg="#ffffff", relief=tk.FLAT,
            selectbackground="#93c5fd",
        )
        scrollbar = ttk.Scrollbar(transcript_frame, command=self._transcript_text.yview)
        self._transcript_text.configure(yscrollcommand=self._on_transcript_scroll)
        self._transcript_autoscroll = True
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self._transcript_text.pack(fill=tk.BOTH, expand=True)
        self._transcript_scrollbar = scrollbar
        # Bind mouse wheel to detect manual scrolling (Windows)
        self._transcript_text.bind("<MouseWheel>", self._on_transcript_mousewheel)
        self._transcript_text.bind("<Button-4>", self._on_transcript_mousewheel)
        self._transcript_text.bind("<Button-5>", self._on_transcript_mousewheel)

        self._transcript_text.tag_configure("patient", background=PATIENT_BG, lmargin1=8, lmargin2=8, spacing3=4)
        self._transcript_text.tag_configure("user", background=USER_BG, lmargin1=8, lmargin2=8, spacing3=4)
        self._transcript_text.tag_configure("system", background=SYSTEM_BG, lmargin1=4, lmargin2=4, spacing3=2)
        self._transcript_text.tag_configure("error", background=ERROR_BG, lmargin1=4, lmargin2=4, spacing3=2)
        self._transcript_text.tag_configure("turn_label", font=("Segoe UI", 8, "bold"), foreground="#6b7280")
        # [SCENE CHANGE] stage-direction lines (ledger UI-30): a centered,
        # italic, background-free line inline in the transcript — not a
        # speech bubble like "patient"/"user", and not an app announcement
        # like "system".
        self._transcript_text.tag_configure(
            "narrator", font=("Segoe UI", 9, "italic"),
            foreground="#6b7280", justify=tk.CENTER, spacing1=2, spacing3=2)
        self._transcript_text.tag_configure(
            "placeholder_title", font=("Segoe UI", 13, "bold"),
            foreground="#9ca3af", justify=tk.CENTER, spacing3=6)
        self._transcript_text.tag_configure(
            "placeholder_body", font=("Segoe UI", 10),
            foreground="#9ca3af", justify=tk.CENTER, spacing3=4)
        self._build_investigation_result_prompt(transcript_frame)
        self._show_transcript_placeholder()

        # Typed-demo input bar — only shown in the keyless Demo (no mic). Built
        # here so the layout stays stable; _show/_hide_demo_input pack it on demand.
        self._demo_input_frame = tk.Frame(transcript_frame, bg="#eef2ff")
        self._demo_input_var = tk.StringVar()
        self._demo_input_entry = tk.Entry(
            self._demo_input_frame, textvariable=self._demo_input_var, font=("Segoe UI", 11)
        )
        self._demo_input_entry.bind("<Return>", lambda e: self._on_demo_submit())
        self._demo_input_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 4), pady=6)
        ttk.Button(
            self._demo_input_frame, text=t("demo.input_send", "Send ▶"),
            command=self._on_demo_submit,
        ).pack(side=tk.RIGHT, padx=(0, 8), pady=6)

        # A saved Demo backend is already enough to know that voice-only
        # controls do not apply, even before the first session starts. Keep the
        # Start action available, but remove the disabled manual-turn button and
        # audio-speed dial until a live backend is selected.
        self._set_typed_demo_controls(False)

        # UI-18: paint the initial "Connecting" badge immediately — otherwise
        # it stays blank until the first status/mute/session-state event.
        self._refresh_turn_badge()

    # ── AI playback speed dial ────────────────────────────────────────────────

    def _current_playback_speed(self) -> float:
        try:
            speed = float(queries.get_setting("playback_speed", "1.0"))
        except (TypeError, ValueError):
            speed = 1.0
        return min(2.5, max(0.5, speed))

    def _on_playback_speed_change(self, _value=None) -> None:
        speed = round(self._speed_var.get() * 20) / 20  # snap to 0.05 steps
        for label in getattr(self, "_speed_value_labels", [self._speed_value_label]):
            try:
                label.config(text=f"{speed:.2f}×")
            except Exception:
                pass
        from app.voice.capabilities import plan_playback_speed
        backend = getattr(
            self, "_active_voice_backend",
            "mock" if self.dev_mode else queries.get_setting("voice_backend", "gemini"),
        )
        plan = plan_playback_speed(backend, speed)
        self._on_speed_plan_changed(plan)
        if self.current_case is not None:
            self.current_case.update({
                "playback_speed": plan.requested,
                "provider_speed": plan.provider_speed,
                "local_speed": plan.local_speed,
                "experimental_speed": plan.experimental,
            })
        # Never split one utterance across two local algorithms. A drag during
        # AI speech is activated after audio_turn_done; OpenAI independently
        # queues its official server-side speed at response.done.
        if self._ai_audio_turn_active:
            self._pending_speed_plan = plan
        else:
            self._activate_speed_plan(plan)
        if backend == "openai":
            self._schedule_provider_speed_update(plan.provider_speed)
        # Persist after the drag settles rather than on every tick.
        if self._speed_save_after_id:
            self.parent_frame.after_cancel(self._speed_save_after_id)
        live_change = bool(getattr(self, "_running", False))
        self._speed_save_after_id = self.parent_frame.after(
            500, lambda: self._persist_playback_speed(speed, plan, live_change)
        )

    def _persist_playback_speed(
        self, speed: float, plan, record_live_event: bool | None = None,
    ) -> None:
        """Persist a settled speed change and its live-session evidence."""
        self._speed_save_after_id = None
        queries.set_setting("playback_speed", f"{speed:.2f}")
        if record_live_event is None:
            record_live_event = bool(getattr(self, "_running", False))
        if not record_live_event:
            return
        turns = getattr(self, "_transcript", []) or []
        last_turn = turns[-1].get("turn_index") if turns else None
        self._record_learning_event(
            "playback_speed_change",
            requested_speed=plan.requested,
            provider_speed=plan.provider_speed,
            local_speed=plan.local_speed,
            experimental=plan.experimental,
            after_turn_index=last_turn,
        )

    def _activate_speed_plan(self, plan) -> None:
        self._speed_plan = plan
        if self._audio_player is not None:
            try:
                # Legacy full-turn plans are stretched explicitly at flush.
                # Current Gemini plans use the low-latency stream stretcher.
                local_stream_speed = 1.0 if plan.buffer_full_turn else plan.local_speed
                self._audio_player.set_speed(local_stream_speed)
            except Exception:
                pass

    def _schedule_provider_speed_update(self, provider_speed: float) -> None:
        if self._speed_provider_after_id:
            try:
                self.parent_frame.after_cancel(self._speed_provider_after_id)
            except Exception:
                pass
        self._speed_provider_after_id = self.parent_frame.after(
            250, lambda speed=provider_speed: self._request_provider_speed(speed)
        )

    def _request_provider_speed(self, provider_speed: float) -> None:
        self._speed_provider_after_id = None
        # No hasattr probe: `request_output_speed` is on the VoiceClient contract
        # with a no-op default, so backends without server-side speed answer it
        # honestly instead of the caller guessing which ones can (ledger LOG-29f).
        if (self._voice_client is None
                or self._voice_loop is None or self._voice_loop.is_closed()):
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self._voice_client.request_output_speed(provider_speed),
                self._voice_loop,
            )
        except RuntimeError:
            pass

    def _show_demo_input(self) -> None:
        """Reveal the typed-demo input bar at the bottom of the transcript pane."""
        # `before` keeps the bar below the (expand=True) transcript text in the
        # packing order so the text doesn't starve it of space.
        self._demo_input_frame.pack(side=tk.BOTTOM, fill=tk.X, before=self._transcript_text)
        try:
            self._demo_input_entry.focus_set()
        except Exception:
            pass

    def _hide_demo_input(self) -> None:
        self._demo_input_frame.pack_forget()

    def _set_typed_demo_controls(self, active: bool) -> None:
        """Keep the session toolbar relevant to the current interaction mode.

        Typed Demo needs only End & Analyze plus its text-entry Send action.
        The disabled Start button, Gemini manual-turn action, and audio speed
        dial are misleading there. Live and developer modes retain the full
        toolbar, and Start is restored after a demo session finishes.
        """
        if active:
            self._start_btn.pack_forget()
            self._turn_end_btn.pack_forget()
            self._speed_frame.pack_forget()
            return

        if not self._start_btn.winfo_manager():
            self._start_btn.pack(
                side=tk.LEFT, padx=6, pady=6, before=self._stop_btn,
            )

        demo_backend = (
            not self.dev_mode
            and queries.get_setting("voice_backend", "gemini") == "demo"
        )
        if demo_backend:
            self._turn_end_btn.pack_forget()
            self._speed_frame.pack_forget()
            return

        if not self._turn_end_btn.winfo_manager():
            self._turn_end_btn.pack(
                side=tk.LEFT, padx=4, pady=6, after=self._stop_btn,
            )
        if not self._speed_frame.winfo_manager():
            self._speed_frame.pack(side=tk.RIGHT, padx=8)

    def _on_demo_submit(self) -> None:
        text = self._demo_input_var.get().strip()
        if not text or not self._running:
            return
        self._demo_input_var.set("")
        client = getattr(self, "_voice_client", None)
        if client is None:
            return
        # The typed-demo bar is only ever shown for a backend that accepts typed
        # turns, so a NotImplementedError here is a wiring bug worth surfacing
        # rather than a learner's sentence silently disappearing (LOG-29f).
        try:
            client.submit_user_text(text)
        except AttributeError:
            self._set_mic_status("listening", t(
                "session.typed_input_unsupported",
                "This backend cannot accept typed replies.",
            ))

    def _toggle_checklist(self) -> None:
        if self._checklist_visible.get():
            self._cl_items_frame.pack_forget()
            self._checklist_visible.set(False)
            self._cl_toggle_btn.config(text=t("session.pre_checklist_label", "▶ Pre-session Checklist"))
        else:
            self._populate_checklist()
            self._cl_items_frame.pack(fill=tk.BOTH, expand=True, padx=0, pady=(0, 4))
            self._checklist_visible.set(True)
            self._cl_toggle_btn.config(text=t("session.pre_checklist_expanded", "▼ Pre-session Checklist"))
        # Resize the checklist pane to fit content after layout settles
        self._checklist_frame.after(20, self._sync_checklist_sash)

    def _sync_checklist_sash(self) -> None:
        """Move the sash in _left_aids_paned so the checklist shows all its content."""
        paned = self._left_aids_paned
        if len(paned.panes()) < 2:
            return
        self._checklist_frame.update_idletasks()
        needed = self._checklist_frame.winfo_reqheight()
        total = paned.winfo_height()
        if total > 10:
            needed = min(needed, int(total * 0.65))
        paned.sashpos(0, max(needed, 28))

    def _populate_checklist(self) -> None:
        for w in self._cl_items_frame.winfo_children():
            w.destroy()
        self._cl_vars: list[tk.BooleanVar] = []

        if not self.current_eval:
            tk.Label(self._cl_items_frame, text=t("session.no_eval_template", "No eval template loaded."), bg="#f0f4ff",
                     font=("Segoe UI", 9), foreground="#6b7280").pack(anchor="w", padx=10, pady=6)
            return

        items = self.current_eval.get("checklist", [])
        for item in items:
            label = item.get("item", "")
            required = item.get("required", False)
            var = tk.BooleanVar(value=False)
            self._cl_vars.append(var)

            row = tk.Frame(self._cl_items_frame, bg="#f0f4ff")
            row.pack(fill=tk.X, padx=4, pady=1)

            indicator = tk.Label(row, text="★" if required else "◆",
                                 bg="#f0f4ff", font=("Segoe UI", 9),
                                 foreground="#b91c1c" if required else "#6366f1", width=2)
            indicator.pack(side=tk.LEFT, padx=(4, 0))

            cb = tk.Checkbutton(
                row, text=label, variable=var,
                bg="#f0f4ff", font=("Segoe UI", 9), anchor="w",
                selectcolor="#bbf7d0", activebackground="#e0e7ff",
                fg="#1e293b", cursor="hand2",
                command=lambda v=var, r=row, ind=indicator: self._on_cl_item_toggle(v, r, ind),
            )
            cb.pack(side=tk.LEFT, fill=tk.X, expand=True)

        if any(item.get("required") for item in items):
            tk.Label(self._cl_items_frame, text=t("session.required_optional_legend", "★ required  ◆ optional"),
                     bg="#f0f4ff", font=("Segoe UI", 8), foreground="#6b7280").pack(
                anchor="w", padx=8, pady=(4, 2))

    def _on_cl_item_toggle(self, var: tk.BooleanVar, row: tk.Frame, indicator: tk.Label) -> None:
        done = var.get()
        bg = "#dcfce7" if done else "#f0f4ff"
        fg = "#15803d" if done else "#1e293b"
        row.config(bg=bg)
        indicator.config(bg=bg, foreground=("#15803d" if done else
                                            ("#b91c1c" if indicator.cget("text") == "★" else "#6366f1")))
        for w in row.winfo_children():
            if isinstance(w, tk.Checkbutton):
                w.config(bg=bg, fg=fg, selectcolor="#bbf7d0", activebackground=bg)

    # ── Phrase Helper (beginner cue card) ─────────────────────────────────────

    _PH_TITLE = "💬 Phrase Helper — sample things you can say"
    _PH_TITLE_I18N = None  # Will be set lazily with t()

    def _build_phrase_helper(self, container: tk.Frame) -> None:
        self._phrase_bank_cache = None
        self._phrase_frame = tk.Frame(container, bg="#ecfdf5", relief=tk.FLAT, bd=0,
                                      highlightbackground="#a7f3d0", highlightthickness=1)
        # UI-20 Appendix C `phrasebook_enabled`: seeds the initial visibility
        # only — the beginner-case auto-expand logic in refresh_phrase_helper
        # still runs unchanged after this.
        self._phrase_visible = tk.BooleanVar(
            value=queries.get_setting("phrasebook_enabled", "false") == "true")
        header = tk.Frame(self._phrase_frame, bg="#ecfdf5")
        header.pack(fill=tk.X)
        from app.i18n import t
        ph_title = t("session.phrase_helper_title", "💬 Phrase Helper — sample things you can say")
        self._ph_toggle_btn = tk.Button(
            header, text="▶ " + ph_title, font=("Segoe UI", 9, "bold"),
            bg="#ecfdf5", relief=tk.FLAT, anchor="w", command=self._toggle_phrase_helper,
        )
        self._ph_toggle_btn.pack(fill=tk.X, padx=6, pady=2)

        self._ph_body = tk.Frame(self._phrase_frame, bg="#ecfdf5")
        self._ph_text = tk.Text(
            self._ph_body, wrap=tk.WORD, height=9, font=("Segoe UI", 10),
            bg="#ffffff", relief=tk.FLAT, padx=8, pady=6, cursor="arrow",
        )
        sb = ttk.Scrollbar(self._ph_body, command=self._ph_text.yview)
        self._ph_text.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._ph_text.pack(fill=tk.BOTH, expand=True)
        self._ph_text.tag_configure("case", font=("Segoe UI", 9, "bold"), foreground="#b45309", spacing1=4)
        self._ph_text.tag_configure("cat", font=("Segoe UI", 9, "bold"), foreground="#047857", spacing1=8)
        self._ph_text.tag_configure("phrase", font=("Segoe UI", 10), foreground="#111827", lmargin1=16, lmargin2=24)
        self._ph_text.tag_configure("hint", font=("Segoe UI", 8, "italic"), foreground="#6b7280", spacing1=6)

    def _load_phrase_bank(self) -> dict:
        if self._phrase_bank_cache is not None:
            return self._phrase_bank_cache
        try:
            with open(config.FOUNDATIONS_PHRASES_PATH, encoding="utf-8") as f:
                self._phrase_bank_cache = json.load(f)
        except Exception:
            self._phrase_bank_cache = {"categories": []}
        return self._phrase_bank_cache

    def _toggle_phrase_helper(self) -> None:
        ph_title = self._phrase_helper_title(self.current_case or {})
        if self._phrase_visible.get():
            self._ph_body.pack_forget()
            self._phrase_visible.set(False)
            self._ph_toggle_btn.config(text="▶ " + ph_title)
            if self._is_warmup_case(self.current_case):
                self._session_paned.pane(self._aids_paned, weight=0)
        else:
            self._ph_body.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 6))
            self._phrase_visible.set(True)
            self._ph_toggle_btn.config(text="▼ " + ph_title)
            self._session_paned.pane(self._aids_paned, weight=1)

    def _phrase_helper_title(self, case: dict) -> str:
        if self._is_warmup_case(case):
            return t(
                "session.warmup_helper_title",
                "Need an idea? Conversation starters",
            )
        return t(
            "session.phrase_helper_title",
            "💬 Phrase Helper — sample things you can say",
        )

    def _populate_phrase_helper(self, case: dict) -> None:
        txt = self._ph_text
        txt.config(state=tk.NORMAL)
        txt.delete("1.0", tk.END)
        warmup = self._is_warmup_case(case)
        suggested = case.get("suggested_questions") or []
        if suggested:
            heading = (
                t("session.conversation_starters", "★ Conversation starters — try one:\n")
                if warmup
                else t("session.patient_starters", "★ For this patient — try asking:\n")
            )
            txt.insert(tk.END, heading, "case")
            for s in suggested:
                txt.insert(tk.END, f"• {s}\n", "phrase")
        # Skill drills can supply their own cue-card categories; otherwise use
        # the shared encounter phrase bank.
        categories = case.get("phrase_categories")
        if categories is None:
            # The no-pressure welcome chat is not a clinical history. Its own
            # conversation starters are sufficient; appending the patient
            # phrase bank underneath would contradict that framing.
            categories = [] if warmup else self._load_phrase_bank().get("categories", [])
        for cat in categories:
            txt.insert(tk.END, f"{cat.get('name', '')}\n", "cat")
            for p in cat.get("phrases", []):
                txt.insert(tk.END, f"• {p}\n", "phrase")
        if not self.dev_mode and queries.get_setting("voice_backend", "gemini") == "demo":
            instruction = t(
                "session.type_line_instruction",
                "Type one to get started, then make it your own.",
            )
        elif warmup:
            instruction = t(
                "session.use_starter_instruction",
                "Use one if you want help getting the conversation moving.",
            )
        else:
            instruction = t(
                "session.read_line_instruction",
                "Read a line aloud to start, then make it your own.",
            )
        txt.insert(tk.END, "\n" + instruction + "\n", "hint")
        txt.config(state=tk.DISABLED)

    def refresh_phrase_helper(self) -> None:
        """Show the cue card for coaching/Foundations cases and for any case
        that ships its own phrase material (e.g. SBAR scaffolding); hide it
        otherwise."""
        if not hasattr(self, "_phrase_frame"):
            return
        case = self.current_case or {}
        has_content = (case.get("coaching_mode") or case.get("phrase_categories")
                       or case.get("suggested_questions"))
        phrase_path = str(self._phrase_frame)
        is_shown = phrase_path in set(self._left_aids_paned.panes())

        if has_content:
            self._populate_phrase_helper(case)
            if hasattr(self, "_ph_toggle_btn"):
                marker = "▼" if self._phrase_visible.get() else "▶"
                self._ph_toggle_btn.config(
                    text=f"{marker} {self._phrase_helper_title(case)}")
            if not is_shown:
                self._left_aids_paned.add(self._phrase_frame, weight=1)
            # Most beginner cases benefit from visible scaffolding. The first
            # warm-up is intentionally calmer: show the helper header, but let
            # the learner opt in to the starter list.
            should_expand = not self._is_warmup_case(case)
            if should_expand != self._phrase_visible.get():
                self._toggle_phrase_helper()
        else:
            if is_shown:
                self._left_aids_paned.forget(self._phrase_frame)

    # ── Session lifecycle ─────────────────────────────────────────────────────

    def _set_session_running(self, running: bool) -> None:
        """Set running state and notify tabs that own setup-only controls.

        Playback speed deliberately remains outside this lifecycle hook: it is
        safe and useful to change while an AI turn is live.
        """
        self._running = bool(running)
        if running:
            # UI-26: a new generation now owns the screen — any analysis
            # still in flight from a prior generation must discard its
            # result rather than presenting it over this one.
            self._session_generation += 1
        self._on_session_running_changed(self._running)
        self._refresh_investigation_controls()
        self._refresh_turn_badge()

    def _capture_session_snapshot(self, system_prompt: str) -> None:
        """Freeze the exact case, rubric, and prompt used for this session."""
        self._active_snapshot_session_id = None
        self._active_case_snapshot = copy.deepcopy(self.current_case or {})
        self._active_eval_snapshot = copy.deepcopy(self.current_eval or {})
        self._active_prompt_snapshot = str(system_prompt or "")
        # Keep the rendered prompt beside its structured realization so a
        # historical session remains reproducible after prompt/data upgrades.
        self._active_case_snapshot["system_prompt_snapshot"] = self._active_prompt_snapshot

    @staticmethod
    def _decode_session_json(value, fallback: dict) -> dict:
        if isinstance(value, dict):
            return copy.deepcopy(value)
        if isinstance(value, str) and value.strip():
            try:
                parsed = json.loads(value)
                if isinstance(parsed, dict):
                    return parsed
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
        return copy.deepcopy(fallback)

    def _analysis_session_context(self, session_id: Optional[int]) -> tuple[dict, dict]:
        """Return session-start inputs, never the current picker selection."""
        active_case = getattr(self, "_active_case_snapshot", None)
        active_eval = getattr(self, "_active_eval_snapshot", None)
        active_session_id = getattr(self, "_active_snapshot_session_id", None)
        if (active_case is not None
                and (active_session_id is None or session_id == active_session_id)):
            return (
                copy.deepcopy(active_case),
                copy.deepcopy(active_eval or {}),
            )

        # A retry can outlive a later session. In that case its database row is
        # the authoritative snapshot for the requested session id.
        if session_id:
            try:
                row = queries.get_session(session_id) or {}
                return (
                    self._decode_session_json(row.get("raw_case_json"), {}),
                    self._decode_session_json(row.get("raw_eval_json"), {}),
                )
            except Exception:
                pass
        return {}, {}

    def _record_learning_event(self, event_type: str, **details) -> bool:
        """Attach a live assistance event to the frozen session snapshot.

        These events are deliberately separate from transcript turns: they
        describe what help the learner saw, allowing analysis to distinguish
        unaided listening from a correct response made after assistance.
        """
        snapshot = getattr(self, "_active_case_snapshot", None)
        if not isinstance(snapshot, dict) or not event_type:
            return False
        event = {
            "event_type": str(event_type),
            "recorded_at_epoch_ms": int(time.time() * 1000),
            **copy.deepcopy(details),
        }
        events = snapshot.setdefault("learning_events", [])
        if not isinstance(events, list):
            events = []
            snapshot["learning_events"] = events
        events.append(event)

        session_id = getattr(self, "_session_id", None)
        if session_id:
            try:
                queries.update_session_case_snapshot(session_id, snapshot)
            except Exception:
                # Keep the in-memory snapshot accurate so this session's
                # analysis still sees the event even if persistence failed.
                return False
        return True

    # ── Case-authored tests and results ─────────────────────────────────────

    def _prepare_investigation_state(self) -> None:
        from app.analysis import investigation_results
        case = self.current_case or {}
        self._available_results = investigation_results.parse_available_results(case)
        self._authored_investigation_events = investigation_results.parse_events(case)
        self._pending_investigation_events = []
        self._revealed_investigation_events = []
        self._refresh_investigation_controls()

    def _build_investigation_result_prompt(self, parent: tk.Widget) -> None:
        from app.ui import theme
        p = theme.PALETTE
        frame = tk.Frame(
            parent, bg=p["info_bg"],
            highlightbackground=p["border"], highlightthickness=1,
        )
        self._investigation_prompt_frame = frame
        self._investigation_prompt_title = tk.StringVar()
        text = tk.Frame(frame, bg=p["info_bg"])
        text.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10, pady=6)
        tk.Label(
            text, text=t("investigation.result_available", "Result available"),
            bg=p["info_bg"], fg=p["text"], font=("Segoe UI", 9, "bold"),
            anchor="w",
        ).pack(fill=tk.X)
        tk.Label(
            text, textvariable=self._investigation_prompt_title,
            bg=p["info_bg"], fg=p["text_muted"], font=("Segoe UI", 8),
            anchor="w",
        ).pack(fill=tk.X)
        ttk.Button(
            frame, text=t("investigation.view", "View result"),
            command=self._view_first_pending_investigation,
        ).pack(side=tk.RIGHT, padx=10, pady=8)

    def _investigation_state(self):
        return (
            tuple(self._available_results),
            tuple(self._authored_investigation_events),
            tuple(self._pending_investigation_events),
            tuple(self._revealed_investigation_events),
        )

    def _refresh_investigation_controls(self) -> None:
        if not self._running:
            window = getattr(self, "_investigation_window", None)
            if window is not None:
                try:
                    if window.win.winfo_exists():
                        window.win.destroy()
                except tk.TclError:
                    pass
                self._investigation_window = None
        button = getattr(self, "_investigation_btn", None)
        has_content = bool(
            getattr(self, "_available_results", [])
            or getattr(self, "_authored_investigation_events", [])
            or getattr(self, "_pending_investigation_events", [])
            or getattr(self, "_revealed_investigation_events", [])
        )
        if button is not None:
            if self._running and has_content and not button.winfo_manager():
                button.pack(side=tk.LEFT, padx=4, pady=6, after=self._turn_end_btn)
            elif (not self._running or not has_content) and button.winfo_manager():
                button.pack_forget()

        prompt = getattr(self, "_investigation_prompt_frame", None)
        pending = getattr(self, "_pending_investigation_events", [])
        if prompt is None:
            return
        if self._running and pending:
            # Deliberately neutral: never render availability_message before
            # explicit View result because authored prose may contain the answer.
            self._investigation_prompt_title.set(pending[0].title)
            if not prompt.winfo_manager():
                prompt.pack(fill=tk.X, before=self._transcript_text, pady=(0, 2))
        elif prompt.winfo_manager():
            prompt.pack_forget()

    def _open_investigation_results(self) -> None:
        from app.ui.investigation_results import show_investigation_results
        existing = getattr(self, "_investigation_window", None)
        if existing is not None and existing.win.winfo_exists():
            existing.render()
            existing.win.lift()
            return
        self._investigation_window = show_investigation_results(
            self.parent_frame,
            self._investigation_state,
            self._order_investigation,
            self._reveal_investigation_result,
        )

    def _make_investigation_results_available(self, candidates, source: str) -> None:
        active_ids = {
            event.id for event in (
                list(self._pending_investigation_events)
                + list(self._revealed_investigation_events)
            )
        }
        for event in candidates:
            if event.id in active_ids:
                continue
            active_ids.add(event.id)
            self._pending_investigation_events.append(event)
            self._record_learning_event(
                "investigation_result_available",
                event_id=event.id,
                title=event.title,
                source=source,
            )
        self._refresh_investigation_controls()

    def _detect_investigation_orders(self, learner_turn: str) -> None:
        events = getattr(self, "_authored_investigation_events", [])
        if not getattr(self, "_running", False) or not events:
            return
        from app.analysis.investigation_results import detect_orders
        triggered = {
            event.id for event in (
                list(self._pending_investigation_events)
                + list(self._revealed_investigation_events)
            )
        }
        self._make_investigation_results_available(
            detect_orders(learner_turn, events, triggered),
            source="voice",
        )

    def _order_investigation(self, event_id: str) -> None:
        if not self._running:
            return
        event = next(
            (item for item in self._authored_investigation_events if item.id == event_id),
            None,
        )
        if event is not None:
            self._make_investigation_results_available([event], source="ui")

    def _reveal_investigation_result(self, event_id: str) -> None:
        if not self._running:
            return
        event = next(
            (item for item in self._pending_investigation_events if item.id == event_id),
            None,
        )
        if event is None:
            return
        self._pending_investigation_events = [
            item for item in self._pending_investigation_events if item.id != event_id
        ]
        if not any(item.id == event_id for item in self._revealed_investigation_events):
            self._revealed_investigation_events.append(event)
        self._record_learning_event(
            "investigation_result_viewed", event_id=event.id, title=event.title
        )
        self._refresh_investigation_controls()

    def _view_first_pending_investigation(self) -> None:
        if not self._pending_investigation_events:
            return
        self._reveal_investigation_result(self._pending_investigation_events[0].id)
        self._open_investigation_results()

    def start_session_if_ready(self) -> None:
        """Begin a session from an external trigger (e.g. the dashboard's
        'Start Now') when a case is loaded and nothing is running yet, so one
        click carries the user all the way into the session."""
        if self.current_case and not self._running:
            self._on_start()

    def recover_failed_start(self) -> None:
        """Roll back a synchronous start failure to a clean, retryable UI."""
        try:
            self._set_session_running(False)
        except Exception:
            self._running = False
        self._cancel_turn_wait()
        try:
            self._stop_audio_io()
        except Exception:
            pass
        if getattr(self, "_timer_after_id", None):
            try:
                self.parent_frame.after_cancel(self._timer_after_id)
            except Exception:
                pass
            self._timer_after_id = None
        client = getattr(self, "_voice_client", None)
        loop = getattr(self, "_voice_loop", None)
        thread = getattr(self, "_voice_thread", None)
        if client and loop and not loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(client.close(), loop)
            except RuntimeError:
                pass
        # Give a transport that is already unwinding a very small opportunity
        # to finish.  Never wait indefinitely here: this runs on Tk's UI
        # thread, and some provider shutdowns depend on network I/O.
        if thread and thread is not threading.current_thread() and thread.is_alive():
            try:
                thread.join(timeout=0.05)
            except RuntimeError:
                # A thread can race from constructed to starting/finished.
                pass
        # The worker owns snapshots of these objects, so clearing the UI-facing
        # references is safe even if its bounded shutdown did not complete.  An
        # identity check also avoids erasing a replacement installed by a
        # concurrent retry.
        if getattr(self, "_voice_client", None) is client:
            self._voice_client = None
        if getattr(self, "_voice_loop", None) is loop:
            self._voice_loop = None
        if getattr(self, "_voice_thread", None) is thread:
            self._voice_thread = None
        session_id = getattr(self, "_session_id", None)
        if session_id:
            try:
                queries.delete_session(session_id)
            except Exception:
                pass
        # Android sweeps the spool from cancelSession for the same reason: the row
        # is gone, so nothing will ever name these working copies again.
        self._reset_pronunciation_capture(session_id)
        self._session_id = None
        self._start_time = None
        self._typed_demo = False
        try:
            while True:
                self._ui_queue.get_nowait()
        except queue.Empty:
            pass
        self._transcript.clear()
        self._clear_transcript_display()
        self._start_btn.config(state=tk.NORMAL)
        self._stop_btn.config(state=tk.DISABLED)
        self._turn_end_btn.config(state=tk.DISABLED)
        self._timer_label.pack_forget()
        self._hide_demo_input()
        self._set_typed_demo_controls(False)
        self._set_mic_status("idle", t("session.mic_idle", "🎙 Idle"))

    @staticmethod
    def _is_warmup_case(case: Optional[dict]) -> bool:
        """Return whether ``case`` is the low-pressure, unscored welcome chat."""
        case = case or {}
        return bool(case.get("no_score") or case.get("id") == "warmup_chat")

    def _should_show_demo_case_picker(self) -> bool:
        """Whether Typed Demo needs its small scripted-patient chooser.

        ``_skip_demo_picker_once`` lets a caller that already made the case
        choice (e.g. the warm-up summary's "meet your first patient" CTA)
        skip the redundant re-ask for exactly the next ``_on_start()`` call.
        """
        if getattr(self, "_skip_demo_picker_once", False):
            self._skip_demo_picker_once = False
            return False
        return (
            self.mode not in {"survival", "lounge"}
            and not self._is_warmup_case(self.current_case)
        )

    def _prompt_missing_key(self) -> Optional[str]:
        """Modal shown when a live backend is selected but its key is missing.

        Returns "key" (open Preferences), "demo" (switch to the keyless Demo
        and start now), or None (cancel). Keeping the Demo one click away here
        turns the missing-key wall into an activation path instead of a
        drop-off."""
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE

        result: list[Optional[str]] = [None]
        dlg = tk.Toplevel(self.parent_frame)
        dlg.title(t("session.key_needed_title", "API key needed"))
        dlg.resizable(False, False)
        dlg.grab_set()

        body = tk.Frame(dlg, bg=p["surface"], padx=24, pady=18)
        body.pack(fill=tk.BOTH, expand=True)
        tk.Label(body, text=t("session.key_needed_title", "API key needed"),
                 font=("Segoe UI", 12, "bold"), bg=p["surface"], fg=p["text"]).pack(anchor="w")
        tk.Label(
            body,
            text=t("session.key_needed_body",
                   "Live AI voice runs on your own free Google Gemini key "
                   "(about a minute to get). No key yet? Try the typed Demo "
                   "right now — it needs nothing and analyzes your real English."),
            font=("Segoe UI", 10), bg=p["surface"], fg=p["text_muted"],
            wraplength=420, justify=tk.LEFT,
        ).pack(anchor="w", pady=(6, 14))

        def _pick(value: Optional[str]) -> None:
            result[0] = value
            dlg.destroy()

        btn_row = tk.Frame(body, bg=p["surface"])
        btn_row.pack(fill=tk.X)
        tk.Button(
            btn_row, text=t("session.key_needed_demo", "🧪 Try the Demo now"),
            font=("Segoe UI", 10, "bold"), bg=p["accent"], fg=p["on_accent"],
            activebackground=p["accent_hover"], relief=tk.FLAT, cursor="hand2",
            padx=12, pady=6, command=lambda: _pick("demo"),
        ).pack(side=tk.LEFT)
        tk.Button(
            btn_row, text=t("session.key_needed_add", "Add my key…"),
            font=("Segoe UI", 10, "bold"), bg=p["primary_bright"], fg=p["on_primary"],
            activebackground=p["primary_hover"], relief=tk.FLAT, cursor="hand2",
            padx=12, pady=6, command=lambda: _pick("key"),
        ).pack(side=tk.LEFT, padx=(8, 0))
        tk.Button(
            btn_row, text=t("session.key_needed_cancel", "Cancel"),
            font=("Segoe UI", 9), bg=p["surface"], fg=p["text_muted"],
            relief=tk.FLAT, cursor="hand2", padx=8, pady=6,
            command=lambda: _pick(None),
        ).pack(side=tk.RIGHT)

        dlg.protocol("WM_DELETE_WINDOW", lambda: _pick(None))
        dlg.bind("<Escape>", lambda _e: _pick(None))
        from app.ui import dialogs
        dialogs.place_window(dlg, self.parent_frame)
        self.parent_frame.winfo_toplevel().wait_window(dlg)
        return result[0]

    def _on_start(self) -> None:
        if not self.current_case:
            messagebox.showwarning("No case selected", "Please select a case or scenario before starting.")
            return

        # UI-18: per-session turn-state flags, reset so a prior session's
        # mute/reconnect/hardware-failure state can't leak into a new one.
        self._user_muted = False
        self._mic_hardware_available = True
        self._reconnecting = False
        self._connection_failed = False
        if self._opening_scaffold_card is not None:
            try:
                self._opening_scaffold_card.destroy()
            except Exception:
                pass
            self._opening_scaffold_card = None

        # Imported for both live and typed-demo branches. Keeping this inside
        # the method avoids a UI-heavy module import at startup, while avoiding
        # the typed-demo UnboundLocalError caused by importing only in ``else``.
        from app.ui import coach
        backend = queries.get_setting("voice_backend", "gemini")

        # No API key yet? Catch it here with a friendly choice instead of
        # letting the voice thread fail with a cryptic async error. Crucially
        # the keyless Demo is one click away — never a dead end that tells the
        # user to restart the app.
        if not self.dev_mode:
            from app import api_keys
            if api_keys.voice_key_missing(backend):
                choice = self._prompt_missing_key()
                if choice == "key":
                    from app.ui.preferences_window import PreferencesWindow
                    PreferencesWindow(self.parent_frame.winfo_toplevel())
                    return
                if choice == "demo":
                    queries.set_setting("voice_backend", "demo")
                    queries.set_setting("feedback_backend", "demo")
                    self._on_start()  # re-enter: demo needs no key
                    return
                return

        # Typed-demo mode: no mic or headphones involved.
        # Show the case-picker dialog instead of the headphone primer.
        self._typed_demo = (not self.dev_mode) and backend == "demo"
        if self._typed_demo:
            if self._should_show_demo_case_picker():
                from app.analysis import demo_tour
                default_case = demo_tour.get_first_unseen_demo_case_id()
                from app.ui.demo_intro_dialog import show_demo_intro_dialog
                selected_case = show_demo_intro_dialog(
                    self.parent_frame, default_case=default_case,
                )
                if selected_case is None:
                    return
                queries.set_setting("demo_case_id", selected_case)
                # Point current_case at the paired real clinical case so the
                # system prompt matches this patient instead of whatever was
                # last selected (which can otherwise re-trigger warm-up
                # detection in the mock client and silently override the
                # scripted dialogue the user just picked).
                demo_tour.select_real_case_for_demo(self, selected_case)
        else:
            # First-session primer: recommend headphones (avoids the AI hearing its
            # own voice) and offer a quick mic check. Shows once; cancel aborts start.
            if not coach.audio_preflight(self.parent_frame, dev_mode=self.dev_mode):
                return

        # UI-02: Open Book's pre-visit "Go in Cold" / "Review First" gate.
        # A no-op hook here (EncounterTab's OpenBookSessionMixin overrides it);
        # must run before the transcript/mic state below, since choosing to
        # review the case notes must not let the microphone open early.
        if not self._maybe_resolve_open_book_briefing():
            return

        self._prepare_investigation_state()
        if self._available_results:
            from app.ui.investigation_results import show_pre_encounter_results
            case_name = str(
                self.current_case.get("patient_name")
                or self.current_case.get("id")
                or "Patient encounter"
            )
            if not show_pre_encounter_results(
                self.parent_frame, case_name, self._available_results
            ):
                return

        # Collapse checklist
        if self._checklist_visible.get():
            self._toggle_checklist()

        # From here on the tab flips into its running state. Any failure while
        # the session is being wired up (prompt building, the DB row, the voice
        # client) must roll back to a clean, retryable screen — otherwise Start
        # stays disabled under a ticking timer with nothing polling events.
        # The previous session's id is cleared first so the rollback can never
        # delete (or later finalize) a session that already finished.
        self._session_id = None
        try:
            self._begin_session()
        except Exception as exc:
            self._handle_start_failure(exc)

    def _handle_start_failure(self, exc: BaseException) -> None:
        import traceback
        traceback.print_exception(type(exc), exc, exc.__traceback__)
        try:
            from app import telemetry
            telemetry.track_error("session_start", exc)
        except Exception:
            pass
        try:
            self.recover_failed_start()
        except Exception:
            pass
        messagebox.showerror(
            t("session.start_failed_title", "Could not start the session"),
            t("session.start_failed_body",
              "The session could not be started, so nothing was recorded.\n\n"
              "Details: {error}\n\nPlease try again, or pick another case.",
              error=f"{type(exc).__name__}: {exc}"[:300]),
            parent=self.parent_frame.winfo_toplevel(),
        )

    def _begin_session(self) -> None:
        """Wire up and start a session whose preflight already succeeded."""
        from app.ui import coach
        backend = queries.get_setting("voice_backend", "gemini")
        self._transcript.clear()
        self._cancel_turn_wait()
        self._pron_audio_buffer.clear()
        self._turn_audio_buffer.clear()
        self._reset_pronunciation_capture()
        self._clear_transcript_display()
        self._start_btn.config(state=tk.DISABLED)
        self._stop_btn.config(state=tk.NORMAL)
        self._set_typed_demo_controls(self._typed_demo)
        self._timer_label.pack(side=tk.LEFT, padx=10, before=self._mic_label)
        self._set_session_running(True)
        self._start_time = time.time()
        self._time_limit_secs = self._resolve_time_limit()
        self._time_up_notified = False
        self._mic_level = 0.0
        self._mic_peak = 0.0
        self._low_mic_warned = False
        self._mute_while_speaking = queries.get_setting("mute_while_speaking", "true") == "true"
        # Decided once per session, like Android's analyzePronunciationForSession:
        # flipping the preference mid-session would leave a half-spooled run whose
        # findings cover only part of what the learner said.
        self._pron_capture_enabled = (
            not self.dev_mode
            and queries.get_setting("pronunciation_analysis_enabled") == "true"
        )

        if self._phase_tracker_enabled():
            from app.analysis.phase_tracker import InterviewPhaseTracker
            self.phase_tracker = InterviewPhaseTracker(case=self.current_case)

            # Initialize phase timing & UI state for current session
            self._current_ui_phase = 0
            self._phase_start_times = {i: None for i in range(5)}
            self._phase_start_times[0] = self._start_time
            self._blink_state = False
            self._update_phase_tracker_ui()
        else:
            self.phase_tracker = None
            self._current_ui_phase = -1
            self._phase_start_times = {}

        self._tick_timer()


        # Build the system prompt BEFORE creating the session row: prompt
        # building may enrich self.current_case for this session (e.g. the
        # randomly assigned complexity modifier), and that enriched case must
        # be the one persisted to raw_case_json so the post-session analysis
        # sees exactly what the live patient was instructed to do.
        system_prompt = self._build_system_prompt()
        if isinstance(self.current_case, dict):
            self.current_case["session_mode"] = self.mode
            from app.analysis.score_domains import is_everyday_case
            eval_metric_keys = set(((self.current_eval or {}).get("metrics") or {}).keys())
            self.current_case["analysis_domain"] = (
                "everyday"
                if is_everyday_case(self.current_case)
                or bool(eval_metric_keys & {
                    "naturalness", "interaction", "comprehension_repair",
                })
                else "clinical"
            )
        system_prompt = self._apply_ai_speaking_pace(system_prompt)

        backend = queries.get_setting("voice_backend", "gemini")
        self._active_voice_backend = "mock" if self.dev_mode else backend
        # Both live backends can commit the microphone buffer on demand now
        # (ledger LOG-29e); the mock and the typed demo have no live turn to end.
        self._turn_end_btn.config(
            state=tk.NORMAL
            if self._active_voice_backend in ("gemini", "openai")
            else tk.DISABLED
        )
        from app.voice.capabilities import plan_playback_speed
        self._speed_plan = plan_playback_speed(
            self._active_voice_backend, self._current_playback_speed()
        )
        self._pending_speed_plan = None
        self._ai_audio_turn_active = False
        self._ai_output_last_audible = 0.0
        self._buffered_ai_audio.clear()
        self.current_case.update({
            "playback_speed": self._speed_plan.requested,
            "provider_speed": self._speed_plan.provider_speed,
            "local_speed": self._speed_plan.local_speed,
            "experimental_speed": self._speed_plan.experimental,
            "speed_implementation": self._speed_plan.explanation,
        })
        # Resolve any per-session voice randomization once, before freezing the
        # snapshot. Reusing this exact config prevents the persisted speaker
        # identity from drifting from the voice client that actually starts.
        extra_voice_config: dict = {}
        try:
            extra_voice_config = self._extra_voice_config() or {}
        except Exception:
            pass
        resolved_voice_name = extra_voice_config.get("voice_name") or {
            "gemini": "Puck",
            "openai": "marin",
            "mock": "mock",
            "demo": "typed-demo",
        }.get(self._active_voice_backend)
        if resolved_voice_name:
            self.current_case["voice_name"] = resolved_voice_name
        self._capture_session_snapshot(system_prompt)
        self._on_speed_plan_changed(self._speed_plan)
        self._session_id = queries.create_session(
            mode=self.mode,
            case_name=self._session_display_name(self._active_case_snapshot),
            case_id=self._active_case_snapshot.get("id"),
            eval_template=(self._active_eval_snapshot.get("name")
                           if self._active_eval_snapshot else None),
            voice_backend="mock" if self.dev_mode else backend,
            raw_case_json=copy.deepcopy(self._active_case_snapshot),
            raw_eval_json=copy.deepcopy(self._active_eval_snapshot),
        )
        self._active_snapshot_session_id = self._session_id

        # Anonymous telemetry: which practice modes/backends are actually used.
        # No case content, transcript, or identity — just the mode and backend.
        try:
            from app import telemetry
            telemetry.track(
                "session_start",
                mode=self.mode,
                voice_backend="mock" if self.dev_mode else backend,
            )
        except Exception:
            pass

        # Leave voice_name unset so each backend applies its own valid default
        # (Gemini → "Puck", OpenAI → "marin"). Passing a Gemini-only voice name
        # to the OpenAI Realtime API would be rejected as invalid.
        voice_config: dict = {}
        if self.mode == "interview":
            # The interviewer speaks first, as in a real interview. Each backend
            # turns this into its own "AI opens the conversation" mechanism.
            voice_config["kickoff_text"] = (
                "(The candidate has just entered the room and sat down. "
                "Greet them briefly and ask your opening question.)"
            )
        elif self._active_case_snapshot.get("kickoff_text"):
            # Cases can declare that the AI opens the conversation (e.g. the
            # attending on rounds asking for the presentation, or a viva
            # professor asking the first question).
            voice_config["kickoff_text"] = self._active_case_snapshot["kickoff_text"]

        # Tabs may contribute backend voice options (e.g. Survival English
        # varies the AI voice per session so the learner's ear doesn't overfit
        # to one speaker).
        voice_config.update(extra_voice_config)
        voice_config["provider_speed"] = self._speed_plan.provider_speed

        # Survival "Advanced Beta" scene transitions (ledger UI-30 / LOG-13).
        # Only survival_tab ever stamps `advanced_beta` on the composed case;
        # every other mode leaves this False and the tool is never declared.
        if self._active_case_snapshot.get("advanced_beta"):
            voice_config["scene_transition_enabled"] = True
            self._scene_previous_role = str(self._active_case_snapshot.get("counterpart_role") or "")

        # Free Talk only (None everywhere else): watches each finished partner
        # turn and nudges the live model back to one short line (_handle_event).
        from app.analysis import free_talk
        self._brevity_guard = free_talk.brevity_guard_for(self._active_case_snapshot)

        from app.voice.factory import create_voice_client
        voice_client = create_voice_client(
            self._ui_queue,
            dev_mode=self.dev_mode,
            mode=self.mode,
            session_case=copy.deepcopy(self._active_case_snapshot),
        )

        voice_loop = asyncio.new_event_loop()
        voice_thread = threading.Thread(
            target=self._run_voice_loop,
            args=(voice_loop, voice_client, self._active_prompt_snapshot, voice_config),
            daemon=True,
        )
        self._voice_client = voice_client
        self._voice_loop = voice_loop
        self._voice_thread = voice_thread
        voice_thread.start()

        self._start_audio_io()
        self._set_mic_status("listening", "🎤 Listening…")

        # Keyless typed Demo: no mic — the user types replies and we analyze
        # their real words. Swap the mic affordance for a typing bar + a banner
        # that sets the right expectation (this is a limited preview).
        from app.i18n import t
        if self._typed_demo:
            self._show_demo_input()
            self._set_mic_status("idle", t("session.mic_typed_demo", "⌨ Type your reply below"))
            self._append_system_message(t(
                "demo.session_banner",
                "⌨ Typed Demo: the partner is scripted; your English is analyzed. "
                "Add an API key later for live voice and full AI feedback.",
            ))
        else:
            self._hide_demo_input()

        # First-session coaching: a single in-transcript line so a newcomer
        # knows how to respond in this interaction mode, then end when ready.
        tip = coach.first_session_tip(typed_demo=self._typed_demo)
        if tip:
            self._append_system_message(tip)

        self._maybe_show_opening_scaffold()
        # Hook for a subclass's own post-start UI (e.g. EncounterTab's Live
        # Checklist Card) — called after the scaffold so it always renders
        # below it (both pack(before=self._transcript_text); see UI-18 spec
        # §표시 정보 order 4 then 5).
        self._after_opening_scaffold_resolved()

        self.parent_frame.after(config.QUEUE_POLL_MS, self._poll_queue)

    def _after_opening_scaffold_resolved(self) -> None:
        """No-op for tabs with nothing to add here (overridden by EncounterTab)."""
        pass

    def _maybe_resolve_open_book_briefing(self) -> bool:
        """No-op outside EncounterTab (overridden by OpenBookSessionMixin).

        Returns ``False`` to abort ``_on_start`` — never happens here, only
        when a forced pre-visit dialog exists to abort out of, but kept as a
        return value so the override's shape matches every other start-gate
        in this method (missing key, typed-demo picker, audio preflight)."""
        return True

    # ── UI-18: Opening Scaffold card (Encounter, live mic, first time only) ──

    def _maybe_show_opening_scaffold(self) -> None:
        from app.ui import first_run_tutorial
        if getattr(self, "mode", None) != "encounter":
            return
        if self._typed_demo or self.dev_mode:
            # No live mic to open on — fold the framing into the one-time
            # standalone dialog instead (Android: a typed/demo first
            # encounter shows EnglishFirstIntroDialog, not the scaffold).
            if first_run_tutorial.should_show_english_first_intro():
                first_run_tutorial.show_english_first_intro(self.parent_frame)
            return
        if self._transcript or not first_run_tutorial.should_show_opening_scaffold():
            return
        from app.ui import coach as _coach
        from app.ui.opening_scaffold import OpeningScaffoldCard
        line = _coach.opening_scaffold_line((self.current_case or {}).get("patient_name"))
        show_framing = first_run_tutorial.should_show_english_first_intro()
        card = OpeningScaffoldCard(
            self._transcript_container, line, show_framing,
            on_hide=self._dismiss_opening_scaffold)
        card.pack(fill=tk.X, before=self._transcript_text, pady=(0, 4))
        self._opening_scaffold_card = card

    def _dismiss_opening_scaffold(self) -> None:
        from app.ui import first_run_tutorial
        first_run_tutorial.mark_opening_scaffold_seen()
        # §핵심 판단: the scaffold carries the framing, so a learner who has
        # seen it has effectively seen the standalone dialog's content too.
        if first_run_tutorial.should_show_english_first_intro():
            first_run_tutorial.mark_english_first_intro_seen()
        card = self._opening_scaffold_card
        self._opening_scaffold_card = None
        if card is not None:
            try:
                card.destroy()
            except Exception:
                pass

    # ── Audio I/O (microphone in, speaker out) ───────────────────────────────

    def _start_audio_io(self) -> None:
        """Open the mic capture + speaker playback streams for a live session.

        Skipped entirely in dev/mock mode (no real audio). Any failure here is
        non-fatal: the session still runs, the user just sees an inline notice.
        """
        if self.dev_mode or queries.get_setting("voice_backend", "gemini") == "demo":
            return
        from app.voice.audio_io import (
            AudioCapture, AudioPlayer, resolve_input_device,
            resolve_output_device, sounddevice_available,
        )
        if not sounddevice_available():
            from app.i18n import t
            self._append_error_message(
                t("session.sounddevice_error", "sounddevice not installed — no microphone or audio playback. Run: pip install sounddevice")
            )
            self._track_session_error("sounddevice_missing")
            return

        in_rate = getattr(self._voice_client, "INPUT_SAMPLE_RATE", 16000)
        out_rate = getattr(self._voice_client, "OUTPUT_SAMPLE_RATE", 24000)

        try:
            out_name = queries.get_setting("output_device", "")
            out_dev = resolve_output_device(out_name)
            if out_name and out_dev is None:
                self._append_system_message(
                    f'Saved speaker "{out_name}" not found — using the system default.'
                )
            self._audio_player = AudioPlayer(out_rate, device=out_dev)
            self._audio_player.start()
            local_speed = (
                1.0 if self._speed_plan and self._speed_plan.buffer_full_turn
                else self._speed_plan.local_speed if self._speed_plan else 1.0
            )
            if abs(local_speed - 1.0) >= 1e-3:
                self._audio_player.set_speed(local_speed)
        except Exception as exc:
            self._audio_player = None
            from app.i18n import t
            self._append_error_message(
                t("session.audio_output_error", "Audio output unavailable: {error}", error=str(exc))
            )
            self._track_session_error("audio_output")

        try:
            device_name = queries.get_setting("input_device", "")
            device = resolve_input_device(device_name)
            if device_name and device is None:
                self._append_system_message(
                    f'Saved microphone "{device_name}" not found — using the system default.'
                )
            self._audio_capture = AudioCapture(self._on_mic_chunk, in_rate, device=device)
            self._audio_capture.start()
        except Exception as exc:
            self._audio_capture = None
            self._mic_hardware_available = False
            self._refresh_turn_badge()
            from app.i18n import t
            self._append_error_message(
                t("session.audio_input_error", "Microphone unavailable: {error}. Check your input device and OS microphone permissions.", error=str(exc))
            )
            self._track_session_error("mic_input")

    def _on_mic_chunk(self, data: bytes) -> None:
        """Forward a captured PCM chunk to the voice client (PortAudio thread)."""
        loop = self._voice_loop
        client = self._voice_client
        if not (self._running and loop and client and not loop.is_closed()):
            return

        # Echo prevention: while the AI is speaking through the speakers, replace
        # real mic audio with silence so the AI doesn't hear its own voice looping
        # back through the microphone. We still send silence (not nothing) to keep
        # the continuous audio stream alive and the server-side VAD stable.
        # Disabled when the user wants barge-in (interrupt AI mid-sentence).
        # The decision reads the live playback state here on the capture thread
        # rather than the polled _mic_state: the UI poll flips "speaking" back
        # to "listening" only every QUEUE_POLL_MS — later still when the turn's
        # transcript/DB work stalls Tk — and that lag used to swallow the first
        # words of a learner who answers the instant the AI stops talking.
        # UI-18 user mute: same "send silence, not nothing" treatment as the
        # echo-prevention mute below, so either one keeps the VAD stream alive.
        # getattr: lightweight test doubles construct a SessionBase subclass
        # without running __init__ (see tests/test_session_turn_wait.py).
        if (self._mute_while_speaking and self._ai_output_audible()) or getattr(self, "_user_muted", False):
            try:
                asyncio.run_coroutine_threadsafe(
                    client.send_audio_chunk(bytes(len(data))), loop
                )
            except RuntimeError:
                pass
            return

        # Track the input level so the UI can show a live mic meter (and warn
        # when the mic appears dead). int16 mono PCM.
        rms = pcm16_rms(data)
        if rms:
            self._mic_level = rms
            if rms > self._mic_peak:
                self._mic_peak = rms
        try:
            asyncio.run_coroutine_threadsafe(client.send_audio_chunk(data), loop)
        except RuntimeError:
            # Loop finished/closed between the guard and the scheduling call.
            pass
        # Accumulate for post-session pronunciation analysis (capped to save memory)
        if len(self._pron_audio_buffer) < self._pron_audio_max:
            self._pron_audio_buffer.extend(data)
        if len(self._turn_audio_buffer) < self._pron_audio_max:
            self._turn_audio_buffer.extend(data)

    def _ai_output_audible(self) -> bool:
        """Whether AI speech is (or was moments ago) coming out of the speakers.

        Called from the PortAudio capture thread for every mic chunk, so it
        reads only thread-safe state: the player's lock-guarded buffer length
        and plain attribute loads. The short tail after the buffer empties
        keeps the mute up while the last block is still physically playing in
        the output device.
        """
        player = self._audio_player
        audible = player is not None and player.buffered_bytes > 0
        if not audible and self._ai_audio_turn_active:
            # Legacy full-turn stretch plans hold the whole reply outside the
            # player until turn end; nothing is audible yet, but muting during
            # accumulation keeps barge-in policy identical to streamed playback.
            plan = self._speed_plan
            audible = bool(plan is not None and getattr(plan, "buffer_full_turn", False))
        now = time.monotonic()
        if audible:
            self._ai_output_last_audible = now
            return True
        return (now - self._ai_output_last_audible) < self._AI_ECHO_TAIL_SEC

    def _stop_audio_io(self) -> None:
        self._buffered_ai_audio.clear()
        self._ai_audio_turn_active = False
        self._pending_speed_plan = None
        if self._audio_capture is not None:
            self._audio_capture.stop()
            self._audio_capture = None
        if self._audio_player is not None:
            self._audio_player.stop()
            self._audio_player = None

    def _run_voice_loop(
        self,
        loop: asyncio.AbstractEventLoop,
        client,
        system_prompt: str,
        voice_config: dict,
    ) -> None:
        """Run one immutable voice transport generation.

        ``self._voice_loop`` and ``self._voice_client`` may be replaced by a
        fast retry while an older worker is still winding down.  The worker
        must therefore use only the objects captured when it was created.
        """
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(
                client.connect(system_prompt, voice_config)
            )
            # Some clients (e.g. the mock) schedule background tasks via
            # create_task and return immediately from connect(). Drain those
            # tasks so the session actually plays out instead of being dropped
            # the moment connect() resolves.
            pending = asyncio.all_tasks(loop)
            if pending:
                loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
        finally:
            loop.close()

    def _open_end_session_sheet(self) -> None:
        """UI-18 EndSessionSheet — the one place the End button (and, in
        time, every other exit path) lands. "Keep talking" needs no callback
        (the sheet just closes and the session is untouched)."""
        from app.ui.end_session_sheet import EndSessionSheet
        EndSessionSheet(
            self.parent_frame,
            on_finish=self._on_stop,
            on_discard=lambda: self._on_stop(discard=True),
        )

    def _on_stop(self, discard: bool = False) -> None:
        # The End sheet stays open while events keep polling, so a server-side
        # "session_end" can stop the session first; a second stop here would
        # finalize and analyse the same session twice (with duration 0).
        if not getattr(self, "_running", False):
            return
        self._set_session_running(False)
        self._cancel_turn_wait()
        self._reset_scene_transition_state()
        self._turn_end_btn.config(state=tk.DISABLED)
        self._stop_audio_io()
        if self._timer_after_id:
            self.parent_frame.after_cancel(self._timer_after_id)
        if self._voice_client and self._voice_loop and not self._voice_loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(self._voice_client.close(), self._voice_loop)
            except RuntimeError:
                # Loop already finished/closed between the guard and the call.
                pass

        self._stop_btn.config(state=tk.DISABLED)
        self._set_mic_status("idle", "🎤 Idle")
        self._hide_demo_input()

        duration = int(time.time() - self._start_time) if self._start_time else 0
        self._start_time = None

        # The voice client may still be flushing its final transcript events
        # (e.g. the transcription of the last exchange). Give them a short
        # grace period and drain the queue once more before analysing, so the
        # closing turns are not silently dropped from the analysis. Start stays
        # disabled until then so a new session cannot race the old one's events.
        self.parent_frame.after(600, lambda: self._finish_session(duration, discard=discard))

    def _on_manual_turn_end_key(self, event):
        """Space finishes speech unless the user is editing text."""
        if not self._running or self._active_voice_backend != "gemini":
            return None
        if isinstance(event.widget, (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox, tk.Spinbox)):
            return None
        self._on_manual_turn_end()
        return "break"

    def _on_manual_turn_end(self) -> None:
        if (not self._running or self._active_voice_backend != "gemini"
                or self._mic_state in ("speaking", "waiting")):
            if getattr(self, "_mic_state", None) == "waiting":
                self._log_voice_diag("duplicate_turn_end_ignored")
            return
        client = self._voice_client
        loop = self._voice_loop
        if not (client and loop and not loop.is_closed()):
            self._log_voice_diag("turn_end_not_dispatched", reason="voice_loop_unavailable", level="WARNING")
            return

        self._turn_request_seq += 1
        request_id = self._turn_request_seq
        self._turn_wait_request_id = request_id
        self._turn_wait_phase = "dispatch"
        self._turn_wait_started_at = time.monotonic()
        # Whether the client heard any local speech since the last committed
        # turn. When it hasn't, the model almost certainly has nothing to
        # answer, so the response wait fails fast with a targeted hint instead
        # of the generic 12 s "no AI response" warning.
        self._turn_wait_local_activity = True
        if hasattr(client, "input_activity_snapshot"):
            try:
                snapshot = client.input_activity_snapshot() or {}
                self._turn_wait_local_activity = bool(
                    snapshot.get("local_activity", True)
                )
            except Exception:
                pass
        self._log_voice_diag(
            "turn_end_requested",
            request_id=request_id,
            local_activity=self._turn_wait_local_activity,
        )
        # Waiting is intentionally distinct from speaking. Echo prevention only
        # mutes real mic PCM while provider audio is actually playing.
        self._set_mic_status(
            "waiting",
            t("session.turn_end_sent", "Turn sent — AI preparing response…"),
        )
        try:
            future = asyncio.run_coroutine_threadsafe(client.end_input_turn(), loop)
        except RuntimeError:
            self._recover_turn_wait(
                request_id,
                reason="dispatch_runtime_error",
                notify=True,
            )
            return
        future.add_done_callback(
            lambda done, rid=request_id, sid=self._session_id:
                self._queue_turn_end_result(done, rid, sid)
        )
        self._schedule_turn_wait_timeout(
            request_id,
            self._session_id,
            "dispatch",
            self.TURN_END_DISPATCH_TIMEOUT_MS,
        )

    def _queue_turn_end_result(self, future, request_id: int, session_id) -> None:
        """Bridge a voice-loop Future result back to the Tk/UI event queue."""
        try:
            success = bool(future.result())
            error_type = ""
        except Exception as exc:
            success = False
            error_type = exc.__class__.__name__
        self._ui_queue.put_nowait({
            "type": "turn_end_dispatch_result",
            "request_id": request_id,
            "session_id": session_id,
            "success": success,
            "error_type": error_type,
        })

    def _schedule_turn_wait_timeout(
        self, request_id: int, session_id, phase: str, delay_ms: int,
    ) -> None:
        if self._turn_wait_after_id is not None:
            try:
                self.parent_frame.after_cancel(self._turn_wait_after_id)
            except Exception:
                pass
        self._turn_wait_phase = phase
        self._turn_wait_after_id = self.parent_frame.after(
            delay_ms,
            lambda: self._on_turn_wait_timeout(request_id, session_id, phase),
        )

    def _on_turn_wait_timeout(self, request_id: int, session_id, phase: str) -> None:
        self._turn_wait_after_id = None
        if (request_id != self._turn_wait_request_id
                or session_id != self._session_id
                or phase != self._turn_wait_phase):
            return
        self._log_voice_diag(
            "turn_wait_timeout",
            request_id=request_id,
            phase=phase,
            level="WARNING",
        )
        self._recover_turn_wait(request_id, reason=f"{phase}_timeout", notify=True)

    def _cancel_turn_wait(self) -> None:
        after_id = getattr(self, "_turn_wait_after_id", None)
        if after_id is not None and getattr(self, "parent_frame", None) is not None:
            try:
                self.parent_frame.after_cancel(after_id)
            except Exception:
                pass
        self._turn_wait_after_id = None
        self._turn_wait_request_id = None
        self._turn_wait_phase = None
        self._turn_wait_started_at = None

    def _acknowledge_turn_response(self, reason: str) -> None:
        request_id = getattr(self, "_turn_wait_request_id", None)
        if request_id is None:
            return
        started = self._turn_wait_started_at
        latency_ms = int((time.monotonic() - started) * 1000) if started else None
        self._log_voice_diag(
            "turn_response_received",
            request_id=request_id,
            reason=reason,
            latency_ms=latency_ms,
        )
        self._cancel_turn_wait()

    def _recover_turn_wait(self, request_id: int, reason: str, notify: bool) -> None:
        if request_id != getattr(self, "_turn_wait_request_id", None):
            return
        had_local_speech = getattr(self, "_turn_wait_local_activity", True)
        self._cancel_turn_wait()
        self._ai_audio_turn_active = False
        self._log_voice_diag(
            "turn_wait_recovered",
            request_id=request_id,
            reason=reason,
            level="WARNING",
        )
        if self._running:
            self._set_mic_status(
                "listening",
                t("session.mic_listening", "🎤 Listening…"),
            )
            if notify:
                if reason == "response_timeout" and not had_local_speech:
                    # The most common cause of "no answer": nothing was heard
                    # since the AI's last reply (a too-quick answer used to be
                    # swallowed by the echo mute, or the mic is too quiet), so
                    # the model had nothing to respond to.
                    self._append_error_message(t(
                        "session.turn_no_speech_timeout",
                        "The microphone didn't catch any speech since the AI's last reply, "
                        "so there was nothing to answer. Wait for 🎤 Listening…, say your "
                        "line, then press Send turn.",
                    ))
                else:
                    self._append_error_message(t(
                        "session.turn_response_timeout",
                        "No AI response was received. Listening resumed — please speak again and retry Send turn.",
                    ))

    _VOICE_DIAG_FIELDS = {
        "request_id", "phase", "reason", "latency_ms", "success",
        "error_type", "model", "source", "has_input", "has_output",
        "operation", "chunks", "bytes", "peak_rms", "local_activity",
        "time_left", "pending_sends", "max_pending_sends",
        "max_send_latency_ms",
    }

    def _log_voice_diag(self, event: str, level: str = "INFO", **details) -> None:
        """Persist privacy-safe voice milestones for the next reproduction."""
        payload = {
            "event": str(event)[:80],
            "backend": getattr(self, "_active_voice_backend", ""),
            "mic_state": getattr(self, "_mic_state", ""),
            "elapsed_ms": (
                int((time.time() - self._start_time) * 1000)
                if getattr(self, "_start_time", None) else None
            ),
            "mic_rms": int(getattr(self, "_mic_level", 0.0) or 0.0),
            "ui_queue": getattr(getattr(self, "_ui_queue", None), "qsize", lambda: 0)(),
            "voice_thread_alive": bool(
                getattr(self, "_voice_thread", None)
                and self._voice_thread.is_alive()
            ),
            "voice_loop_closed": bool(
                getattr(self, "_voice_loop", None)
                and self._voice_loop.is_closed()
            ),
            "client_running": bool(getattr(getattr(self, "_voice_client", None), "_running", False)),
        }
        for key, value in details.items():
            if key not in self._VOICE_DIAG_FIELDS or value is None:
                continue
            if isinstance(value, (str, int, float, bool)):
                payload[key] = value if not isinstance(value, str) else value[:80]
        try:
            from app.db.database import log_event
            log_event(
                level,
                "VOICE_DIAG " + json.dumps(payload, ensure_ascii=True, sort_keys=True),
                session_id=getattr(self, "_session_id", None),
            )
        except Exception:
            pass

    def _finish_session(self, duration: int, discard: bool = False) -> None:
        self._drain_queue()
        self._start_btn.config(state=tk.NORMAL)
        self._set_typed_demo_controls(False)
        self._timer_label.pack_forget()
        if discard:
            # UI-18 EndSessionSheet "Discard without analyzing": the transcript
            # is already on disk (every turn is persisted as it arrives), so
            # nothing is lost — this only skips the paid analysis call.
            queries.finalize_empty_session(self._session_id, duration)
            self._append_system_message(t(
                "session.discarded",
                "Session discarded — not analyzed. Your transcript is still saved.",
            ))
            return
        if self._transcript:
            self._run_analysis(duration)
        else:
            self._append_system_message("Session ended with no transcript.")
            queries.finalize_empty_session(self._session_id, duration)

    # ── Queue polling (main thread only) ─────────────────────────────────────

    def _drain_queue(self) -> None:
        try:
            while True:
                event = self._ui_queue.get_nowait()
                try:
                    self._handle_event(event)
                except Exception as e:
                    print(f"Error handling UI event: {e}")
                    import traceback
                    traceback.print_exc()
        except queue.Empty:
            pass

    # One ladder for every microphone meter in the app (ledger LOG-36).
    _LEVEL_BARS = widgets.MIC_BARS
    _LEVEL_THRESHOLDS = widgets.MIC_BAR_THRESHOLDS

    @classmethod
    def _level_bar(cls, rms: float) -> str:
        return widgets.mic_level_bar(rms)

    def _poll_queue(self) -> None:
        try:
            self._drain_queue()
            if self._running:
                # While the AI's speech is still playing show "Speaking"; once the
                # playback buffer drains, flip back to "Listening" so the student
                # knows it is their turn. Gate this on the exact same real-time
                # check _on_mic_chunk uses to lift the echo mute (buffer state +
                # echo tail), not just a raw buffered_bytes==0 read — otherwise the
                # bar could turn green up to _AI_ECHO_TAIL_SEC before the mic is
                # actually unmuted, or (previously) lag behind it.
                if (self._mic_state == "speaking"
                        and not self._ai_audio_turn_active
                        and not self._ai_output_audible()):
                    self._set_mic_status("listening", "🎤 Listening…")
                # Live mic level meter so the student can SEE whether their voice
                # is actually being picked up.
                if self._mic_state == "listening" and self._audio_capture is not None:
                    self._mic_label.config(text=f"🎤 Listening… {self._level_bar(self._mic_level)}")
                    self._mic_waveform.set_level(
                        mic_level_from_rms(self._mic_level), active=True)
                self._check_mic_health()
        except Exception as e:
            print(f"Error in queue poll loop: {e}")
            import traceback
            traceback.print_exc()
        finally:
            if self._running:
                interval = (
                    self._SPEAKING_POLL_MS
                    if self._mic_state == "speaking"
                    else config.QUEUE_POLL_MS
                )
                self.parent_frame.after(interval, self._poll_queue)

    def _check_mic_health(self) -> None:
        """Warn once if, well into the session, the mic has only ever produced
        near-silence — the most common cause of 'the AI never answers me'."""
        if self._audio_capture is not None and hasattr(self._audio_capture, "ensure_alive"):
            self._audio_capture.ensure_alive()

        if (self._low_mic_warned or self._audio_capture is None
                or not self._start_time):
            return
        if (time.time() - self._start_time > 12
                and self._mic_peak < QUIET_MIC_RMS_THRESHOLD):
            self._low_mic_warned = True
            from app.i18n import t
            self._append_error_message(
                t("session.mic_health_warning", "Your voice doesn't seem to be reaching the microphone — the input level has stayed near zero since the session started. Check: Windows Settings → System → Sound → Input: pick the right device and raise its volume, then restart the session.")
            )

    # ── LOG-04 turn wiring ────────────────────────────────────────────────────

    def _spool_pronunciation_turn(self, turn_idx: int, pcm: bytes) -> None:
        """Gate one learner turn and spool it for the post-session pass.

        Port of the `capture.analyzePronunciation` half of Android's
        `scheduleLearnerAudioCapture`. The gate runs here, before any API call,
        because audio the on-device check already knows is unusable would spend a
        multimodal round-trip to be told what the samples said for free.

        A rejected turn is not silently dropped: its reason is kept so the
        feedback summary can say the turn was skipped rather than let the learner
        read an empty pronunciation section as "nothing was wrong".
        """
        if not self._pron_capture_enabled or not self._session_id or not pcm:
            return
        try:
            from app.voice import pronunciation_audio_store
            spool = pronunciation_audio_store.spool_turn(self._session_id, turn_idx, pcm)
        except Exception as exc:
            print(f"Error spooling pronunciation turn: {exc}")
            return
        path = spool.get("file")
        if path:
            self._pron_turn_files[turn_idx] = path
            return
        reason = (spool.get("quality") or {}).get("reason")
        if reason:
            self._pron_quality_warnings[turn_idx] = str(reason)

    def _run_pronunciation_pass(
        self,
        result: dict,
        transcript: list,
        pron_turns: dict,
        pron_warnings: dict,
        pron_audio: bytes,
        domain: str = "clinical",
    ) -> None:
        """Run the blind-listener pass and fold it into ``result``.

        Port of Android's `runPronunciationAnalysis` + the `qualityAwareEval` /
        `calibratedEval` merge. Runs on the analysis worker thread.

        Two entry points, and which one runs is decided by what the session
        actually captured rather than by a setting. Per-turn sources are the real
        path — a finding that can name its turn is a finding the learner can
        replay. The whole-session buffer is the fallback for a session where the
        quality gate rejected every turn, or one recorded before this wiring
        existed; its findings are correct but unanchored, which is strictly
        better than reporting nothing.
        """
        import os

        from app.analysis import pronunciation_session

        l1 = queries.get_setting("native_language", "ko")
        gemini_key = os.environ.get("GEMINI_API_KEY", "")
        explanation_language = ""
        if queries.get_setting("native_explanations_enabled", "false") == "true":
            lang = (l1 or "").strip()
            if lang and lang.lower() not in ("en", "english"):
                explanation_language = lang

        sources = pronunciation_session.build_sources(pron_turns, transcript)
        if sources:
            analysis = pronunciation_session.run_pronunciation_analysis(
                sources,
                domain=domain,
                l1_lang=l1,
                # Blank until UI-20 adds the fields; the Azure route then lights
                # up without another change here, and stays inert until it does.
                azure_key=queries.get_setting("azure_speech_key", ""),
                azure_region=queries.get_setting("azure_speech_region", ""),
                gemini_key=gemini_key,
                explanation_language=explanation_language,
            )
            # The per-turn blind rows ride inside `intelligibility` (they are part
            # of acoustic_metrics()), not as a second top-level key: UI-29's
            # observation card reads the Android shape, and a duplicate list in a
            # different shape is how the two apps start disagreeing.
            pronunciation_session.merge_into_result(result, analysis, pron_warnings)
            return

        # Fallback: one source covering the whole session.
        if not pron_audio:
            pronunciation_session.merge_into_result(result, None, pron_warnings)
            return
        from app.analysis.pronunciation_lab import analyze_pronunciation
        corrections = analyze_pronunciation(
            gemini_key, pron_audio, transcript, l1, domain=domain,
        )
        pronunciation_session.merge_into_result(result, None, pron_warnings)
        if corrections:
            result["corrections"] = list(result.get("corrections") or []) + [
                c.as_dict() for c in corrections
            ]

    def _reset_pronunciation_capture(self, session_id: Optional[int] = None) -> None:
        """Forget this session's spool and delete the files behind it.

        Called at session start, after analysis, and when a session is abandoned.
        The spool lives under a cache directory precisely so an interrupted run
        leaves nothing a learner has to clean up, but that only holds if every
        exit path actually sweeps it.
        """
        target = session_id if session_id is not None else self._session_id
        self._pron_turn_files = {}
        self._pron_quality_warnings = {}
        if target:
            try:
                from app.voice import pronunciation_audio_store
                pronunciation_audio_store.cleanup_session(target)
            except Exception:
                pass

    def _handle_event(self, event: dict) -> None:
        etype = event.get("type")
        if etype == "transcript":
            role = event.get("role", "user")
            text = event.get("text", "")
            if role != "user":
                self._acknowledge_turn_response("assistant_transcript")
                # A safety notice the provider bolted onto the patient's line is
                # not something the patient said: keep it out of the transcript.
                text = strip_disclaimer(text)
                if not text:
                    return
            # UI-18: the first real turn is "seen" the opening scaffold —
            # a learner who has started talking doesn't need the card anymore.
            # getattr (not self._opening_scaffold_card): several tests build a
            # SessionBase-derived tab via __new__ and call _handle_event
            # directly without running __init__.
            if getattr(self, "_opening_scaffold_card", None) is not None:
                self._dismiss_opening_scaffold()
            turn_idx = event.get("turn_index", len(self._transcript))
            turn = {"turn_index": turn_idx, "role": role, "text": text, "ts": time.time()}
            
            audio_path = ""
            if role == "user" and self._turn_audio_buffer and self._session_id:
                turn_pcm = bytes(self._turn_audio_buffer)
                # UI-20 Appendix C `learner_audio_saving_enabled` — gates only
                # the keepsake clip (UI-12 playback), not the pronunciation
                # spool two lines down: that reads the same `turn_pcm` but is
                # its own independent toggle (`pronunciation_analysis_enabled`),
                # already gated inside _spool_pronunciation_turn. Defaults to
                # the desktop's existing always-on behavior so turning this
                # setting on for the first time can't silently disable either.
                if queries.get_setting("learner_audio_saving_enabled", "true") == "true":
                    try:
                        clip = learner_audio_store.save_turn(
                            self._session_id, turn_idx, turn_pcm
                        )
                        # None means the turn was silence once trimmed — nothing worth
                        # keeping, and no clickable clip to offer for it.
                        if clip is not None:
                            audio_path = clip["relativePath"]
                    except Exception as e:
                        print(f"Error saving turn audio: {e}")
                # LOG-04 turn wiring. Both stores read the *same* PCM: the keepsake
                # clip is the learner's, the spool is the analyzer's working copy,
                # and re-deriving one from the other would let them disagree about
                # what was said in this turn.
                self._spool_pronunciation_turn(turn_idx, turn_pcm)
                self._turn_audio_buffer.clear()

            if audio_path:
                turn[learner_audio_store.TRANSCRIPT_AUDIO_KEY] = audio_path

            self._transcript.append(turn)
            if self._session_id:
                queries.append_turn(self._session_id, turn)
            # Persist every turn regardless of display policy. Listening-first
            # modes can hide AI words without ever risking transcript loss.
            if self._should_display_transcript_turn(role, text, turn_idx):
                self._append_transcript_turn(role, text, turn_idx, audio_path=audio_path)
            if role == "user":
                self._detect_investigation_orders(text)
                self._update_phase_tracking_from_user_turn(text)
                self._on_user_turn(text)
            else:
                self._update_phase_tracking_from_patient_turn(text)
                self._on_patient_turn(text)
                # Free Talk brevity guard (no-op unless this session has one).
                from app.voice import brevity_nudge
                brevity_nudge.after_partner_turn(
                    getattr(self, "_brevity_guard", None),
                    getattr(self, "_voice_client", None),
                    getattr(self, "_voice_loop", None),
                    role, text,
                )

        elif etype == "status":
            from app.voice import reconnect_policy
            status_text = event.get("text", "")
            # UI-18: distinguish "reconnecting" from a normal listening status —
            # both arrive as the same event type, told apart only by wording
            # (§bug found while porting: this used to render the reconnect
            # message under a plain "listening" mic state).
            if reconnect_policy.is_reconnect_status(status_text):
                self._reconnecting = True
                self._refresh_turn_badge()
                self._mic_label.config(text=status_text)
            else:
                self._reconnecting = False
                # Connection notices must not overwrite an active response/wait.
                if self._running and self._mic_state not in ("speaking", "waiting"):
                    self._set_mic_status("listening", status_text)
                else:
                    self._refresh_turn_badge()

        elif etype == "voice_diag":
            diag_event = str(event.get("event", "unknown"))
            details = {k: v for k, v in event.items() if k not in ("type", "event")}
            self._log_voice_diag(diag_event, **details)

        elif etype == "turn_end_dispatch_result":
            request_id = event.get("request_id")
            if (request_id == self._turn_wait_request_id
                    and event.get("session_id") == self._session_id):
                if event.get("success"):
                    started = self._turn_wait_started_at
                    latency_ms = int((time.monotonic() - started) * 1000) if started else None
                    self._log_voice_diag(
                        "turn_end_dispatched",
                        request_id=request_id,
                        latency_ms=latency_ms,
                    )
                    self._schedule_turn_wait_timeout(
                        request_id,
                        self._session_id,
                        "response",
                        self.TURN_RESPONSE_TIMEOUT_MS
                        if self._turn_wait_local_activity
                        else self.TURN_RESPONSE_NO_SPEECH_TIMEOUT_MS,
                    )
                else:
                    self._log_voice_diag(
                        "turn_end_dispatch_failed",
                        request_id=request_id,
                        error_type=event.get("error_type", ""),
                        level="WARNING",
                    )
                    self._recover_turn_wait(
                        request_id,
                        reason="dispatch_failed",
                        notify=True,
                    )

        elif etype == "model_used":
            model = event.get("model")
            if model:
                self._active_voice_model = model
            if self._session_id and model:
                queries.update_session_models(self._session_id, voice_model=model)

        elif etype == "usage":
            # One completed response's provider-reported counts. Summed here and
            # written once at session end: Gemini Live's prompt counts already
            # include the reprocessed context, so the running total is what the
            # provider actually bills (ledger LOG-22 / LOG-29d).
            usage = event.get("usage")
            if usage is not None:
                try:
                    self._voice_usage = (
                        usage if self._voice_usage is None else self._voice_usage + usage
                    )
                except ValueError:
                    # Two providers in one session cannot be summed into a total
                    # any pricing table can price. Keep the first rather than
                    # producing a number nothing can price.
                    pass

        elif etype == "audio_turn_started":
            # OpenAI exposes response.created before the first audio delta.
            # Treat that as the turn boundary so local residual speed cannot
            # change while the provider-side speed is still queued.
            self._acknowledge_turn_response("audio_turn_started")
            self._ai_audio_turn_active = True
            self._set_mic_status("speaking", "⏳ AI preparing response…")

        elif etype == "audio_out":
            data = event.get("data")
            if data:
                self._acknowledge_turn_response("audio_out")
                self._ai_audio_turn_active = True
                if self._audio_player is None:
                    self._set_mic_status("speaking", "🔊 AI Speaking…")
                elif self._speed_plan and self._speed_plan.buffer_full_turn:
                    self._buffered_ai_audio.extend(data)
                    # This is still the model's turn even though local playback
                    # waits for the complete buffer. Mark it as speaking so the
                    # normal echo-prevention setting sends silence rather than
                    # accidentally interrupting an unheard response.
                    self._set_mic_status("speaking", "⏳ Buffering complete AI turn…")
                else:
                    self._audio_player.play(data)
                    self._set_mic_status("speaking", "🔊 AI Speaking…")

        elif etype == "audio_turn_done":
            self._acknowledge_turn_response("audio_turn_done")
            self._flush_buffered_ai_audio()
            if self._audio_player is not None and hasattr(self._audio_player, "finish_turn"):
                self._audio_player.finish_turn()
            self._finish_ai_audio_turn()

        elif etype == "audio_interrupted":
            self._acknowledge_turn_response("audio_interrupted")
            self._buffered_ai_audio.clear()
            if self._audio_player is not None:
                self._audio_player.clear()
            self._finish_ai_audio_turn()

        elif etype == "error":
            pending_request = self._turn_wait_request_id
            if pending_request is not None:
                self._recover_turn_wait(
                    pending_request,
                    reason="voice_error",
                    notify=False,
                )
            self._log_voice_diag(
                "voice_error",
                error_type="provider_error",
                level="WARNING",
            )
            error_message = event.get("message", "Unknown error")
            from app.voice import reconnect_policy
            if reconnect_policy.is_exhausted_message(error_message):
                self._reconnecting = False
                self._connection_failed = True
                self._refresh_turn_badge()
            self._append_error_message(error_message)
            self._track_session_error("voice_stream")

        elif etype == "scene_transition_proposal":
            self._on_scene_transition_proposal(event)

        elif etype == "scene_transition_dismissed":
            call_id = event.get("id")
            if self._scene_transition is not None and self._scene_transition.get("id") == call_id:
                self._cancel_scene_transition_timer()
                self._scene_transition = None
                self._render_scene_transition_widgets()

        elif etype == "session_end":
            if self._running:
                self._on_stop()

    # ── Survival "Advanced Beta" scene transitions (ledger UI-30) ────────────

    def _build_scene_transition_widgets(self, parent: tk.Frame, theme) -> None:
        """Proposal chip / relay fact card / return bar, stacked above the transcript.

        Three ``tk.Frame``s, each ``pack_forget()`` by default — the tkinter
        equivalent of a Compose value being null and the block not composing
        at all (see the UI-30 spec card). Colors: chip=accent/on_accent, relay
        card=info_bg/border, return bar=surface/border — a deliberate reuse of
        existing tokens, not a new brand decision: Android's own three roles
        are unbranded Material3 baseline colors with no app palette behind
        them to match (see docs/parity/specs/UI-30.md's "Android를 따라 할
        근거 자체가 없는 드문 사례").
        """
        p = theme.PALETTE

        chip = tk.Frame(parent, bg=p["accent"])
        self._scene_chip_frame = chip
        self._scene_chip_title_var = tk.StringVar()
        self._scene_chip_desc_var = tk.StringVar()
        tk.Label(
            chip, textvariable=self._scene_chip_title_var, bg=p["accent"], fg=p["on_accent"],
            font=("Segoe UI", 10, "bold"), anchor="w", justify=tk.LEFT, wraplength=560,
        ).pack(fill=tk.X, padx=10, pady=(8, 0))
        tk.Label(
            chip, textvariable=self._scene_chip_desc_var, bg=p["accent"], fg=p["on_accent"],
            font=("Segoe UI", 9), anchor="w", justify=tk.LEFT, wraplength=560,
        ).pack(fill=tk.X, padx=10, pady=(2, 4))
        chip_btn_row = tk.Frame(chip, bg=p["accent"])
        chip_btn_row.pack(fill=tk.X, padx=10, pady=(0, 6))
        ttk.Button(
            chip_btn_row, text=t("scene_transition.accept", "Let's go"), style=theme.ACCENT_BUTTON,
            command=lambda: self._decide_scene_transition(True),
        ).pack(side=tk.LEFT)
        tk.Button(
            chip_btn_row, text=t("scene_transition.decline", "Not now"),
            bg=p["accent"], fg=p["on_accent"], relief=tk.FLAT, bd=0,
            activebackground=p["accent_hover"], font=("Segoe UI", 9),
            command=lambda: self._decide_scene_transition(False),
        ).pack(side=tk.LEFT, padx=(8, 0))
        # timeoutMillis varies with the session's tool-call mode (blocking vs
        # non-blocking) on Android; the desktop always declares the tool
        # non-blocking (see gemini_client._build_live_config), so a single
        # PROPOSAL_TIMEOUT_MILLIS is the only value this bar ever animates —
        # still read from the event's timeout_ms, never hardcoded here.
        self._scene_chip_progress = ttk.Progressbar(chip, mode="determinate", maximum=1000, length=200)
        self._scene_chip_progress.pack(fill=tk.X, padx=10, pady=(0, 8))

        card = tk.Frame(parent, bg=p["info_bg"], highlightbackground=p["border"], highlightthickness=1)
        self._relay_card_frame = card
        self._relay_card_header_var = tk.StringVar()
        self._relay_card_guidance_var = tk.StringVar()
        tk.Label(
            card, textvariable=self._relay_card_header_var, bg=p["info_bg"], fg=p["info_ink"],
            font=("Segoe UI", 10, "bold"), anchor="w",
        ).pack(fill=tk.X, padx=10, pady=(8, 0))
        tk.Label(
            card, textvariable=self._relay_card_guidance_var, bg=p["info_bg"], fg=p["text_muted"],
            font=("Segoe UI", 9), anchor="w", justify=tk.LEFT, wraplength=560,
        ).pack(fill=tk.X, padx=10, pady=(2, 4))
        self._relay_card_facts_frame = tk.Frame(card, bg=p["info_bg"])
        self._relay_card_facts_frame.pack(fill=tk.X, padx=10)
        relay_btn_row = tk.Frame(card, bg=p["info_bg"])
        relay_btn_row.pack(fill=tk.X, padx=10, pady=(4, 8))
        self._relay_card_action_btn = ttk.Button(relay_btn_row, style=theme.ACCENT_BUTTON)
        self._relay_card_action_btn.pack(side=tk.RIGHT)

        bar = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"], highlightthickness=1)
        self._return_bar_frame = bar
        self._return_bar_var = tk.StringVar()
        tk.Label(
            bar, textvariable=self._return_bar_var, bg=p["surface"], fg=p["text"],
            font=("Segoe UI", 9), anchor="w",
        ).pack(side=tk.LEFT, padx=10, pady=6)
        tk.Button(
            bar, text=t("scene_transition.go_back", "Go back"), bg=p["surface"], fg=p["primary_bright"],
            relief=tk.FLAT, bd=0, font=("Segoe UI", 9, "underline"),
            command=self._on_return_to_previous_character,
        ).pack(side=tk.RIGHT, padx=10, pady=6)

    def _render_scene_transition_widgets(self) -> None:
        """Sync the three frames to current state. Idempotent — safe to call after any mutation."""
        self._scene_chip_frame.pack_forget()
        self._relay_card_frame.pack_forget()
        self._return_bar_frame.pack_forget()

        proposal = self._scene_transition
        if proposal is not None:
            icon = {
                "move": "📍", "time_skip": "⏭️", "new_character": "🧑",
                "solo_errand": "🚶", "return_to_previous": "↩️",
            }.get(proposal.get("transition_type"), "")
            self._scene_chip_title_var.set(f"{icon} {proposal.get('title', '')}".strip())
            self._scene_chip_desc_var.set(proposal.get("description", ""))
            self._scene_chip_frame.pack(fill=tk.X, before=self._transcript_text, pady=(0, 2))

        card = self._relay_fact_card
        if card is not None:
            header = t("scene_transition.relay_header", "📋 What you found out")
            place = card.get("place", "")
            if place:
                header += f" · {place}"
            self._relay_card_header_var.set(header)
            awaiting = card.get("awaiting_return", True)
            self._relay_card_guidance_var.set(
                t("scene_transition.relay_reading",
                  "Take your time reading these — nobody is waiting on you yet.")
                if awaiting else
                t("scene_transition.relay_reporting",
                  "They weren't with you — tell them all of this in your own words.")
            )
            for child in self._relay_card_facts_frame.winfo_children():
                child.destroy()
            from app.ui import theme as _t
            for fact in card.get("facts", []):
                tk.Label(
                    self._relay_card_facts_frame, text=f"• {fact}", bg=_t.PALETTE["info_bg"],
                    fg=_t.PALETTE["text"], font=("Segoe UI", 9), anchor="w", justify=tk.LEFT,
                    wraplength=540,
                ).pack(fill=tk.X, anchor="w")
            self._relay_card_action_btn.config(
                text=t("scene_transition.relay_report", "I'm back — tell them") if awaiting
                else t("scene_transition.relay_done", "Done reporting"),
                command=self._on_relay_card_report if awaiting else self._on_relay_card_done,
            )
            self._relay_card_frame.pack(fill=tk.X, before=self._transcript_text, pady=(0, 2))

        if self._scene_character_role:
            role = self._scene_character_role.strip() or "someone else"
            self._return_bar_var.set(t(
                "scene_transition.with_character", "🧑 You're talking to {role}", role=role))
            self._return_bar_frame.pack(fill=tk.X, before=self._transcript_text, pady=(0, 2))

    def _reset_scene_transition_state(self) -> None:
        """Cleared at session end (spec: chip/card/stand-in role never survive a session)."""
        self._cancel_scene_transition_timer()
        self._scene_transition = None
        self._relay_fact_card = None
        self._pending_relay_proposal = None
        self._scene_character_role = None
        self._scene_previous_role = ""
        if hasattr(self, "_scene_chip_frame"):
            self._render_scene_transition_widgets()

    def _append_narrator_turn(self, text: str) -> None:
        """[SCENE CHANGE] stage-direction line (ledger UI-30): a centered italic line, not a
        speech bubble. Persisted like any other turn but exempt from ear-only hiding — it is
        stage direction, not something the partner said (matches Android's NARRATOR_ROLE
        exclusion from fluency_metrics.is_partner_turn / the ear-only reveal).
        """
        turn_idx = len(self._transcript)
        turn = {"turn_index": turn_idx, "role": NARRATOR_ROLE, "text": text, "ts": time.time()}
        self._transcript.append(turn)
        if self._session_id:
            queries.append_turn(self._session_id, turn)
        tw = self._transcript_text
        tw.config(state=tk.NORMAL)
        tw.insert(tk.END, f"{text}\n\n", "narrator")
        tw.config(state=tk.DISABLED)
        if getattr(self, "_transcript_autoscroll", True):
            tw.see(tk.END)

    def _scene_transition_proposal_from_dict(self, event: dict) -> scene_transition.SceneTransitionProposal:
        return scene_transition.SceneTransitionProposal(
            id=event.get("id", ""),
            type=scene_transition.SceneTransitionType.from_wire(event.get("transition_type")),
            title=event.get("title", ""),
            description=event.get("description", ""),
            new_character_role=event.get("new_character_role", ""),
            place=event.get("place", ""),
        )

    def _on_scene_transition_proposal(self, event: dict) -> None:
        self._scene_transition = dict(event)
        timeout_ms = int(event.get("timeout_ms") or scene_transition.PROPOSAL_TIMEOUT_MILLIS)
        self._start_scene_transition_timer(timeout_ms)
        self._render_scene_transition_widgets()

    def _start_scene_transition_timer(self, timeout_ms: int) -> None:
        self._cancel_scene_transition_timer()
        self._scene_transition_total_ms = max(timeout_ms, 1)
        self._scene_transition_deadline = time.time() + timeout_ms / 1000.0
        self._tick_scene_transition_timeout()

    def _cancel_scene_transition_timer(self) -> None:
        if self._scene_transition_after_id is not None:
            try:
                self.parent_frame.after_cancel(self._scene_transition_after_id)
            except Exception:
                pass
            self._scene_transition_after_id = None
        self._scene_transition_deadline = None

    def _tick_scene_transition_timeout(self) -> None:
        if self._scene_transition is None or self._scene_transition_deadline is None:
            return
        remaining = self._scene_transition_deadline - time.time()
        fraction = max(0.0, min(1.0, remaining / (self._scene_transition_total_ms / 1000.0)))
        if hasattr(self, "_scene_chip_progress"):
            self._scene_chip_progress["value"] = fraction * 1000
        if remaining <= 0:
            self._scene_transition_after_id = None
            self._on_scene_transition_timeout()
            return
        self._scene_transition_after_id = self.parent_frame.after(100, self._tick_scene_transition_timeout)

    def _decide_scene_transition(self, accept: bool) -> None:
        if accept:
            self._accept_scene_transition()
        else:
            self._decline_scene_transition()

    def _decline_scene_transition(self) -> None:
        event = self._scene_transition
        if event is None:
            return
        self._cancel_scene_transition_timer()
        self._scene_transition = None
        self._render_scene_transition_widgets()
        proposal = self._scene_transition_proposal_from_dict(event)
        self._respond_scene_transition(proposal, scene_transition.SceneTransitionOutcome.DECLINED_BY_USER)

    def _on_scene_transition_timeout(self) -> None:
        event = self._scene_transition
        if event is None:
            return
        self._cancel_scene_transition_timer()
        self._scene_transition = None
        self._render_scene_transition_widgets()
        proposal = self._scene_transition_proposal_from_dict(event)
        self._respond_scene_transition(proposal, scene_transition.SceneTransitionOutcome.EXPIRED_UNANSWERED)

    def _accept_scene_transition(self) -> None:
        event = self._scene_transition
        if event is None:
            return
        self._cancel_scene_transition_timer()
        self._scene_transition = None
        self._render_scene_transition_widgets()
        proposal = self._scene_transition_proposal_from_dict(event)

        is_solo_errand = proposal.type is scene_transition.SceneTransitionType.SOLO_ERRAND
        relay_facts: list[str] = []
        if is_solo_errand:
            from app.analysis import scene_transition_catalog
            category = (self.current_case or {}).get("category")
            relay_facts = scene_transition_catalog.load().errand_facts(category, proposal.place)
            if not relay_facts:
                # Not a refusal: the learner said yes and the app could not
                # deliver a relay task. Telling the model it was turned down
                # would make it back off from an idea nobody rejected.
                self._respond_scene_transition(
                    proposal, scene_transition.SceneTransitionOutcome.EXPIRED_UNANSWERED)
                self._set_mic_status(
                    "listening", "That errand didn't work out — carry on where you are.")
                return

        self._append_narrator_turn(scene_transition.transcript_line_for(proposal, relay_facts))
        # Read by prompt_builder's RELAY_TASK_SCORING_NOTE gate
        # (case_data.get("advanced_beta")) and mirrors Android's unconditional
        # recordLearningEvent("scene_transition", ...) at accept time. Also
        # what re-persists the snapshot to the DB (see _record_learning_event) —
        # relayed_facts below piggybacks on that same flush.
        self._record_learning_event("scene_transition", transition_type=proposal.type.wire, title=proposal.title)

        if is_solo_errand:
            self._relay_fact_card = {
                "place": proposal.place or proposal.title,
                "facts": relay_facts,
                "awaiting_return": True,
            }
            self._pending_relay_proposal = event
            # Read by prompt_builder's RELAY_TASK_SCORING_NOTE
            # (case_data.get("relay_facts")) so post-session scoring can grade the
            # report against what the learner was actually handed. Mutates the
            # frozen *snapshot*, not self.current_case — analysis reads
            # self._active_case_snapshot (see _analysis_session_context), which
            # was already deep-copied at session start. Appended, not
            # overwritten — a session may run more than one errand. The
            # _record_learning_event call above already flushed this session's
            # snapshot to the DB once; re-persisted again here since this key
            # is set after that call.
            snapshot = getattr(self, "_active_case_snapshot", None)
            if isinstance(snapshot, dict):
                snapshot.setdefault("relay_facts", []).append({
                    "place": proposal.place or proposal.title,
                    "facts": list(relay_facts),
                })
                session_id = getattr(self, "_session_id", None)
                if session_id:
                    try:
                        queries.update_session_case_snapshot(session_id, snapshot)
                    except Exception:
                        pass
            self._render_scene_transition_widgets()
            # Stage 3: the learner is off on the errand now, reading the facts
            # they were handed. Only the stage direction waits for their tap —
            # releasing it here would have the partner ask "so what did they
            # say?" while the learner is still on the first line. The
            # acceptance itself is answered right away so the model stays
            # unblocked.
            self._respond_scene_transition(proposal, scene_transition.SceneTransitionOutcome.ACCEPTED)
            return

        self._respond_scene_transition(proposal, scene_transition.SceneTransitionOutcome.ACCEPTED)
        stage_direction = scene_transition.stage_direction_for(proposal)
        if not proposal.type.requires_reconnect:
            self._send_scene_stage_direction(stage_direction)
            return
        self._begin_character_switch(proposal, stage_direction)

    def _on_relay_card_report(self) -> None:
        """'I'm back — tell them': release the deferred stage direction; the card stays up as a
        reference list (Android: the card converts, it does not close)."""
        event = self._pending_relay_proposal
        if event is None:
            return
        self._pending_relay_proposal = None
        if self._relay_fact_card is not None:
            self._relay_fact_card["awaiting_return"] = False
        proposal = self._scene_transition_proposal_from_dict(event)
        self._send_scene_stage_direction(scene_transition.stage_direction_for(proposal))
        self._render_scene_transition_widgets()

    def _on_relay_card_done(self) -> None:
        """'Done reporting': dismiss the card. Defensive fallback — release the stage direction
        first if 'I'm back' was somehow never tapped, so the scene is never left stalled."""
        if self._pending_relay_proposal is not None:
            self._on_relay_card_report()
        self._relay_fact_card = None
        self._render_scene_transition_widgets()

    def _respond_scene_transition(
        self, proposal: scene_transition.SceneTransitionProposal,
        outcome: scene_transition.SceneTransitionOutcome,
    ) -> None:
        client = self._voice_client
        loop = getattr(self, "_voice_loop", None)
        # respond_to_scene_transition/switch_character exist only on
        # GeminiLiveClient — the only client that ever emits a
        # scene_transition_proposal event in the first place, so this branch
        # is unreachable for any other backend today. Guarded anyway rather
        # than relying on that invariant never changing.
        if client is None or loop is None or loop.is_closed() or not hasattr(
                client, "respond_to_scene_transition"):
            return
        try:
            asyncio.run_coroutine_threadsafe(
                client.respond_to_scene_transition(proposal.id, proposal.name, outcome), loop)
        except RuntimeError:
            pass

    def _send_scene_stage_direction(self, text: str) -> None:
        client = self._voice_client
        loop = getattr(self, "_voice_loop", None)
        if client is None or loop is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(client.send_text(text), loop)
        except RuntimeError:
            pass

    def _begin_character_switch(
        self, proposal: scene_transition.SceneTransitionProposal, stage_direction: str,
    ) -> None:
        from app.analysis import prompt_builder
        returning = proposal.type is scene_transition.SceneTransitionType.RETURN_TO_PREVIOUS
        case = self.current_case or {}
        accent = case.get("listening_accent", "us")
        style = case.get("speech_style", "clear")
        if returning:
            base_prompt = self._active_prompt_snapshot or ""
            new_prompt = base_prompt + prompt_builder.scene_return_note(
                proposal.description or proposal.title, self._scene_character_role or "")
            self._scene_character_role = None
        else:
            new_prompt = prompt_builder.build_scene_character_prompt(
                proposal.new_character_role, proposal.description or proposal.title,
                self._scene_previous_role, accent=accent, style=style)
            self._scene_character_role = (proposal.new_character_role or "").strip() or "someone else"
        self._render_scene_transition_widgets()

        client = self._voice_client
        loop = getattr(self, "_voice_loop", None)
        if client is None or loop is None or loop.is_closed() or not hasattr(client, "switch_character"):
            return
        try:
            asyncio.run_coroutine_threadsafe(
                client.switch_character(new_prompt, stage_direction, returning=returning), loop)
        except RuntimeError:
            pass

    def _on_return_to_previous_character(self) -> None:
        """The learner's own "Go back" tap — not a model-initiated proposal, so there is no
        outstanding tool call to answer (mirrors Android's blank-id synthesized proposal)."""
        if not self._scene_character_role:
            return
        proposal = scene_transition.SceneTransitionProposal(
            id="", type=scene_transition.SceneTransitionType.RETURN_TO_PREVIOUS,
            title="", description="",
        )
        self._append_narrator_turn(scene_transition.transcript_line_for(proposal))
        self._begin_character_switch(proposal, scene_transition.stage_direction_for(proposal))

    # ── Transcript display ────────────────────────────────────────────────────

    def _flush_buffered_ai_audio(self) -> None:
        if not self._buffered_ai_audio or self._audio_player is None:
            return
        data = bytes(self._buffered_ai_audio)
        self._buffered_ai_audio.clear()
        speed = self._speed_plan.local_speed if self._speed_plan else 1.0
        if hasattr(self._audio_player, "play_complete"):
            self._audio_player.play_complete(data, speed=speed)
        else:
            self._audio_player.play(data)
        self._set_mic_status("speaking", "🔊 AI Speaking (buffered speed)…")

    def _finish_ai_audio_turn(self) -> None:
        self._ai_audio_turn_active = False
        if self._pending_speed_plan is not None:
            plan = self._pending_speed_plan
            self._pending_speed_plan = None
            self._activate_speed_plan(plan)

    def _append_transcript_turn(self, role: str, text: str, turn_index: int, audio_path: str = "") -> None:
        tw = self._transcript_text
        tw.config(state=tk.NORMAL)
        tag = "patient" if role in ("patient", "interviewer") else "user"
        if role == "patient" and self._is_warmup_case(self.current_case):
            label = t("session.partner_label", "PARTNER")
        else:
            label = self._transcript_role_label(role)
        if audio_path:
            label += "  " + t("session.mic_listening", "🔊 (Click to listen)")

        tw.insert(tk.END, f"[{turn_index}] {label}", "turn_label")

        # UI-13 · AI-response report entry point ① (surface="live_patient_response").
        # Only the AI's own turns are reportable — the learner's own speech isn't.
        if tag == "patient":
            report_tag = f"report_turn_{turn_index}"
            tw.insert(tk.END, "  ", "turn_label")
            tw.insert(tk.END, t("ai_report.entry_link", "⚑ Report"),
                     ("turn_label", report_tag))
            tw.tag_bind(report_tag, "<Button-1>",
                       lambda e, resp=text: self._report_ai_turn(resp))
            from app.ui import theme as _theme
            tw.tag_config(report_tag, foreground=_theme.PALETTE["danger"])
            tw.tag_raise(report_tag)  # win the foreground color over "turn_label"
        tw.insert(tk.END, "\n", "turn_label")

        start_idx = tw.index(tk.END)
        tw.insert(tk.END, f"{text}\n\n", tag)

        if audio_path:
            turn_tag = f"turn_audio_{turn_index}"
            tw.tag_add(turn_tag, start_idx, tw.index(f"{tk.END}-2c"))
            tw.tag_bind(turn_tag, "<Button-1>", lambda e, p=audio_path: self._play_turn_audio(p))

        tw.config(state=tk.DISABLED)
        if getattr(self, "_transcript_autoscroll", True):
            tw.see(tk.END)

    @staticmethod
    def _resolve_legacy_turn_audio(path: str) -> Optional[str]:
        """Absolute path of a clip saved before LOG-30, or None.

        Those turns stored `audio/session_N_turn_I.wav` under `data/`. The files
        are still on disk and are still the learner's own voice, so old sessions
        keep playing; only new turns use the learner-audio root. Containment is
        checked the same way the new store checks it — the path comes from a
        stored transcript either way.
        """
        if not path or not path.strip():
            return None
        try:
            root = os.path.realpath(os.path.join(config.DATA_DIR, "audio"))
            candidate = os.path.realpath(os.path.join(config.DATA_DIR, path))
        except OSError:
            return None
        if not candidate.startswith(root + os.sep) or not os.path.isfile(candidate):
            return None
        return candidate

    def _report_ai_turn(self, ai_response: str) -> None:
        from app.ui.report_dialogs import show_ai_response_report_dialog
        show_ai_response_report_dialog(
            self.parent_frame, ai_response=ai_response,
            surface="live_patient_response",
            provider=self._active_voice_backend, model=self._active_voice_model,
        )

    def _play_turn_audio(self, path: str) -> None:
        full_path = learner_audio_store.resolve(path)
        if full_path is None:
            full_path = self._resolve_legacy_turn_audio(path)
        if full_path is None:
            return


        def play():
            try:
                from app.voice.audio_io import sounddevice_available
                if not sounddevice_available():
                    return
                import sounddevice as sd
                with wave.open(full_path, "rb") as wf:
                    data = wf.readframes(wf.getnframes())
                    import numpy as np
                    samples = np.frombuffer(data, dtype=np.int16)
                    sd.play(samples, samplerate=wf.getframerate())
            except Exception as e:
                print(f"Failed to play turn audio: {e}")
                
        threading.Thread(target=play, daemon=True).start()

    def _append_system_message(self, text: str) -> None:
        tw = self._transcript_text
        tw.config(state=tk.NORMAL)
        tw.insert(tk.END, f"ℹ {text}\n\n", "system")
        tw.config(state=tk.DISABLED)
        if getattr(self, "_transcript_autoscroll", True):
            tw.see(tk.END)

    def _track_session_error(self, reason: str) -> None:
        """Coarse funnel telemetry: that a session error happened — never its
        text (error messages can embed device names, paths, or key fragments).
        ``reason`` is one of a small fixed set of labels chosen at call sites."""
        try:
            from app import telemetry
            telemetry.track(
                "session_error",
                reason=reason,
                backend=queries.get_setting("voice_backend", ""),
            )
        except Exception:
            pass

    def _append_error_message(self, text: str) -> None:
        tw = self._transcript_text
        tw.config(state=tk.NORMAL)
        tw.insert(tk.END, f"⚠ {text}\n\n", "error")
        tw.config(state=tk.DISABLED)
        if getattr(self, "_transcript_autoscroll", True):
            tw.see(tk.END)

    def _on_transcript_scroll(self, first: str, last: str) -> None:
        """Called whenever the transcript scrollbar position changes.

        Pauses auto-scroll while the user is browsing earlier content;
        resumes when they scroll back to the bottom.
        """
        self._transcript_scrollbar.set(first, last)
        # At the bottom when 'last' is 1.0 (full content visible) or very close.
        at_bottom = float(last) >= 0.999
        self._transcript_autoscroll = at_bottom

    def _on_transcript_mousewheel(self, event) -> None:
        """Any upward wheel movement pauses auto-scroll."""
        delta = getattr(event, "delta", 0)
        num = getattr(event, "num", 0)
        scrolling_up = delta > 0 or num == 4
        if scrolling_up:
            self._transcript_autoscroll = False

    def _clear_transcript_display(self) -> None:
        self._transcript_text.config(state=tk.NORMAL)
        self._transcript_text.delete("1.0", tk.END)
        self._transcript_text.config(state=tk.DISABLED)
        self._transcript_autoscroll = True

    def _show_transcript_placeholder(self) -> None:
        """Friendly empty state: before the first ● Start, the transcript is a
        huge blank void that leaves a new user guessing what to do. Name the
        one action that matters (it disappears the moment a session begins)."""
        from app.i18n import t
        tw = self._transcript_text
        tw.config(state=tk.NORMAL)
        tw.delete("1.0", tk.END)
        tw.insert(tk.END, "\n\n\n\n")
        tw.insert(tk.END,
                  t("session.empty_title", "🎙  Your conversation will appear here") + "\n",
                  "placeholder_title")
        tw.insert(tk.END,
                  t("session.empty_body",
                    "Pick a case above, then press  ● Start  below.\n"
                    "Speak naturally in English — every word is transcribed live.\n"
                    "When you're done, press  ■ End & Analyze  for scored feedback."),
                  "placeholder_body")
        tw.config(state=tk.DISABLED)

    # ── Timer ─────────────────────────────────────────────────────────────────

    # Default station lengths (minutes) when the case does not set its own
    # "station_minutes" — modelled on a typical OSCE station and a standard
    # residency interview slot. Coaching/beginner cases run untimed.
    DEFAULT_STATION_MINUTES = {"encounter": 8, "interview": 10}

    def _resolve_time_limit(self) -> Optional[int]:
        case = self.current_case or {}
        explicit = case.get("station_minutes")
        if explicit:
            try:
                return int(float(explicit) * 60)
            except (TypeError, ValueError):
                pass
        if case.get("coaching_mode"):
            return None  # no time pressure for beginners
        minutes = self.DEFAULT_STATION_MINUTES.get(self.mode)
        return minutes * 60 if minutes else None

    def _tick_timer(self) -> None:
        if not self._running or not self._start_time:
            return
        elapsed = int(time.time() - self._start_time)
        minutes, seconds = divmod(elapsed, 60)
        text = f"⏱ {minutes:02d}:{seconds:02d}"
        color = "#374151"
        limit = self._time_limit_secs
        if limit:
            lm, ls = divmod(limit, 60)
            text += f" / {lm:02d}:{ls:02d}"
            remaining = limit - elapsed
            if remaining <= 0:
                color = "#dc2626"
                if not self._time_up_notified:
                    self._time_up_notified = True
                    from app.i18n import t
                    self._append_system_message(
                        t("session.station_timeout_msg", "⏰ Station time is up — wrap up now: summarize, check understanding, and close.")
                    )
            elif remaining <= 120:
                color = "#d97706"
        self._timer_label.config(text=text, foreground=color)

        # Update Dynamic Phase Tracker tick
        if self._phase_tracker_enabled():
            self._tick_phase_tracker()

        self._timer_after_id = self.parent_frame.after(1000, self._tick_timer)

    def _get_phase_budget(self, phase_idx: int) -> int:
        limit = self._time_limit_secs or 600
        ratios = {0: 0.10, 1: 0.40, 2: 0.20, 3: 0.15, 4: 0.15}
        return int(limit * ratios.get(phase_idx, 0.2))

    def _tick_phase_tracker(self) -> None:
        if not self._phase_tracker_enabled():
            return
        if not hasattr(self, "_phase_widgets") or not self._phase_widgets:
            return

        now = time.time()
        self._blink_state = not self._blink_state

        tracker = getattr(self, "phase_tracker", None)
        # Each phase keeps independent evidence. A jump to medications no
        # longer paints undetected initiation/HPI/PMH as completed.
        for p in range(5):
            f = self._phase_widgets[p]
            title_lbl = self._phase_title_labels[p]
            time_lbl = self._phase_time_labels[p]
            start_t = self._phase_start_times.get(p)
            progress = (
                tracker.phase_progress(p)
                if tracker is not None and hasattr(tracker, "phase_progress")
                else {"status": "active" if p == self._current_ui_phase else "not_started",
                      "covered": 0, "total": 0}
            )
            status = progress.get("status")
            count_text = (
                f" {progress['covered']}/{progress['total']}"
                if progress.get("total") else ""
            )

            if status in ("completed", "visited", "skipped"):
                next_start = self._phase_start_times.get(p + 1)
                if next_start and start_t:
                    spent = int(next_start - start_t)
                elif start_t:
                    spent = int(now - start_t)
                else:
                    spent = 0
                m, s = divmod(spent, 60)
                if status == "completed":
                    time_lbl.config(text=f"[{m:02d}:{s:02d}] ✓{count_text}")
                    f.config(highlightbackground="#10b981", bg="#ecfdf5")
                    title_lbl.config(bg="#ecfdf5", fg="#047857")
                    time_lbl.config(bg="#ecfdf5", fg="#047857")
                elif status == "visited":
                    time_lbl.config(text=f"[{m:02d}:{s:02d}] •{count_text}")
                    f.config(highlightbackground="#14b8a6", bg="#f0fdfa")
                    title_lbl.config(bg="#f0fdfa", fg="#0f766e")
                    time_lbl.config(bg="#f0fdfa", fg="#0f766e")
                else:
                    time_lbl.config(text="--:-- ?")
                    f.config(highlightbackground="#f59e0b", bg="#fffbeb")
                    title_lbl.config(bg="#fffbeb", fg="#b45309")
                    time_lbl.config(bg="#fffbeb", fg="#b45309")

            elif status == "active":
                if start_t:
                    spent = int(now - start_t)
                else:
                    spent = 0

                m, s = divmod(spent, 60)
                budget = self._get_phase_budget(p)

                if spent > budget:
                    time_lbl.config(text=f"[{m:02d}:{s:02d}] ⚠️{count_text}")
                    if self._blink_state:
                        f.config(highlightbackground="#f59e0b", bg="#fffbeb")
                        title_lbl.config(bg="#fffbeb", fg="#b45309")
                        time_lbl.config(bg="#fffbeb", fg="#b45309")
                    else:
                        f.config(highlightbackground="#3b82f6", bg="#eff6ff")
                        title_lbl.config(bg="#eff6ff", fg="#1d4ed8")
                        time_lbl.config(bg="#eff6ff", fg="#1d4ed8")
                else:
                    time_lbl.config(text=f"[{m:02d}:{s:02d}]{count_text}")
                    f.config(highlightbackground="#3b82f6", bg="#eff6ff")
                    title_lbl.config(bg="#eff6ff", fg="#1d4ed8")
                    time_lbl.config(bg="#eff6ff", fg="#1d4ed8")

            else:
                time_lbl.config(text="--:--")
                f.config(highlightbackground="#e5e7eb", bg="#f9fafb")
                title_lbl.config(bg="#f9fafb", fg="#9ca3af")
                time_lbl.config(bg="#f9fafb", fg="#9ca3af")

    def _update_phase_tracker_ui(self) -> None:
        self._tick_phase_tracker()


    # ── Mic indicator ────────────────────────────────────────────────────────

    def _set_mic_status(self, state: str, text: str) -> None:
        colors = {
            "listening": "#16a34a",
            "waiting": "#d97706",
            "speaking": "#d97706",
            "idle": "#9ca3af",
        }
        self._mic_state = state
        self._mic_label.config(text=text, foreground=colors.get(state, "#9ca3af"))
        waveform = getattr(self, "_mic_waveform", None)
        if waveform is not None:
            if state == "listening":
                waveform.pack(side=tk.LEFT, padx=(2, 4))
            else:
                # Flattens to a centerline before it's hidden rather than
                # freezing mid-bar, so a re-show never starts on a stale level.
                waveform.set_level(0.0, active=False)
                waveform.pack_forget()
        button = getattr(self, "_turn_end_btn", None)
        if button is not None:
            enabled = (
                getattr(self, "_running", False)
                and getattr(self, "_active_voice_backend", "") == "gemini"
                and state == "listening"
            )
            button.config(state=tk.NORMAL if enabled else tk.DISABLED)
        self._refresh_turn_badge()

    # ── UI-18: 8-state turn badge + user mute ───────────────────────────────

    def _refresh_turn_badge(self) -> None:
        from app.analysis import turn_state
        widget = getattr(self, "_turn_badge_label", None)
        if widget is None:
            return
        state = turn_state.derive_turn_state(
            running=getattr(self, "_running", False),
            connecting=getattr(self, "_running", False) and self._mic_state == "idle",
            reconnecting=self._reconnecting,
            connection_failed=self._connection_failed,
            mic_available=self._mic_hardware_available,
            mic_muted=self._user_muted,
            ai_speaking=self._mic_state in ("speaking", "waiting"),
        )
        badge = turn_state.badge_for(state, getattr(self, "mode", ""))
        widget.config(
            text=f"{badge.emoji} {t(badge.text_key, badge.text_default)}",
            foreground=badge.color,
        )
        mute_btn = getattr(self, "_mute_btn", None)
        if mute_btn is not None:
            can_mute = getattr(self, "_running", False) and self._mic_hardware_available
            mute_btn.config(
                state=tk.NORMAL if can_mute else tk.DISABLED,
                text=(t("session.unmute_btn", "🔊 Unmute") if self._user_muted
                      else t("session.mute_btn", "🔇 Mute")),
            )

    def _toggle_user_mute(self) -> None:
        self._user_muted = not self._user_muted
        self._refresh_turn_badge()

    def _apply_ai_speaking_pace(self, system_prompt: str) -> str:
        """Append the user's pace preference to the live model prompt.

        A tab can set ``self._pace_override`` (e.g. the Survival English tab's
        per-session pace picker) to take precedence over the global setting."""
        pace = getattr(self, "_pace_override", None) or queries.get_setting("ai_speaking_pace", "normal")
        if self.current_case is not None:
            try:
                self.current_case["ai_speaking_pace"] = pace
            except TypeError:
                pass
        try:
            from app.analysis.prompt_builder import ai_speaking_pace_instruction
            instruction = ai_speaking_pace_instruction(pace)
        except Exception:
            instruction = ""
        return f"{system_prompt}\n\n{instruction}" if instruction else system_prompt

    # ── Analysis progress UI ─────────────────────────────────────────────────

    def _show_analysis_progress(self, text: str) -> None:
        # `_analysis_running` (not winfo_ismapped()) is the "already open"
        # check: a tab that isn't the notebook's currently-selected page can
        # stay unmapped even after pack(), which used to reset the checklist
        # log back to empty on every single call.
        first_call = not self._analysis_running
        if first_call:
            self._analysis_stage_log: list[str] = []
            self._analysis_running = True
            self._analysis_skip_requested = False
            self._analysis_progress_frame.pack(fill=tk.X, padx=0, pady=(0, 2),
                                               before=self._transcript_text)
            self._analysis_progressbar.start(12)
        # Accumulating checklist: every prior line is done (✓), the newest is
        # in progress (…) — UI-18's "3단계 체크리스트" spirit, without forcing
        # this pipeline's real step order into a fixed 3-name template.
        log = getattr(self, "_analysis_stage_log", [])
        if log:
            log[-1] = f"✓ {log[-1].split(' ', 1)[-1]}"
        log.append(f"… {text}")
        self._analysis_stage_log = log
        self._analysis_status_var.set("\n".join(log))

    def _hide_analysis_progress(self) -> None:
        self._analysis_running = False
        self._analysis_progressbar.stop()
        self._analysis_progress_frame.pack_forget()

    def _skip_analysis(self) -> None:
        """UI-18 AnalyzingScreen "Skip (keep transcript)": stop waiting now.

        The transcript is already safe (persisted per turn), so this only
        suppresses the Feedback window / fluency-summary popup this analysis
        would otherwise open when it finishes — the already-dispatched AI
        call still runs to completion and its result is still saved (SRS
        cards, error tracker, and debrief-commitment updates all happen deep
        inside that worker; unwinding them mid-flight risked leaving those in
        an inconsistent state, so this is a deliberately narrower "skip" than
        a true cancel). The scored result is still reachable from History
        once that screen ships (UI-19).
        """
        self._analysis_skip_requested = True
        self._hide_analysis_progress()
        self._append_system_message(t(
            "session.analysis_skip_confirm",
            "Not waiting for feedback — the scored result will still be "
            "saved and reachable from History when it's ready.",
        ))

    # ── Analysis flow ────────────────────────────────────────────────────────

    def _run_analysis(self, duration: int) -> None:
        self._show_analysis_progress("Starting analysis…")
        # Self-assessment and SOAP note are now collected inside the Feedback
        # window after the user has seen the summary — no blocking pre-analysis
        # popups. We start analysis immediately with no self scores or student
        # SOAP; both can be submitted from the Feedback window's dedicated tabs.
        self._do_analysis(duration, self_scores=None, student_soap=None)

    def _show_self_assessment_dialog(self, duration: int) -> None:
        if not self.current_eval:
            self._check_soap_note_dialog(duration, self_scores=None)
            return

        metrics = self.current_eval.get("metrics", {})
        if not metrics:
            self._check_soap_note_dialog(duration, self_scores=None)
            return

        dialog = tk.Toplevel(self.parent_frame)
        dialog.title("Self-Assessment")
        # No fixed geometry: size to content so the sliders and the submit
        # button are never clipped on high-DPI displays.
        dialog.resizable(False, False)
        dialog.grab_set()

        # Anchored to the bottom edge first so it can never be the clipped part.
        btn_row = tk.Frame(dialog)
        btn_row.pack(side=tk.BOTTOM, pady=16)
        submit_btn = ttk.Button(btn_row, text="Submit Self-Assessment")
        submit_btn.pack(side=tk.LEFT, padx=8)
        skip_btn = ttk.Button(btn_row, text="Skip →",
                              command=lambda: (dialog.destroy(),
                                              self._check_soap_note_dialog(duration, self_scores=None)))

        tk.Label(dialog, text="How did you feel you performed?",
                 font=("Segoe UI", 11, "bold")).pack(pady=(16, 4))
        tk.Label(dialog, text="Rate yourself on each dimension (0 = poor, 10 = excellent)",
                 font=("Segoe UI", 9), foreground="#6b7280").pack(pady=(0, 12))

        sliders: dict[str, tk.DoubleVar] = {}
        for key, meta in metrics.items():
            row = tk.Frame(dialog)
            row.pack(fill=tk.X, padx=20, pady=4)
            tk.Label(row, text=meta.get("label", key), width=26, anchor="w",
                     font=("Segoe UI", 10)).pack(side=tk.LEFT)
            # 0-100 integers, matching Android's self-assessment slider
            # (FeedbackScreen.kt: valueRange = 0f..100f, default 50) and the
            # scale the AI scores are now stored on. See LOG-32.
            var = tk.DoubleVar(value=float(score_scale.SELF_ASSESSMENT_DEFAULT))
            sliders[key] = var
            scale = ttk.Scale(row, from_=0, to=score_scale.STORAGE_MAX,
                              orient=tk.HORIZONTAL, variable=var, length=160)
            scale.pack(side=tk.LEFT, padx=8)
            val_label = tk.Label(row, text=str(score_scale.SELF_ASSESSMENT_DEFAULT),
                                 width=4, font=("Segoe UI", 10))
            val_label.pack(side=tk.LEFT)
            scale.config(command=lambda v, lbl=val_label: lbl.config(text=f"{round(float(v))}"))

        def submit():
            self_scores = {k: float(round(v.get())) for k, v in sliders.items()}
            if self._session_id:
                queries.save_self_scores(self._session_id, self_scores)
            dialog.destroy()
            self._check_soap_note_dialog(duration, self_scores=self_scores)

        submit_btn.config(command=submit)
        skip_btn.pack(side=tk.LEFT, padx=8)
        from app.ui import dialogs
        dialogs.retint_default_bg(dialog)
        dialogs.place_window(dialog, self.parent_frame)
        dialog.wait_window()

    def _check_soap_note_dialog(self, duration: int, self_scores: Optional[dict]) -> None:
        if queries.get_setting("student_soap_note_typing") == "true":
            dialog = tk.Toplevel(self.parent_frame)
            dialog.title("Write Your SOAP Note")
            dialog.grab_set()

            soap_btn = ttk.Button(dialog, text="Submit SOAP Note")
            soap_btn.pack(side=tk.BOTTOM, pady=16)

            tk.Label(dialog, text="Please write your SOAP note based on the encounter.", font=("Segoe UI", 11, "bold")).pack(pady=10)

            soap_vars = {}
            for key, label in [("subjective", "Subjective (S)"), ("objective", "Objective (O)"), ("assessment", "Assessment (A)"), ("plan", "Plan (P)")]:
                tk.Label(dialog, text=label, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=10)
                text = tk.Text(dialog, height=4, font=("Segoe UI", 10))
                text.pack(fill=tk.X, padx=10, pady=2)
                soap_vars[key] = text

            def submit_soap():
                soap_text = {k: v.get("1.0", tk.END).strip() for k, v in soap_vars.items()}
                combined = json.dumps(soap_text)
                if self._session_id:
                    queries.save_student_soap(self._session_id, combined)
                dialog.destroy()
                self._do_analysis(duration, self_scores, student_soap=soap_text)

            soap_btn.config(command=submit_soap)
            from app.ui import dialogs
            dialogs.retint_default_bg(dialog)
            dialogs.place_window(dialog, self.parent_frame)
            dialog.wait_window()
        else:
            self._do_analysis(duration, self_scores)

    def _do_analysis(
        self,
        duration: int,
        self_scores: Optional[dict],
        student_soap: Optional[dict] = None,
        session_id: Optional[int] = None,
        transcript: Optional[list] = None,
        case: Optional[dict] = None,
        eval_data: Optional[dict] = None,
        pron_audio: Optional[bytes] = None,
        pron_turns: Optional[dict] = None,
        pron_warnings: Optional[dict] = None,
    ) -> None:
        # UI-26 ownership guard: the generation this analysis belongs to,
        # frozen now so the eventual result can tell whether a *newer*
        # session has since claimed the screen (see _should_present_late_result).
        finishing_generation = self._session_generation
        # Snapshot the session's state up front. The analysis runs in a worker
        # thread; meanwhile the user can start a new session or change the case,
        # which would otherwise mutate self._session_id / self._transcript /
        # self.current_case under the worker's feet (results saved to the wrong
        # row, or analysed against the wrong case). On retry these are re-passed.
        if session_id is None:
            session_id = self._session_id
        if transcript is None:
            transcript = list(self._transcript)
        if case is None or eval_data is None:
            snapshot_case, snapshot_eval = self._analysis_session_context(session_id)
            if case is None:
                case = snapshot_case
            if eval_data is None:
                eval_data = snapshot_eval
        from app.analysis.score_domains import is_everyday_case
        metric_keys = set((eval_data.get("metrics") or {}).keys())
        everyday_session = (
            is_everyday_case(case)
            or bool(metric_keys & {"naturalness", "interaction", "comprehension_repair"})
        )
        if everyday_session and case.get("analysis_domain") != "everyday":
            case = copy.deepcopy(case)
            case["analysis_domain"] = "everyday"

        # Snapshot pronunciation audio buffer (PortAudio thread writes, main thread reads here)
        if pron_audio is None:
            pron_audio = bytes(self._pron_audio_buffer)
            self._pron_audio_buffer.clear()
            self._turn_audio_buffer.clear()
        else:
            pron_audio = bytes(pron_audio)

        # LOG-04 turn wiring. Snapshot the spool the same way: the worker runs on
        # another thread while the learner is free to start a new session, and the
        # files are deleted after this analysis, so the retry path must carry its
        # own copy of the mapping rather than re-read live state.
        if pron_turns is None:
            pron_turns = dict(self._pron_turn_files)
            pron_warnings = dict(self._pron_quality_warnings)
            # The dicts are cleared but the *files* are not: the worker below still
            # has to read them. Cleanup happens once the pass is done.
            self._pron_turn_files = {}
            self._pron_quality_warnings = {}
        else:
            pron_turns = dict(pron_turns)
            pron_warnings = dict(pron_warnings or {})

        def worker():
            def _status(msg: str) -> None:
                self.parent_frame.after(0, lambda: self._show_analysis_progress(msg))

            try:
                _status("Step 1/4: Sending session to AI for feedback…")
                demo_analysis = (
                    self.dev_mode
                    or queries.get_setting("feedback_backend", "gemini") == "demo"
                    or queries.get_setting("voice_backend", "gemini") == "demo"
                )
                # The user-facing keyless Demo (not --dev) gets an honest, mostly
                # locked report; --dev keeps the fully-populated mock so developers
                # can still exercise every feedback tab.
                user_demo = demo_analysis and not self.dev_mode
                if demo_analysis:
                    from app.analysis.feedback_engine import MockAnalysisEngine
                    result = MockAnalysisEngine.run(
                        transcript, case, eval_data, self_scores, session_id, student_soap,
                        duration_seconds=duration, locked_demo=user_demo,
                    )
                else:
                    from app.analysis.feedback_engine import run_analysis
                    result = run_analysis(
                        transcript, case, eval_data, self_scores, session_id, student_soap,
                        duration_seconds=duration,
                    )

                # ── Feature ②: objective fluency metrics ─────────────────────
                _status("Step 2/4: Computing fluency metrics…")
                from app.analysis.fluency_metrics import compute_fluency_metrics, add_wpm
                fm = compute_fluency_metrics(transcript)
                # Words-per-minute is a *speech* pace metric; against typed-demo
                # input timed by wall-clock it is meaningless and would unfairly
                # read as "slow/uncertain". Leave it out so the demo shows only
                # what is genuinely measurable from text (the feedback window then
                # labels pace/hesitation as unlock-with-your-key).
                if not user_demo:
                    add_wpm(fm, duration)
                result["fluency_metrics"] = fm

                from app.analysis.intelligibility import compute_intelligibility_metrics
                result["intelligibility"] = compute_intelligibility_metrics(
                    transcript,
                    mode="everyday" if everyday_session else "clinical",
                )

                # ── Feature ①: audio pronunciation analysis (optional) ───────
                pron_enabled = queries.get_setting("pronunciation_analysis_enabled") == "true"
                if pron_enabled and (pron_turns or pron_audio) and not demo_analysis:
                    _status("Step 3/4: Analysing pronunciation audio…")
                    # Ledger LOG-04. The blind-listener engine replaces the old
                    # single reference-aware prompt, which was shown the intended
                    # words and asked whether they were said clearly -- a question
                    # it almost always answered yes to.
                    self._run_pronunciation_pass(
                        result,
                        transcript,
                        pron_turns,
                        pron_warnings,
                        pron_audio,
                        domain="everyday" if everyday_session else "clinical",
                    )

                # ── Feature ③: shadowing material ────────────────────────────
                if not demo_analysis:
                    _status("Step 3/4: Generating shadowing drills…")
                    from app.analysis.shadowing_engine import generate_shadowing_items
                    from app.analysis.feedback_engine import _resolve_feedback_backend
                    fb_backend = _resolve_feedback_backend()
                    result["shadowing_items"] = generate_shadowing_items(
                        transcript,
                        result.get("corrections", []),
                        fb_backend,
                        domain="everyday" if everyday_session else "clinical",
                    )

                from app.analysis.scoring_calibration import build_score_reliability
                result["score_reliability"] = build_score_reliability(
                    result, transcript, eval_data, case
                )

                _status("Step 4/4: Saving results…")
                if session_id:
                    queries.finalize_session(session_id, duration, result)
                    # Persist fluency scalars for trend tracking
                    fm_to_save = result.get("fluency_metrics") or {}
                    if fm_to_save:
                        try:
                            queries.save_fluency_metrics(session_id, fm_to_save)
                        except Exception:
                            pass

                # Exact voice usage, if the provider reported any. Written once
                # per session rather than per turn: the counts are cumulative
                # and a mid-session write would be re-superseded every turn.
                if self._voice_usage is not None:
                    try:
                        queries.save_voice_usage(session_id, self._voice_usage)
                    except Exception:
                        pass

                # Anonymous telemetry: a completed, analyzed session — the core
                # engagement signal. Only coarse counters (mode, duration, rounded
                # average score, feedback backend); never transcript or scores text.
                try:
                    from app import telemetry
                    from app.analysis.feedback_engine import _resolve_feedback_backend
                    _scores = result.get("overall_scores") or {}
                    _nums = [v for v in _scores.values() if isinstance(v, (int, float))]
                    telemetry.track(
                        "session_end",
                        mode=self.mode,
                        duration_seconds=int(duration) if duration else None,
                        feedback_backend=_resolve_feedback_backend(),
                        avg_score=round(sum(_nums) / len(_nums), 1) if _nums else None,
                    )
                except Exception:
                    pass
                _no_score = bool(case.get("no_score"))
                if user_demo and not _no_score:
                    # Scored demo patient (not the warm-up) just finished —
                    # advance the tour so the strip/picker/decision screen
                    # all agree on what's left. §3.2.
                    try:
                        from app.analysis import demo_tour
                        demo_tour.mark_demo_case_completed(
                            queries.get_setting("demo_case_id"))
                    except Exception:
                        pass
                _fm_snap = dict(result.get("fluency_metrics") or {})
                _sid_snap = session_id
                if _no_score:
                    # Warm-up / no-score path: skip scored feedback, show
                    # an encouraging fluency summary and store the baseline.
                    self.parent_frame.after(0, lambda: self._deliver_fluency_summary(
                        _fm_snap, _sid_snap, finishing_generation))
                else:
                    self.parent_frame.after(0, lambda: self._deliver_feedback(
                        result, self_scores, session_id, finishing_generation))
            except Exception as exc:
                import traceback
                tb = traceback.format_exc()
                error_message = str(exc)
                from app.db.database import log_event
                log_event("ERROR", f"Analysis failed: {exc}", session_id, tb)
                self.parent_frame.after(
                    0,
                    lambda: (
                        self._hide_analysis_progress(),
                        self._show_retry_analysis(
                            duration, self_scores, student_soap, error_message,
                            session_id, transcript, case, eval_data, pron_audio,
                            pron_turns, pron_warnings,
                        ),
                    )
                )
            finally:
                # The spool is swept on every exit, including the failing one.
                # A retry still has audio to work with — the whole-session buffer
                # is in memory and is passed back — so keeping working copies on
                # disk against a retry that may never come is the worse trade.
                if session_id:
                    try:
                        from app.voice import pronunciation_audio_store
                        pronunciation_audio_store.cleanup_session(session_id)
                    except Exception:
                        pass

        t = threading.Thread(target=worker, daemon=True)
        t.start()

    def _should_present_late_result(self, finishing_generation: int) -> bool:
        """UI-26 — the two-gate check a just-arrived analysis result must
        pass before it may open a window over whatever is on screen now."""
        from app.analysis.session_completion_ownership import (
            should_present_feedback, still_owns_ui,
        )
        if not still_owns_ui(finishing_generation, self._session_generation):
            return False
        return should_present_feedback(has_evaluation=True, has_active_session=self._running)

    def _deliver_fluency_summary(
        self, fm: dict, session_id: Optional[int], finishing_generation: int,
    ) -> None:
        self._hide_analysis_progress()
        if self._analysis_skip_requested:
            return
        if not self._should_present_late_result(finishing_generation):
            return
        self._open_fluency_summary(fm, session_id)

    def _deliver_feedback(
        self, result: dict, self_scores: Optional[dict], session_id: Optional[int],
        finishing_generation: int,
    ) -> None:
        self._hide_analysis_progress()
        if self._analysis_skip_requested:
            return
        if not self._should_present_late_result(finishing_generation):
            return
        self._open_feedback(result, self_scores, session_id)

    def _open_feedback(self, result: dict, self_scores: Optional[dict], session_id: Optional[int]) -> None:
        session = queries.get_session(session_id) if session_id else {}
        from app.ui.feedback_window import FeedbackWindow

        original_close = getattr(self, "_on_feedback_close", None)

        def _on_fb_close():
            if original_close:
                original_close()
            # Trigger check-in after feedback window closes (main thread)
            try:
                from app.ui.checkin_prompt import maybe_show_checkin
                self.parent_frame.after(
                    400,
                    lambda: maybe_show_checkin(self.parent_frame, self.dev_mode),
                )
            except Exception:
                pass

        FeedbackWindow(
            self.parent_frame,
            session=session or {},
            analysis=result,
            on_practice_again=self._start_review if hasattr(self, "_start_review") else None,
            on_close=_on_fb_close,
            on_try_another_demo=lambda: self.parent_frame.after(100, self._on_start),
        )

    def _open_fluency_summary(self, fm: dict, session_id: Optional[int]) -> None:
        """Encouraging post-session summary for no_score (warm-up) cases.
        No numeric scores, no level labels — just friendly fluency signals."""
        import json
        from app.i18n import t
        from app.db.queries import set_setting
        from app.ui import theme

        # Persist confidence baseline once (keyed by date so it's a one-time anchor)
        if fm:
            baseline = {
                "user_word_count": fm.get("user_word_count"),
                "words_per_minute": fm.get("words_per_minute"),
                "filler_rate": fm.get("filler_rate"),
                "talk_time_ratio": fm.get("talk_time_ratio"),
                "confidence_band": fm.get("confidence_band"),
                "date": __import__("datetime").date.today().isoformat(),
            }
            try:
                set_setting("confidence_baseline", json.dumps(baseline))
            except Exception:
                pass

        p = theme.PALETTE
        is_user_demo = (
            not getattr(self, "dev_mode", False)
            and queries.get_setting("voice_backend", "gemini") == "demo"
        )

        dialog = tk.Toplevel(self.parent_frame)
        dialog.title(t("warmup.summary_title", "Nice work!"))
        # No fixed geometry: the content height varies (demo nudge, stat count)
        # and a hard-coded 480x340 used to clip the primary CTA button.
        dialog.resizable(False, False)
        dialog.grab_set()
        dialog.focus_set()

        # R2-1: the old handler always fired the callback on close; this one
        # must too, or a user who X-closes (declining "meet your first
        # patient") never triggers `_after_session_analyzed` — History and
        # the dashboard go stale and the first-session tab unlock is
        # delayed until some *later* feedback window happens to close.
        # X-close/<Escape> counts as "decide later", not a re-push.
        _dismissed = [False]

        def _dismiss(reason: str) -> None:
            if _dismissed[0]:
                return
            _dismissed[0] = True
            dialog.destroy()
            cb = getattr(self, "_on_feedback_close", None)
            if cb:
                cb()
            try:
                from app import telemetry
                telemetry.track("warmup_summary_dismissed", reason=reason,
                                demo=is_user_demo)
            except Exception:
                pass

        dialog.protocol("WM_DELETE_WINDOW", lambda: _dismiss("close"))
        dialog.bind("<Escape>", lambda _e: _dismiss("close"))

        tk.Frame(dialog, bg=p["primary"], height=6).pack(fill=tk.X)

        body = tk.Frame(dialog, bg=p["surface"], padx=28, pady=20)
        body.pack(fill=tk.BOTH, expand=True)

        tk.Label(body,
                 text=t("warmup.summary_headline", "You're warming up!"),
                 font=("Segoe UI", 16, "bold"),
                 bg=p["surface"], fg=p["primary"]).pack(anchor="w")
        tk.Label(body,
                 text=t("warmup.summary_subhead",
                         "You already know English — you just spoke it. Here's what we noticed:"),
                 font=("Segoe UI", 10), bg=p["surface"], fg=p["text"],
                 wraplength=420, justify=tk.LEFT).pack(anchor="w", pady=(8, 16))

        words = fm.get("user_word_count", 0)
        wpm = fm.get("words_per_minute")
        filler = fm.get("filler_rate", 0)
        band = fm.get("confidence_band", "warming up")
        ratio = fm.get("talk_time_ratio", 0)

        stats = []
        if words:
            stats.append(t("warmup.stat_words", "You spoke {n} words", n=words))
        if wpm:
            stats.append(t("warmup.stat_wpm", "~{n} words per minute", n=int(wpm)))
        stats.append(t("warmup.stat_band", "Confidence: {band}", band=band))
        if ratio:
            pct = int(ratio * 100)
            stats.append(t("warmup.stat_ratio", "You held {pct}% of the conversation", pct=pct))
        if filler <= 5:
            stats.append(t("warmup.stat_filler_low", "Very few filler words — smooth!"))
        elif filler <= 12:
            stats.append(t("warmup.stat_filler_mid", "Filler rate is normal — keep going!"))

        for stat in stats:
            row = tk.Frame(body, bg=p["surface"])
            row.pack(anchor="w", pady=2)
            tk.Label(row, text="✓", font=("Segoe UI", 11, "bold"),
                     bg=p["surface"], fg=p["success"]).pack(side=tk.LEFT)
            tk.Label(row, text=f"  {stat}", font=("Segoe UI", 10),
                     bg=p["surface"], fg=p["text"]).pack(side=tk.LEFT)

        tk.Label(body,
                 text=t("warmup.summary_next",
                         "Your first real patient case is next — same relaxed pace, just a bit more clinical."),
                 font=("Segoe UI", 9, "italic"), bg=p["surface"], fg=p["text_muted"],
                 wraplength=420, justify=tk.LEFT).pack(anchor="w", pady=(14, 0))

        # In demo mode, add a quiet nudge toward getting a free key. Demoted
        # from a competing colored button (§3.1): the key pitch is stronger
        # after the scored feedback, and two colored buttons here split a
        # user who has been in the app for three minutes.
        if is_user_demo:
            tk.Frame(body, bg=p["border"], height=1).pack(fill=tk.X, pady=(14, 6))
            nudge_row = tk.Frame(body, bg=p["surface"])
            nudge_row.pack(anchor="w")
            tk.Label(nudge_row,
                     text=t("demo.nudge",
                             "Liked that? With your free Gemini key the AI responds to *you* live. "),
                     font=("Segoe UI", 9), bg=p["surface"], fg=p["text_muted"],
                     wraplength=420, justify=tk.LEFT).pack(side=tk.LEFT)

            def _open_unlock():
                _dismiss("key_link")
                from app.ui import unlock_sheet
                unlock_sheet.open_unlock_dialog(
                    self.parent_frame, everyday=False, source="warmup")

            link = tk.Label(nudge_row, text=t("demo.nudge_link", "Get my free key →"),
                            font=("Segoe UI", 9, "bold underline"),
                            bg=p["surface"], fg=p["primary"], cursor="hand2")
            link.pack(side=tk.LEFT)
            link.bind("<Button-1>", lambda _e: _open_unlock())

        def _start_first_case():
            if is_user_demo:
                queries.set_setting("demo_case_id", "chest_pain")
            from app.analysis import demo_tour
            demo_tour.select_real_case_for_demo(self, "chest_pain")
            # The click already made the case choice — don't re-ask via the
            # picker for this one hop (§3.1). Only demo has a picker to
            # skip; setting this for live users would silently skip it once
            # with a stale demo_case_id if they later fall back to demo (R2-5).
            if is_user_demo:
                self._skip_demo_picker_once = True
            _dismiss("cta")
            self.parent_frame.after(100, self._on_start)

        tk.Button(body, text=t("warmup.summary_cta",
                               "Meet your first patient — Mr. Johnson, 58, chest pain →"),
                  font=("Segoe UI", 11, "bold"),
                  bg=p["primary"], fg="#ffffff",
                  activebackground=p["primary_dark"],
                  relief=tk.FLAT, cursor="hand2",
                  padx=16, pady=8, wraplength=420,
                  command=_start_first_case).pack(pady=(16, 0))

        # Auto-sized dialog: center it over the main window once built.
        from app.ui import dialogs
        dialogs.place_window(dialog, self.parent_frame)
        # ``focus_set`` above may run before a newly created Toplevel is mapped.
        # Reassert focus once idle so Escape reliably reaches this modal even
        # after another dialog has just been destroyed.
        dialog.after_idle(dialog.focus_force)

    def _show_retry_analysis(
        self,
        duration: int,
        self_scores: Optional[dict],
        student_soap: Optional[dict],
        error: str,
        session_id: Optional[int],
        transcript: list,
        case: dict,
        eval_data: dict,
        pron_audio: bytes,
        pron_turns: Optional[dict] = None,
        pron_warnings: Optional[dict] = None,
    ) -> None:
        self._append_error_message(f"Analysis failed: {error}")
        self._track_session_error("analysis_failed")
        frame = tk.Frame(self.parent_frame, bg="#fee2e2")
        frame.pack(fill=tk.X, padx=6)
        tk.Button(
            frame, text="Retry Analysis", bg="#dc2626", fg="white",
            font=("Segoe UI", 10, "bold"),
            command=lambda: (
                frame.destroy(),
                self._do_analysis(duration, self_scores, student_soap,
                                  session_id, transcript, case, eval_data, pron_audio,
                                  pron_turns, pron_warnings),
            ),
        ).pack(pady=4)

    # ── To be implemented by subclass ─────────────────────────────────────────

    def _build_system_prompt(self) -> str:
        raise NotImplementedError

    def _add_extra_controls(self, ctrl_frame: tk.Frame) -> None:
        """Subclasses may add mode-specific buttons to the controls bar."""

    def _transcript_role_label(self, role: str) -> str:
        """The speaker label drawn above a live transcript turn.

        Subclasses whose two voices are not "user" and "patient" (the Nursing
        track's nurse and "the other person") override this."""
        return role.upper()

    def _session_display_name(self, case_snapshot: dict) -> str:
        """The ``case_name`` a session is stored — and listed in History — under.

        Subclasses override it when the case authors a better title than its
        ``patient_name`` (a nursing card's title, a Free Talk topic)."""
        return case_snapshot.get("patient_name") or case_snapshot.get("id", "custom")

    def _extra_voice_config(self) -> dict:
        """Subclasses may contribute voice_config entries (e.g. a per-session
        ``voice_name`` valid for the active backend)."""
        return {}

    def _on_speed_plan_changed(self, plan) -> None:
        """Subclasses may explain provider/local/experimental speed handling."""

    def _on_session_running_changed(self, running: bool) -> None:
        """Subclasses may lock setup-only controls for a live session."""

    def _update_phase_tracking_from_user_turn(self, text: str) -> None:
        tracker = getattr(self, "phase_tracker", None)
        if not self._phase_tracker_enabled() or tracker is None:
            return
        old_p = self._current_ui_phase
        tracker.update_from_turn(text)
        self._apply_phase_progress(old_p, tracker.current_phase)

    def _update_phase_tracking_from_patient_turn(self, text: str) -> None:
        """Let a clear patient answer corroborate a garbled learner turn."""
        tracker = getattr(self, "phase_tracker", None)
        if not self._phase_tracker_enabled() or tracker is None:
            return
        old_p = self._current_ui_phase
        tracker.update_from_patient_turn(text)
        self._apply_phase_progress(old_p, tracker.current_phase)

    def _apply_phase_progress(self, old_p: int, new_p: int) -> None:
        if new_p > old_p:
            self._current_ui_phase = new_p
            now = time.time()
            for p in range(old_p + 1, new_p + 1):
                if self._phase_start_times.get(p) is None:
                    self._phase_start_times[p] = now
            self._update_phase_tracker_ui()

    def _on_user_turn(self, text: str) -> None:
        """Called after shared phase tracking for every transcribed student turn."""
        pass


    def _should_display_transcript_turn(self, role: str, text: str, turn_index: int) -> bool:
        """Whether a persisted turn should also be rendered in the live pane.

        The default is fully visible. A listening-focused tab may suppress AI
        text while retaining the complete database transcript for analysis.
        """
        return True


    def _on_patient_turn(self, text: str) -> None:
        """Called on the main thread for every transcribed patient/AI turn.
        Subclasses use this to bias rule-based hints toward natural follow-ups."""
