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
from app.db import queries
from app.i18n import t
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
        self._active_voice_backend = (
            "mock" if dev_mode else queries.get_setting("voice_backend", "gemini")
        )
        self._speed_plan = None
        self._pending_speed_plan = None
        self._ai_audio_turn_active = False
        self._turn_wait_request_id: Optional[int] = None
        self._turn_wait_after_id = None
        self._turn_wait_phase: Optional[str] = None
        self._turn_wait_started_at: Optional[float] = None
        self._turn_request_seq = 0
        self._speed_provider_after_id = None
        self._buffered_ai_audio = bytearray()
        self._typed_demo = False

        # Pronunciation audio buffer — filled by PortAudio thread, capped at ~6 MB
        # (~3 min of 16 kHz PCM16) to stay within Gemini's inline audio limit.
        self._pron_audio_buffer: bytearray = bytearray()
        self._turn_audio_buffer: bytearray = bytearray()
        _MAX_PRON_BYTES = 6 * 1024 * 1024
        self._pron_audio_max = _MAX_PRON_BYTES

        # These must be set by subclass before _build_session_ui is called
        self.mode: str = "encounter"
        self.current_case: Optional[dict] = None
        self.current_eval: Optional[dict] = None
        self.phase_tracker = None

        # Phase tracking state variables
        self._blink_state: bool = False
        self._current_ui_phase: int = -1
        self._phase_start_times: dict = {}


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

        from app.i18n import t
        self._start_btn = ttk.Button(ctrl_frame, text=t("session.start_btn", "● Start"),
                                     style=_theme.SUCCESS_BUTTON, command=self._on_start)
        self._start_btn.pack(side=tk.LEFT, padx=6, pady=6)

        self._stop_btn = ttk.Button(ctrl_frame, text=t("session.end_btn", "■ End & Analyze"),
                                    style=_theme.PRIMARY_BUTTON,
                                    command=self._on_stop, state=tk.DISABLED)
        self._stop_btn.pack(side=tk.LEFT, padx=4, pady=6)

        self._turn_end_btn = ttk.Button(
            ctrl_frame,
            text=t("session.turn_end_btn", "Send turn  [Space]"),
            command=self._on_manual_turn_end,
            state=tk.DISABLED,
        )
        self._turn_end_btn.pack(side=tk.LEFT, padx=4, pady=6)
        container.winfo_toplevel().bind("<space>", self._on_manual_turn_end_key, add="+")

        self._add_extra_controls(ctrl_frame)

        self._timer_label = ttk.Label(ctrl_frame, text=t("session.timer", "⏱ {time}", time="00:00"), style="Status.TLabel")
        self._timer_label.pack(side=tk.LEFT, padx=10)
        self._timer_label.pack_forget()  # hidden until session starts

        self._mic_label = ttk.Label(ctrl_frame, text=t("session.mic_idle", "🎤 Idle"), style="Status.TLabel")
        self._mic_label.pack(side=tk.LEFT, padx=4)

        if self.dev_mode:
            dev_badge = ttk.Label(ctrl_frame, text=t("session.dev_mode", "[DEV MODE]"), foreground="red", style="Status.TLabel")
            dev_badge.pack(side=tk.RIGHT, padx=8)

        # AI voice speed dial — pitch-preserving client-side time-stretch of the
        # AI's speech (0.5× = half speed, 2.5× = extreme challenge). Works live mid-session
        # and independently of the prompt-level "AI speaking pace" preference,
        # so the learner always has a guaranteed listening-speed control.
        self._speed_frame = speed_frame = tk.Frame(ctrl_frame, bg="#ffffff")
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

        # Analysis progress bar — shown only while analysis is running
        self._analysis_progress_frame = tk.Frame(transcript_frame, bg="#eff6ff", relief=tk.FLAT, bd=0,
                                                 highlightbackground="#bfdbfe", highlightthickness=1)
        self._analysis_status_var = tk.StringVar(value="")
        tk.Label(
            self._analysis_progress_frame, textvariable=self._analysis_status_var,
            bg="#eff6ff", font=("Segoe UI", 9), foreground="#1d4ed8", anchor="w",
        ).pack(fill=tk.X, padx=8, pady=(4, 0))
        self._analysis_progressbar = ttk.Progressbar(
            self._analysis_progress_frame, mode="indeterminate", length=400,
        )
        self._analysis_progressbar.pack(fill=tk.X, padx=8, pady=(2, 6))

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
        self._transcript_text.tag_configure(
            "placeholder_title", font=("Segoe UI", 13, "bold"),
            foreground="#9ca3af", justify=tk.CENTER, spacing3=6)
        self._transcript_text.tag_configure(
            "placeholder_body", font=("Segoe UI", 10),
            foreground="#9ca3af", justify=tk.CENTER, spacing3=4)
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
        if (self._voice_client is None
                or not hasattr(self._voice_client, "request_output_speed")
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
        if client is not None and hasattr(client, "submit_user_text"):
            client.submit_user_text(text)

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
        self._phrase_visible = tk.BooleanVar(value=False)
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
        self._on_session_running_changed(self._running)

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

        # Collapse checklist
        if self._checklist_visible.get():
            self._toggle_checklist()

        self._transcript.clear()
        self._cancel_turn_wait()
        self._pron_audio_buffer.clear()
        self._turn_audio_buffer.clear()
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
        self._turn_end_btn.config(
            state=tk.NORMAL if self._active_voice_backend == "gemini" else tk.DISABLED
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
            case_name=(self._active_case_snapshot.get("patient_name")
                       or self._active_case_snapshot.get("id", "custom")),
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

        self.parent_frame.after(config.QUEUE_POLL_MS, self._poll_queue)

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
        if self._mute_while_speaking and self._ai_output_audible():
            try:
                asyncio.run_coroutine_threadsafe(
                    client.send_audio_chunk(bytes(len(data))), loop
                )
            except RuntimeError:
                pass
            return

        # Track the input level so the UI can show a live mic meter (and warn
        # when the mic appears dead). int16 mono PCM.
        samples = array.array("h")
        samples.frombytes(data[: len(data) - (len(data) % 2)])
        if samples:
            rms = (sum(s * s for s in samples) / len(samples)) ** 0.5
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

    def _on_stop(self) -> None:
        self._set_session_running(False)
        self._cancel_turn_wait()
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
        self.parent_frame.after(600, lambda: self._finish_session(duration))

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

    def _finish_session(self, duration: int) -> None:
        self._drain_queue()
        self._start_btn.config(state=tk.NORMAL)
        self._set_typed_demo_controls(False)
        self._timer_label.pack_forget()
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

    _LEVEL_BARS = "▁▂▃▄▅▆▇█"
    # RMS thresholds per bar step — roughly logarithmic so quiet mics still
    # visibly register speech.
    _LEVEL_THRESHOLDS = (50, 100, 200, 400, 800, 1600, 3200)

    @classmethod
    def _level_bar(cls, rms: float) -> str:
        idx = sum(1 for t in cls._LEVEL_THRESHOLDS if rms >= t)
        return cls._LEVEL_BARS[idx]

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
        if time.time() - self._start_time > 12 and self._mic_peak < 200:
            self._low_mic_warned = True
            from app.i18n import t
            self._append_error_message(
                t("session.mic_health_warning", "Your voice doesn't seem to be reaching the microphone — the input level has stayed near zero since the session started. Check: Windows Settings → System → Sound → Input: pick the right device and raise its volume, then restart the session.")
            )

    def _handle_event(self, event: dict) -> None:
        etype = event.get("type")
        if etype == "transcript":
            role = event.get("role", "user")
            text = event.get("text", "")
            if role != "user":
                self._acknowledge_turn_response("assistant_transcript")
            turn_idx = event.get("turn_index", len(self._transcript))
            turn = {"turn_index": turn_idx, "role": role, "text": text, "ts": time.time()}
            
            audio_path = ""
            if role == "user" and self._turn_audio_buffer and self._session_id:
                try:
                    audio_dir = os.path.join(config.DATA_DIR, "audio")
                    os.makedirs(audio_dir, exist_ok=True)
                    file_name = f"session_{self._session_id}_turn_{turn_idx}.wav"
                    full_path = os.path.join(audio_dir, file_name)
                    
                    sample_rate = getattr(self._voice_client, "INPUT_SAMPLE_RATE", 16000)
                    with wave.open(full_path, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(sample_rate)
                        wf.writeframes(self._turn_audio_buffer)
                        
                    audio_path = os.path.join("audio", file_name)
                except Exception as e:
                    print(f"Error saving turn audio: {e}")
                finally:
                    self._turn_audio_buffer.clear()
            
            if audio_path:
                turn["audio_path"] = audio_path

            self._transcript.append(turn)
            if self._session_id:
                queries.append_turn(self._session_id, turn)
            # Persist every turn regardless of display policy. Listening-first
            # modes can hide AI words without ever risking transcript loss.
            if self._should_display_transcript_turn(role, text, turn_idx):
                self._append_transcript_turn(role, text, turn_idx, audio_path=audio_path)
            if role == "user":
                self._update_phase_tracking_from_user_turn(text)
                self._on_user_turn(text)
            else:
                self._update_phase_tracking_from_patient_turn(text)
                self._on_patient_turn(text)

        elif etype == "status":
            # Connection notices must not overwrite an active response/wait.
            if self._running and self._mic_state not in ("speaking", "waiting"):
                self._set_mic_status("listening", event.get("text", ""))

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
            if self._session_id and model:
                queries.update_session_models(self._session_id, voice_model=model)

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
            self._append_error_message(event.get("message", "Unknown error"))
            self._track_session_error("voice_stream")

        elif etype == "session_end":
            if self._running:
                self._on_stop()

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
            label = role.upper()
        if audio_path:
            label += "  " + t("session.mic_listening", "🔊 (Click to listen)")
            
        tw.insert(tk.END, f"[{turn_index}] {label}\n", "turn_label")
        
        start_idx = tw.index(tk.END)
        tw.insert(tk.END, f"{text}\n\n", tag)
        
        if audio_path:
            turn_tag = f"turn_audio_{turn_index}"
            tw.tag_add(turn_tag, start_idx, tw.index(f"{tk.END}-2c"))
            tw.tag_bind(turn_tag, "<Button-1>", lambda e, p=audio_path: self._play_turn_audio(p))
            
        tw.config(state=tk.DISABLED)
        if getattr(self, "_transcript_autoscroll", True):
            tw.see(tk.END)

    def _play_turn_audio(self, path: str) -> None:
        full_path = os.path.join(config.DATA_DIR, path)
        if not os.path.exists(full_path):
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
        button = getattr(self, "_turn_end_btn", None)
        if button is not None:
            enabled = (
                getattr(self, "_running", False)
                and getattr(self, "_active_voice_backend", "") == "gemini"
                and state == "listening"
            )
            button.config(state=tk.NORMAL if enabled else tk.DISABLED)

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
        self._analysis_status_var.set(text)
        if not self._analysis_progress_frame.winfo_ismapped():
            self._analysis_progress_frame.pack(fill=tk.X, padx=0, pady=(0, 2),
                                               before=self._transcript_text)
            self._analysis_progressbar.start(12)

    def _hide_analysis_progress(self) -> None:
        self._analysis_progressbar.stop()
        self._analysis_progress_frame.pack_forget()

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
            var = tk.DoubleVar(value=5.0)
            sliders[key] = var
            scale = ttk.Scale(row, from_=0, to=10, orient=tk.HORIZONTAL, variable=var, length=160)
            scale.pack(side=tk.LEFT, padx=8)
            val_label = tk.Label(row, text="5.0", width=4, font=("Segoe UI", 10))
            val_label.pack(side=tk.LEFT)
            scale.config(command=lambda v, lbl=val_label: lbl.config(text=f"{float(v):.1f}"))

        def submit():
            self_scores = {k: round(v.get(), 1) for k, v in sliders.items()}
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
    ) -> None:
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
                if pron_enabled and pron_audio and not demo_analysis:
                    _status("Step 3/4: Analysing pronunciation audio…")
                    from app.analysis.pronunciation_engine import analyze_pronunciation
                    l1 = queries.get_setting("native_language", "ko")
                    pron_corr = analyze_pronunciation(
                        pron_audio,
                        transcript,
                        l1,
                        domain="everyday" if everyday_session else "clinical",
                    )
                    if pron_corr:
                        result.setdefault("corrections", [])
                        result["corrections"] = result["corrections"] + pron_corr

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
                    self.parent_frame.after(0, lambda: (
                        self._hide_analysis_progress(),
                        self._open_fluency_summary(_fm_snap, _sid_snap),
                    ))
                else:
                    self.parent_frame.after(0, lambda: (
                        self._hide_analysis_progress(),
                        self._open_feedback(result, self_scores, session_id),
                    ))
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
                        ),
                    )
                )

        t = threading.Thread(target=worker, daemon=True)
        t.start()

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
                                  session_id, transcript, case, eval_data, pron_audio),
            ),
        ).pack(pady=4)

    # ── To be implemented by subclass ─────────────────────────────────────────

    def _build_system_prompt(self) -> str:
        raise NotImplementedError

    def _add_extra_controls(self, ctrl_frame: tk.Frame) -> None:
        """Subclasses may add mode-specific buttons to the controls bar."""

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
