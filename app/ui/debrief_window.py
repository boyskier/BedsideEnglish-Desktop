"""Interactive Socratic debrief with the AI tutor.

The debrief is a first-class part of the learning loop, not an optional chat:

* The tutor knows the student's open debrief commitments and most persistent
  tracked errors, so each debrief continues the previous one instead of
  starting from zero.
* When the debrief ends, an extraction pass (``app.analysis.debrief_engine``)
  mines the conversation for English corrections (→ the SRS error tracker)
  and self-authored commitments (→ checked by the next session's analysis).
* The student can speak instead of type: push-to-talk STT and spoken tutor
  replies via TTS (``app.voice.dictation``). Text chat remains the default —
  the tutor itself always runs on a strong TEXT model (see dictation module
  docstring for why STT+TTS was chosen over the realtime voice APIs here).
"""
import json
import os
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import anthropic

from app.db import queries

# Injected first user turn that kicks off the Socratic debrief. Stored in the
# message history (so the API always receives a user-first, alternating list)
# but hidden from the chat display.
_KICKOFF_MESSAGE = "Hi Dr. Tutor, I'm ready for the debrief."

# Canned tutor turns for --dev / keyless demo mode so the whole debrief loop
# (chat → close → extraction → commitments) can be exercised offline.
_DEMO_TUTOR_TURNS = [
    "Welcome back! Before we look at the numbers — in your own words, how did "
    "that encounter feel? What is one moment you would replay differently?",
    "That's honest reflection. What do you think the patient needed from you "
    "in that moment, and what got in the way of giving it?",
    "Good insight. Let's make it concrete: what is ONE specific thing you "
    "commit to doing differently in your next encounter? Say it as a plain "
    "action, e.g. 'I will summarize the plan back to the patient.'",
    "Excellent — I'll hold you to that next time. This was a productive "
    "debrief; close the window whenever you're ready and I'll file your "
    "takeaways into your practice plan.",
]


class DebriefWindow:
    def __init__(self, parent: tk.Widget, session: dict, analysis: dict):
        from app.i18n import t
        self.session = session
        self.analysis = analysis

        try:
            from app.analysis.feedback_engine import _resolve_feedback_backend
            self.backend = _resolve_feedback_backend()
        except Exception:
            self.backend = "gemini"

        if self.backend == "gemini":
            self.api_key = os.environ.get("GEMINI_API_KEY", "")
            self.api_key_name = "GEMINI_API_KEY"
        elif self.backend == "openai":
            self.api_key = os.environ.get("OPENAI_API_KEY", "")
            self.api_key_name = "OPENAI_API_KEY"
        elif self.backend == "demo":
            self.api_key = "demo"
            self.api_key_name = ""
        else:
            self.api_key = os.environ.get("ANTHROPIC_API_KEY", "")
            self.api_key_name = "ANTHROPIC_API_KEY"

        self.win = tk.Toplevel(parent)
        self.win.title(t("debrief.title", "Interactive Debrief with AI Tutor"))
        from app.ui import dialogs
        dpi_scale = self._scale = dialogs.dpi_scale(self.win)

        self.win.resizable(True, True)
        dialogs.place_window(self.win, parent, 620, 600, scale=dpi_scale)
        self.win.protocol("WM_DELETE_WINDOW", self._on_close)

        self._messages = []
        saved_chat = self.session.get("debrief_chat")
        if saved_chat:
            try:
                self._messages = json.loads(saved_chat)
            except Exception:
                self._messages = []

        # Voice state (push-to-talk STT + spoken tutor replies)
        self._recording = False
        self._capture = None
        self._pcm_lock = threading.Lock()
        self._pcm_buffer = bytearray()
        self._reply_player = None
        self._speak_replies = tk.BooleanVar(
            value=queries.get_setting("debrief_speak_replies", "false") == "true"
        )
        self._insights_saved = False
        self._debrief_finished = False
        self._closing = False

        self._build_ui()
        self._init_conversation()

    def _save_chat_to_db(self) -> None:
        if self.session.get("id"):
            queries.save_debrief_chat(self.session["id"], json.dumps(self._messages))

    def _build_ui(self) -> None:
        from app.i18n import t
        from app.ui import dialogs, theme
        p = theme.PALETTE

        # Shared branded header — matches the Feedback popup and demo dialog.
        dialogs.banner(
            self.win, self._scale,
            t("debrief.title", "Interactive Debrief with AI Tutor"),
            subtitle=t("debrief.header_subtitle",
                       "Talk it through with your AI attending — reflect, then commit to one change."),
        )

        chat_frame = tk.Frame(self.win)
        chat_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        self.chat_display = tk.Text(chat_frame, state=tk.DISABLED, wrap=tk.WORD, font=("Segoe UI", 10),
                                    bg=p["surface"], relief=tk.FLAT, highlightthickness=1,
                                    highlightbackground=p["border"], padx=10, pady=8)
        vsb = ttk.Scrollbar(chat_frame, orient=tk.VERTICAL, command=self.chat_display.yview)
        self.chat_display.configure(yscrollcommand=vsb.set)

        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.chat_display.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.chat_display.tag_configure("system", foreground="#6b7280", font=("Segoe UI", 9, "italic"))
        self.chat_display.tag_configure("user", foreground="#1d4ed8", font=("Segoe UI", 10, "bold"))
        self.chat_display.tag_configure("ai", foreground="#047857", font=("Segoe UI", 10))

        input_frame = tk.Frame(self.win)
        input_frame.pack(fill=tk.X, padx=10, pady=(0, 4))

        self.entry = ttk.Entry(input_frame, font=("Segoe UI", 10))
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        self.entry.bind("<Return>", lambda e: self._send_message())

        self.send_btn = ttk.Button(input_frame, text=t("debrief.send_btn", "Send"),
                                   command=self._send_message, style=theme.PRIMARY_BUTTON)
        self.send_btn.pack(side=tk.RIGHT)

        self.mic_btn = ttk.Button(
            input_frame, text=t("debrief.mic_btn", "🎤 Speak"),
            command=self._toggle_recording, width=10,
        )
        self.mic_btn.pack(side=tk.RIGHT, padx=(0, 5))
        self._setup_voice_availability()

        bottom = dialogs.action_bar(self.win)
        pad = int(10 * self._scale)

        self._speak_check = ttk.Checkbutton(
            bottom, text=t("debrief.speak_replies", "🔊 Speak tutor replies"),
            variable=self._speak_replies, command=self._on_speak_toggle,
        )
        self._speak_check.configure(style="Bar.TCheckbutton")
        self._speak_check.pack(side=tk.LEFT, padx=(pad, 0), pady=pad)

        self._status_label = tk.Label(
            bottom, text="", font=("Segoe UI", 9), bg="#f3f4f6", fg=p["text_muted"],
        )
        self._status_label.pack(side=tk.LEFT, padx=(12, 0), pady=pad)

        self.finish_btn = dialogs.button(
            bottom,
            t("debrief.finish_btn", "End debrief & save takeaways"),
            self._finish_debrief, variant="success", scale=self._scale,
        )
        self.finish_btn.pack(side=tk.RIGHT, padx=(0, pad), pady=pad)
        # Colors to restore when the button unlocks — captured once, before
        # _update_finish_lock starts overwriting them with the greyed-out look.
        self._finish_btn_active_colors = dict(
            bg=self.finish_btn["bg"], fg=self.finish_btn["fg"],
            activebackground=self.finish_btn["activebackground"],
            activeforeground=self.finish_btn["activeforeground"],
            highlightbackground=self.finish_btn["highlightbackground"],
        )

        self._finish_lock_label = tk.Label(
            bottom, text="", font=("Segoe UI", 9), bg="#f3f4f6", fg=p["text_muted"],
        )
        self._finish_lock_label.pack(side=tk.RIGHT, padx=(0, 8), pady=pad)
        self._update_finish_lock()

    def _setup_voice_availability(self) -> None:
        """Disable voice input when hardware or an STT-capable key is missing."""
        from app.i18n import t
        try:
            from app.voice.audio_io import sounddevice_available
            from app.voice.dictation import resolve_stt_backend
            if not sounddevice_available():
                reason = t("debrief.mic_no_audio", "Voice input unavailable: no audio device support.")
            elif self.backend != "demo" and resolve_stt_backend() is None:
                reason = t("debrief.mic_no_key",
                           "Voice input needs an OpenAI or Gemini API key (Claude has no speech recognition).")
            else:
                return
        except Exception:
            reason = t("debrief.mic_no_audio", "Voice input unavailable: no audio device support.")
        self.mic_btn.config(state=tk.DISABLED)
        # _set_busy() re-runs this check after every reply; attach the
        # explanatory tooltip only once.
        if not getattr(self, "_mic_tooltip_attached", False):
            self._mic_tooltip_attached = True
            try:
                from app.ui import coach
                coach.attach_tooltip(self.mic_btn, reason)
            except Exception:
                pass

    def _update_finish_lock(self) -> None:
        """Grey out the finish button until the debrief has real content to mine.

        The button stays visible at all times (never hidden) so the closed
        loop is discoverable; it's just disabled — with an inline hint
        explaining what unlocks it — until ``worth_extracting`` would pass.
        """
        from app.i18n import t
        if self._debrief_finished:
            return
        from app.analysis.debrief_engine import (
            MIN_LEARNER_TURNS, MIN_LEARNER_CHARS, learner_engagement,
        )
        turns, chars = learner_engagement(self._messages, _KICKOFF_MESSAGE)
        unlocked = turns >= MIN_LEARNER_TURNS and chars >= MIN_LEARNER_CHARS
        if unlocked:
            self.finish_btn.config(state=tk.NORMAL, **self._finish_btn_active_colors)
            self._finish_lock_label.config(text="")
            return
        from app.ui import theme
        p = theme.PALETTE
        self.finish_btn.config(
            state=tk.DISABLED, bg=p["border"], fg=p["text_muted"],
            activebackground=p["border"], activeforeground=p["text_muted"],
            highlightbackground=p["border"],
        )
        remaining_turns = max(0, MIN_LEARNER_TURNS - turns)
        if remaining_turns:
            hint = t(
                "debrief.finish_locked_hint_turns",
                "\U0001f512 Locked — reply {n} more time(s) to unlock saving takeaways.",
                n=remaining_turns,
            )
        else:
            hint = t(
                "debrief.finish_locked_hint_detail",
                "\U0001f512 Locked — share a bit more detail to unlock saving takeaways.",
            )
        self._finish_lock_label.config(text=hint)

    def _prompt_missing_api_key(self) -> None:
        from app.i18n import t
        if messagebox.askyesno(
            t("debrief.api_key_required", "API Key Required"),
            t("debrief.api_key_missing", "{key_name} is not set.\n\nThe AI Tutor needs this key to work.\n\nOpen Preferences to add it now?", key_name=self.api_key_name),
            parent=self.win,
        ):
            from app.ui.preferences_window import PreferencesWindow
            PreferencesWindow(self.win)
        self._append_text(
            t("debrief.system_label", "System"),
            t("debrief.key_not_set", "{key_name} is not set — cannot start the debrief. Add it in Preferences, then reopen this window.", key_name=self.api_key_name),
            "system",
        )

    def _learning_loop_context(self) -> str:
        """Open commitments + stubborn errors, so the tutor debriefs with memory."""
        sections = []
        try:
            commitments = queries.get_open_commitments(limit=3)
        except Exception:
            commitments = []
        if commitments:
            lines = "\n".join(
                f"- {c['text']}" for c in commitments if c.get("text")
            )
            sections.append(
                "=== STUDENT'S OPEN COMMITMENTS (from previous debriefs) ===\n"
                f"{lines}\n"
                "Early in the conversation, naturally ask how ONE of these went "
                "in today's encounter. Praise genuine follow-through."
            )
        try:
            errors = queries.get_all_active_error_items(max_items=3)
        except Exception:
            errors = []
        if errors:
            lines = "\n".join(
                f"- says \"{e.get('original', '')}\" instead of \"{e.get('corrected', '')}\""
                for e in errors if e.get("corrected")
            )
            sections.append(
                "=== STUDENT'S MOST PERSISTENT ENGLISH ERRORS (tracked) ===\n"
                f"{lines}\n"
                "If one of these appears in the student's messages, briefly model "
                "the correct form in your reply (no lecturing)."
            )
        return "\n\n".join(sections)

    def _init_conversation(self) -> None:
        from app.i18n import t
        if not self.api_key:
            self.entry.config(state=tk.DISABLED)
            self.send_btn.config(state=tk.DISABLED)
            self.win.after(100, self._prompt_missing_api_key)
            return

        transcript = self.session.get("raw_transcript", "[]")
        loop_context = self._learning_loop_context()

        system_prompt = f"""You are a Senior Attending Physician acting as a mentor.
You are debriefing a medical student after a simulated clinical encounter.
Review the following transcript and your previous analysis, then engage in a Socratic dialogue to help them reflect on their performance.
Keep your responses relatively brief (1-2 paragraphs). Ask guiding questions rather than just lecturing.

=== ENCOUNTER TRANSCRIPT ===
{transcript}

=== FEEDBACK GIVEN ===
{json.dumps(self.analysis, indent=2)}

{loop_context}

Debrief goals (weave these in naturally, never as a checklist):
1. Help the student articulate insights in their OWN words — your questions do the work.
2. The student is a non-native English speaker practicing professional English; if they make a notable English mistake in the chat, briefly model the correct phrasing inside your reply.
3. Before the conversation winds down, guide the student to state ONE concrete, observable commitment for their next encounter (e.g. "I will summarize the plan back to the patient"). Their own phrasing matters more than perfection.

Begin by warmly welcoming the student and asking an open-ended question about how they felt the encounter went.
"""
        self.system_prompt = system_prompt

        if self._messages:
            for msg in self._messages:
                role = msg.get("role")
                text = msg.get("content", "")
                if role == "user":
                    if text == _KICKOFF_MESSAGE:
                        continue  # Skip initial system-injected trigger
                    self._append_text(t("debrief.you_label", "You"), text, "user")
                elif role == "assistant":
                    self._append_text(t("debrief.tutor_label", "AI Tutor"), text, "ai")
            self._update_finish_lock()
        else:
            self._append_text(t("debrief.system_label", "System"), t("debrief.connecting", "Connecting to AI Tutor..."), "system")
            # Persist the kickoff turn so the message history always starts with a
            # user turn — the Anthropic API rejects a history that begins with an
            # assistant message (which is what happened on the user's 2nd turn).
            self._messages.append({"role": "user", "content": _KICKOFF_MESSAGE})
            self._generate_ai_response()

    def _append_text(self, sender: str, text: str, tag: str) -> None:
        self.chat_display.config(state=tk.NORMAL)
        self.chat_display.insert(tk.END, f"{sender}:\n", tag)
        self.chat_display.insert(tk.END, f"{text}\n\n", tag)
        self.chat_display.config(state=tk.DISABLED)
        self.chat_display.see(tk.END)

    def _set_status(self, text: str) -> None:
        try:
            self._status_label.config(text=text)
        except Exception:
            pass

    def _set_busy(self, busy: bool) -> None:
        state = tk.DISABLED if busy else tk.NORMAL
        self.entry.config(state=state)
        self.send_btn.config(state=state)
        # The mic button keeps its availability-based disable; only re-enable
        # it when voice input is actually usable.
        if busy:
            self.mic_btn.config(state=tk.DISABLED)
        else:
            self.mic_btn.config(state=tk.NORMAL)
            self._setup_voice_availability()

    def _send_message(self) -> None:
        from app.i18n import t
        user_text = self.entry.get().strip()
        if not user_text:
            return

        self.entry.delete(0, tk.END)
        self._append_text(t("debrief.you_label", "You"), user_text, "user")
        self._messages.append({"role": "user", "content": user_text})
        self._save_chat_to_db()
        self._update_finish_lock()

        self._set_busy(True)
        self._generate_ai_response()

    # ── Voice input (push-to-talk STT) ────────────────────────────────────────

    def _toggle_recording(self) -> None:
        if self._recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self) -> None:
        from app.i18n import t
        # Never record while the tutor's reply is still playing — without echo
        # cancellation the mic would transcribe the speaker output.
        self._stop_reply_playback()
        try:
            from app.voice.audio_io import AudioCapture, resolve_input_device
            from app.voice.dictation import DICTATION_SAMPLE_RATE
            device = resolve_input_device(queries.get_setting("input_device", ""))
            with self._pcm_lock:
                self._pcm_buffer = bytearray()
            self._capture = AudioCapture(
                on_chunk=self._on_mic_chunk,
                sample_rate=DICTATION_SAMPLE_RATE,
                device=device,
            )
            self._capture.start()
        except Exception as exc:
            self._capture = None
            self._set_status(t("debrief.mic_error", "Microphone error: {error}", error=str(exc)))
            return
        self._recording = True
        self.mic_btn.config(text=t("debrief.mic_stop_btn", "⏹ Stop"))
        self._set_status(t("debrief.listening", "Listening… click Stop when done."))

    def _stop_recording(self) -> None:
        from app.i18n import t
        self._recording = False
        self.mic_btn.config(text=t("debrief.mic_btn", "🎤 Speak"))
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            self._capture = None
        with self._pcm_lock:
            pcm = bytes(self._pcm_buffer)
            self._pcm_buffer = bytearray()
        if not pcm:
            self._set_status("")
            return
        self._set_status(t("debrief.transcribing", "Transcribing…"))
        self.mic_btn.config(state=tk.DISABLED)

        def worker():
            try:
                if self.backend == "demo":
                    text = "(dev mode) I felt rushed when explaining the plan."
                else:
                    from app.voice.dictation import transcribe_pcm16
                    text = transcribe_pcm16(pcm)
                self.win.after(0, lambda: self._on_transcription_done(text, None))
            except Exception as exc:
                self.win.after(0, lambda: self._on_transcription_done("", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_mic_chunk(self, chunk: bytes) -> None:
        # PortAudio callback thread — buffer only, no UI/API work here.
        with self._pcm_lock:
            self._pcm_buffer.extend(chunk)

    def _on_transcription_done(self, text: str, error: str | None) -> None:
        from app.i18n import t
        if self._closing:
            return
        self._set_status("")
        self.mic_btn.config(state=tk.NORMAL)
        self._setup_voice_availability()
        if error:
            self._set_status(t("debrief.stt_failed", "Speech recognition failed: {error}", error=error))
            return
        text = (text or "").strip()
        if not text:
            self._set_status(t("debrief.stt_empty", "Didn't catch that — try again a bit closer to the mic."))
            return
        existing = self.entry.get().strip()
        self.entry.delete(0, tk.END)
        self.entry.insert(0, f"{existing} {text}".strip() if existing else text)
        self._send_message()

    # ── Spoken tutor replies (TTS) ────────────────────────────────────────────

    def _on_speak_toggle(self) -> None:
        try:
            queries.set_setting(
                "debrief_speak_replies",
                "true" if self._speak_replies.get() else "false",
            )
        except Exception:
            pass
        if not self._speak_replies.get():
            self._stop_reply_playback()

    def _speak_reply(self, text: str) -> None:
        from app.i18n import t
        try:
            from app.voice.audio_io import sounddevice_available
            if not sounddevice_available():
                return
        except Exception:
            return
        self._set_status(t("debrief.tts_generating", "Generating speech…"))

        def worker():
            try:
                from app.voice.dictation import synthesize_reply
                result = synthesize_reply(text)
            except Exception:
                result = None
            self.win.after(0, lambda: self._play_reply(result))

        threading.Thread(target=worker, daemon=True).start()

    def _play_reply(self, result) -> None:
        from app.i18n import t
        if self._closing:
            return
        self._set_status("")
        if not result or not result[0]:
            self._set_status(t("debrief.tts_failed", "Couldn't generate speech for this reply."))
            return
        audio, sample_rate = result
        try:
            from app.voice.audio_io import AudioPlayer, resolve_output_device
            self._stop_reply_playback()
            device = resolve_output_device(queries.get_setting("output_device", ""))
            player = AudioPlayer(sample_rate, device=device)
            player.start()
            player.play(audio)
            self._reply_player = player
            duration_ms = int(len(audio) / (sample_rate * 2) * 1000) + 500
            self.win.after(duration_ms, self._stop_reply_playback)
        except Exception:
            self._stop_reply_playback()

    def _stop_reply_playback(self) -> None:
        if self._reply_player is not None:
            try:
                self._reply_player.stop()
            except Exception:
                pass
            self._reply_player = None

    # ── Tutor response generation ─────────────────────────────────────────────

    def _generate_ai_response(self) -> None:
        def worker():
            try:
                from app.analysis.analysis_providers import ANALYSIS_MODELS
                model_name = ANALYSIS_MODELS.get(self.backend, "claude-sonnet-4-6")

                if self.backend == "demo":
                    # Offline canned Socratic turns keyed by how many tutor
                    # replies exist so far.
                    prior = sum(1 for m in self._messages if m.get("role") == "assistant")
                    ai_text = _DEMO_TUTOR_TURNS[min(prior, len(_DEMO_TUTOR_TURNS) - 1)]

                elif self.backend == "gemini":
                    from google import genai
                    from google.genai import types
                    client = genai.Client(api_key=self.api_key)
                    contents = []
                    for msg in self._messages:
                        contents.append(
                            types.Content(
                                role="user" if msg["role"] == "user" else "model",
                                parts=[types.Part.from_text(text=msg["content"])]
                            )
                        )
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            system_instruction=self.system_prompt,
                            max_output_tokens=1024,
                        ),
                    )
                    ai_text = (resp.text or "").strip()

                elif self.backend == "openai":
                    import openai
                    client = openai.OpenAI(api_key=self.api_key)
                    msgs = [{"role": "system", "content": self.system_prompt}]
                    for msg in self._messages:
                        msgs.append({"role": msg["role"], "content": msg["content"]})

                    # Determine if reasoning model
                    kwargs = {}
                    if "gpt-5" in model_name:
                        kwargs["max_completion_tokens"] = 1024
                        kwargs["reasoning_effort"] = "low"
                    else:
                        kwargs["max_tokens"] = 1024

                    resp = client.chat.completions.create(
                        model=model_name,
                        messages=msgs,
                        **kwargs
                    )
                    ai_text = (resp.choices[0].message.content or "").strip()

                else:
                    client = anthropic.Anthropic(api_key=self.api_key)

                    msgs = self._messages.copy()
                    # The Anthropic API requires the history to begin with a user
                    # turn. New sessions persist the kickoff turn up front; this also
                    # repairs legacy chats saved before that fix (which start with an
                    # assistant turn) so resuming them doesn't 400.
                    if not msgs or msgs[0].get("role") != "user":
                        msgs = [{"role": "user", "content": _KICKOFF_MESSAGE}] + msgs

                    response = client.messages.create(
                        model=model_name,
                        max_tokens=1024,
                        system=self.system_prompt,
                        messages=msgs,
                    )
                    ai_text = response.content[0].text.strip()

                self._messages.append({"role": "assistant", "content": ai_text})
                self._save_chat_to_db()

                self.win.after(0, lambda: self._on_ai_response_success(ai_text))
            except Exception as e:
                self.win.after(0, lambda: self._on_ai_response_error(str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_ai_response_success(self, text: str) -> None:
        from app.i18n import t
        if self._closing:
            return
        self._append_text(t("debrief.tutor_label", "AI Tutor"), text, "ai")
        self._set_busy(False)
        self.entry.focus_set()
        if self._speak_replies.get():
            self._speak_reply(text)

    def _on_ai_response_error(self, error: str) -> None:
        from app.i18n import t
        if self._closing:
            return
        self._append_text(t("debrief.error_label", "System Error"), str(error), "system")
        self._set_busy(False)

    # ── Ending the debrief → learning-loop extraction ─────────────────────────

    def _needs_extraction(self) -> bool:
        from app.analysis.debrief_engine import worth_extracting, already_extracted
        if self._insights_saved:
            return False
        if not worth_extracting(self._messages, _KICKOFF_MESSAGE):
            return False
        return not already_extracted(self.session, self._messages, _KICKOFF_MESSAGE)

    def _finish_debrief(self) -> None:
        """Explicit end: extract takeaways with visible progress, then report."""
        from app.i18n import t
        try:
            if not self._needs_extraction():
                self._on_close()
                return
        except Exception:
            self._on_close()
            return

        self._set_busy(True)
        self.finish_btn.config(state=tk.DISABLED)
        self._append_text(
            t("debrief.system_label", "System"),
            t("debrief.saving_takeaways", "Saving your takeaways into the learning loop…"),
            "system",
        )

        session_id = self.session.get("id")
        messages = list(self._messages)
        analysis = self.analysis

        def worker():
            from app.analysis.debrief_engine import run_debrief_extraction
            insights = run_debrief_extraction(
                session_id, messages, analysis, kickoff_message=_KICKOFF_MESSAGE
            )
            self.win.after(0, lambda: self._on_extraction_done(insights))

        threading.Thread(target=worker, daemon=True).start()

    def _on_extraction_done(self, insights) -> None:
        from app.i18n import t
        if self._closing:
            return
        self._insights_saved = insights is not None
        self._debrief_finished = True
        if insights:
            self.session["debrief_insights"] = json.dumps(insights)
            n_corr = len(insights.get("corrections") or [])
            n_comm = len(insights.get("commitments") or [])
            self._append_text(
                t("debrief.system_label", "System"),
                t("debrief.takeaways_saved",
                  "Saved: {n_corr} English correction(s) → your error tracker, "
                  "{n_comm} commitment(s) → your next session will check them. "
                  "You can close this window.",
                  n_corr=n_corr, n_comm=n_comm),
                "system",
            )
        else:
            self._append_text(
                t("debrief.system_label", "System"),
                t("debrief.takeaways_skipped",
                  "No new takeaways to save. You can close this window."),
                "system",
            )
        self._set_busy(False)
        self.finish_btn.config(
            state=tk.NORMAL,
            text=t("debrief.close_btn", "Close"),
            command=self._on_close,
        )

    def _on_close(self) -> None:
        """Window close: stop audio, fire best-effort extraction, destroy."""
        self._closing = True
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            self._capture = None
        self._stop_reply_playback()
        try:
            if self._needs_extraction():
                session_id = self.session.get("id")
                messages = list(self._messages)
                analysis = self.analysis

                def worker():
                    from app.analysis.debrief_engine import run_debrief_extraction
                    run_debrief_extraction(
                        session_id, messages, analysis,
                        kickoff_message=_KICKOFF_MESSAGE,
                    )

                threading.Thread(target=worker, daemon=True).start()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
