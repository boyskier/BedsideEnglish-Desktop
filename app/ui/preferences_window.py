import os
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import config
from app import i18n, telemetry
from app.i18n import t
from app.db.queries import get_setting, set_setting

def _get_pace_labels():
    """Get pace labels for UI display (translatable via i18n)."""
    from app.i18n import t
    return {
        t("prefs.pace_slow", "Slow learner mode"): "slow",
        t("prefs.pace_normal", "Normal US clinic"): "normal",
        t("prefs.pace_fast", "Fast US clinic"): "fast",
        t("prefs.pace_challenge", "Challenge: busy hospital"): "challenge",
    }

PACE_LABEL_TO_CODE = _get_pace_labels()  # Will be replaced at module load time
PACE_CODE_TO_LABEL = {code: label for label, code in PACE_LABEL_TO_CODE.items()}


# Text-size presets: label → font_scale. Kept coarse (four steps) because a
# free slider produced awkward half-scaled layouts; these map onto the
# theme's clamped 0.85–1.35 range.
_TEXT_SIZE_LABELS = [
    ("prefs.text_small", "Small", 0.85),
    ("prefs.text_normal", "Normal", 1.0),
    ("prefs.text_large", "Large", 1.15),
    ("prefs.text_xlarge", "Extra Large", 1.3),
]


class PreferencesWindow:
    def __init__(self, parent: tk.Widget, on_language_changed=None,
                 on_appearance_changed=None):
        self.win = tk.Toplevel(parent)
        self.win.title(t("prefs.title", "Preferences"))
        # No fixed geometry: let tk size the window to its content so nothing
        # (especially the Save button) gets clipped on high-DPI displays.
        self.win.resizable(False, True)
        from app.ui import theme
        self.win.configure(bg=theme.PALETTE["bg"])
        self.win.grab_set()
        self._test_capture = None
        self._test_level = 0.0
        self._on_language_changed = on_language_changed
        self._on_appearance_changed = on_appearance_changed
        self._initial_values: dict = {}
        self._build_ui()
        self._load_settings()
        self._retint_default_backgrounds()
        # Auto-sized window: center it over the parent once content exists.
        from app.ui import dialogs
        dialogs.place_window(self.win, parent)
        # Snapshot initial values AFTER _load_settings so we can detect changes
        self.win.after(0, self._snapshot_initial)
        self.win.protocol("WM_DELETE_WINDOW", self._on_close)

    def _snapshot_initial(self) -> None:
        """Record current widget values so we can detect unsaved changes on close."""
        self._initial_values = self._current_values()

    def _current_values(self) -> dict:
        return {
            "backend": self._backend_var.get(),
            "feedback": self._feedback_var.get(),
            "tts": self._tts_var.get(),
            "mic": self._mic_var.get(),
            "spk": self._spk_var.get(),
            "docx_dir": self._docx_dir_var.get(),
            "auto_save": self._auto_save_var.get(),
            "student_soap": self._student_soap_var.get(),
            "backup_dir": self._backup_dir_var.get(),
            "pron": self._pron_var.get(),
            "mute": self._mute_speaking_var.get(),
            "pace": self._pace_var.get(),
            "lang": self._lang_var.get(),
            "ui_lang": self._ui_lang_var.get(),
            "telemetry": self._telemetry_var.get(),
            "text_size": self._text_size_var.get(),
            "high_contrast": self._high_contrast_var.get(),
        }

    def _has_unsaved_changes(self) -> bool:
        if not self._initial_values:
            return False
        return self._current_values() != self._initial_values

    def _build_ui(self) -> None:
        # Re-scan audio devices so earbuds (re)connected after app launch
        # appear in the pickers below.
        try:
            from app.voice.audio_io import refresh_devices
            refresh_devices()
        except Exception:
            pass

        from app.ui import dialogs, theme
        scale = dialogs.dpi_scale(self.win)
        dialogs.banner(self.win, scale, t("prefs.title", "Preferences"),
                       subtitle=t("prefs.banner_subtitle",
                                  "Voice, language, audio, and privacy — changes apply when you press Save."))

        # Save / Cancel pinned at the bottom, always reachable.
        btn_row = dialogs.action_bar(self.win)
        dialogs.button(btn_row, t("prefs.save_button", "Save"), self._save,
                       variant="primary", scale=scale).pack(
            side=tk.RIGHT, padx=12, pady=10)
        dialogs.button(btn_row, t("prefs.cancel_button", "Cancel"), self._on_close,
                       variant="ghost", scale=scale, bold=False).pack(
            side=tk.RIGHT, pady=10)

        # Tabbed layout — settings are grouped so users can find what they need
        # without scrolling through a single long list.
        nb = ttk.Notebook(self.win)
        nb.pack(fill=tk.BOTH, expand=True, padx=8, pady=(8, 0))

        self._build_appearance_tab(nb)
        self._build_language_tab(nb)
        self._build_voice_tab(nb)
        self._build_audio_tab(nb)
        self._build_apikeys_tab(nb)
        self._build_analysis_tab(nb)
        self._build_export_tab(nb)
        self._build_privacy_tab(nb)

    def _retint_default_backgrounds(self) -> None:
        from app.ui import dialogs
        dialogs.retint_default_bg(self.win)

    # ── Tab helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def _tab_frame(nb: ttk.Notebook, title: str) -> tk.Frame:
        from app.ui import theme
        f = tk.Frame(nb, padx=16, pady=12, bg=theme.PALETTE["surface"])
        nb.add(f, text=title)
        f.columnconfigure(1, weight=1)
        return f

    def _build_appearance_tab(self, nb: ttk.Notebook) -> None:
        f = self._tab_frame(nb, t("prefs.appearance_tab", "Appearance"))

        tk.Label(f, text=t("prefs.text_size_title", "Text size"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        tk.Label(f, text=t("prefs.text_size_label", "Interface text size:"),
                 font=("Segoe UI", 10)).grid(row=1, column=0, sticky="w",
                                             padx=8, pady=3)
        self._text_size_var = tk.StringVar()
        self._text_size_labels = [t(k, d) for k, d, _s in _TEXT_SIZE_LABELS]
        self._text_size_cb = ttk.Combobox(
            f, textvariable=self._text_size_var, state="readonly",
            values=self._text_size_labels, width=20,
        )
        self._text_size_cb.grid(row=1, column=1, sticky="w", pady=3)
        tk.Label(f, text=t("prefs.text_size_hint",
                           "Scales buttons, menus and labels. Larger sizes help "
                           "on high-resolution screens."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=420,
                 justify=tk.LEFT).grid(row=2, column=0, columnspan=2, sticky="w",
                                       padx=8)

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(
            row=3, column=0, columnspan=2, sticky="ew", pady=12)

        tk.Label(f, text=t("prefs.contrast_title", "Contrast"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._high_contrast_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._high_contrast_var,
            text=t("prefs.high_contrast_label",
                   "High-contrast mode (black on white for low-vision users)"),
        ).grid(row=5, column=0, columnspan=2, sticky="w", padx=8)
        tk.Label(f, text=t("prefs.appearance_apply_hint",
                           "Applied when you press Save. Some already-open text "
                           "resizes fully after a restart."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=420,
                 justify=tk.LEFT).grid(row=6, column=0, columnspan=2, sticky="w",
                                       padx=8, pady=(8, 0))

    def _build_voice_tab(self, nb: ttk.Notebook) -> None:
        f = self._tab_frame(nb, t("prefs.voice_backend_title", "Voice Backend"))

        tk.Label(f, text=t("prefs.voice_backend_title", "Voice Backend"), font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._backend_var = tk.StringVar(value="gemini")
        ttk.Radiobutton(f, text=t("prefs.demo_no_api", "Demo (No API, scripted)"), variable=self._backend_var, value="demo").grid(
            row=1, column=0, columnspan=2, sticky="w", padx=8)
        ttk.Radiobutton(f, text=t("prefs.gemini_live", "Gemini Live"), variable=self._backend_var, value="gemini").grid(
            row=2, column=0, sticky="w", padx=8)
        ttk.Radiobutton(f, text=t("prefs.openai_realtime", "OpenAI Realtime"), variable=self._backend_var, value="openai").grid(
            row=2, column=1, sticky="w")

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(row=3, column=0, columnspan=2, sticky="ew", pady=12)

        tk.Label(f, text=t("prefs.feedback_ai_title", "Feedback AI (post-session analysis)"), font=("Segoe UI", 10, "bold")).grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._feedback_var = tk.StringVar(value="claude")
        fb_row = tk.Frame(f)
        fb_row.grid(row=5, column=0, columnspan=2, sticky="w", padx=8)
        ttk.Radiobutton(fb_row, text=t("prefs.demo_no_api_feedback", "Demo (No API)"), variable=self._feedback_var, value="demo").pack(side=tk.LEFT, padx=(0, 12))
        ttk.Radiobutton(fb_row, text=t("prefs.feedback_claude", "Claude"), variable=self._feedback_var, value="claude").pack(side=tk.LEFT, padx=(0, 12))
        ttk.Radiobutton(fb_row, text=t("prefs.feedback_gemini", "Gemini"), variable=self._feedback_var, value="gemini").pack(side=tk.LEFT, padx=(0, 12))
        ttk.Radiobutton(fb_row, text=t("prefs.feedback_openai", "OpenAI"), variable=self._feedback_var, value="openai").pack(side=tk.LEFT)

        tk.Label(
            f,
            text=t("prefs.demo_mode_note", "Demo mode is fully local/scripted. It never sends audio or text to an API."),
            font=("Segoe UI", 8), foreground="#166534", wraplength=420, justify=tk.LEFT,
        ).grid(row=6, column=0, columnspan=2, sticky="w", padx=8, pady=(4, 0))

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(row=7, column=0, columnspan=2, sticky="ew", pady=12)

        tk.Label(f, text=t("prefs.echo_prevention_title", "Echo Prevention"), font=("Segoe UI", 10, "bold")).grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._mute_speaking_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._mute_speaking_var,
            text=t("prefs.mute_while_speaking", "Mute microphone while AI is speaking (recommended without headphones)"),
        ).grid(row=9, column=0, columnspan=2, sticky="w", padx=8)
        tk.Label(
            f,
            text=t("prefs.mute_explanation", "Prevents the AI from hearing its own voice through your speakers.\nTurn OFF only if you want to barge in and interrupt the AI mid-sentence."),
            font=("Segoe UI", 8), foreground="#6b7280", wraplength=420, justify=tk.LEFT,
        ).grid(row=10, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 4))

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(row=11, column=0, columnspan=2, sticky="ew", pady=12)

        tk.Label(f, text=t("prefs.ai_pace_title", "AI Speaking Pace"), font=("Segoe UI", 10, "bold")).grid(
            row=12, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._pace_var = tk.StringVar(value=t("prefs.pace_normal", "Normal US clinic"))
        pace_cb = ttk.Combobox(
            f, textvariable=self._pace_var, state="readonly",
            values=list(PACE_LABEL_TO_CODE.keys()), width=28,
        )
        pace_cb.grid(row=13, column=0, columnspan=2, sticky="w", padx=8)
        tk.Label(
            f,
            text=t("prefs.pace_explanation", "Applies to live voice sessions through the system prompt. Use Fast or Challenge to train real US hospital listening speed."),
            font=("Segoe UI", 8), foreground="#6b7280", wraplength=420, justify=tk.LEFT,
        ).grid(row=14, column=0, columnspan=2, sticky="w", padx=8, pady=(2, 4))

    def _build_language_tab(self, nb: ttk.Notebook) -> None:
        f = self._tab_frame(nb, t("prefs.language_tab", "Language"))

        tk.Label(f, text=t("prefs.display_language_title", "Display language"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        tk.Label(f, text=t("prefs.ui_language", "Display language"),
                 font=("Segoe UI", 10)).grid(row=1, column=0, sticky="w", padx=8, pady=3)
        self._ui_lang_codes = list(config.UI_LANGUAGES.keys())
        self._ui_lang_var = tk.StringVar()
        self._ui_lang_cb = ttk.Combobox(
            f, textvariable=self._ui_lang_var, state="readonly",
            values=[config.UI_LANGUAGES[c] for c in self._ui_lang_codes], width=28,
        )
        self._ui_lang_cb.grid(row=1, column=1, sticky="w", pady=3)
        tk.Label(f, text=t("prefs.ui_language_hint",
                           "Language for the app's buttons and menus. Restart to fully apply. "
                           "Untranslated text stays in English."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=420,
                 justify=tk.LEFT).grid(row=2, column=0, columnspan=2, sticky="w", padx=8)

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(row=3, column=0, columnspan=2,
                                                    sticky="ew", pady=12)

        tk.Label(f, text=t("prefs.native_language_title", "Native language"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(0, 4))
        tk.Label(f, text=t("prefs.native_language", "Native language:"),
                 font=("Segoe UI", 10)).grid(row=5, column=0, sticky="w", padx=8, pady=3)
        self._lang_codes = list(config.NATIVE_LANGUAGES.keys())
        self._lang_var = tk.StringVar()
        self._lang_cb = ttk.Combobox(
            f, textvariable=self._lang_var, state="readonly",
            values=[config.NATIVE_LANGUAGES[c] for c in self._lang_codes], width=28,
        )
        self._lang_cb.grid(row=5, column=1, sticky="w", pady=3)
        tk.Label(f, text=t("prefs.native_language_hint",
                           "Used for L1-aware feedback and language-specific drills. "
                           "It does not change the app UI language."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=420,
                 justify=tk.LEFT).grid(row=6, column=0, columnspan=2, sticky="w", padx=8)

    def _build_audio_tab(self, nb: ttk.Notebook) -> None:
        f = self._tab_frame(nb, t("prefs.audio_tab", "Audio Devices"))

        tk.Label(f, text=t("prefs.microphone_title", "Microphone"), font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        mic_row = tk.Frame(f)
        mic_row.grid(row=1, column=0, columnspan=2, sticky="ew", padx=8)
        system_default_label = t("prefs.system_default", "(system default)")
        self._mic_var = tk.StringVar(value=system_default_label)
        devices = [system_default_label]
        try:
            from app.voice.audio_io import list_input_devices
            devices += list_input_devices()
        except Exception:
            pass
        self._mic_cb = ttk.Combobox(mic_row, textvariable=self._mic_var,
                                    values=devices, width=50, state="readonly")
        self._mic_cb.pack(side=tk.LEFT)
        self._mic_cb.bind("<<ComboboxSelected>>", lambda e: self._stop_mic_test())
        self._mic_test_btn = ttk.Button(mic_row, text=t("prefs.test_mic", "Test Mic"), command=self._toggle_mic_test)
        self._mic_test_btn.pack(side=tk.LEFT, padx=6)

        self._mic_level_var = tk.StringVar(value="")
        self._mic_level_label = tk.Label(f, textvariable=self._mic_level_var,
                                         font=("Segoe UI", 10), foreground="#16a34a", anchor="w")
        self._mic_level_label.grid(row=2, column=0, columnspan=2, sticky="ew", padx=8)
        tk.Label(f,
                 text=t("prefs.mic_tip", "Tip: if the mic cuts out after a second, try the [MME] version of your microphone in the list above — WASAPI drivers on some laptops silently kill streams."),
                 font=("Segoe UI", 8), foreground="#b45309", wraplength=420, justify=tk.LEFT).grid(
            row=3, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 2))

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(row=4, column=0, columnspan=2, sticky="ew", pady=12)

        tk.Label(f, text=t("prefs.speaker_title", "Speaker / Headphones"), font=("Segoe UI", 10, "bold")).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(0, 4))
        spk_row = tk.Frame(f)
        spk_row.grid(row=6, column=0, columnspan=2, sticky="ew", padx=8)
        system_default_label = t("prefs.system_default", "(system default)")
        self._spk_var = tk.StringVar(value=system_default_label)
        out_devices = [system_default_label]
        try:
            from app.voice.audio_io import list_output_devices
            out_devices += list_output_devices()
        except Exception:
            pass
        self._spk_cb = ttk.Combobox(spk_row, textvariable=self._spk_var,
                                    values=out_devices, width=50, state="readonly")
        self._spk_cb.pack(side=tk.LEFT)
        ttk.Button(spk_row, text=t("prefs.test_speaker", "Test Speaker"), command=self._test_speaker).pack(side=tk.LEFT, padx=6)
        tk.Label(f, text=t("prefs.speaker_tip", "Tip: with a Bluetooth headset, pick its 'Hands-Free' output if the normal one is silent during sessions."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=420, justify=tk.LEFT).grid(
            row=7, column=0, columnspan=2, sticky="w", padx=8)

    def _build_apikeys_tab(self, nb: ttk.Notebook) -> None:
        f = self._tab_frame(nb, t("prefs.apikeys_tab", "API Keys"))

        tk.Label(f, text=t("prefs.apikeys_title", "API Keys"), font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        tk.Label(f, text=t("prefs.apikeys_env_note", "Keys set in the .env file take precedence over values entered here."),
                 font=("Segoe UI", 9), foreground="#6b7280").grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))

        self._key_vars: dict[str, tk.StringVar] = {}
        for row_offset, (key_name, label) in enumerate([
            ("GEMINI_API_KEY",     t("prefs.gemini_api_key", "Gemini API Key")),
            ("ANTHROPIC_API_KEY",  t("prefs.anthropic_api_key", "Anthropic (Claude) API Key")),
            ("OPENAI_API_KEY",     t("prefs.openai_api_key", "OpenAI API Key")),
        ]):
            tk.Label(f, text=label, font=("Segoe UI", 10)).grid(
                row=2 + row_offset, column=0, sticky="w", padx=8, pady=4)
            var = tk.StringVar()
            self._key_vars[key_name] = var
            entry = tk.Entry(f, textvariable=var, width=38, show="•", font=("Segoe UI", 10))
            entry.grid(row=2 + row_offset, column=1, sticky="ew", pady=4)

        tk.Label(f,
                 text=t("prefs.apikeys_note", "• Gemini key: used for voice sessions and optional shadowing TTS\n• Anthropic key: used for post-session feedback and AI Tutor debrief\n• OpenAI key: used for voice sessions (OpenAI Realtime backend)"),
                 font=("Segoe UI", 8), foreground="#6b7280", justify=tk.LEFT).grid(
            row=5, column=0, columnspan=2, sticky="w", padx=8, pady=(12, 0))

    def _build_export_tab(self, nb: ttk.Notebook) -> None:
        f = self._tab_frame(nb, t("prefs.export_tab", "Export"))
        import config

        tk.Label(f, text=t("prefs.export_settings_title", "Export Settings"), font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))

        tk.Label(f, text=t("prefs.docx_folder", "Docx export folder:"), font=("Segoe UI", 10)).grid(
            row=1, column=0, sticky="w", padx=8, pady=3)
        self._docx_dir_var = tk.StringVar()
        docx_row = tk.Frame(f)
        docx_row.grid(row=1, column=1, sticky="ew")
        tk.Entry(docx_row, textvariable=self._docx_dir_var, width=28, font=("Segoe UI", 10)).pack(side=tk.LEFT)
        ttk.Button(docx_row, text=t("prefs.browse_button", "Browse…"), command=self._browse_docx_dir).pack(side=tk.LEFT, padx=4)

        tk.Label(f, text=t("prefs.auto_save_docx", "Auto-save Docx:"), font=("Segoe UI", 10)).grid(
            row=2, column=0, sticky="w", padx=8, pady=3)
        self._auto_save_var = tk.BooleanVar()
        ttk.Checkbutton(f, variable=self._auto_save_var,
                        text=t("prefs.auto_save_label", "Save a report automatically after every session")).grid(row=2, column=1, sticky="w")

        tk.Label(f, text=t("prefs.student_soap", "Student SOAP Note:"), font=("Segoe UI", 10)).grid(
            row=3, column=0, sticky="w", padx=8, pady=3)
        self._student_soap_var = tk.BooleanVar()
        ttk.Checkbutton(f, variable=self._student_soap_var,
                        text=t("prefs.student_soap_label", "Require typing SOAP note after session")).grid(row=3, column=1, sticky="w")

        tk.Label(f, text=t("prefs.backup_folder", "Backup folder:"), font=("Segoe UI", 10)).grid(
            row=4, column=0, sticky="w", padx=8, pady=3)
        self._backup_dir_var = tk.StringVar()
        backup_row = tk.Frame(f)
        backup_row.grid(row=4, column=1, sticky="ew")
        tk.Entry(backup_row, textvariable=self._backup_dir_var, width=28, font=("Segoe UI", 10)).pack(side=tk.LEFT)
        ttk.Button(backup_row, text=t("prefs.browse_button", "Browse…"), command=self._browse_backup_dir).pack(side=tk.LEFT, padx=4)

    def _build_analysis_tab(self, nb: ttk.Notebook) -> None:
        f = self._tab_frame(nb, t("prefs.analysis_tab", "Analysis"))

        tk.Label(f, text=t("prefs.pronunciation_title", "Pronunciation Analysis"), font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._pron_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._pron_var,
            text=t("prefs.pronunciation_label", "Analyze mic audio for L1 pronunciation errors after each session"),
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=8)
        tk.Label(
            f,
            text=t("prefs.pronunciation_warning", "⚠ Requires headphones (no echo).  Sends mic audio to Gemini — adds ~$0.01/session."),
            font=("Segoe UI", 8), foreground="#b45309", wraplength=420, justify=tk.LEFT,
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 4))

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(row=3, column=0, columnspan=2, sticky="ew", pady=12)

        tk.Label(f, text=t("prefs.tts_title", "TTS Engine (Shadowing)"), font=("Segoe UI", 10, "bold")).grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(0, 4))
        tk.Label(f, text=t("prefs.tts_description", "Used to read aloud the ideal shadowing versions in the Feedback window."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=420, justify=tk.LEFT).grid(
            row=5, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 6))
        self._tts_var = tk.StringVar(value="windows")
        tts_row = tk.Frame(f)
        tts_row.grid(row=6, column=0, columnspan=2, sticky="w", padx=8)
        ttk.Radiobutton(tts_row, text=t("prefs.tts_windows", "Windows Default (Free)"), variable=self._tts_var, value="windows").pack(side=tk.LEFT, padx=(0, 12))
        ttk.Radiobutton(tts_row, text=t("prefs.tts_gemini", "Gemini ($)"), variable=self._tts_var, value="gemini").pack(side=tk.LEFT, padx=(0, 12))
        ttk.Radiobutton(tts_row, text=t("prefs.tts_openai", "OpenAI ($)"), variable=self._tts_var, value="openai").pack(side=tk.LEFT)

    def _build_privacy_tab(self, nb: ttk.Notebook) -> None:
        f = self._tab_frame(nb, t("prefs.privacy_tab", "Privacy"))

        tk.Label(f, text=t("prefs.telemetry_title", "Anonymous usage statistics"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._telemetry_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._telemetry_var,
            text=t("prefs.telemetry_toggle",
                   "Share anonymous usage stats to support this free project"),
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=8)
        tk.Label(
            f,
            text=t("prefs.telemetry_detail",
                   "Collected: session start/end, mode, session length, app version, OS, "
                   "UI/native language, country (from system locale), rounded average score.\n"
                   "Never collected: audio, transcripts, API keys, names, or any free text.\n"
                   "Sent with a random anonymous ID and can be turned off anytime."),
            font=("Segoe UI", 8), foreground="#6b7280", wraplength=440, justify=tk.LEFT,
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=8, pady=(4, 0))

    # ── Mic test ─────────────────────────────────────────────────────────────

    _BARS = "▁▂▃▄▅▆▇█"
    _BAR_THRESHOLDS = (50, 100, 200, 400, 800, 1600, 3200)

    def _toggle_mic_test(self) -> None:
        if self._test_capture is not None:
            self._stop_mic_test()
            return
        try:
            from app.voice.audio_io import AudioCapture, resolve_input_device
            name = self._mic_var.get()
            device = resolve_input_device("" if name == "(system default)" else name)
            self._test_capture = AudioCapture(self._on_test_chunk, 16000, device=device)
            self._test_capture.start()
        except Exception as exc:
            self._test_capture = None
            self._mic_level_var.set(t("prefs.mic_test_failed", "Mic test failed: {exc}", exc=exc))
            return
        self._mic_test_btn.config(text=t("prefs.cancel_button", "Cancel"))
        self._poll_test_level()

    def _on_test_chunk(self, data: bytes) -> None:  # PortAudio thread
        import array
        samples = array.array("h")
        samples.frombytes(data[: len(data) - (len(data) % 2)])
        if samples:
            self._test_level = (sum(s * s for s in samples) / len(samples)) ** 0.5

    def _poll_test_level(self) -> None:
        if self._test_capture is None:
            return
        # Keep the stream alive: Realtek/Intel SST WASAPI drivers silently kill
        # streams; ensure_alive() detects the stale timestamp and reopens.
        self._test_capture.ensure_alive()
        lvl = self._test_level
        idx = sum(1 for t in self._BAR_THRESHOLDS if lvl >= t)
        if lvl < 50:
            verdict = t("prefs.mic_no_signal", "No signal — check mic permissions or try a different device")
            color = "#dc2626"
        elif lvl < 200:
            verdict = t("prefs.mic_quiet", "Quiet — speak louder or move closer to the mic")
            color = "#d97706"
        elif lvl < 800:
            verdict = t("prefs.mic_good", "Good — mic is working")
            color = "#16a34a"
        else:
            verdict = t("prefs.mic_strong", "Strong signal — good to go")
            color = "#16a34a"
        self._mic_level_var.set(t("prefs.mic_level", "Input level: {bars}  {verdict}", bars=self._BARS[idx], verdict=verdict))
        if hasattr(self, "_mic_level_label"):
            self._mic_level_label.config(foreground=color)
        self.win.after(100, self._poll_test_level)

    def _test_speaker(self) -> None:
        """Play a short beep through the selected output device."""
        import array, math
        try:
            from app.voice.audio_io import AudioPlayer, resolve_output_device
            name = self._spk_var.get()
            device = resolve_output_device("" if name == "(system default)" else name)
            if getattr(self, "_beep_player", None) is not None:
                self._beep_player.stop()
            rate = 24000
            self._beep_player = AudioPlayer(rate, device=device)
            self._beep_player.start()
            tone = array.array("h", (
                int(11000 * math.sin(2 * math.pi * 440 * i / rate))
                for i in range(int(rate * 0.8))
            )).tobytes()
            self._beep_player.play(tone)
            self.win.after(1500, self._stop_beep)
        except Exception as exc:
            messagebox.showwarning("Test Speaker", f"Could not play test tone:\n{exc}")

    def _stop_beep(self) -> None:
        if getattr(self, "_beep_player", None) is not None:
            self._beep_player.stop()
            self._beep_player = None

    def _stop_mic_test(self) -> None:
        if self._test_capture is not None:
            self._test_capture.stop()
            self._test_capture = None
        if hasattr(self, "_mic_test_btn"):
            self._mic_test_btn.config(text="Test Mic")
            self._mic_level_var.set("")

    def _on_close(self) -> None:
        self._stop_mic_test()
        self._stop_beep()
        if self._has_unsaved_changes():
            answer = messagebox.askyesnocancel(
                t("prefs.unsaved_title", "Unsaved Changes"),
                t("prefs.unsaved_prompt", "You have unsaved changes.\n\nSave before closing?"),
                parent=self.win,
            )
            if answer is True:
                self._save()
                return
            elif answer is None:
                return  # Cancel — keep window open
        self.win.destroy()

    def _load_settings(self) -> None:
        self._backend_var.set(get_setting("voice_backend", "gemini"))
        self._feedback_var.set(get_setting("feedback_backend", config.DEFAULT_FEEDBACK_BACKEND))
        self._tts_var.set(get_setting("tts_backend", "windows"))
        saved_mic = get_setting("input_device", "")
        if saved_mic and saved_mic in self._mic_cb["values"]:
            self._mic_var.set(saved_mic)
        saved_spk = get_setting("output_device", "")
        if saved_spk and saved_spk in self._spk_cb["values"]:
            self._spk_var.set(saved_spk)
        self._docx_dir_var.set(get_setting("docx_export_dir", ""))
        self._auto_save_var.set(get_setting("auto_save_docx", "false") == "true")
        self._student_soap_var.set(get_setting("student_soap_note_typing", "false") == "true")
        self._backup_dir_var.set(get_setting("backup_dir", ""))
        self._pron_var.set(get_setting("pronunciation_analysis_enabled", "false") == "true")
        self._mute_speaking_var.set(get_setting("mute_while_speaking", "true") == "true")
        pace_code = get_setting("ai_speaking_pace", "normal")
        self._pace_var.set(PACE_CODE_TO_LABEL.get(pace_code, "Normal US clinic"))
        lang_code = get_setting("native_language", config.DEFAULT_NATIVE_LANGUAGE)
        if lang_code not in self._lang_codes:
            lang_code = config.DEFAULT_NATIVE_LANGUAGE
        self._lang_var.set(config.NATIVE_LANGUAGES[lang_code])
        ui_code = get_setting("ui_language", "") or i18n.get_language()
        if ui_code not in self._ui_lang_codes:
            ui_code = config.DEFAULT_UI_LANGUAGE
        self._ui_lang_var.set(config.UI_LANGUAGES[ui_code])
        self._telemetry_var.set(
            get_setting(
                "telemetry_consent", config.TELEMETRY_DEFAULT_CONSENT
            ) == "granted")
        # Appearance
        try:
            cur_scale = float(get_setting("font_scale", "1.0"))
        except (TypeError, ValueError):
            cur_scale = 1.0
        closest = min(_TEXT_SIZE_LABELS, key=lambda r: abs(r[2] - cur_scale))
        self._text_size_var.set(t(closest[0], closest[1]))
        self._high_contrast_var.set(get_setting("high_contrast", "false") == "true")
        # Load API keys from env (masked)
        import os as _os
        for key_name in self._key_vars:
            env_val = _os.environ.get(key_name, "")
            self._key_vars[key_name].set(env_val)

    def _browse_docx_dir(self) -> None:
        d = filedialog.askdirectory(title=t("prefs.select_docx_folder", "Select Docx Export Folder"))
        if d:
            self._docx_dir_var.set(d)

    def _browse_backup_dir(self) -> None:
        d = filedialog.askdirectory(title=t("prefs.select_backup_folder", "Select Backup Folder"))
        if d:
            self._backup_dir_var.set(d)

    def _save(self) -> None:
        self._stop_mic_test()
        voice_backend = self._backend_var.get()
        feedback_backend = "demo" if voice_backend == "demo" else self._feedback_var.get()
        set_setting("voice_backend", voice_backend)
        set_setting("feedback_backend", feedback_backend)
        set_setting("tts_backend", self._tts_var.get())
        mic = self._mic_var.get()
        set_setting("input_device", "" if mic == "(system default)" else mic)
        spk = self._spk_var.get()
        set_setting("output_device", "" if spk == "(system default)" else spk)
        set_setting("docx_export_dir", self._docx_dir_var.get())
        set_setting("auto_save_docx", "true" if self._auto_save_var.get() else "false")
        set_setting("student_soap_note_typing", "true" if self._student_soap_var.get() else "false")
        set_setting("backup_dir", self._backup_dir_var.get())
        set_setting("pronunciation_analysis_enabled", "true" if self._pron_var.get() else "false")
        set_setting("mute_while_speaking", "true" if self._mute_speaking_var.get() else "false")
        set_setting("ai_speaking_pace", PACE_LABEL_TO_CODE.get(self._pace_var.get(), "normal"))
        import config
        prev_lang = get_setting("native_language", config.DEFAULT_NATIVE_LANGUAGE)
        chosen_name = self._lang_var.get()
        new_lang_code = prev_lang
        for code in self._lang_codes:
            if config.NATIVE_LANGUAGES[code] == chosen_name:
                set_setting("native_language", code)
                new_lang_code = code
                break

        # Update API keys in the running process and persist them to .env so
        # they survive a restart.
        from app import api_keys as _api_keys
        changed_keys = {}
        for key_name, var in self._key_vars.items():
            val = var.get().strip()
            if val and val != os.environ.get(key_name, ""):
                changed_keys[key_name] = val

        if changed_keys and not _api_keys.apply_and_persist(changed_keys, source="preferences"):
            messagebox.showwarning(
                t("prefs.title", "Preferences"),
                t("prefs.apikeys_error", "Could not write API keys to .env — they will work for this session only."),
            )

        # Display (UI) language. Applies to newly opened windows immediately; a
        # restart is needed to relabel already-built widgets, so we say so.
        prev_ui = get_setting("ui_language", "") or i18n.get_language()
        new_ui = prev_ui
        chosen_ui_name = self._ui_lang_var.get()
        for code in self._ui_lang_codes:
            if config.UI_LANGUAGES[code] == chosen_ui_name:
                new_ui = code
                break
        ui_changed = (new_ui != prev_ui)
        if ui_changed:
            set_setting("ui_language", new_ui)
            i18n.set_language(new_ui)

        # Anonymous-telemetry consent.
        telemetry.set_consent(self._telemetry_var.get())

        # Appearance: map the chosen label back to a font scale and persist
        # both accessibility settings, then re-apply the theme live.
        prev_scale = get_setting("font_scale", "1.0")
        prev_contrast = get_setting("high_contrast", "false")
        new_scale = "1.00"
        for key, default, scale in _TEXT_SIZE_LABELS:
            if t(key, default) == self._text_size_var.get():
                new_scale = f"{scale:.2f}"
                break
        set_setting("font_scale", new_scale)
        new_contrast = "true" if self._high_contrast_var.get() else "false"
        set_setting("high_contrast", new_contrast)
        appearance_changed = (new_scale != prev_scale or new_contrast != prev_contrast)
        if appearance_changed and self._on_appearance_changed:
            self._on_appearance_changed()

        lang_changed = (new_lang_code != prev_lang)
        if lang_changed and self._on_language_changed:
            self._on_language_changed()

        msg = t("prefs.saved", "Settings saved.")
        if lang_changed:
            msg += t("prefs.lang_refreshed", "\n\nNative language changed — the case list has been refreshed.")
        if ui_changed:
            msg += t("prefs.ui_lang_restart", "\n\nDisplay language changed — restart the app to fully apply it.")
        messagebox.showinfo(t("prefs.title", "Preferences"), msg)
        self._initial_values = self._current_values()  # reset dirty-check after save
        self.win.destroy()

