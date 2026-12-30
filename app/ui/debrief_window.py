"""UI-22 — the post-session English tutor ("Speaking Tutor" / "English Coach").

Port of Android ``ui/screens/DebriefScreen.kt``. Full replacement of this
module's earlier Socratic-clinical-reflection debrief (see the maintainer
decision recorded in ``docs/parity/specs/UI-22.md``) — Android moved past that
design, and ``tutor_prompt_builder.py`` (LOG-20) already says so in its own
docstring: "The desktop's debrief has been a Socratic clinical coach... This
one is a language coach." Its whole value is correction quality: work one
concrete English fix at a time, model the natural phrasing, then have the
learner say it back. It is grounded in the learner's own distilled
``LearnerProfile`` (LOG-07, recurring mistakes from the SRS error tracker) and
the just-finished session transcript, so its examples come from what the
learner actually said.

Two entry points, one screen (§진입점 — the core judgment call this screen
makes):

* **Session-linked** — opened from the Feedback window right after a session.
  Draws on that session's transcript/summary/SOAP note; its chat is saved
  onto that session's row and mined for corrections/commitments.
* **Standalone** (``standalone=True``) — opened from the dashboard with no
  session in play. Deliberately pulls in NO transcript/summary/SOAP (stale
  material from an old session would only confuse) and grounds itself purely
  in the learner's saved mistake profile. Its chat is ephemeral — never
  written to any session row — but corrections/commitments still flow into
  the same SRS + daily-mission pipeline via a null session id.

Speaking is the default: the composer's primary control is a mic button with
a live waveform (mirrors the encounter's mic bar, UI-12's ``VoiceWaveform``);
the text field stays folded behind "Type instead" until asked for, or forced
open when no STT-capable key exists. Voice input/output reuses
``app.voice.dictation`` verbatim (push-to-talk STT + device TTS reply) — that
module's own docstring already explains why STT+text-model+TTS was chosen
over a realtime API for this screen.
"""
from __future__ import annotations

import json
import threading
import tkinter as tk
from tkinter import ttk
from typing import Optional

from app.db import queries
from app.ui import theme
from app.ui.voice_waveform import VoiceWaveform
from app.ui.widgets import ScrollableFrame
from app.voice.mic_level import pcm16_mic_level

# Deterministic canned turns for --dev / keyless demo mode, in the "one fix,
# say it back" shape the real tutor uses — keyed by how many tutor replies
# exist so far, same convention the old Socratic demo turns used.
_DEMO_TUTOR_TURNS = [
    "Nice work! Let's polish one thing — you said “I will check about your test.” "
    "Try: “I'll look into your test results.” Say it back?",
    "Better. One more: instead of “you have pain since when,” try "
    "“How long have you had this pain?” Give it a go.",
    "Great retry — subject, then verb, that's the pattern. You're getting it.",
    "Good session. I'll hold onto these for next time — close this window whenever you're ready.",
]


class DebriefWindow:
    def __init__(
        self,
        parent: tk.Widget,
        session: Optional[dict] = None,
        analysis: Optional[dict] = None,
        *,
        standalone: bool = False,
    ) -> None:
        from app.analysis.score_domains import is_everyday_session

        self.standalone = standalone
        from app.analysis.tutor_prompt_builder import Mode
        self.mode = Mode.GUIDED_PRACTICE
        self._mode_chats = {}
        self._mode_drafts = {}
        self._mode_saved = {}
        self._reply_generation = 0
        self._request_generation = 0
        self.session = session or {}
        self.analysis = analysis or {}
        # §진입점: a standalone coach pulls in no session material at all —
        # dragging in an old session's transcript/summary/SOAP would only
        # confuse (§목적).
        self.everyday = False if standalone else is_everyday_session(self.session)
        self.session_summary = "" if standalone else str(self.analysis.get("summary_feedback") or "")
        # Flattened, not str()-ed: the note is a dict whose `subjective` is the
        # six-subsection object, and a Python repr in the tutor prompt reads as
        # noise the model has to decode before it can use the note as context.
        from app.analysis.soap_note_formatter import soap_note_to_text
        self.soap_note = "" if standalone else soap_note_to_text(self.analysis.get("soap_note"))
        self.transcript = [] if standalone else self._parse_transcript(self.session.get("raw_transcript"))
        self.learner_profile = self._build_learner_profile()

        try:
            from app.analysis.feedback_engine import _resolve_feedback_backend
            self.backend = _resolve_feedback_backend()
        except Exception:
            self.backend = "gemini"

        self._messages: list[dict] = []
        if not standalone:
            saved_chat = self.session.get("debrief_chat")
            if saved_chat:
                try:
                    self._messages = json.loads(saved_chat)
                except Exception:
                    self._messages = []

        # Voice state (push-to-talk STT + spoken tutor replies).
        self._recording = False
        self._transcribing = False
        self._tutor_loading = False
        self._capture = None
        self._pcm_lock = threading.Lock()
        self._pcm_buffer = bytearray()
        self._reply_player = None
        self._mic_level = 0.0
        # §목적: speaking is the default, so the reply voice defaults on too
        # (the speaker toggle is the opt-OUT, not the opt-in).
        self._voice_reply_enabled = tk.BooleanVar(
            value=queries.get_setting("debrief_speak_replies", "true") == "true"
        )
        self._show_typed_input = False
        self._stt_available = True
        self._insights_saved = False
        self._extraction_running = False
        self._debrief_finished = False
        self._closing = False
        self._loading_row: Optional[tk.Frame] = None

        title = self._title_text()
        self.win = tk.Toplevel(parent)
        self.win.title(title)
        from app.ui import dialogs
        dpi_scale = self._scale = dialogs.dpi_scale(self.win)
        self.win.resizable(True, True)
        dialogs.place_window(self.win, parent, 640, 660, scale=dpi_scale)
        self.win.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui(title)
        self._init_conversation()

    # ── setup helpers ─────────────────────────────────────────────────────

    def _title_text(self) -> str:
        from app.i18n import t
        if self.everyday or self.standalone:
            return t("debrief.title_coach", "English Coach")
        return t("debrief.title_tutor", "Speaking Tutor")

    def _tutor_bubble_label(self) -> str:
        from app.i18n import t
        if self.everyday or self.standalone:
            return t("debrief.bubble_coach", "ENGLISH COACH")
        return t("debrief.bubble_tutor", "SPEAKING TUTOR")

    @staticmethod
    def _parse_transcript(raw) -> list:
        if isinstance(raw, list):
            return raw
        try:
            parsed = json.loads(raw or "[]")
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []

    def _build_learner_profile(self) -> str:
        try:
            from app.analysis.learner_profile import distill
            error_items = queries.get_all_active_error_items(max_items=20)
            return distill(error_items)
        except Exception:
            return ""

    # ── UI construction ──────────────────────────────────────────────────

    def _build_ui(self, title: str) -> None:
        from app.i18n import t
        from app.ui import dialogs
        p = theme.PALETTE

        dialogs.banner(
            self.win, self._scale, title,
            subtitle=t("debrief.header_subtitle",
                       "One concrete English fix at a time — say it back and it sticks."),
        )
        ctrl_row = tk.Frame(self.win, bg=p["surface"])
        ctrl_row.pack(fill=tk.X)
        if self.standalone:
            from app.analysis.tutor_prompt_builder import Mode
            self._mode_labels = {Mode.GUIDED_PRACTICE:t('debrief.guided_mode','Guided practice'),
                                 Mode.FREE_CORRECTION:t('debrief.free_mode','Free correction')}
            self._mode_var = tk.StringVar(value=self._mode_labels[self.mode])
            self._mode_picker = ttk.Combobox(ctrl_row,textvariable=self._mode_var,
                values=list(self._mode_labels.values()),state='readonly',width=24)
            self._mode_picker.pack(side=tk.LEFT,padx=12,pady=4)
            self._mode_picker.bind('<<ComboboxSelected>>',lambda e:self.switch_mode(next(
                m for m,label in self._mode_labels.items() if label==self._mode_var.get())))
        self._speaker_btn = tk.Label(
            ctrl_row, font=theme.font(13), bg=p["surface"], fg=p["text_muted"], cursor="hand2",
        )
        self._speaker_btn.pack(side=tk.RIGHT, padx=12, pady=4)
        self._speaker_btn.bind("<Button-1>", lambda e: self._toggle_voice_reply())
        self._update_speaker_icon()
        ttk.Separator(self.win).pack(fill=tk.X)

        chat_wrap = tk.Frame(self.win, bg=p["bg"])
        chat_wrap.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self._chat_scroll = ScrollableFrame(chat_wrap, bg=p["bg"])
        self._chat_scroll.pack(fill=tk.BOTH, expand=True)
        self._chat_body = self._chat_scroll.scrollable_frame

        # §표시 정보 3 — conditional status line: recording instruction while
        # recording, else an STT/mic error. Empty (not packed away) the rest
        # of the time, so the layout never jumps.
        self._status_label = tk.Label(self.win, text="", font=theme.font(9), bg=p["bg"], anchor="w")
        self._status_label.pack(fill=tk.X, padx=14)

        composer = tk.Frame(self.win, bg=p["surface"], highlightthickness=1,
                             highlightbackground=p["border"])
        composer.pack(fill=tk.X, padx=6, pady=(0, 6))

        speak_row = tk.Frame(composer, bg=p["surface"])
        speak_row.pack(fill=tk.X, padx=10, pady=(10, 4))
        self.mic_btn = tk.Label(
            speak_row, text="\U0001f3a4", font=theme.font(15), width=3,
            bg=p["brand_tint"], fg=p["primary"], cursor="hand2",
        )
        self.mic_btn.bind("<Button-1>", lambda e: self._toggle_recording())
        self._mic_waveform = VoiceWaveform(speak_row, width=140, height=26)
        self._speak_hint = tk.Label(speak_row, text="", font=theme.font(9), bg=p["surface"],
                                     fg=p["text_muted"], anchor="w")
        self._type_toggle_btn = ttk.Button(
            speak_row, text=t("debrief.type_instead", "⌨ Type instead"),
            command=self._toggle_typed_input,
        )

        self._typed_row = tk.Frame(composer, bg=p["surface"])
        self.entry = ttk.Entry(self._typed_row, font=("Segoe UI", 10))
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 6), pady=(0, 10))
        self.entry.bind("<Return>", lambda e: self._send_typed())
        self.send_btn = ttk.Button(
            self._typed_row, text=t("debrief.send_btn", "Send"),
            command=self._send_typed, style=theme.PRIMARY_BUTTON,
        )
        self.send_btn.pack(side=tk.RIGHT, padx=(0, 10), pady=(0, 10))

        self._speak_row = speak_row
        self._setup_voice_availability()

        bottom = dialogs.action_bar(self.win)
        pad = int(10 * self._scale)
        self._finish_lock_label = tk.Label(
            bottom, text="", font=theme.font(9), bg="#f3f4f6", fg=p["text_muted"],
        )
        self._finish_lock_label.pack(side=tk.LEFT, padx=(pad, 0), pady=pad)
        self.finish_btn = dialogs.button(
            bottom, t("debrief.finish_btn", "End & save takeaways"),
            self._finish_debrief, variant="success", scale=self._scale,
        )
        self.finish_btn.pack(side=tk.RIGHT, padx=(0, pad), pady=pad)
        self._finish_btn_active_colors = dict(
            bg=self.finish_btn["bg"], fg=self.finish_btn["fg"],
            activebackground=self.finish_btn["activebackground"],
            activeforeground=self.finish_btn["activeforeground"],
            highlightbackground=self.finish_btn["highlightbackground"],
        )
        self._update_finish_lock()

    def _setup_voice_availability(self) -> None:
        """§빈/로딩/에러 — no STT-capable key/hardware: hide the mic entirely
        and force the typed row open (the only way in), rather than a mic the
        learner can tap into a dead end."""
        from app.i18n import t
        stt_ok = True
        reason = ""
        try:
            from app.voice.audio_io import sounddevice_available
            from app.voice.dictation import resolve_stt_backend
            if not sounddevice_available():
                stt_ok = False
                reason = t("debrief.mic_no_audio", "Voice input unavailable: no audio device support.")
            elif self.backend != "demo" and resolve_stt_backend() is None:
                stt_ok = False
                reason = t("debrief.mic_no_key",
                           "Voice input needs an OpenAI or Gemini API key (Claude has no speech recognition).")
        except Exception:
            stt_ok = False
            reason = t("debrief.mic_no_audio", "Voice input unavailable: no audio device support.")
        self._stt_available = stt_ok
        if stt_ok:
            self.mic_btn.pack(side=tk.LEFT)
            self._speak_hint.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 8))
            self._type_toggle_btn.pack(side=tk.RIGHT)
            self._update_speak_hint()
        else:
            self.mic_btn.pack_forget()
            self._mic_waveform.pack_forget()
            self._type_toggle_btn.pack_forget()
            self._speak_hint.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 8))
            self._speak_hint.config(text=reason, fg=theme.PALETTE["text_muted"])
        self._sync_typed_row_visibility()

    def _sync_typed_row_visibility(self) -> None:
        show = self._show_typed_input or not self._stt_available
        if show:
            self._typed_row.pack(fill=tk.X)
            self.win.after(10, lambda: self.entry.focus_set())
        else:
            self._typed_row.pack_forget()

    def _toggle_typed_input(self) -> None:
        from app.i18n import t
        self._show_typed_input = not self._show_typed_input
        self._type_toggle_btn.config(
            text=t("debrief.hide_typing", "Hide typing") if self._show_typed_input
            else t("debrief.type_instead", "⌨ Type instead")
        )
        self._sync_typed_row_visibility()

    def _update_speak_hint(self) -> None:
        from app.i18n import t
        if not self._stt_available or self._recording:
            return
        if self._transcribing:
            text = t("debrief.transcribing_hint", "Transcribing your answer…")
        else:
            text = t("debrief.speak_hint", "Tap the mic and say it out loud.")
        self._speak_hint.config(text=text, fg=theme.PALETTE["text_muted"])

    # ── chat rendering ────────────────────────────────────────────────────

    def _append_bubble(self, role: str, text: str) -> None:
        from app.i18n import t
        p = theme.PALETTE
        is_tutor = role != "user"
        row = tk.Frame(self._chat_body, bg=p["bg"])
        row.pack(fill=tk.X, pady=4, padx=4)
        bubble = tk.Frame(row, bg=(p["surface_alt"] if is_tutor else p["primary"]))
        bubble.pack(side=(tk.LEFT if is_tutor else tk.RIGHT))
        label_text = self._tutor_bubble_label() if is_tutor else t("debrief.you_bubble", "YOU")
        label_fg = p["text_muted"] if is_tutor else "#dbeafe"
        tk.Label(bubble, text=label_text, font=theme.font(7, "bold"), bg=bubble["bg"],
                  fg=label_fg, anchor="w").pack(fill=tk.X, padx=10, pady=(6, 0))
        tk.Label(bubble, text=text, font=theme.font(10), bg=bubble["bg"],
                  fg=(p["text"] if is_tutor else "#ffffff"), anchor="w", justify=tk.LEFT,
                  wraplength=380).pack(fill=tk.X, padx=10, pady=(0, 6))
        self._scroll_chat_to_bottom()

    def _append_system_note(self, text: str) -> None:
        p = theme.PALETTE
        tk.Label(self._chat_body, text=text, font=theme.font(9, "italic"), bg=p["bg"],
                  fg=p["text_muted"], wraplength=420, justify=tk.CENTER).pack(pady=4)
        self._scroll_chat_to_bottom()

    def _show_loading_bubble(self) -> None:
        from app.i18n import t
        if self._loading_row is not None:
            return
        p = theme.PALETTE
        row = tk.Frame(self._chat_body, bg=p["bg"])
        row.pack(fill=tk.X, pady=4, padx=4)
        bubble = tk.Frame(row, bg=p["surface_alt"])
        bubble.pack(side=tk.LEFT)
        tk.Label(bubble, text=t("debrief.thinking", "Tutor is thinking..."),
                  font=theme.font(10, "italic"), bg=p["surface_alt"], fg=p["text_muted"]).pack(
            padx=10, pady=8)
        self._loading_row = row
        self._scroll_chat_to_bottom()

    def _hide_loading_bubble(self) -> None:
        if self._loading_row is not None:
            try:
                self._loading_row.destroy()
            except Exception:
                pass
            self._loading_row = None

    def _scroll_chat_to_bottom(self) -> None:
        self._chat_body.update_idletasks()
        try:
            self._chat_scroll.canvas.yview_moveto(1.0)
        except Exception:
            pass

    def _set_status(self, text: str, error: bool = False) -> None:
        p = theme.PALETTE
        self._status_label.config(text=text, fg=(p["danger_strong"] if error else p["primary"]))

    def _set_busy(self, busy: bool) -> None:
        self._tutor_loading = busy
        if busy:
            self._show_loading_bubble()
        else:
            self._hide_loading_bubble()
        state = tk.DISABLED if busy or self._debrief_finished else tk.NORMAL
        self.entry.config(state=state)
        self.send_btn.config(state=state)
        if hasattr(self,'_mode_picker'):
            self._mode_picker.config(state=tk.DISABLED if self._busy() or self._debrief_finished else 'readonly')
        self._update_finish_lock()

    def _busy(self):
        return self._recording or self._transcribing or self._tutor_loading

    def switch_mode(self, mode):
        """Standalone chats/drafts never share context; in-flight work owns its mode."""
        from app.analysis.tutor_prompt_builder import Mode
        mode = Mode(mode)
        if not self.standalone or self._closing or self._busy() or self._debrief_finished:
            if hasattr(self,'_mode_var'):
                self._mode_var.set(self._mode_labels[self.mode])
            return False
        if mode == self.mode:
            return True
        self._mode_chats[self.mode] = self._messages
        self._mode_drafts[self.mode] = self.entry.get()
        self._mode_saved[self.mode] = self._insights_saved
        self._stop_reply_playback()
        self._request_generation += 1
        self.mode = mode
        self._mode_var.set(self._mode_labels[mode])
        self._messages = self._mode_chats.setdefault(mode,[])
        self._insights_saved = self._mode_saved.get(mode,False)
        self.entry.delete(0,tk.END)
        self.entry.insert(0,self._mode_drafts.get(mode,''))
        for child in self._chat_body.winfo_children():
            child.destroy()
        self._set_status('')
        self._init_conversation()
        self._update_finish_lock()
        return True

    # ── conversation lifecycle ────────────────────────────────────────────

    def _init_conversation(self) -> None:
        if self._messages:
            for msg in self._messages:
                role = msg.get("role")
                text = msg.get("content", "")
                if role in ("user", "assistant") and text:
                    self._append_bubble(role, text)
            self._update_finish_lock()
            return
        from app.analysis import tutor_prompt_builder as tpb
        opener = tpb.standalone_opener(self.mode) if self.standalone else tpb.opener(self.everyday)
        self._append_bubble("assistant", opener)
        self._messages.append({"role": "assistant", "content": opener})
        if not self.standalone:
            self._save_chat_to_db()
        if self._voice_reply_enabled.get():
            self._speak_reply(opener)

    def _save_chat_to_db(self) -> None:
        if self.standalone:
            return
        if self.session.get("id"):
            queries.save_debrief_chat(self.session["id"], json.dumps(self._messages))

    def _send_typed(self) -> None:
        if self._closing or self._busy() or self._debrief_finished:
            return
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, tk.END)
        self._send_turn(text)

    def _send_turn(self, text: str) -> None:
        text = text.strip()
        if not text or self._closing or self._busy() or self._debrief_finished:
            return
        self._stop_reply_playback()
        self._insights_saved = False
        self._append_bubble("user", text)
        self._messages.append({"role": "user", "content": text})
        if not self.standalone:
            self._save_chat_to_db()
        self._update_finish_lock()
        self._set_busy(True)
        self._generate_tutor_reply()

    def _generate_tutor_reply(self) -> None:
        from app.analysis import tutor_prompt_builder as tpb
        everyday = self.everyday
        backend = self.backend
        mode = self.mode
        generation = self._request_generation
        chat_pairs = [(m.get("role", ""), m.get("content", "")) for m in self._messages]
        prompt = tpb.turn_prompt(
            everyday=everyday, learner_profile=self.learner_profile,
            session_summary=self.session_summary, soap_note=self.soap_note,
            transcript=self.transcript, chat_history=chat_pairs,
            mode=mode,
        )

        def worker():
            try:
                if backend == "demo":
                    prior = sum(1 for role,_ in chat_pairs if role == 'assistant')
                    reply = ('(Demo) Say your intended meaning in English or a mix of languages. Live correction needs your API key.'
                             if mode == tpb.Mode.FREE_CORRECTION else _DEMO_TUTOR_TURNS[min(prior,len(_DEMO_TUTOR_TURNS)-1)])
                else:
                    from app.analysis.analysis_providers import call_analysis
                    domain = "everyday" if everyday else "clinical"
                    raw, _usage = call_analysis(
                        backend, prompt, domain=domain,
                        system_prompt=tpb.system_instruction(everyday,mode),
                    )
                    reply = (raw or "").strip()
                self._safe_after(0, lambda: self._accept_reply(reply,mode,generation))
            except Exception as exc:
                error_text = f"Sorry, I couldn't reply right now. {exc}"
                self._safe_after(0, lambda: self._on_reply_error(error_text) if not self._closing and generation==self._request_generation and mode==self.mode else None)

        threading.Thread(target=worker, daemon=True).start()

    def _accept_reply(self, reply, mode, generation):
        if self._closing or generation != self._request_generation or mode != self.mode:
            return
        self._messages.append({'role':'assistant','content':reply})
        self._save_chat_to_db()
        self._on_reply_success(reply)

    def _on_reply_success(self, text: str) -> None:
        if self._closing:
            return
        self._append_bubble("assistant", text)
        self._set_busy(False)
        if self._voice_reply_enabled.get():
            self._speak_reply(text)

    def _on_reply_error(self, text: str) -> None:
        # §빈/로딩/에러 — an error becomes a tutor bubble, not a blocking
        # dialog: the chat keeps going, and it is never persisted into
        # _messages (a retried send must not re-feed the apology back in).
        if self._closing:
            return
        self._append_bubble("assistant", text)
        self._set_busy(False)

    # ── voice input (push-to-talk STT) ────────────────────────────────────

    def _toggle_recording(self) -> None:
        if not self._stt_available or self._closing or self._tutor_loading or self._transcribing or self._debrief_finished:
            return
        if self._recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self) -> None:
        from app.i18n import t
        # Never record while the tutor's reply is still playing — without
        # echo cancellation the mic would transcribe the speaker output
        # (§액션 — same reasoning as the encounter's howling problem).
        self._stop_reply_playback()
        try:
            from app.voice.audio_io import AudioCapture, resolve_input_device
            from app.voice.dictation import DICTATION_SAMPLE_RATE
            device = resolve_input_device(queries.get_setting("input_device", ""))
            with self._pcm_lock:
                self._pcm_buffer = bytearray()
            self._capture = AudioCapture(
                on_chunk=self._on_mic_chunk, sample_rate=DICTATION_SAMPLE_RATE, device=device,
            )
            self._capture.start()
        except Exception as exc:
            self._capture = None
            self._set_status(t("debrief.mic_error", "Microphone error: {error}", error=str(exc)), error=True)
            return
        self._recording = True
        if hasattr(self,'_mode_picker'):
            self._mode_picker.config(state=tk.DISABLED)
        self._update_finish_lock()
        self.mic_btn.config(text="⏹", bg=theme.PALETTE["danger_strong"], fg="#ffffff")
        self._set_status(t("debrief.listening", "Listening — tap the mic again when you're done."))
        self._speak_hint.pack_forget()
        self._mic_waveform.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 8))
        self._poll_mic_level()

    def _stop_recording(self) -> None:
        self._recording = False
        self.mic_btn.config(text="\U0001f3a4", bg=theme.PALETTE["brand_tint"], fg=theme.PALETTE["primary"])
        self._mic_waveform.set_level(0.0, active=False)
        self._mic_waveform.pack_forget()
        self._speak_hint.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 8))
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
            if hasattr(self,'_mode_picker'):
                self._mode_picker.config(state='readonly')
            self._update_finish_lock()
            return
        self._transcribing = True
        self._update_finish_lock()
        self._update_speak_hint()
        self._set_status("")

        def worker():
            try:
                if self.backend == "demo":
                    text = "(dev mode) I think I did explain good the diagnosis."
                else:
                    from app.voice.dictation import transcribe_pcm16
                    text = transcribe_pcm16(pcm)
                self._safe_after(0, lambda: self._on_transcription_done(text, None))
            except Exception as exc:
                self._safe_after(0, lambda msg=str(exc): self._on_transcription_done("", msg))

        threading.Thread(target=worker, daemon=True).start()

    def _on_mic_chunk(self, chunk: bytes) -> None:
        # PortAudio callback thread — buffer only, no UI/API work here.
        self._mic_level = pcm16_mic_level(chunk)
        with self._pcm_lock:
            self._pcm_buffer.extend(chunk)

    def _poll_mic_level(self) -> None:
        if not self._recording:
            return
        self._mic_waveform.set_level(self._mic_level, active=True)
        self.win.after(80, self._poll_mic_level)

    def _on_transcription_done(self, text: str, error: Optional[str]) -> None:
        from app.i18n import t
        if self._closing:
            return
        self._transcribing = False
        if hasattr(self,'_mode_picker'):
            self._mode_picker.config(state='readonly')
        self._update_finish_lock()
        self._update_speak_hint()
        if error:
            self._set_status(t("debrief.stt_failed", "Speech recognition failed: {error}", error=error), error=True)
            return
        text = (text or "").strip()
        if not text:
            self._set_status(t("debrief.stt_empty", "Didn't catch that — hold the mic and speak."), error=True)
            return
        # §액션 — a successful transcription auto-sends as the learner's turn,
        # no separate confirmation step.
        self._send_turn(text)

    # ── spoken tutor replies (TTS) ─────────────────────────────────────────

    def _toggle_voice_reply(self) -> None:
        self._voice_reply_enabled.set(not self._voice_reply_enabled.get())
        try:
            queries.set_setting(
                "debrief_speak_replies", "true" if self._voice_reply_enabled.get() else "false")
        except Exception:
            pass
        if not self._voice_reply_enabled.get():
            self._stop_reply_playback()
        self._update_speaker_icon()

    def _update_speaker_icon(self) -> None:
        on = self._voice_reply_enabled.get()
        self._speaker_btn.config(text="\U0001f50a" if on else "\U0001f507")

    def _speak_reply(self, text: str) -> None:
        generation = self._reply_generation
        mode = self.mode
        try:
            from app.voice.audio_io import sounddevice_available
            if not sounddevice_available():
                return
        except Exception:
            return

        def worker():
            try:
                from app.voice.dictation import synthesize_reply
                result = synthesize_reply(text)
            except Exception:
                result = None
            self._safe_after(0, lambda: self._play_reply(result) if not self._closing and generation==self._reply_generation and mode==self.mode and self._voice_reply_enabled.get() and not self._recording else None)

        threading.Thread(target=worker, daemon=True).start()

    def _play_reply(self, result) -> None:
        if self._closing or not result or not result[0]:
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
            self.win.after(duration_ms, lambda: self._stop_reply_playback() if self._reply_player is player else None)
        except Exception:
            self._stop_reply_playback()

    def _stop_reply_playback(self) -> None:
        self._reply_generation += 1
        if self._reply_player is not None:
            try:
                self._reply_player.stop()
            except Exception:
                pass
            self._reply_player = None

    # ── ending the debrief → learning-loop extraction ─────────────────────

    def _update_finish_lock(self) -> None:
        """Grey out the finish button until the debrief has real content to
        mine — visible at all times (never hidden) so the closed loop is
        discoverable, just disabled with an inline hint."""
        from app.i18n import t
        if self._debrief_finished:
            return
        from app.analysis.debrief_engine import (
            MIN_LEARNER_TURNS, MIN_LEARNER_CHARS, learner_engagement,
        )
        turns, chars = learner_engagement(self._messages, "")
        unlocked = turns >= MIN_LEARNER_TURNS and chars >= MIN_LEARNER_CHARS and not self._busy()
        if unlocked:
            self.finish_btn.config(state=tk.NORMAL, **self._finish_btn_active_colors)
            self._finish_lock_label.config(text="")
            return
        p = theme.PALETTE
        self.finish_btn.config(
            state=tk.DISABLED, bg=p["border"], fg=p["text_muted"],
            activebackground=p["border"], activeforeground=p["text_muted"],
            highlightbackground=p["border"],
        )
        remaining_turns = max(0, MIN_LEARNER_TURNS - turns)
        if remaining_turns:
            hint = t("debrief.finish_locked_hint_turns",
                     "\U0001f512 Locked — reply {n} more time(s) to unlock saving takeaways.",
                     n=remaining_turns)
        else:
            hint = t("debrief.finish_locked_hint_detail",
                     "\U0001f512 Locked — share a bit more detail to unlock saving takeaways.")
        self._finish_lock_label.config(text=hint)

    def _needs_extraction(self) -> bool:
        from app.analysis.debrief_engine import worth_extracting, already_extracted
        if self._extraction_running:
            return False
        if self.standalone:
            return bool(self._pending_mode_extractions())
        if self._insights_saved:
            return False
        if not worth_extracting(self._messages, ""):
            return False
        return not already_extracted(self.session, self._messages, "")

    def _pending_mode_extractions(self):
        from app.analysis.debrief_engine import worth_extracting
        chats = {**self._mode_chats,self.mode:self._messages}
        saved = {**self._mode_saved,self.mode:self._insights_saved}
        return [(mode,list(messages)) for mode,messages in chats.items()
                if not saved.get(mode,False) and worth_extracting(messages,'')]

    def _finish_debrief(self) -> None:
        """Explicit end: extract takeaways with visible progress, then report."""
        from app.i18n import t
        if self._busy() or self._closing:
            return
        try:
            if not self._needs_extraction():
                self._on_close()
                return
        except Exception:
            self._on_close()
            return

        self._set_busy(True)
        self._extraction_running = True
        self.finish_btn.config(state=tk.DISABLED)
        self._append_system_note(
            t("debrief.saving_takeaways", "Saving your takeaways into the learning loop…"))

        session_id = None if self.standalone else self.session.get("id")
        messages = list(self._messages)
        analysis = None if self.standalone else self.analysis
        batches = self._pending_mode_extractions() if self.standalone else []

        def worker():
            from app.analysis.debrief_engine import run_debrief_extraction
            if self.standalone:
                insights = None
                for _mode,chat in batches:
                    result = run_debrief_extraction(None,chat,None,kickoff_message='')
                    if result:
                        insights = insights or {'corrections':[],'commitments':[]}
                        for key in ('corrections','commitments'):
                            insights[key].extend(result.get(key) or [])
            else:
                insights = run_debrief_extraction(session_id, messages, analysis, kickoff_message="")
            self._safe_after(0, lambda: self._on_extraction_done(insights))

        threading.Thread(target=worker, daemon=True).start()

    def _on_extraction_done(self, insights) -> None:
        from app.i18n import t
        if self._closing:
            return
        self._extraction_running = False
        self._insights_saved = insights is not None
        self._debrief_finished = True
        if self.standalone:
            for mode in self._mode_chats:
                self._mode_saved[mode] = True
        if insights:
            if not self.standalone:
                self.session["debrief_insights"] = json.dumps(insights)
            n_corr = len(insights.get("corrections") or [])
            n_comm = len(insights.get("commitments") or [])
            self._append_system_note(t(
                "debrief.takeaways_saved",
                "Saved: {n_corr} English correction(s) → your error tracker, "
                "{n_comm} commitment(s) → your next session will check them. "
                "You can close this window.",
                n_corr=n_corr, n_comm=n_comm,
            ))
        else:
            self._append_system_note(t(
                "debrief.takeaways_skipped", "No new takeaways to save. You can close this window."))
        self._set_busy(False)
        self.finish_btn.config(
            state=tk.NORMAL, text=t("debrief.close_btn", "Close"), command=self._on_close)

    def _safe_after(self, delay_ms: int, callback) -> None:
        """Schedule ``callback`` on the Tk main thread, unless the window is
        already closing.

        Every worker thread in this class ends by handing its result back via
        ``self.win.after(...)`` — the standard cross-thread pattern for Tk.
        Calling ``after`` on a ``Toplevel`` that a *different* thread has
        already destroyed does not raise a catchable Python exception on
        Windows; it can corrupt the Tcl interpreter. ``_closing`` is set
        synchronously at the top of :meth:`_on_close`, before ``destroy()``
        runs, so this check closes almost all of that race.
        """
        if self._closing:
            return
        try:
            self.win.after(delay_ms, callback)
        except Exception:
            pass

    def _on_close(self) -> None:
        """Window close (button or OS close): stop audio, best-effort
        extraction, destroy. §액션 — must run on every exit path, not just the
        explicit Finish button."""
        self._closing = True
        self._request_generation += 1
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            self._capture = None
        self._stop_reply_playback()
        try:
            if self._needs_extraction():
                session_id = None if self.standalone else self.session.get("id")
                messages = list(self._messages)
                analysis = None if self.standalone else self.analysis
                batches = self._pending_mode_extractions() if self.standalone else []

                def worker():
                    from app.analysis.debrief_engine import run_debrief_extraction
                    if self.standalone:
                        for _mode,chat in batches:
                            run_debrief_extraction(None,chat,None,kickoff_message='')
                    else:
                        run_debrief_extraction(session_id, messages, analysis, kickoff_message="")

                threading.Thread(target=worker, daemon=True).start()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
